"""speaking の採点（05 §5）。

音声そのものは使わず、ASR テキスト・発言長・無音区間だけを見る決定論の実装。
無音区間が計測できないときは 05 §5.3 の後退式を使い、**fluency 軸の合計が常に
25** になる（07 §5 の検証項目）。
"""

from __future__ import annotations

from ..text import align, edit_distance, match_word, tokenize

AXIS_TOTALS = {"accuracy": 60.0, "fluency": 25.0, "phrasing": 15.0}

# 05 §5.3 の 3 指標平均。検出できない指標は重みから外して合計 25 を保つ。
#   全て検出   : 25 × mean(速度, ポーズ, 言い直し)
#   無音なし   : 20 × 速度 + 5 × ポーズ（検出できないので 0）→ 後退式で 25 × 速度
SELF_EVAL_SCORES = {"low": 40.0, "ok": 70.0, "good": 90.0}

TARGET_WPM_LOW = 110.0
TARGET_WPM_HIGH = 160.0
WPM_FALL = 40.0  # 目標帯からこの幅だけ外れると速度スコア 0
LONG_PAUSE_MS = 700
LONG_PAUSE_ZERO_AT = 3.0
PUNCT_PAUSE_MIN_MS = 120
PUNCT_PAUSE_MAX_MS = 450


def speed_score(wpm: float) -> float:
    """110〜160 wpm で 1.0、±40 wpm で 0（05 §5.3）。"""
    if wpm <= 0:
        return 0.0
    if TARGET_WPM_LOW <= wpm <= TARGET_WPM_HIGH:
        return 1.0
    if wpm < TARGET_WPM_LOW:
        return max(0.0, (wpm - (TARGET_WPM_LOW - WPM_FALL)) / WPM_FALL)
    return max(0.0, ((TARGET_WPM_HIGH + WPM_FALL) - wpm) / WPM_FALL)


def pause_score(long_pauses: int) -> float:
    """0.7 s 超の無音が 0 回で 1.0、3 回で 0（05 §5.3）。"""
    return max(0.0, 1.0 - long_pauses / LONG_PAUSE_ZERO_AT)


def count_restarts(hypothesis: list[str]) -> int:
    """直前と短い差 3 語以内の語を言い直している回数（05 §5.3 の簡易版）。

    厳密な言い直し検出は 0.8 s 以内のやり直しを見るが、ここでは無音区間が
    無いと判定できないため、同じ語の連続出現だけを数える。
    """
    n = 0
    for i in range(1, len(hypothesis)):
        if hypothesis[i] == hypothesis[i - 1] and hypothesis[i] not in (",", "."):
            n += 1
    return n


def _fluency(
    *,
    s_speed: float,
    s_pause: float,
    s_restart: float | None,
    has_pauses: bool,
) -> tuple[float, dict]:
    """fluency 軸（25 点）を組成分数で組み立てる。検出できない指標は除外する。"""
    parts = {"speed": s_speed}
    weights = {"speed": 20.0}
    if has_pauses:
        parts["pause"] = s_pause
        weights["pause"] = 5.0
        if s_restart is not None:
            parts["restart"] = s_restart
            # 3 指標のときは速度・ポーズ・言い直しの等価平均（合算分を 25 に正規化）
            parts = {k: parts[k] for k in ("speed", "pause", "restart")}
            value = 25.0 * sum(parts.values()) / 3.0
            return value, {"speed": s_speed, "pause": s_pause, "restart": s_restart}
    value = 25.0 * (weights["speed"] * parts["speed"] + weights.get("pause", 0.0) * parts.get("pause", 0.0)) / sum(weights.values())
    return value, parts


def word_details(reference: list[str], hypothesis: list[str]) -> tuple[list[dict], float, int, float]:
    """語ごとの判定（05 §5.2）と、`accuracy_words`（0..1）と挿入数。

    戻り値 4 つ目は近似一致（編集距離 1 の綴り違いなど）の割合で、friendly 補正に使う。
    """
    pairs, insertions = align(reference, hypothesis)
    by_ref = {r: h for r, h in pairs}
    words: list[dict] = []
    total = 0.0
    for i, ref in enumerate(reference):
        h_idx = by_ref.get(i, -1)
        if h_idx < 0:
            words.append({"ref": ref, "hyp": None, "state": "missing", "confidence": "high"})
            continue
        hyp = hypothesis[h_idx]
        m = match_word(ref, hyp)
        total += max(m.value, 0.0)
        state = "ok" if m.value >= 1.0 else ("near" if m.value > 0 else "wrong")
        # 疑似一致（編集距離 1 など）は ASR の誤認識と発音ミスを選別できないので低確信扱い（黄）
        words.append(
            {
                "ref": ref,
                "hyp": hyp,
                "state": state,
                "confidence": "low" if m.low_confidence else "high",
            }
        )
    accuracy_words = total / len(reference) if reference else 0.0
    return words, accuracy_words, insertions, 0.0


