# 04. データモデルと API 契約

共通。物理スキーマ、HTTP API、共有型定義を定める。アプリ側はこれ以外に永続化しない。

## 1. SQLite スキーマ

`backend/migrations/001_init.sql`。UTF-8、`PRAGMA foreign_keys = ON`、`journal_mode = WAL`。

```sql
CREATE TABLE scenes (
  id                TEXT PRIMARY KEY,            -- "sc_<ulid>"
  title             TEXT NOT NULL,
  topic             TEXT,
  level             TEXT NOT NULL,               -- A1 | A2 | B1 | B2
  language          TEXT NOT NULL DEFAULT 'en',  -- 会話の言語（当面は en のみ）
  summary           TEXT,                        -- 日本語
  payload_json      TEXT NOT NULL,               -- DialogueScene（§3）
  source            TEXT NOT NULL CHECK (source IN ('generated','seed')),
  status            TEXT NOT NULL CHECK (status IN ('unused','consumed','archived')),
  validation_json,                               -- 検証結果。警告を UI に出すために保持
  prompt_tokens     INTEGER,
  completion_tokens INTEGER,
  reasoning_tokens  INTEGER,
  generation_secs   REAL,
  created_at        TEXT NOT NULL,
  consumed_at       TEXT
);
CREATE INDEX idx_scenes_status ON scenes(status, created_at);

CREATE TABLE scene_word_pools (
  scene_id       TEXT NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
  turn_index     INTEGER NOT NULL,
  pool_json      TEXT NOT NULL,   -- 決定論生成済みの word pool（06 §4）。再生産可能だが再現のために保存
  created_at     TEXT NOT NULL,
  PRIMARY KEY (scene_id, turn_index)
);

CREATE TABLE scene_jobs (
  id           TEXT PRIMARY KEY,                 -- "sj_<ulid>"
  state        TEXT NOT NULL CHECK (state IN ('queued','running','succeeded','failed')),
  request_json TEXT NOT NULL,                    -- {speaker_count, level, seed, purpose}
  scene_id     TEXT REFERENCES scenes(id),
  error_code   TEXT,
  error_msg    TEXT,
  attempts     INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL,
  started_at   TEXT,
  finished_at  TEXT
);
CREATE INDEX idx_scene_jobs_state ON scene_jobs(state, created_at);

CREATE TABLE sessions (
  id               TEXT PRIMARY KEY,             -- "se_<ulid>"
  app              TEXT NOT NULL CHECK (app IN ('speaking','listening')),
  scene_id         TEXT NOT NULL REFERENCES scenes(id),
  user_speaker_id  TEXT NOT NULL,
  status           TEXT NOT NULL CHECK (status IN ('running','finished','abandoned')),
  current_index    INTEGER NOT NULL DEFAULT 0,
  score_total      REAL NOT NULL DEFAULT 0,
  started_at       TEXT NOT NULL,
  finished_at      TEXT
);
CREATE INDEX idx_sessions_scene ON sessions(scene_id);

CREATE TABLE attempts (
  id           TEXT PRIMARY KEY,                 -- "at_<ulid>"
  session_id   TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  turn_index   INTEGER NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('read_aloud','assemble','skip')),
  payload_json TEXT NOT NULL,                    -- §3.3 の AttemptPayload（試行ログは保存必須）
  result_json  TEXT NOT NULL,                    -- 採点結果（ScoringResult）
  score        REAL NOT NULL DEFAULT 0,
  duration_ms  INTEGER,
  created_at   TEXT NOT NULL
);
CREATE INDEX idx_attempts_session ON attempts(session_id, turn_index);

CREATE TABLE feedback_messages (
  id          TEXT PRIMARY KEY,
  session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  content     TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
```

- 主キーは文字列 ULID。時刻順が並びに効くので「新しい会話の一覧」が作れる。
- 音声ファイルは保存しない（05 §6）。保存するのは ASR からのテキストとスコアのみ。
- 単語テーブル（word bank）は**移行データではなくアプリ同梱の JSON リソース**とし、DB には置かない。

## 2. HTTP API

Base: `http://localhost:8000/api/v1`。API の JSON は `camelCase`。認証なし（localhost 限定、07 §2）。

`scene.scene_json` は LLM 出力を **snake_case のまま**保存する（03 §4 のスキーマが正）。サーバが読み出すときだけ `speaker_id → speakerId`、`meaning_ja → meaningJa` のように変換し、クライアントに snake_case を見せない。

### 2.1 ヘルス／設定

| Method | Path | 説明 |
| --- | --- | --- |
| GET | `/health` | `{status:"ok"\|"degraded", llmReachable:bool, bankUnused:int, seedLoaded:bool}` |

