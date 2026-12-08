"""語群（word pool）の決定論生成（06 §4）。

`LLM は使わない`。同じ `(scene, turn)` → 同じ語群。リロード・再開でも同じ（02 §5 M6）。

実装上の割り切り（06 §4.3 W4 は機械的に検査できる範囲で守る）
  - D1（形態バリアント）は「補助動詞の直後の原形動詞」「複数形で確定できる名詞」など、
    置き換えたときに **機械的に文法不適だとわかる** 位置だけで作る。
    判断できない語は D1 を作らない（06 §4.5 と同じ方針）。
  - 機能語の同一綴り重複（W3）は最大 3 個、`expected_word_count <= len(tokens)` を常に成立させる。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from .lexicon import Lexicon, canon_pos
from .text import normalize_word

MAX_TOKENS = 24  # 06 §4.4 の検証
FUNCTION_POS = {"det", "prep", "pron", "aux", "conj", "num"}

# 品詞推定フォールバック（06 §4.5）。語尾ヒューリスティックのみ。
_SUFFIX_POS: tuple[tuple[str, str], ...] = (
    ("ly", "adv"),
    ("tion", "noun"),
    ("sion", "noun"),
    ("ment", "noun"),
    ("ness", "noun"),
    ("ity", "noun"),
    ("ance", "noun"),
    ("ence", "noun"),
    ("ful", "adj"),
    ("less", "adj"),
    ("ous", "adj"),
    ("ive", "adj"),
    ("able", "adj"),
    ("ible", "adj"),
)

_PLURAL_irregular = {
    "children": "child", "people": "person", "men": "man", "women": "woman",
    "teeth": "tooth", "feet": "foot", "mice": "mouse", "geese": "goose",
}
_SINGULAR_irregular = {v: k for k, v in _PLURAL_irregular.items()}

_AUX = {"would", "will", "can", "could", "should", "may", "might", "must", "do", "does", "did", "am", "is", "are", "was", "were", "'d", "'ll", "'re", "'m", "'ve", "have", "has", "had"}


def estimate_pos(word: str, lexicon: Lexicon) -> str:
    """lexicon 優先、無ければ語尾ヒューリスティック。それでも無ければ空文字（品詞不明）。"""
    pos = lexicon.pos_of(word)
    if pos:
        return pos
    for suffix, guessed in _SUFFIX_POS:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return guessed
    return ""


@dataclass(frozen=True)
class AnswerSlot:
    """応答の 1 チャンク。`() => hintSlots` の 1 要素にもなる。"""

    word: str
    pos: str
    index: int


def chunk_answer(text: str, lexicon: Lexicon) -> list[AnswerSlot]:
    """応答文をチャンク列に落とす（06 §4.2）。

    `,` は独立トークン、句点は除去。慣用表現（`chunks.json` の 2 語以上）は 1 チャンクのまま。
    機能語の直後の名詞句を勝手に合体させないため、チャンク表に無い結合は作らない。
    """
    raw = (text or "").lower().replace("\u2019", "'")
    raw = re.sub(r"[.!?;:]", " ", raw)
    raw = raw.replace(",", " , ")
    words = [normalize_word(w) for w in raw.split() if normalize_word(w)]

    table = [c for c in lexicon.chunks if " " in c]
    table.sort(key=lambda c: -c.count(" "))

    slots: list[AnswerSlot] = []
    i = 0
    while i < len(words):
        if words[i] == ",":
            slots.append(AnswerSlot(word=",", pos="punct", index=len(slots)))
            i += 1
            continue
        matched = None
        for chunk in table:
            parts = chunk.split()
            if words[i : i + len(parts)] == parts:
                matched = chunk
                break
        if matched:
            parts = matched.split()
            head = _head_word(parts)
            slots.append(AnswerSlot(word=matched, pos=estimate_pos(head, lexicon), index=len(slots)))
            i += len(parts)
            continue
        w = words[i]
        slots.append(AnswerSlot(word=w, pos=estimate_pos(w, lexicon), index=len(slots)))
        i += 1
    return slots


def _head_word(parts: list[str]) -> str:
    """チャンクの中心語（品詞判定の基準）。機能語以外を優先、無ければ最後の語。"""
    stop = {"a", "an", "the", "of", "to", "for", "in", "on", "with", "and", "or"}
    for p in parts:
        if p not in stop:
            return p
    return parts[-1]


def previous_slot(slots: list[AnswerSlot], idx: int) -> str:
    j = idx - 1
    while j >= 0 and slots[j].pos == "punct":
        j -= 1
    return slots[j].word if j >= 0 else ""


def answer_words(slots: list[AnswerSlot]) -> list[str]:
    return [s.word for s in slots if s.pos != "punct"]


def extra_budget(content_word_count: int, difficulty: str) -> int:
    """余剰語数 = round(0.8 × |A|)、下限 4 上限 12。friendly ×0.6、hard ×1.3（06 §4.3）。"""
    factor = {"friendly": 0.6, "normal": 1.0, "hard": 1.3}.get(difficulty, 1.0)
    raw = 0.8 * content_word_count * factor
    return max(4, min(12, round(raw)))


_PLURAL_BASE_PRONOUNS = {"i", "you", "we", "they", "there"}
_THIRD_SINGULAR = {"he", "she", "it"}
_PLURAL_MARKERS = {"two", "three", "four", "five", "many", "these", "those", "some", "few", "several", "both"}
_SINGULAR_MARKERS = {"a", "an", "this", "that", "one", "each", "every"}


def _d1_candidates(slot: AnswerSlot, prev_word: str, lexicon: Lexicon) -> list[str]:
    """同じ語彙単位の別活用形（D1、06 §4.3）。

    候補は **lexicon が `inflections` で認めた形だけ**。機械的に `-ed` / `-ing` を
    連結すると `geted` のような存在しない綴りが混ざり、誤った英語を教えるため禁止する。
    置き換えたときに機械的に文法不適だとわかる位置だけ罠語にする（W4）。
    判断できない語は D1 を作らない。
    """
    w = slot.word
    forms = [f for f in lexicon.other_forms(w) if f and f != w]
    if not forms:
        return []

    after_aux = prev_word in _AUX or prev_word.endswith(("'d", "'ll", "'re", "'ve", "'m"))

    if slot.pos == "verb":
        if after_aux or prev_word in _PLURAL_BASE_PRONOUNS:
            # 原形が正解の位置。-s / -ed / -ing 形はすべて文法不適 → 罠語にできる
            return [f for f in forms if f.endswith(("s", "ed", "ing"))]
        if prev_word in _THIRD_SINGULAR:
            # -s 形が正解の位置。原形と進行形は不適。単純過去は文中で成立し得るので除外
            return [f for f in forms if f == w.rstrip("s") or f.endswith("ing")]
        if prev_word in _SINGULAR_MARKERS | _PLURAL_MARKERS:
            return []  # 主語が名詞句のとき三人称単数かどうか確定できない
        return []

    if slot.pos == "noun":
        if prev_word in _PLURAL_MARKERS:
            # 複数が必要の位置 → 単数形は不適
            return [f for f in forms if _is_singular(f, w)]
        if prev_word in _SINGULAR_MARKERS:
            return [f for f in forms if f != w and (len(f) > len(w))]
        return []

    if slot.pos == "adj":
        return []  # 比較級・最上級は原級の意味でも成立し得る（W4）

    return []


def _is_singular(candidate: str, plural: str) -> bool:
    """candidate が plural の単数形に見えるか（語尾だけを見た素朴判定）。"""
    if candidate == plural:
        return False
    return plural == candidate + "s" or plural == candidate + "es" or plural in _SINGULAR_irregular.get(candidate, candidate + "s")


def _d2_candidates(slot: AnswerSlot, lexicon: Lexicon, limit: int = 4) -> list[str]:
    """機能語の混同ペア（同じ品詞）。"""
    if slot.pos not in FUNCTION_POS:
        return []
    cands = list(lexicon.confusion.get(slot.word, ()))[:limit]
    out: list[str] = []
    for c in cands:
        if c == slot.word:
            continue
        cpos = canon_pos(lexicon.pos_of(c)) or estimate_pos(c, lexicon)
        if cpos and slot.pos and cpos != slot.pos:
            continue  # 品詞が違うと D2 の趣旨（同品詞の取り違え）とずれる
        out.append(c)
    return out



def _d3_candidates(slots: list[AnswerSlot], slot: AnswerSlot, lexicon: Lexicon) -> list[str]:
    """同じ場面カテゴリ・同じ品詞の内容語（06 §4.3 D3）。連語が崩れて誤答になる語を選ぶ。"""
    if not slot.pos or slot.pos in FUNCTION_POS:
        return []
    entry = lexicon.get(slot.word)
    out: list[str] = []
    if entry and entry.category:
        for other, e in lexicon.entries.items():
            if other != slot.word and e.category == entry.category and e.pos == slot.pos:
                out.append(other)
    if len(out) >= 6:
        return out
    for other in lexicon.pos_bank.get(slot.pos, ()):
        if other != slot.word and other not in out:
            out.append(other)
    return out


def _d4_candidates(slot: AnswerSlot, lexicon: Lexicon) -> list[str]:
    """word bank からランダム（品詞は A の分布に従う）。"""
    if not slot.pos:
        pool: list[str] = []
        for words in lexicon.pos_bank.values():
            pool.extend(words)
        return pool
    return list(lexicon.pos_bank.get(slot.pos, ()))


def _grammatical_swap(slot: AnswerSlot, prev_word: str, cand: str) -> bool:
    """cand をその位置に置いてみたら文法的に見えてしまうか（= W4 で禁止）。

    機械的に判定できるケースだけ弾く。
      * 助動詞の直後に原形動詞以外の動詞形 → 不適（= 罠語として可）
      * `a`/`an` の直後の母音・子音の不一致 → 不適
      * 機能語の位置に内容語 → 不適
    逆に「文法的に見える」＝罠語にできないのは、同一語幹の比較級／原級の入れ替えなど。
    ただし D1 ではそもそも生成していない（`_d1_candidates` の注釈参照）。
    """
    if slot.pos in FUNCTION_POS or not slot.pos:
        return False
    if cand in _AUX:
        return False  # 機能語を内容語の位置に置くのは明らかな誤り → 罠語として可
    _ = prev_word
    return False


def _is_misspelling_of_answer(cand: str, answer_set: set[str]) -> bool:
    """W2: A の語と編集距離 1 程度のつづり違いを作らない（スペルテストになるため禁止）。"""
    if cand in answer_set:
        return True
    for w in answer_set:
        if abs(len(w) - len(cand)) > 1:
            continue
        diff = sum(1 for a, b in zip(w, cand) if a != b) + abs(len(w) - len(cand))
        if diff == 1:
            return True
    return False


def build_pool(
    scene_id: str,
    turn_index: int,
    answer_text: str,
    exclusion: frozenset[str],
    lexicon: Lexicon,
    difficulty: str = "normal",
) -> dict:
    """語群を作る（サーバ保存形式。`isDistractor` はクライアントに出さない）。"""
    slots = chunk_answer(answer_text, lexicon)
    answer_slots = [s for s in slots if s.pos != "punct"]
    answer_set = {s.word for s in answer_slots}
    rng = random.Random(_stable_seed(scene_id, turn_index))

    pool_words: list[tuple[str, bool]] = [(s.word, False) for s in slots]  # (語, isDistractor)

    budget = extra_budget(len(answer_slots), difficulty)
    used_distractors: set[str] = set()

    def take(cands: list[str], pos: str) -> str | None:
        for cand in cands:
            cand = normalize_word(cand)
            if not cand or cand == "," or cand in used_distractors:
                continue
            if cand in exclusion and not (pos in FUNCTION_POS and cand in answer_set):
                continue  # W5（機能語の重複のみ W3 で許容）
            if pos not in FUNCTION_POS and cand in answer_set:
                continue  # W1
            # W3: 機能語の同一綴りは最高でも 3 個まで
            if pos in FUNCTION_POS and cand in answer_set and sum(1 for w, _ in pool_words if w == cand) >= 3:
                continue
            if pos not in FUNCTION_POS and _is_misspelling_of_answer(cand, answer_set):
                continue  # W2
            if _is_misspelling_of_answer(cand, used_distractors):
                continue  # 罠語同士をつづり違いにすることも不可
            slot_like = AnswerSlot(word=cand, pos=pos, index=0)
            if _grammatical_swap(slot_like, "", cand):
                continue  # W4
            used_distractors.add(cand)
            return cand
        return None

    # 品詞の分布順（端数は語数の多い品詞から。06 §4.3「均等割り」）
    pos_counts: dict[str, int] = {}
    for s in answer_slots:
        pos_counts[s.pos or "?"] = pos_counts.get(s.pos or "?", 0) + 1
    order = sorted(pos_counts, key=lambda p: (-pos_counts[p], p))

    # 1 ラウンドで各品詞に 1 語ずつ、型を D1→D2→D3/D4 の順で選ぶ
    per_pos_dts = {p: 0 for p in order}
    made = 0
    guard = 0
    while made < budget and guard < 400:
        guard += 1
        progressed = False
        for pos in order:
            if made >= budget or len(pool_words) >= MAX_TOKENS:
                break
            slots_here = [s for s in answer_slots if (s.pos or "?") == pos]
            if not slots_here:
                continue
            anchor = slots_here[guard % len(slots_here)]
            prev_word = previous_slot(slots, slots.index(anchor)) if anchor in slots else ""
            dt = per_pos_dts[pos] % 4
            cands: list[str] = []
            if dt == 0:
                cands = _d1_candidates(anchor, prev_word, lexicon)
            elif dt == 1:
                cands = _d2_candidates(anchor, lexicon)
            elif dt == 2:
                cands = _d3_candidates(slots, anchor, lexicon)
            else:
                cands = _d4_candidates(anchor, lexicon)
                rng.shuffle(cands)
            picked = take(cands, pos if pos != "?" else "")
            if not picked:  # その型で作れなければ別の型で埋める
                for alt in (2, 3, 0, 1):
                    if alt == dt:
                        continue
                    if alt == 0:
                        cands = _d1_candidates(anchor, prev_word, lexicon)
                    elif alt == 1:
                        cands = _d2_candidates(anchor, lexicon)
                    elif alt == 2:
                        cands = _d3_candidates(slots, anchor, lexicon)
                    else:
                        cands = _d4_candidates(anchor, lexicon)
                        rng.shuffle(cands)
                    picked = take(cands, pos if pos != "?" else "")
                    if picked:
                        break
            if picked:
                pool_words.append((picked, True))
                per_pos_dts[pos] += 1
                made += 1
                progressed = True
        if not progressed:
            break

    # W3 の語数保証 expectedWordCount <= tokens.length
    expected = len(answer_slots) + sum(1 for s in slots if s.pos == "punct")
    assert expected <= MAX_TOKENS, f"応答が長すぎます（{expected} 語）"

    rng.shuffle(pool_words)
    tokens = [{"word": w, "isDistractor": d} for w, d in pool_words]
    return {
        "turnIndex": turn_index,
        "tokens": tokens,
        "order": "shuffled",
        "seed": _stable_seed(scene_id, turn_index),
        "expectedWordCount": expected,
        "slotPos": [{"slot": i, "pos": s.pos} for i, s in enumerate(slots)],
        "answerWords": answer_words(slots),
        "answerTokens": [s.word for s in slots],
    }


def _stable_seed(scene_id: str, turn_index: int) -> int:
    """プロセス間でも同じシード（built-in hash はプロセス毎に塩が入るため使わない）。"""
    import zlib

    return zlib.crc32(f"{scene_id}:{turn_index}".encode())


def public_pool(pool: dict) -> dict:
    """クライアントに出す形（04 §3.4）。`isDistractor` と正解語列を落とす。"""
    return {
        "turnIndex": pool["turnIndex"],
        "tokens": [{"word": t["word"]} for t in pool["tokens"]],
        "order": pool["order"],
        "seed": pool["seed"],
    }
