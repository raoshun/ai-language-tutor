"""listening の採点（06 §5 / §6）。

判定は決定的な文字列処理だけを使い、LLM は呼ばない。
サーバはクライアントの採点結果を**再検証**するために同じ式を使う（04 §4）。
"""

from __future__ import annotations

from ..text import contraction_variants, lcs_length, tokenize_answer
from .read_aloud import _label  # 4 段階のラベルは共通（05 §5.5）

AXIS_TOTALS = {"accuracy": 55.0, "order": 25.0, "coverage": 10.0, "efficiency": 10.0}

# 06 §5.1 は「軽く減じる」だけの記述なので、具体的な値をここで決める。
# 縮約展開でしか一致しない提出（モード B 一致）からの減点
VARIANT_PENALTY = 3.0
# 06 §6 の coverage「もう一度を使わねば満点、以降逓減」の逓減表。
# 「もう一度」の回数に対する係数（3 回以上は 0.15 で頭打ち）
COVERAGE_BY_REPLAY = {0: 1.0, 1: 0.7, 2: 0.4}
COVERAGE_FLOOR = 0.15
REVEAL_CAP = 40.0  # 06 §7「正解表示」を使うと上限 40 点

# 06 §7 のヒント別減点（efficiency 軸から引く）。slow は遅い再生で 1 回分
HINT_COST = {"headWord": 5.0, "translation": 10.0, "pos": 5.0, "slow": 5.0}


def coverage_factor(replay_count: int) -> float:
    if replay_count <= 0:
        return 1.0
    return COVERAGE_BY_REPLAY.get(replay_count, COVERAGE_FLOOR)


def efficiency_score(hints_used: int, hint_breakdown: dict | None) -> float:
    """ヒント使用で efficiency 軸（10 点）から減点する（06 §6 / §7）。

    ヒントの内訳が送られた場合は hint ごとの金額、無い場合は一律 5 点／回。
    """
    if hint_breakdown:
        cost = sum(price * int(hint_breakdown.get(name) or 0) for name, price in HINT_COST.items())
        return max(0.0, AXIS_TOTALS["efficiency"] - cost)
    return max(0.0, AXIS_TOTALS["efficiency"] - 5.0 * max(0, int(hints_used)))


def _compare(picked: list[str], answer: list[str]) -> dict:
    lcs = lcs_length(picked, answer)
    word_accuracy = lcs / max(len(answer), 1)
    denom = max(len(picked), len(answer))
    order_score = lcs / denom if denom else 0.0
    extra_ratio = (len(picked) - lcs) / max(len(picked), 1)
    return {
        "lcs": lcs,
        "wordAccuracy": word_accuracy,
        "orderScore": order_score,
        "extraRatio": extra_ratio,
    }


def _match_flags(picked: list[str], answer: list[str]) -> list[str]:
    """提出語ごとに `ok` / `extra` を返す（不合格の語を色分けするため、06 §6）。

    LCS に含まれる提出語だけ ok にする。等しい語が複数ある場合は後ろの出現を優先する。
    """
    n, m = len(picked), len(answer)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            if picked[i] == answer[j]:
                dp[i][j] = dp[i + 1][j + 1] + 1
            else:
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
    flags: list[str] = []
    i = j = 0
    while i < n and j < m:
        if picked[i] == answer[j]:
            flags.append("ok")
            i, j = i + 1, j + 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            flags.append("extra")
            i += 1
        else:
            j += 1
    while i < n:
        flags.append("extra")
        i += 1
    return flags


def answer_candidates(expected_text: str, variants: list[str] | None = None) -> list[tuple[list[str], bool]]:
    """比較対象の応答語列（モード A と縮約展開したモード B）。

    06 §5.2 の `A_v`（turns[i].variants）は 03 §4 の NPC 側の言い換えであり、
    ユーザー応答の accepted_variant とは別物なのでここでは使わない。
    """
    a = tokenize_answer(expected_text)
    out: list[tuple[list[str], bool]] = [(a, False)] if a else []
    for expansion in contraction_variants(a):
        if expansion != a:
            out.append((expansion, True))
    return out


