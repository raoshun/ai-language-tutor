# 02. 共通会話セッションモデル

両アプリの土台。「シーン」「役割」「ターン」「セッション」の定義と進行規則を定める。
ここで決めた不変条件はアプリ側で変えてはいけない。

## 1. 用語

| 用語 | 定義 |
| --- | --- |
| シーン Scene | 日常会話 1 件の台本。話し手 2〜3 人、ターン 6〜12 件 |
| 話し手 Speaker | シーンに登場する人物。`id`（`s1`,`s2`,`s3`）、表示名、役割（店員など）、一人称の性格メモ |
| ターン Turn | 「話し手 X が台本 Y を言う」という最小単位。会話内の連番 `index` を持つ |
| ユーザー役割 | セッションでユーザーが担当する話し手 1 人 |
| NPC 役割 | ユーザー役割以外の話し手（音声再生される側） |
| セッション Session | 「シーン × ユーザー役割 × 進行位置 × 試行記録」の実行単位 |
| 試行 Attempt | ユーザーターン 1 件に対するユーザーの操作 1 回（読み上げ 1 回、組み立て 1 回） |

## 2. シーン／ターンのデータ構造（概念）

物理スキーマと JSON スキーマは [04-api-and-data.md](./04-api-and-data.md)。概念としては以下。

```jsonc
{
  "title": "Morning at the Convenience Store",
  "topic": "shopping",
  "level": "A2",
  "summary": "A customer buys breakfast and asks where to pay.",
  "speakers": [
    { "id": "s1", "name": "Aiko", "role_label": "customer", "persona": "in a hurry, polite" },
    { "id": "s2", "name": "Riku", "role_label": "clerk",    "persona": "cheerful, new at the job" }
  ],
  "turns": [
    { "index": 0, "speaker_id": "s2", "text": "Hi there! Finding everything OK?",
      "ja": "いらっしゃいませ。お探しのものは見つかりました？",
      "stage_note": "looks up from the register", "variants": [] },
    { "index": 1, "speaker_id": "s1", "text": "Yes, thanks. Where can I pay?",
      "ja": "はい、ありがとうございます。お会計はどこですか？",
      "stage_note": "holding a rice ball and coffee",
      "variants": ["Great. Where do I pay?"] }
  ],
  "vocabulary": [ { "word": "register", "meaning_ja": "会計レジ" } ]
}
```

- `turns[].text` が**正解の台本**。シーンは英語で書く（学習対象言語）。`summary`・`turns[].ja`・`vocabulary[].meaning_ja` のみ日本語（学習者は日本語話者）。
- `stage_note` は演出メモ。字幕には出さず、場面イラスト／ト書きとして使い、先読みの抑制に寄与する。
- 判定方針は**アプリごとに固定**で、シーンには持たせない（future proof のためではなく単純化のため）。
  speaking = `text`（＋必要なら `variants`）との照合、listening = `text` の語列との照合。許容幅は採点式で作る（05 §5 / 06 §6）。
- `variants` はlistening の言い換え許容（06 §9 の拡張）と、speaking の採点外コメントに使う。

### 2.1 シーンの妥当性規則（生成時バリデーション）

- 話し手 2〜3 人。**話し手ごとに最低 2 ターン**（1 ターンだけの人物を作らない）。
- ターン 6〜12。うちユーザーになり得る話し手のターンは 3〜6。
- 1 ターン 1〜3 文、8〜18 語。1 文平均 12 語以下。
- 会話が前後でつながっている（受け答えが噛み合っている）。同じ文の繰り返しなし。
- 後発ターンでしかわからない情報を先に出さない（ネタバレで会話が成立しなくなるため）。
- 1 シーン内で話し手名の一貫性を保つ（`s1` が途中で他人にならない）。
- 暴言・性的表現・政治的争点・固有名詞（実在ブランド除く。商標は出さない）を禁止。

## 3. 役割の選び方

1. セッション作成時にシーンを作り（または取り出し）、**話し手一覧をクライアントに返す**。
2. ユーザーが 1 人を選ぶ。既定は「ユーザーから見て後のターンを先に担当する人物」
   （最初の 1 ターンは NPC の挨拶になり、会話が「始まった」と感じられるため）。
3. 選んだ瞬間にセッションが確定し、`user_speaker_id` が決まる。
4. ユーザー役割の台本はこの時点でもクライアントに渡さない（§5）。

## 4. セッションのライフサイクル

