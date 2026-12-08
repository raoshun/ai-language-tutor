# 03. シーン生成パイプライン

「都度作成」を実装する場所。ローカル LLM の 1〜2 分かかる生成を、いかにして体験を壊さずに成立させるかが主眼。

## 1. 要求の分解

| 要求 | 意味 | 設計への帰結 |
| --- | --- | --- |
| 会話シーンを**そのつど**作成する | 毎回ちがう題材・台本 | キャッシュヒットで終わらせない。ただし「毎回その場で生成」は体験として成立しない |
| 2 人以上 | 2 既定、3 はオプション | スキーマで `minItems: 2, maxItems: 3` |
| ユーザーが一人を担当 | 全話し手が会話し、欠けても成立する台本 | 役割数とターン配分の検証規則 |
| 両アプリで同じシーンを流用 | listening 用に語群の素材も要る | 語彙を 1 回の呼び出しで同時に生成 |

## 2. 2 経路の取得モデル

```mermaid
flowchart TD
  U[アプリ: 新しい会話] --> P{シーンバンクに\n未使用がある?}
  P -- あり --> T[未使用シーンを取り出す<br/>≈100ms]
  P -- なし --> F{seed シーンが<br/>読み込み済み?}
  F -- 即時モード --> T2[即座に seed を返す<br/>バックグラウンドで生成継続]
  F -- 待つモード --> G
  T --> R[ready]
  T2 --> R
  B[バンクロール: サーバ起動時 / 空き時] --> G[生成キュー投入]
  G --> W[ワーカー 1 並列]
  W --> L[LLM json_schema 呼び出し]
  L --> V[検証]
  V -- OK --> S[(scenes に保存<br/>unused としてバンク入り)]
  V -- NG --> RT[エラーフィードバック付き 1 回だけ再試行]
  RT --> L
  RT -- 失敗 --> X[ジョブ failed<br/>UI は seed を案内]
```

- **バンクロール**：サーバ起動時に `SCENE_BANK_TARGET`（既定 6、07 §3）まで生成。セッションが 1 つ消費するたびに 1 つ補充。
  「そのつど作成」の体験は、**バンクから毎回ちがうものを取り出す**ことで満たす（同一シーン再利用は既定しない）。
- **明示生成**：ユーザーが UI で「新しい会話をリクエスト」を押すと、ジョブが未投入でもその場で投入し、生成完了を待つ。
  進捗は SSE で出す（§3 のイベント）。1〜2 分かかることを UI に最初から書かせ、待っている必要はないと伝える。

## 3. 生成ジョブ

`scene_jobs` テーブル（04）で行う。

| 状態 | 遷移 |
| --- | --- |
| `queued` | 投入時。キューは FIFO |
| `running` | ワーカーが LLM を呼んだ |
| `succeeded` | 検証 OK、`scenes` に 1 行追加済み |
| `failed` | 検証 NG を 2 回、またはタイムアウト／サーバ疎通 NG |

SSE（`GET /scene-jobs/{id}/events`）で送出するイベント：

| event | data | 用途 |
| --- | --- | --- |
| `status` | `{state}` | 状態変化 |
| `usage` | `{prompt_tokens, completion_tokens, reasoning_tokens, seconds}` | 実測値の蓄積（01 §4 の宿題） |
| `partial` | `{title}` | タイトル確定時点で表示して「動いている」感を出す（パーサが許す場合のみ） |
| `done` | `{scene_id}` | 完了 |
| `error` | `{code, message, retryable}` | 失敗。`retryable` は再試行ボタンを出すか |

## 4. 出力スキーマ（`response_format.json_schema`）

strict モードで動作確認済み（01 §3）。**フィールド順 = 生成順**になることを利用し、
セマンティックに重要なもの（話者・台本）を前に、付随情報（語彙・翻訳）を後ろに置く。
後ろは途中で切れても捨てて使えるため。

