# 07. 非機能要件・リポジトリ構成・テスト戦略

## 1. 性能

| 項目 | 目標 | 実装方針 |
| --- | --- | --- |
| `turns/next` | p95 < 50 ms（localhost） | 1 クエリ 1 行取得。ターン単位でしか読まない設計（02 §5 M1） |
| セッション開始操作 → 会話開始 | < 1 s（バンクヒット時） | DB から 1 行。生成を待たない |
| 新規会話のリクエスト → 会話開始 | 2 分以内（生成時） | SSE で進捗、タイムアウト 180 s、超過で seed 提示 |
| 語群生成 | < 20 ms | 決定論（06 §4） |
| 採点（1 ターン） | < 30 ms | LCS / 編集距離は |A| ≤ 20 で打ち切り。超過は切捨て |
| メモリ | 常時 < 300 MB | 音声を保存しない、モデルは持たない |
| ストレージ | 100 シーンで < 10 MB | 音声なし。`payload_json` のみ |

LLM は上表のいずれのパスにも無い（01 §6）。

## 2. セキュリティ・プライバシー

| 項目 | 方針 |
| --- | --- |
| 結合先 | `127.0.0.1` バインド既定。LAN 公開は明示的な設定変更時だけ（LAN 公開時はヘッダーに警告表示） |
| 認証 | なし（単一ローカルユーザー）。LAN 公開時に限って共有トークンを要求できる構造にする |
| 音声 | ブラウザ内処理。サーバに送らない。Web Speech API を使った場合のみ音声が発話元ベンダへ渡る。UI に常時アイコン表示 |
| LLM への入力 | 台本生成のプロンプトにお題・レベル・直近タイトル以外を含めない（履歴・個人情報は送らない） |
| 保存データ | 会話テキストと採点結果のみ。パスワード系は持たないため `.env` は Git 管理外（既定の `.gitignore`） |
| CORS | 開発時 `http://localhost:5173` のみ許可。本番ビルドは同一オリジン配信 |

## 3. 設定（環境変数）

```bash
API_HOST=127.0.0.1
API_PORT=8000
DB_PATH=./var/app.db

LLM_BASE_URL=http://192.168.11.45:8080/v1
LLM_MODEL=qwen3.8-flash-next-unsloth-ud-iq4_xs
LLM_CONNECT_TIMEOUT_S=10
LLM_READ_TIMEOUT_S=180
LLM_MAX_PARALLEL=1              # 01 §3。>1 は実験用にのみ開放
LLM_WARMUP_AT_START=true        # 起動時に 1 トークン投げて疎通確認（/health と併用）

SCENE_BANK_TARGET=6
SCENE_MAX_TOTAL=120
SEED_DIR=./seeds
POOL_DIFFICULTY=normal          # friendly | normal | hard
FEEDBACK_LLM_ENABLED=true       # false にすると template 文のみ（05 §6 / 06 §10）
```

検証手順：起動時に `GET /v1/models` でモデル ID の存在を確認し、無ければ `degraded` で起動を続ける
（**LLM が無ければ起動しない、を作ってはいけない**。03 §9）。

**ブラウザ側の設定は env にしない。** API URL とキー以外的設定（翻訳の既定表示、録音自動停止、
ASR の可否、採点の厳しさ、TTS の話速など。05 §7 / 06 §9）は `localStorage` に保存し、
既定値だけを `packages/shared/src/types.ts` と同じ箇所で定義する。サーバには送らない。

## 4. リポジトリ構成

```
ai-language-tutor/
├── apps/
│   ├── speaking/            # React + Vite
│   │   └── src/{screens,components,hooks,asr}
│   └── listening/           # React + Vite
│       └── src/{screens,components,hooks,pool}
├── packages/
│   └── shared/              # 両アプリ共通（アプリから直接参照、npm workspace）
│       └── src/{types.ts,apiClient.ts,DialogueRunner.tsx,subtitles,tts,scoringUtils}
├── backend/
│   ├── app/{main.py,routers,services,db.py,llm_client.py,validators,prompts}
│   ├── migrations/001_init.sql
│   └── tests/
├── seeds/                   # シーン 6 件（03 §8）＋ seed 説明文
│   ├── convenience-store.json
│   ├── returning-a-sweater.json
│   ├── ...
├── content/                 # 静的リソース（LLM 生成物は置かない）
│   ├── situation-seeds.json # お題プール 60 件（03 §5）
│   ├── word-bank/{pos,confusion}.json
│   ├── lexicon/{a1,a2,b1,b2}.json
│   ├── chunks.json          # 06 §4.2
│   └── levels/{a1,a2,b1,b2}.json
├── docs/design/             # 本ディレクトリ
├── .github/workflows/ci.yml
└── README.md
```

- 2 アプリは**別パッケージ**（共有ロジックは `packages/shared`）。単一アプリ内にタブで同居させる案は、
  画面設計と操作が根本的に違うため却下。
