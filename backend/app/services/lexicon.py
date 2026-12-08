"""静的語彙リソース（`content/`）の読み込み（06 §4.1）。

ファイルが無しても起動は続けられる（07 §3「LLM が無ければ起動しないを作るな」同じ方針）。
その場合、品詞情報がない語は D1/D2 を作らない（06 §4.5）＋組み込みの小規模フォールバック語群で
語群生成だけは成立させる。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

POS_ALIASES = {
    "noun": "noun", "n": "noun", "nouns": "noun",
    "verb": "verb", "v": "verb", "verbs": "verb",
    "adjective": "adj", "adj": "adj", "adjectives": "adj",
    "adverb": "adv", "adv": "adv", "adverbs": "adv",
    "preposition": "prep", "prep": "prep", "prepositions": "prep",
    "determiner": "det", "det": "det", "article": "det", "articles": "det",
    "pronoun": "pron", "pron": "pron", "pronouns": "pron",
    "conjunction": "conj", "conj": "conj", "conjunctions": "conj",
    "auxiliary": "aux", "aux": "aux", "modal": "aux", "modals": "aux",
    "interjection": "intj", "intj": "intj",
    "numeral": "num", "num": "num", "number": "num",
}

LEVELS = ("a1", "a2", "b1", "b2")


def canon_pos(raw) -> str:
    """品詞を正準名に寄せる。複数品詞のリストは、正準化できた最初の語を使う。"""
    if raw is None:
        return ""
    if isinstance(raw, (list, tuple)):
        for item in raw:
            pos = canon_pos(item)
            if pos:
                return pos
        return ""
    return POS_ALIASES.get(str(raw).strip().lower(), "")


@dataclass(frozen=True)
class LexEntry:
    word: str
    pos: str = ""
    lemma: str = ""
    cefr: str = ""
    forms: tuple[str, ...] = ()          # 活用形・比較級・複数形など（D1 の材料）
    countability: str = ""               # "count" | "mass" | "" （W4 の品詞不適フィルタ用）
    category: str = ""                   # 場面カテゴリ（D3 の材料）


@dataclass(frozen=True)
class Lexicon:
    entries: dict[str, LexEntry] = field(default_factory=dict)
    chunks: tuple[str, ...] = ()
    pos_bank: dict[str, tuple[str, ...]] = field(default_factory=dict)
    confusion: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # 活用形のグループ: 語 → 同じ語彙単位の全形（`gets` → get/gets/got/gotten/getting）
    forms_index: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def get(self, word: str) -> LexEntry | None:
        return self.entries.get(word)

    def pos_of(self, word: str) -> str:
        e = self.entries.get(word)
        return e.pos if e else ""

    def other_forms(self, word: str) -> tuple[str, ...]:
        """その語の別活用形。辞書が `inflections` で認めた形だけを返す（`geted` のような机上の語を作らない）。"""
        return self.forms_index.get(word, ())


def _read_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _word_list(data) -> list[str]:
    """["a", "b"] / [{"word": "a"}] / {"words": [...]} のいずれかを受け取る。"""
    if data is None:
        return []
    if isinstance(data, dict):
        for key in ("words", "entries", "items", "list"):
            if key in data:
                return _word_list(data[key])
        return []
    out: list[str] = []
    for item in data:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            w = item.get("word") or item.get("token") or item.get("name")
            if w:
                out.append(str(w))
    return out


def _entry_records(data) -> list[dict]:
    if data is None:
        return []
    if isinstance(data, dict):
        for key in ("entries", "words", "items", "list"):
            if key in data:
                return _entry_records(data[key])
        return []
    return [d if isinstance(d, dict) else {"word": d} for d in data]


def _build_forms_index(entries: dict[str, LexEntry]) -> dict[str, tuple[str, ...]]:
    """`inflections` と `lemma` から活用形グループを作る（D1 の材料、06 §4.3）。

    各語彙単位については、その見出し語と全活用形の集合をそれぞれの形に紐付ける。
    未収録の語（`geted` など機械生成した誤綴り）は候補にならない。
    """
    groups: dict[str, set[str]] = {}
    for word, entry in entries.items():
        key = entry.lemma or word
        members = groups.setdefault(key, set())
        members.add(word)
        members.update(f for f in entry.forms if f)

    # 活用形そのものも自分のグループに紐付ける（`gets` と検索しても `get` の仲間が返るように）
    index: dict[str, set[str]] = {}
    for members in groups.values():
        for word in members:
            index.setdefault(word, set()).update(members)
    return {word: tuple(sorted(members - {word})) for word, members in index.items() if members - {word}}


def _load_lexicon_files(content_dir: Path) -> dict[str, LexEntry]:
    entries: dict[str, LexEntry] = {}
    for level in LEVELS:
        recs = _entry_records(_read_json(content_dir / "lexicon" / f"{level}.json"))
        for rec in recs:
            word = str(rec.get("word") or "").strip().lower()
            if not word:
                continue
            forms = rec.get("forms") or rec.get("inflections") or rec.get("variant_forms") or []
            if isinstance(forms, str):
                forms = [f for f in forms.split()]
            entries[word] = LexEntry(
                word=word,
                pos=canon_pos(rec.get("pos") or rec.get("part_of_speech")),
                lemma=str(rec.get("lemma") or "").strip().lower(),
                cefr=str(rec.get("cefr") or rec.get("level") or level).upper(),
                forms=tuple(str(f).strip().lower() for f in forms if str(f).strip()),
                countability=str(rec.get("countability") or "").strip().lower(),
                category=str(rec.get("category") or "").strip().lower(),
            )
    return entries


def _load_pos_bank(content_dir: Path) -> dict[str, tuple[str, ...]]:
    data = _read_json(content_dir / "word-bank" / "pos.json")
    bank: dict[str, tuple[str, ...]] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            pos = canon_pos(key)
            words = tuple(w.lower() for w in _word_list(value))
            if pos and words:
                bank[pos] = words
    elif data is not None:
        bank["noun"] = tuple(w.lower() for w in _word_list(data))
    return bank


def _load_confusion(content_dir: Path) -> dict[str, tuple[str, ...]]:
    data = _read_json(content_dir / "word-bank" / "confusion.json")
    table: dict[str, list[str]] = {}

    def add(src: str, dst: str) -> None:
        if src and dst and src != dst:
            table.setdefault(src, [])
            if dst not in table[src]:
                table[src].append(dst)

    if isinstance(data, dict):
        # カテゴリ名 -> ペア一覧（content/word-bank/confusion.json の形）を平坦化する
        inner = data.get("pairs") if isinstance(data.get("pairs"), (dict, list)) else data
        if isinstance(inner, dict) and any(
            isinstance(v, list) and v and isinstance(v[0], list) for v in inner.values()
        ):
            flat: list = []
            for group in inner.values():
                flat.extend(group)
            inner = flat
        if isinstance(inner, dict):
            for src, value in inner.items():
                if isinstance(value, dict):
                    value = value.get("confuses") or value.get("with") or []
                for dst in _word_list(value):
                    add(str(src).strip().lower(), dst.lower())
        elif isinstance(inner, list):
            # [{"a": "the", "b": "this"}, ...] または [["the","this"], ...]
            for pair in inner:
                if isinstance(pair, dict):
                    words = [str(v).strip().lower() for v in pair.get("words", [])]
                    if not words:
                        words = [str(pair.get("a", "")).strip().lower(), str(pair.get("b", "")).strip().lower()]
                    for i, w1 in enumerate(words):
                        for w2 in words[i + 1:]:
                            add(w1, w2)
                            add(w2, w1)
                elif isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    words = [str(w).strip().lower() for w in pair]
                    for i, w1 in enumerate(words):
                        for w2 in words[i + 1:]:
                            add(w1, w2)
                            add(w2, w1)
    elif isinstance(data, list):
        for rec in data:
            if isinstance(rec, dict):
                src = str(rec.get("word", "")).strip().lower()
                for dst in _word_list(rec.get("confuses") or rec.get("confusions")):
                    add(src, dst.lower())
    return {k: tuple(v) for k, v in table.items()}


def _load_chunks(content_dir: Path) -> tuple[str, ...]:
    data = _read_json(content_dir / "chunks.json")
    words = _word_list(data)
    if not words and isinstance(data, dict):
        for key in ("chunks", "multiword", "phrases"):
            words = _word_list(data.get(key))
            if words:
                break
    return tuple(w.lower() for w in words if " " in w or "'" in w)


# リソースが無いときの最小フォールバック（06 §4.5 の「出さない方が体験として正しい」に従い
# 品詞の確からしい基本語だけを持つ）
_FALLBACK_POS_BANK: dict[str, tuple[str, ...]] = {
    "noun": ("day", "time", "thing", "place", "idea", "money", "ticket", "weather", "phone", "bag"),
    "verb": ("want", "need", "have", "know", "think", "take", "give", "come", "go", "look"),
    "adj": ("big", "small", "early", "cheap", "busy", "ready", "sorry", "sure", "late", "nice"),
    "adv": ("always", "never", "really", "maybe", "quite", "already", "today", "tomorrow", "here", "there"),
    "prep": ("for", "with", "about", "from", "into", "under", "between", "during", "since", "against"),
    "det": ("this", "that", "these", "those", "each", "every", "another", "plenty", "few", "many"),
    "pron": ("someone", "anyone", "nobody", "yourself", "them", "herself", "which", "whose", "ours", "none"),
    "conj": ("because", "although", "unless", "whereas", "otherwise", "however", "therefore", "while", "after", "before"),
    "aux": ("should", "could", "might", "must", "would", "will", "shall", "may", "dare", "used"),
}

# 機能語の混同ペア（06 §4.3 D2）。リソース側で上書きできる最小集合。
_FALLBACK_CONFUSION: dict[str, tuple[str, ...]] = {
    "the": ("this", "these", "those", "a", "an"),
    "a": ("the", "this", "an"),
    "an": ("a", "that"),
    "this": ("these", "that", "the"),
    "that": ("this", "those", "the"),
    "these": ("this", "those"),
    "those": ("this", "these"),
    "in": ("on", "at", "by", "for", "from"),
    "on": ("in", "at", "by", "onto"),
    "at": ("in", "on", "by"),
    "to": ("for", "from", "of"),
    "for": ("to", "from", "of"),
    "of": ("for", "to", "from"),
    "he": ("him", "his", "they"),
    "she": ("her", "hers", "they"),
    "they": ("them", "their", "he"),
    "we": ("us", "our", "they"),
    "i": ("me", "my", "we"),
    "my": ("mine", "me", "our"),
    "your": ("yours", "you", "her"),
    "would": ("will", "could", "should"),
    "will": ("would", "can", "shall"),
    "can": ("could", "will", "may"),
    "do": ("does", "did", "have"),
    "does": ("do", "did"),
    "did": ("do", "does"),
    "have": ("has", "had", "do"),
    "is": ("are", "was", "be"),
    "are": ("is", "were", "be"),
    "was": ("were", "is", "been"),
}


@lru_cache(maxsize=8)
def load_lexicon(content_dir_str: str) -> Lexicon:
    content_dir = Path(content_dir_str)
    entries = _load_lexicon_files(content_dir)
    confusion = _load_confusion(content_dir) or _FALLBACK_CONFUSION
    for src, targets in _FALLBACK_CONFUSION.items():
        merged = list(confusion.get(src, ()))
        for t in targets:
            if t not in merged:
                merged.append(t)
        confusion[src] = tuple(merged)
    return Lexicon(
        entries=entries,
        chunks=_load_chunks(content_dir),
        pos_bank=_load_pos_bank(content_dir) or _FALLBACK_POS_BANK,
        confusion=confusion,
        forms_index=_build_forms_index(entries),
    )