```jsonc
{
  "name": "dialogue_scene",
  "strict": true,
  "schema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["title", "level", "summary", "speakers", "turns"],
    "properties": {
      "title":     { "type": "string" },
      "level":     { "type": "string" },            // "A1" | "A2" | "B1" | "B2"
      "summary":   { "type": "string" },            // 日本語 1 文。字幕なしで何の話か掴むための説明
      "speakers":  { "type": "array", "minItems": 2, "maxItems": 3, "items": {
        "type": "object", "additionalProperties": false,
        "required": ["id", "name", "role_label", "persona"],
        "properties": {
          "id":         { "type": "string" },       // "s1" / "s2" / "s3" のいずれか
          "name":       { "type": "string" },
          "role_label": { "type": "string" },       // "clerk" 等の役割
          "persona":    { "type": "string" }        // 英語 3〜8 語。喋り方の指針
        } } },
      "turns":     { "type": "array", "minItems": 6, "maxItems": 12, "items": {
        "type": "object", "additionalProperties": false,
        "required": ["speaker_id", "text", "stage_note", "ja", "variants"],
        "properties": {
          "speaker_id": { "type": "string" },
          "text":       { "type": "string" },       // 英語 8〜18 語（正解の台本）
          "stage_note": { "type": "string" },       // 英語 2〜8 語のト書き。字幕には出さない
          "ja":         { "type": "string" },       // text の日本語訳（学習者の母語。任意言語へ拡張できる位置）
          "variants":   { "type": "array", "maxItems": 2, "items": { "type": "string" } }
        } } },                            // variants: listening で意味を通す言い換え（0 個可）
      "vocabulary": { "type": "array", "maxItems": 14, "items": {
        "type": "object", "additionalProperties": false,
        "required": ["word", "meaning_ja"],
        "properties": {
          "word":       { "type": "string" },       // 台本に実際に出現する語／句
          "meaning_ja": { "type": "string" }       // 語の意味（日本語）
        } } }
    }
  }
}
```

**トークン予算の設計**（01 の 13 tok/s からの逆算）

| | 推定語数 | 推定トークン |
| --- | --- | --- |
| speakers（3）＋メタ | 60 | 120 |
| turns（10 × 〜24 語） | 240 | 520 |
| variants + stage_note | 60 | 130 |
| vocabulary（10） | 40 | 90 |
| 記号・改行 | — | 180 |
| **合計** | | **≈ 1,040（+ reasoning 〜250）→ 80〜100 s** |

`max_tokens = 1600`。`finish_reason == "length"` なら **リトライせず**、
vocabulary と variants が欠けた部分として扱う（あるものだけ採用し、欠けた分は §7 の決定論で補う）。

生成物はこの JSON をそのまま `scene.scene_json` に格納する。ただし `title` は `title_json.title_en`、
`summary` は `summary_json.summary_ja` にもコピーする（04 §2.1）。訳を増やすときは同じ場所に
`title_ja` のように列を足す。

## 5. プロンプト

生成は 1 呼び出し。プロンプト長は prefill コストに直結するため **900 語以内に抑える**。01 §3 で実測した prefill は
10.9〜21.5 tok/s（128 トークンのプロンプトで 6〜12 s）と遅い。プロンプトを 2 倍にすれば待機時間もおおむね 2 倍になる。実測の幅が大きい理由は 01 §3 の注記の通り未調査なので、**プロンプトを短く保つこと**と、1,000 トークン程度のプロンプトで待ち時間を測り直すことを、どちらも行う（01 §3 の宿題）。

```text
[system]
You write listening-and-speaking practice dialogues for English learners.
Rules:
- Everyday situations at native speaking speed. No fantasy, no business jargon, no brand names.
- Every line is something a real person says out loud. Contractions required ("I'm", "that's").
- Levels: A1 short concrete sentences. A2 simple exchanges. B1 opinions and follow-ups. B2 nuance.
- Never repeat a sentence. Never let a later line contradict an earlier one.
- The last line closes the conversation naturally.
Output: a single JSON object. No prose.
```

```text
[user]
Write a dialogue.
situation seed: {seed}
participants: {speaker_count}
level: {level}
language: English
Rules for this task:
1. Each speaker has at least 2 turns. No speaker has more than 3 turns in a row.
2. Speaker "{user_candidate_id}" must have between 3 and 6 turns.
3. Each line: 1 to 3 sentences, 8 to 18 words, and it must react to the previous line.
4. speaker_id values: only "s1", "s2", "s3".
5. "variants": a shorter or simpler reply that still fits the previous line. [] if it would change meaning.
6. "vocabulary": 6 to 12 words or phrases that actually appear in the lines.
7. "ja" and "meaning_ja" are written in Japanese. Translate the meaning, not the words, and keep the plain style of spoken language.
seeds must not repeat: {recent_titles}
```

- `{seed}`：お題。`content/situation-seeds.json`（07 §4）のお題（`"returning a sweater that does not fit"` 等）から毎回ちがうものを使う。
  これが「そのつど作成」の多様性の主な源泉なので、プールは **最低 60 件**、使用中のものを除外して抽出する。
- `{user_candidate_id}`：後から役割を選べるように、**特定の役割を優遇しない**発話を要求する。
  代わりに §7 のユーザーターン数の検証は「どの役割を選んでも 3〜6 ターンになる」に緩めて検証する。
- `{recent_titles}`：直近 10 シーンのタイトル。LLM の「コーヒー注文化」を防ぐ。
- 検証 NG 時のリトライは、ユーザーメッセージ末尾に `Problems found: {list}` を追記する。

