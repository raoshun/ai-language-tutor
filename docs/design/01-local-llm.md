# 01. 動作確認用ローカル LLM の実測プロファイル

検証日は 2026-12-07。以降の設計判断はすべてこの実測値にもとづく。

## 1. 対象

| 項目 | 値 |
| --- | --- |
| Base URL | `http://192.168.11.45:8080`（OpenAI 互換 `/v1`、llama.cpp サーバ） |
| モデル ID | `qwen3.8-flash-next-unsloth-ud-iq4_xs` |
| Context | 131,072 tok（出力上限 131,064 tok） |
| 入力モダリティ | text, image（本設計では text のみ使用） |
| 状態 | `loaded`（常駐）。`GET /health` → 200 |

## 2. サポートエンドポイント（実測）

| エンドポイント | 結果 | 本設計での扱い |
| --- | --- | --- |
| `POST /v1/chat/completions` | 200 | 唯一の生成経路 |
| `GET /v1/models` | 200 | 起動確認・モデル名の妥当性チェックに使用 |
| `GET /health`, `GET /props` | 200 | ヘルスチェック。`/props` から sampler 情報を読む |
| `POST /v1/embeddings` | **404** | 使用しない。類義語・罠語は word bank で解決（03 / 06） |
| `POST /v1/audio/transcriptions` | **404** | 使用しない。ASR はブラウザ側（05） |
| `POST /v1/audio/speech` | **404** | 使用しない。TTS はブラウザ側（05 / 06） |

## 3. 実測タイムニング

いずれも同一マシン・同一モデル、コールドキャッシュ（`cached_tokens: 0`）。

| ケース | prompt | completion（うち reasoning） | prefill | decode | 合計 |
| --- | --- | --- | --- | --- | --- |
|  tiny JSON 指示（66 tok → 42 tok） | 66 | 42（35） | 6.0 s（10.9 tok/s） | 2.8 s（15.2 tok/s） | **9.3 s** |
| シーン生成スキーマ（255 tok → 336 tok） | 255 | 336（74） | 11.8 s（21.5 tok/s） | 25.1 s（13.4 tok/s） | **36.9 s** |

- decode は **13〜15 tok/s**。ここが律速。
- reasoning が出力トークンに混ざるため、見かけの生成量が 20〜30% 増える。
- 同一プロンプトの2回目以降は llama.cpp 側プロンプトキャッシュが効くが、キャッシュヒット時の実測は未取得
  （`cached_tokens` で測定できるため、実装時に確認する）。

### 実運用トークン数の目安

`response_format: json_schema`（strict）で 2〜3 人・10 ターン程度＋語彙リストを出力させると
**1,000〜1,400 completion tokens**。つまり **80〜110 秒 + prefill 10〜20 秒**。

→ **1 シーンの生成は 1〜2 分かかる前提で設計する。** これは体験として許容できないので、
「起動時の事前生成バンク」と「都度生成は明示的ユーザー操作 + 進捗表示」の 2 段構えにする（03）。

- 1 クエリのタイムアウト：`timeout = 180 s`（接続 10 s / 読み取り 180 s）。
- リトライ：生成は高コストなので **max 1 回**（検証失敗時のエラーフィードバックリトライのみ、03 参照）。
- アプリ側 同時実行数：**1**。それ以上はキューに積む。

## 4. 応答形状とパース規約

観測した応答（抜粋）:

```json
{
  "choices": [{
    "message": {
      "role": "assistant",
      "content": "{\"title\":\"Ordering Coffee\", ...}",
      "reasoning_content": "We need to respond to user: ... Let me craft concise.\n"
    },
    "finish_reason": "stop"
  }],
  "usage": { "completion_tokens_details": { "reasoning_tokens": 74 } }
}
```

規約：

1. **`message.content` を必ず読む。** `message.reasoning_content`（思考の下書き）は別フィールドなので
   JSON パースは汚染されないが、誤って `content + reasoning_content` を連結してパースするのは禁止。
2. `content` が空で `reasoning_content` のみ、という異常系に備える（`finish_reason: "length"` と併せて
   「出力長不足」エラーとして扱い、リトライではなくスキーマ簡略化の合図にする）。
3. `usage.completion_tokens_details.reasoning_tokens` をログに残す。プロンプト設計の改善指標に使う。
4. サーバ側で思考を止められるか（チャットテンプレートの `enable_thinking` 等）は未確認。
   `/props` と `_extra_params` で確認できるかは **実装時の宿題**。止まれば生成時間を 20〜30% 短縮できる見込み。

## 5. サンプリング設定（シーン生成）

| 引数 | 値 | 理由 |
| --- | --- | --- |
| `temperature` | 0.7 | 会話の多様性が必要。低すぎると「 ordering coffee」ばっかりになる |
| `top_p` | 0.95 | 量子化モデル（IQ4_XS）で崩れた語が出にくくする |
| `max_tokens` | 1600 | 10 ターン + 語彙 + 発話ヒントまで入る上限 |
| `response_format` | `json_schema`（`strict: true`） | 動作確認済み。出力の型崩れを構造的に防ぐ |
| `seed` | セッション単位で乱数（None 可換） | 再現性のあるリトライのために固定できることだけ決めておく |

フィードバック生成（05 / 06 のセッション末尾コメント）は `temperature: 0.4`、`max_tokens: 400`、
`response_format: json_object`。

## 6. 制約の設計への反映（まとめ表）

| 実測からの制約 | 設計での対応 | 詳細 |
| --- | --- | --- |
| 生成 1〜2 分 | ジョブ + SSE、シーンバンク先読み | 03 §2, §8 |
| 出力トークンが効かない | プロンプトは 1 シーン 1 呼び出し、語彙表も同時に頼む | 03 §4 |
| 事前生成に失敗すると遊べない | シードシーン + シーンバンク／seed フォールバック | 03 §8, §9 |
| `embeddings` 無し | 罠語・類義語は word bank と決定論アルゴリズム | 03 §7, 06 §4 |
| 音声系エンドポイント無し | TTS = SpeechSynthesis、ASR = SpeechRecognition / whisper | 05 §4, 06 §8 |
| 推論 13 tok/s | セッション中の同期パスで LLM を呼ばない | 04 §4 |
| 20〜30% が reasoning | reasoningトークン数をロギング、スキーマ精簡を継続 | 本ファイル §4 |
