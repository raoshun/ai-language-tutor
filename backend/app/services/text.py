"""語列の正規化と短文比較の補助（05 §5.2・06 §5.1）。"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 06 §5.1: `,` は保持、`.` / `!` / `?` は除去
DROP_PUNCT = ".!?;:\"“”()[]"

_TOKEN_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")

_CONTRACTIONS: dict[str, list[str]] = {
    "i'm": ["i am"],
    "you're": ["you are"],
    "he's": ["he is"],
    "she's": ["she is"],
    "it's": ["it is"],
    "we're": ["we are"],
    "they're": ["they are"],
    "i've": ["i have"],
    "you've": ["you have"],
    "we've": ["we have"],
    "they've": ["they have"],
    "i'd": ["i would", "i had"],
    "you'd": ["you would", "you had"],
    "we'd": ["we would", "we had"],
    "they'd": ["they would", "they had"],
    "he'd": ["he would", "he had"],
    "she'd": ["she would", "she had"],
    "i'll": ["i will"],
    "you'll": ["you will"],
    "he'll": ["he will"],
    "she'll": ["she will"],
    "we'll": ["we will"],
    "they'll": ["they will"],
    "can't": ["cannot", "can not"],
    "won't": ["will not"],
    "don't": ["do not"],
    "doesn't": ["does not"],
    "didn't": ["did not"],
    "isn't": ["is not"],
    "aren't": ["are not"],
    "wasn't": ["was not"],
    "weren't": ["were not"],
    "couldn't": ["could not"],
    "shouldn't": ["should not"],
    "wouldn't": ["would not"],
    "haven't": ["have not"],
    "hasn't": ["has not"],
    "hadn't": ["had not"],
    "let's": ["let us"],
    "that's": ["that is"],
    "there's": ["there is"],
    "wanna": ["want to"],
    "gonna": ["going to"],
    "gotta": ["got to"],
}

# 数字表記の吸収（06 §5.1）。speaking の正規化でも同じ表を使う。
_NUMBERS = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
    "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten", "11": "eleven",
    "12": "twelve", "13": "thirteen", "14": "fourteen", "15": "fifteen", "16": "sixteen",
    "17": "seventeen", "18": "eighteen", "19": "nineteen", "20": "twenty", "30": "thirty",
    "40": "forty", "50": "fifty", "100": "hundred", "1000": "thousand",
}


def normalize_word(raw: str) -> str:
    """1 語を比較形式に直す。小文字化・句点除去・アポストロフィ正規化・数字→語。"""
    w = raw.strip().lower().replace("\u2019", "'")
    w = w.strip(DROP_PUNCT)
    if not w:
        return ""
    return _NUMBERS.get(w, w)


def tokenize(text: str) -> list[str]:
    """台本／ASR 文を語列に落とす（speaking 用。句読点は落とす）。"""
    out: list[str] = []
    for m in _TOKEN_RE.finditer(text or ""):
        w = normalize_word(m.group(0))
        if w:
            out.append(w)
    return out


def tokenize_answer(text: str) -> list[str]:
    """listening の提出列。06 §5.1 に従い `,` は語として残し、それ以外の句読点は落とす。"""
    raw = (text or "").lower().replace("\u2019", "'")
    raw = raw.replace(",", " , ")
    out: list[str] = []
    for part in raw.split():
        w = normalize_word(part)
        if w:
            out.append(w)
    return out


def contraction_variants(words: list[str]) -> list[list[str]]:
    """縮約を展開した候補列（06 §5.1 モード B）。展開が無ければ空リスト。"""
    if not any(w in _CONTRACTIONS for w in words):
        return []
    expansions: list[list[str]] = [[]]
    for w in words:
        opts = _CONTRACTIONS.get(w)
        if not opts:
            for e in expansions:
                e.append(w)
            continue
        nxt: list[list[str]] = []
        for e in expansions:
            for opt in opts:
                nxt.append([*e, *opt.split()])
        expansions = nxt[:16]  # 組合せ爆発の保険
    return expansions


def strip_comma(w: str) -> str:
    return w.strip(",")


def stem(word: str) -> str:
    """荒い語幹抽出（05 §5.2 の「同一語幹」判定用）。"""
    w = word
    if len(w) <= 3:
        return w
    for suf in ("ies", "ied", "ying", "est", "ers", "ing", "edly", "ed", "ly", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            base = w[: -len(suf)]
            if suf in ("ies", "ied"):
                return base + "y"
            if suf in ("ing", "ed", "est") and len(base) >= 3 and base[-1] in "bdgtnm" and base[-2] not in "aeiou":
                base = base[:-1]  # stopping -> stop
            return base
    return w


_PHONETIC_SUBS = (
    ("tch", "x"), ("sch", "s"), ("ph", "f"), ("sh", "s"), ("th", "t"),
    ("ck", "k"), ("cc", "k"), ("qu", "kw"), ("x", "ks"), ("v", "f"), ("z", "s"),
    ("g", "k"), ("y", "i"), ("w", "u"), ("aa", "a"), ("ee", "i"), ("oo", "u"),
    ("ou", "u"), ("ai", "a"), ("ay", "a"), ("ea", "i"), ("ie", "i"), ("oa", "o"),
)


def phonetic_code(word: str) -> str:
    """簡易メタフォネ（05 §5.2 の 0.4 段階）。綴りのゆれを音に寄せて吸収する。"""
    w = re.sub(r"[^a-z]", "", word.lower())
    for prefix in ("kn", "wr", "gn"):
        if w.startswith(prefix):
            w = w[1:]
    if w.endswith("e") and len(w) > 3:
        w = w[:-1]
    for a, b in _PHONETIC_SUBS:
        w = w.replace(a, b)
    w = re.sub(r"[^aeioubcdfgjklmnprstvxz]", "", w)
    w = re.sub(r"(.)\1+", r"\1", w)
    return w


@dataclass(frozen=True)
class WordMatch:
    kind: str  # ok | near | phonetic | wrong
    value: float
    low_confidence: bool  # 「ASR が怪しい語」。UI で黄色表示（05 §5.2）


def match_word(a: str, b: str) -> WordMatch:
    """05 §5.2 の match(w_r, w_h)。"""
    if not a or not b:
        return WordMatch("wrong", 0.0, False)
    if a == b:
        return WordMatch("ok", 1.0, False)
    if edit_distance(a, b) <= 1 or stem(a) == stem(b):
        return WordMatch("near", 0.7, True)
    code = phonetic_code(a)
    if code and code == phonetic_code(b):
        return WordMatch("phonetic", 0.4, True)
    return WordMatch("wrong", 0.0, False)


def edit_distance(a: str, b: str, limit: int = 3) -> int:
    """有界レーベンシュタイン。limit を超えたら limit+1 を返す。"""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            best = min(best, val)
            cur.append(val)
        if best > limit:
            return limit + 1
        prev = cur
    return prev[len(b)]


def align(ref: list[str], hyp: list[str]) -> tuple[list[tuple[int, int]], int]:
    """語レベルの整列（05 §5.2）。

    戻り値: (対応列表, 挿入数)。対応列表の要素は (ref_index, hyp_index)。
    hyp_index が -1 の要素は台本にあるのに発話に無い（欠落）。
    hyp 側にだけある語は挿入として挿入数にカウントする。
    """
    n, m = len(ref), len(hyp)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        d[i][0] = i
    for j in range(1, m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if match_word(ref[i - 1], hyp[j - 1]).value >= 0.7 else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
    pairs: list[tuple[int, int]] = []
    i, j, insertions = n, m, 0
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            cost = 0 if match_word(ref[i - 1], hyp[j - 1]).value >= 0.7 else 1
            if d[i][j] == d[i - 1][j - 1] + cost:
                pairs.append((i - 1, j - 1))
                i, j = i - 1, j - 1
                continue
        if i > 0 and d[i][j] == d[i - 1][j] + 1:
            pairs.append((i - 1, -1))
            i -= 1
            continue
        insertions += 1
        j -= 1
    pairs.reverse()
    return pairs, insertions


def lcs_length(a: list[str], b: list[str]) -> int:
    """最長共通部分列の長さ（06 §5.2）。語数は 24 程度なので素朴 DP で足りる。"""
    prev = [0] * (len(b) + 1)
    for ai in a:
        cur = [0]
        for j, bj in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if ai == bj else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[len(b)]