## 6. 検証（`dialogue_validator`）

順に実行し、NG を**全部集めて**から 1 回だけリトライに渡す（1 回 1 NG だとはがく）。

| # | 検証 | NG の扱い |
| --- | --- | --- |
| V1 | JSON パース／スキーマ準拠 | 回復不能 → failed |
| V2 | `speaker_id` が speakers の id の部分集合 | 自動修復可（一意に決まる場合のみ。例: "1"→"s1"） |
| V3 | 話し手ごとに 2 ターン以上、連続 4 ターン以上なし | NG → リトライ |
| V4 | 未使用の speaker がいない | NG → リトライ |
| V5 | どの役割を選んでもユーザーターンが 3〜6 ある | NG → リトライ |
| V6 | 1 ターン 1〜3 文、**4〜20 語**（プロンプトの指示は 8〜18 語だが、LLM の語数コントロールは緩いので検証側は広く許容し、範囲外だけを NG にする） | NG → リトライ（1 ターンだけ切り捨てるのは台本の成立を壊す） |
| V7 | 同一 `text` の繰り返しなし（大文字小文字・空白正規化後） | NG → リトライ |
| V7b | ターン数が 6〜12 の範囲 | 自動切り捨て（12 超は先頭 12 ターン、末尾のクロージングは残す） |
| V8 | 後発情報が先行していないか（簡易：`turns[0].text` に "yes" で答えるような質問がない 等） | 警告のみ |
| V9 | `vocabulary[].word` が台本に実在しない | 自動除去 |
| V10 | 語彙レベルプロファイル（`levels/A2.json` の語彙集合）外率が閾値超（既定 25%） | 警告のみ（シーンには `level_confidence` を記録して UI で出す） |
| V11 | 禁止語彙フィルタ | NG → リトライ |

**自動修復で済むものは LLM を呼ばない**（01 のコスト感）。NG が残った場合のみ 1 回リトライ、
それも NG ならジョブを `failed` にし、UI にはシーンバンク／シードを案内する。

## 7. 語群（word pool）の素材について

listening アプリが使う**余剰単語を含む語群は、LLM に作らせない**。理由：

- 余剰単語は「文法的にそれらしいがここで使うと意味が壊れる」ものでなければ訓練にならない。
  これは正解文の品詞・格要求から決定論的に作れる（06 §4）。
- LLM に頼むと 1 呼び出しあたり +300〜500 トークン（+25〜40 秒）。
- 決定論なら単体テストで「同じ正解文 → 同じ語群」を保証できる。

必要なのは **word bank**（引き出し）だけ。内容はシーン生成とは別建ての静的データでよい：

- 品詞別語彙リスト（名詞／動詞／形容詞／副詞／前置詞／代名詞／助動詞）を CEFR 級ごとに。
- 罠語のタイプ定義：同一語幹の活用違い（`go/goes/going/went`）、前置詞の取り違え候補、
  単数・複数、可算・不可算、時制マーカー（`yesterday` に対して `tomorrow`）。
- 生成ロジックが word bank から正解文の品詞要求に沿って選ばせ、シーンごとに利用状況を `scene_word_pools` に保存。
- **シーン内で他のターンに出現する語は余剰単語に使いにくい**（誤解を招く）ため、
  台本の語彙集合は word bank から除外する。→ 04 の `scene_word_pools.base_words_json` に保存。

## 8. 保存・バンク・再生成のポリシー

| 項目 | 既定 |
| --- | --- |
| `SCENE_BANK_TARGET` | 6（未使用シーンの在庫目標） |
| `SCENE_MAX_TOTAL` | 120（超過分は最も古い未使用から削除。消費済みは保持） |
| バンク補充タイミング | サーバ起動時、セッション完了時、`POST /scene-jobs` の都度 |
| 同一シーンの再利用 | 既定しない。消費済みフラグを立て、再び取り出さない |
| seed シーン | リポジトリの `seeds/*.json` を起動時に `source='seed'` で取り込む（生成不要） |
| seed の件数 | 6 件用意（2 人 4 件、3 人 2 件。topic は分散させる） |

## 9. フォールバックで「成立する」状態

LLM サーバが完全に死んでいても、以下が動くこと（CI で検証。07 §5）。

1. サーバ起動 → seed を 6 件ロード → `/health` は `degraded` を返すがセッション開始可能。
2. 新規会話リクエスト → seed から未使用を返し、その旨をレスポンスの `degraded: true` と SSE で伝える。
3. seed を使い切った → `/scene-jobs` が `failed`、UI は「シーンがありません。LLM サーバを確認してください」。