def score_assemble(
    attempt: dict,
    expected_text: str,
    pool: dict | None = None,
) -> dict:
    """`AttemptInput(kind='assemble')` を採点する。

    `pool` は `scene_repository.get_pool` が返す保存形（`isDistractor` を含む）。
    返しは ScoringResult の `score` / `breakdown` / `detail` / `accepted`。
    """
    picked_raw = attempt.get("pickedTokens") or []
    picked_words: list[str] = []
    invalid: list[int] = []
    tokens = (pool or {}).get("tokens") or []
    for item in picked_raw:
        idx = item.get("poolIndex") if isinstance(item, dict) else None
        if isinstance(idx, int) and 0 <= idx < len(tokens):
            word = str(tokens[idx].get("word") or "")
            given = str(item.get("word") or "")
            if given and tokenize_answer(given) and tokenize_answer(given)[0] != tokenize_answer(word)[0]:
                invalid.append(idx)  # クライアントがpool と違う語を送った（改ざん・ズレ）
            picked_words.append(word)
        elif isinstance(item, dict) and item.get("word"):
            picked_words.append(str(item["word"]))  # pool が無い古いセッションは送られた語を信じる
            invalid.append(-1)

    # `tokenize_answer` は `,` を独立語にする。提出順を崩さずに語列化する
    picked = _restore_order(picked_raw, picked_words)

    candidates = answer_candidates(expected_text)
    if not candidates:
        candidates = [(tokenize_answer(expected_text), False)]

    best: dict | None = None
    for answer, is_variant in candidates:
        cmp = _compare(picked, answer)
        accuracy = AXIS_TOTALS["accuracy"] * cmp["wordAccuracy"] * (1.0 - cmp["extraRatio"])
        order = AXIS_TOTALS["order"] * cmp["orderScore"]
        total = accuracy + order
        if is_variant:
            total -= VARIANT_PENALTY
        cand = {"answer": answer, "isVariant": is_variant, "cmp": cmp, "accuracy": accuracy, "order": order}
        if best is None or total > best.get("total", -1.0):
            cand["total"] = total
            best = cand
    assert best is not None

    replay_count = int(attempt.get("replayCount") or 0)
    coverage = AXIS_TOTALS["coverage"] * coverage_factor(replay_count)
    efficiency = efficiency_score(int(attempt.get("hintsUsed") or 0), attempt.get("hintBreakdown"))
    revealed = bool((attempt.get("hintBreakdown") or {}).get("reveal"))

    cmp = best["cmp"]
    raw_total = best["accuracy"] + best["order"] + coverage + efficiency
    if best["isVariant"]:
        raw_total -= VARIANT_PENALTY
    total = min(REVEAL_CAP, raw_total) if revealed else raw_total

    accepted = cmp["wordAccuracy"] >= 0.8 and cmp["orderScore"] >= 0.75
    flags = _match_flags(picked, best["answer"])
    words = [
        {"word": word, "state": flag, "poolIndex": _pool_index(picked_raw, pos, tokens)}
        for pos, (word, flag) in enumerate(zip(picked, flags))
    ]

    return {
        "score": min(100, max(0, round(total))),
        "breakdown": {
            "accuracy": round(best["accuracy"], 1),
            "order": round(best["order"], 1),
            "coverage": round(coverage, 1),
            "efficiency": round(efficiency, 1),
        },
        "detail": {
            "words": words,
            "wordAccuracy": round(cmp["wordAccuracy"], 3),
            "orderScore": round(cmp["orderScore"], 3),
            "extraRatio": round(cmp["extraRatio"], 3),
            "extraCount": len(picked) - cmp["lcs"],
            "acceptedVariant": best["isVariant"],
            "variantPenalty": VARIANT_PENALTY if best["isVariant"] else 0.0,
            "replayCount": replay_count,
            "hintsUsed": int(attempt.get("hintsUsed") or 0),
            "revealed": revealed,
            "scoreCap": REVEAL_CAP if revealed else None,
            "poolMismatch": invalid,
            "msElapsed": int(attempt.get("msElapsed") or 0),
            "label": _label(total),
        },
        "accepted": accepted,
    }


def _restore_order(picked_raw: list, picked_words: list[str]) -> list[str]:
    """提出順どおりの語列（`,` を独立語として保つ）。"""
    seq: list[str] = []
    for item, word in zip(picked_raw, picked_words):
        seq.extend(tokenize_answer(word) or [word])
    if not seq and picked_words:
        seq = list(picked_words)
    return seq


def _pool_index(picked_raw: list, pos: int, tokens: list[dict]) -> int | None:
    item = picked_raw[pos] if pos < len(picked_raw) else None
    idx = item.get("poolIndex") if isinstance(item, dict) else None
    return idx if isinstance(idx, int) else None