```mermaid
stateDiagram-v2
  [*] --> generating: シーン生成ジョブ起動
  generating --> ready: 生成＋検証 OK
  generating --> failed: 検証NG／タイムアウト
  generating --> ready: シーンバンク／シードにフォールバック
  ready --> running: 役割選択（app, user_speaker_id）
  failed --> generating: 再試行
  running --> awaiting_user: ユーザーターンの待機
  awaiting_user --> running: 試行が成立（採点して次へ）
  awaiting_user --> running: スキップ（減点、成立扱いで次へ）
  running --> finished: 最終ターン完了
  running --> abandoned: ユーザーが終了／ブラウザ閉じた
  finished --> [*]
  abandoned --> [*]
```

- `ready` 以降は**セッション作成から 1 回の LLM 呼び出しも発生しない**（セッション末尾コメントを除く）。
- `abandoned` セッションは保存するが、再開は「同じ場所から」のみ（やり直しは新セッション）。

## 5. ターン進行と「先読みさせない」規則

ターンは `index` 順に 1 つずつ進行する。進行ロジックは shared パッケージの `DialogueRunner` に実装し、
両アプリが同じこれを使う（実装差分は `TurnHandler` の差し込みのみ）。

```mermaid
sequenceDiagram
  participant R as DialogueRunner (client)
  participant A as API
  participant U as User
  participant T as TTS
  loop 各ターン index の順に
    R->>A: GET /sessions/{id}/turns/next
    A-->>R: NPC ターン {speaker, text, ja, stageNote}
    R->>T: 再生（字幕は即時表示、再生速度 0.75/1.0）
    T-->>R: ended
    Note over R,A: ユーザーターンなら
    A-->>R: USER ターン {prompt_for_app}
    R->>U: アプリ固有の操作を要求（05 / 06）
    U-->>R: 試行（音声 or 語列）
    R->>A: POST /sessions/{id}/attempts
    A-->>R: 採点結果と次インデックス
  end
```

**規則（両アプリ必須）**

| ID | 規則 |
| --- | --- |
| M1 | サーバは「現在のターン」しか返さない。`GET /sessions/{id}` の応答に後続ターンを含めない |
| M2 | ユーザー役割のターンで、クライアントは「自分の台本」をそのターンになるまで受け取らない（speaking） |
| M3 | listening では、NPC の発話が終わるまで自分の応答候補語群を受け取らない（応答文が word pool の中に先出しされるため） |
| M4 | 1 ターンに複数の試行を許す。試行はすべて保存し、最良の 1 件をそのターンのスコアに使う |
| M5 | スキップ可能。ただしスコアは 0 として記録し、`skipped = true` を残す |
| M6 | 中断再開時は `current_index` から再開。完了済みターンの採点は再計算しない |

> M2 / M3 により、「次の自分の台本を先に読んでおく」ことは原理的にできず、
> 両アプリは「**その場で聞いて、その場で対応する**」訓練になる。
> ただし speaking は台本表示後に読んでよい（表示後 = 発話準備の時間は与える。05 §4）。

## 6. 3 人以上のシーン

- 3 人シーンでは、ユーザーは 1 人だけを担当し、残り 2 人は連続で話を始めるターンを持てる。
- 同一話し手が連続ターンを持つことを**許可**する（「あっ、それから…」など自然な発話のため）。
  ただし 3 ターン以上連続は禁止（ユーザーが待ちになる）。
- NPC 同士のやり取りの間にユーザーターンが挟まらない区間が 4 ターン以上続かないこと
  （待ち時間が長く感じられるため）。
- 3 人シーンは「ユーザー担当ターンのうち、直前が NPC-別の人物であるターン」を 1 つ以上含むこと
  （話し手が切り替わる体験を作る）。

## 7. アプリ間の対応表

| 関心事 | speaking-app | listening-app |
| --- | --- | --- |
| ターンが NPC | 台本を TTS 再生（字幕あり） | 台本を TTS 再生（字幕はトグル、既定オフ） |
| ターンがユーザー | 自分の台本を表示 + 録音して読む | 相手の発話を聞いて語群から応答を作る |
| 正解判定の単位 | 音素／単語の一致（ASR ベース） | トークン列の一致・部分一致 |
| 採点の主体 | サーバ（採点ロジック）＋クライアント（ASR） | クライアント（決定論）＋サーバ（記録） |
| 試行回数 | 無制限（推奨 3 回） | 無制限（ヒント使用で減点） |
| LLM 追加呼び出し | 0 回（セッション終了コメントのみ任意） | 0 回（同じ） |

## 8. 不変条件（レビューで確認すること）

1. LLM が落ちていても、シーンバンク／シードによりセッションを開始できる。
2. ターン進行中に LLM を待たない（同期パスに LLM なし）。
3. 後続ターンの台本がクライアントに漏れない（M1〜M3）。
4. 1 セッションの記録から、後で再生可能（タイムライン + 試行 + スコア）。
5. 各アプリが共有パッケージ以外に会話進行ロジックを持たない。