### 2.2 シーン／生成ジョブ

| Method | Path | Body / Query | 説明 |
| --- | --- | --- | --- |
| POST | `/scene-jobs` | `{speakerCount?:2\|3, level?, purpose?}` → 201 `SceneJob` | 生成依頼。同じ `level` で在庫があっても**明示依頼なら生成する**（「そのつど」の担保） |
| GET | `/scene-jobs/{id}` | → `SceneJob` | ポーリング代わりの取得 |
| GET | `/scene-jobs/{id}/events` | SSE（03 §3） | 進捗 |
| GET | `/scenes/next?app=&level=&speakerCount=` | → `SceneOffer` | バンクから取得（**この時点で消費扱い**）。在庫なしは 409 `NO_SCENE_AVAILABLE` |
| GET | `/scenes/{id}` | → `ScenePublic` | 一覧・履歴表示用。`turns[].text` は `null`（04 §3.2） |

### 2.3 セッション

| Method | Path | Body | 説明 |
| --- | --- | --- | --- |
| POST | `/sessions` | `{app, sceneId, userSpeakerId}` → 201 `Session` | 役割を確定して開始 |
| GET | `/sessions/{id}` | | 再生用スナップショット（M1 準拠：後続ターンは含まない） |
| GET | `/sessions/{id}/turns/next` | | **API の中心**。`{kind:"npc"\|"user"\|"done", turn}` を返す |
| POST | `/sessions/{id}/attempts` | `AttemptInput` → `ScoringResult` | 試行の送信と採点。`kind:"skip"` でスキップ。次インデックスは `ScoringResult.nextIndex` |
| POST | `/sessions/{id}/finish` | `{reason:"user"\|"complete"}` → `Feedback` | 終了。既定はテンプレート文。`FEEDBACK_LLM_ENABLED=true` のとき LLM で 1 回だけ生成（05 §6 / 06 §10） |
| POST | `/sessions/{id}/abandon` | | 中断 |

### 2.4 履歴

| Method | Path | 説明 |
| --- | --- | --- |
| GET | `/sessions?app=&status=&limit=` | 一覧（`SceneBrief` を添付） |
| GET | `/sessions/{id}/timeline` | 全ターン + 全試行。**セッション終了後に限り**台本全文を返す |
| GET | `/stats/summary` | 直近 30 日の練習回数・平均スコア・弱点カテゴリ |

`/sessions` 一覧・`/timeline`・`/stats/summary` は履歴・統計画面（フェーズ F5、07 §6）用。
セッション中のAPI は §2.3 だけを使う。POST `/asr`（whisper ローカル ASR）は `AsrProvider='whisper-local'` を
選んだときだけ呼ぶ拡張で、MVP では未実装（05 §4）。

### 2.5 エラー規約

```json
{ "error": { "code": "NO_SCENE_AVAILABLE", "message": "...", "retryable": false } }
```

| code | HTTP | 意味 |
| --- | --- | --- |
| `LLM_UNREACHABLE` | 503 | LLM サーバ疎通 NG（`/health` は 200 で `degraded`） |
| `LLM_TIMEOUT` | 504 | 180 s 超 |
| `SCENE_VALIDATION_FAILED` | 422 | 検証 NG を修復できず |
| `NO_SCENE_AVAILABLE` | 409 | バンク・シードともに在庫なし |
| `TURN_MISMATCH` | 409 | 送信した `turnIndex` が現在地と違う（二重送信・競合） |
| `SESSION_NOT_RUNNING` | 409 | すでに終了済み |
| `ASR_UNAVAILABLE` | 501 | クライアントが ASR なしでスコアを送った（05 §5 のモード表記を参照） |

`TURN_MISMATCH` は想定内の競合。クライアントは `GET /sessions/{id}/turns/next` を引き直して復旧する。

## 3. 共有型定義（`packages/shared/src/types.ts`）

### 3.1 シーン