def score_read_aloud(attempt: dict, expected_text: str, strict: bool = True) -> dict:
    """`AttemptInput(kind='read_aloud')` を採点する。

    返り値は ScoringResult の `score` / `breakdown` / `detail` に加えて
    `accepted`（常に True、05 §5.5）と `mode` を含む。`nextIndex` は呼び出し側が決める。
    """
    provider = str(attempt.get("asrProvider") or "none")
    # クライアントが送る mode に従う。未指定なら ASR が動いているものとする（自己評価に倒さない）
    mode = str(attempt.get("mode") or "asr")

    if mode in ("self_eval", "none"):
        # 05 §4.3: 3 択の自己評価をそのままスコアにする。合成式は使わない
        rating = str(attempt.get("selfRating") or "")
        if rating not in SELF_EVAL_SCORES:
            rating = "ok"
        value = SELF_EVAL_SCORES[rating]
        return {
            "score": round(value),
            "breakdown": {"selfEval": value},
            "detail": {
                "mode": "self_eval",
                "selfRating": rating,
                "words": [],
                "note": "ASR を使っていないため発音は採点していません",
            },
            "accepted": True,
            "mode": mode,
        }

    reference = tokenize(expected_text)
    hypothesis = tokenize(str(attempt.get("asrText") or ""))
    words, accuracy_words, insertions, _ = word_details(reference, hypothesis)

    if not strict:
        # friendly: 音韻類似の閾値を緩める（05 §7）。編集距離 2 までも部分点にする
        bonus = 0.0
        for w in words:
            if w["state"] == "wrong" and edit_distance(w["ref"], str(w["hyp"] or ""), limit=2) <= 2:
                bonus += 0.4 / max(len(reference), 1)
        accuracy_words = min(1.0, accuracy_words + bonus)

    cap = 0.15 if strict else 0.08
    rate = 0.03 if strict else 0.015
    insertion_penalty = min(cap, rate * insertions)
    accuracy = AXIS_TOTALS["accuracy"] * max(0.0, accuracy_words - insertion_penalty)

    duration_ms = float(attempt.get("audioDurationMs") or 0.0)
    gaps_raw = attempt.get("silenceGapsMs")
    # 空リストは「無音なし」という有効データ、None は「検出できず」
    has_pauses = isinstance(gaps_raw, list)
    gaps = [int(g) for g in (gaps_raw or []) if isinstance(g, (int, float))]
    long_pauses = sum(1 for g in gaps if g >= LONG_PAUSE_MS)

    if duration_ms > 0 and reference:
        wpm = len(reference) / (duration_ms / 1000.0) * 60.0
    else:
        wpm = 0.0

    s_speed = speed_score(wpm)
    s_restart = count_restarts(hypothesis) if has_pauses and hypothesis else None
    s_restart_norm = (
        max(0.0, 1.0 - 2.0 * s_restart / max(len(hypothesis), 1)) if s_restart is not None else None
    )
    fluency, fluency_parts = _fluency(
        s_speed=s_speed,
        s_pause=pause_score(long_pauses),
        s_restart=s_restart_norm,
        has_pauses=has_pauses,
    )

    # 区切り方のふりわけ（05 §5.4）。標点は台本側に無い場合がほとんどなので、
    # 計測不能なら減点しない（15 点満点 + measured: false）
    if gaps:
        phrasing = AXIS_TOTALS["phrasing"] * max(0.0, 1.0 - long_pauses / 4.0)
    else:
        phrasing = AXIS_TOTALS["phrasing"]

    total = accuracy + fluency + phrasing
    return {
        "score": min(100, max(0, round(total))),
        "breakdown": {
            "accuracy": round(accuracy, 1),
            "fluency": round(fluency, 1),
            "phrasing": round(phrasing, 1),
        },
        "detail": {
            "mode": mode,
            "asrProvider": provider,
            "words": words,
            "accuracyWords": round(accuracy_words, 3),
            "insertions": insertions,
            "insertionPenalty": round(insertion_penalty, 3),
            "wpm": round(wpm, 1),
            "longPauses": long_pauses,
            "restarts": s_restart,
            "fluencyParts": {k: round(float(v), 3) for k, v in fluency_parts.items()},
            "phrasingMeasured": bool(gaps),
            "strict": strict,
            "label": _label(total),
        },
        "accepted": True,
        "mode": mode,
    }


def _label(score: float) -> str:
    """05 §5.5 の 4 段階。低スコアでも会話は止めない。"""
    if score >= 85:
        return "great"
    if score >= 70:
        return "good"
    if score >= 50:
        return "almost"
    return "try_again"