- `content/` はレビューで中身を読める形式（JSON）に保ち、生成物をコミットしない。

## 5. テスト戦略

### 5.1 自動テスト

| レイヤ | 対象 | 主なケース |
| --- | --- | --- |
| 単体（后端） | `validators` | 03 §6 の V1〜V11 を NG サンプル付きで全パターン |
| 単体（后端） | `scoring/read_aloud` | 完全一致／near miss／語順逆行／挿入多すぎ／空テキスト |
| 単体（后端） | `scoring/assemble` | 06 §5 と同じ例を手計算した値で検証（余剰混入 12 点差の確認） |
| 単体（后端） | `pool` | W1〜W5 の制約が常に成立すること（1,000 件の擬似応答でプロパティテスト） |
| 単体（前端） | `DialogueRunner` | ターン進行、スキップ、中断再開、`TURN_MISMATCH` 復旧 |
| 単体（前端） | `asr` クラパ | イベント列からの `asrText` 組立、`no-speech` 処理 |
| 契約テスト | API ↔ `types.ts` | `schemathesis` もしくは OpenAPI → 型生成の CI チェック |
| E2E | 両アプリ | **モック LLM を使った 1 本の完走テスト（生成 → 役割選択 → 全ターン → 結果）** |
| E2E | フォールバック | LLM を遮断して seed で完走（03 §9 の不変条件） |

- **LLM を CI で呼ばない**。実 LLM との結合テストは `@pytest.mark.llm` で分離し、手元ネットワーク内の
  ワークフローでのみ実行する（01 の実在サーバが必要）。
- LLM モックは 3 系統：正常 JSON／不完全 JSON（`finish_reason: length`）／疎通 NG。

### 5.2 手動チェックリスト（リリース前）

1. マイク拒否で speaking が音声なしモードに落ち、スコアの別枠表示が出ること。
2. `speechSynthesis` の音声が無い環境で listening が字幕フォールバックになること。
3. 生成中のブラウザリロードで、ジョブが再開されること（`queued` のまま残っている）。
4. 同じシーンを 2 アプリで選んで、どちらも最後まで進行すること。
5. 1 ターン 18 語超・3 ターン連続・未使用話者、といった壊れシーンを seed に入れて UI が破綻しないこと。

## 6. 実装フェーズ

フェーズごとに動くものが残り、レビューできる粒度で切る。

| フェーズ | 成果 | 完了条件 |
| --- | --- | --- |
| F0 | リポジトリ雛形（monorepo, FastAPI, SQLite migration, shared） | `make dev` で 2 アプリ + API が立つ |
| F1 | seed シーン 6 件 + `scenes`/`sessions` API + 会話再生 UI | LLM なしで両アプリが全ターン完走（03 §9） |
| F2 | `llm_client` + プロンプト + 検証 + ジョブ / SSE | 実機で 1 シーン生成、V1〜V11 が失敗を正しく弾く |
| F3 | speaking：録音・ASR 採点・結果画面 | 採点ロジックの単体テスト passing、実発話で 3 回試行 |
| F4 | listening：語群生成・判定・採点・ヒント | プロパティテスト passing、余剰単語が意図どおり混ざる |
| F5 | 履歴・統計・フィードバック（LLM / template） | 履歴からセッションを再生できる |
| F6 | バンクロール・難易度・設定画面・アクセシビリティ微調 | 手動チェックリスト全項目 |

### コミット粒度

各フェーズを 3〜6 コミットに割る（例 F2 = `llm client` / `prompts+schema` / `validators` / `jobs+sse` / `tests`）。
仕様の見直しは該当文書を同じ PR で更新する（**コードが先に進むと仕様が読まれなくなる**）。

## 7. リスクと対処

| リスク | 影響 | 対処 |
| --- | --- | --- |
| ローカル LLM が会話品質を出せない（同じ展開・語彙崩れ） | 練習意味が落ちる | お題プール 60 件、`recent_titles`  除外、`level_confidence` と警告表示、seed 充実 |
| 生成 2 分が体験として辛抱できない | 「都度作成」が避けて使われる | バンクロール（在庫 6）で取り出しを既定化。明示生成はボタン 1 つ |
| Web Speech ASR が使えないブラウザがある | speaking が採点不能 | 05 §4.3 の音声なしモード。`AsrProvider` で差し替え可能に |
| 量子化モデルで JSON が壊れる | 生成失敗 | 構造化出力 strict + 検証 + 自動修復 + 1 リトライ。最終防波堤は seed |
| 罠語が別解を作り判定が怪しくなる | listening の不満 | D1/D3 の品詞不適フィルタ（06 §4.3 W4）と `variants` で吸収、手計算テストで固定 |
| 会話が一人相撲になる（ユーザーの応答が噛み合わなくても進む） | 学習効果の疑問 | 合否で止めず、不合格ターンを結果画面で復習させる設計（05 §5.5 / 06 §6）。自由応答形式は拡張として温存 |