```ts
export type Level = 'A1' | 'A2' | 'B1' | 'B2';

export interface Speaker {
  id: string;          // 's1' | 's2' | 's3'
  name: string;
  roleLabel: string;
  persona: string;
}

/** 1 ターン。text は secret なので、公開用 ScenePublic では常に null */
export interface Turn {
  index: number;
  speakerId: string;
  stageNote: string;
}

export interface ScenePublic {
  id: string;
  title: string;
  topic: string | null;
  level: Level;
  summary: string;
  language: 'en';
  speakers: Speaker[];
  vocabulary: { word: string; meaningJa: string }[];
  turnCount: number;
  warnings: string[];
  degraded: boolean;    // seed フォールバックで得たシーンなら true
}

/** 新規会話リクエストで「取り出された」ことを表す。ここで消費扱いになる */
export interface SceneOffer {
  sceneId: string;
  title: string;
  level: Level;
  speakers: Speaker[];
  turnCount: number;
  degraded: boolean;    // true なら seed／在庫切れフォールバック。UI で明示する
}

/** `POST /sessions/{id}/finish` の返却。既定はテンプレート文（05 §6 / 06 §10） */
export interface Feedback {
  mode: 'template' | 'llm';                 // LLM が使えなければ template（01 §2 の不変条件）
  body: string;                             // 1 パラグラフの所感
  focus: { label: string; count: number }[]; // 多く出た問題語・類型（上位 3）
}

/** サーバ内部（DialogueScene）。LLM 出力はこの形で、そのまま payload_json に保存 */
export interface DialogueScene extends Omit<ScenePublic, 'id' | 'turnCount' | 'warnings' | 'degraded'> {
  turns: (Turn & { text: string; ja: string; variants: string[] })[];
}
```

- `text` が正解の台本（英語）。`ja` はその日本語訳で、UI の「翻訳」表示にだけ使う（学習者は日本語話者を想定）。`ja` は `turns/next` でそのターンになったときだけ渡す（§3.2）。

### 3.2 シークレットの扱い

| レスポンス | 含むもの | 含まないもの |
| --- | --- | --- |
| `SceneOffer` | 進行に必要な進行位置・ユーザー役割 | すべての `text` |
| `turns/next`（NPC） | その 1 ターンの `text`, `ja`, `stageNote`, `speaker` | 他ターン |
| `turns/next`（ユーザー／speaking） | `turnIndex`, `text`, `ja`, `stageNote`（受け取った瞬間に破棄する前提） | 他ターン |
| `turns/next`（ユーザー／listening） | `wordPool`, `expectedWordCount`, `hintSlots` | `answerText`（サーバ側でのみ保持）、`isDistractor` |

> **`answerText` をレスポンスに出さないのは仕様上の必須事項**で、レビュー時に確認する（02 §5 の M2・M3 に対応）。
> listening で `answerText` を渡さないのは、ブラウザの DevTools に正解を出さないためではなく、
> **音声再生読み上げる側（TTS）のバグで読み上げられる**ことを防ぐため。word pool からでも推測は可能だが、
> 表示される情報と音声の情報源を分離しておく。

### 3.3 試行と採点

```ts
export type AttemptInput =
  | { kind: 'read_aloud'; turnIndex: number; asrText: string; asrProvider: AsrProvider;
      audioDurationMs: number; silenceGapsMs: number[]; recordedAt: string;
      mode: 'asr' | 'self_eval' | 'none' }
  | { kind: 'assemble'; turnIndex: number; pickedTokens: PickedToken[];
      hintsUsed: number; msElapsed: number }
  | { kind: 'skip'; turnIndex: number };

export type AsrProvider = 'webspeech' | 'whisper-local' | 'none';

export interface ScoringResult {
  score: number;                     // 0..100
  breakdown: Record<string, number>; // 採点軸の内訳（05 §5 / 06 §6）
  detail: SpeakDetail | AssembleDetail;
  accepted: boolean;
  nextIndex: number;
}
```

### 3.4 word pool

```ts
export interface PickedToken { poolIndex: number; word: string; }
export interface WordPool {
  turnIndex: number;
  tokens: { word: string; isDistractor: boolean }[]; // クライアントには isDistractor を渡さない
  order: 'shuffled';
  seed: number;
}
```

`isDistractor` は**サーバ側で保持し、クライアントには渡さない**（06 §4.4 の検証はサーバで行うため、
サーバ側でも `expectedAnswer` と突き合わせて再検証する）。

## 4. API を選ぶ際の設計判断

| 判断 | 採用 | 棄却 | 理由 |
| --- | --- | --- | --- |
| 進行方式 | クライアント主導（REST 1 ターン 1 取得） | WebSocket の双方向 | サーバに会話を保持させすぎると再開・デバッグが難しい。音声はブラウザ内で完結するため双方向不要 |
| 進捗 | SSE | WebSocket | 一方向で足りる。再接続が素朴に効く |
| 採点の実行場所 | listening=クライアント（サーバは再検証）、speaking=サーバ | 全部クライアント | 採点ロジックをテストしやすく、アプリ間で再計算ロジックを共有するため |
| 台本の送信 | 1 ターンずつ | 全ターンの暗号化一括受信 + クライアント復号 | シークレット管理が過剰。1 ターンあたりの往復（localhost で ~1ms）は許容範囲 |
| ORM | なし（`sqlite3` + 生 SQL） | SQLAlchemy | スキーマが小さく、マイグレーション差分を読める方が運用が楽 |
