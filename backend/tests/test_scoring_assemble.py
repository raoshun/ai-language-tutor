"""listening の採点（06 §5 / §6 / §7）。"""

from __future__ import annotations

from app.services.scoring.assemble import (
    AXIS_TOTALS,
    REVEAL_CAP,
    coverage_factor,
    efficiency_score,
    score_assemble,
)

ANSWER = "I would like a sandwich please."
ANSWER_WORDS = ["i", "would", "like", "a", "sandwich", "please"]


def pool(words: list[str]) -> dict:
    """語群サーバ形式。`isDistractor` が必要になる場合だけ渡す。"""
    return {
        "turnIndex": 1,
        "tokens": [{"word": w} for w in words],
        "order": "shuffled",
        "seed": 1,
    }


def attempt(tokens: list[dict]) -> dict:
    return {"kind": "assemble", "turnIndex": 1, "pickedTokens": tokens, "hintsUsed": 0}


def test_axis_totals_sum_to_hundred():
    assert sum(AXIS_TOTALS.values()) == 100.0


def test_correct_sentence_is_accepted():
    p = pool(ANSWER_WORDS)
    result = score_assemble(attempt([{"poolIndex": i} for i in range(6)]), ANSWER, p)
    assert result["accepted"] is True
    assert result["score"] >= 85


def test_extra_words_are_penalised():
    p = pool(ANSWER_WORDS + ["yesterday", "because", "him"])
    good = score_assemble(attempt([{"poolIndex": i} for i in range(6)]), ANSWER, p)
    padded = score_assemble(
        attempt([{"poolIndex": i} for i in (0, 7, 1, 6, 2, 3, 8, 4, 5)]), ANSWER, p
    )
    assert good["accepted"] is True
    assert padded["score"] < good["score"]
    assert padded["detail"]["extraCount"] > 0


def test_wrong_order_is_rejected():
    p = pool(ANSWER_WORDS)
    scrambled = score_assemble(
        attempt([{"poolIndex": i} for i in (5, 0, 3, 2, 1, 4)]), ANSWER, p
    )
    assert scrambled["accepted"] is False


def test_reveal_caps_the_score():
    p = pool(ANSWER_WORDS)
    revealed = score_assemble(
        {**attempt([{"poolIndex": i} for i in range(6)]), "hintBreakdown": {"reveal": 1}},
        ANSWER,
        p,
    )
    assert revealed["score"] <= REVEAL_CAP


def test_hint_costs_reduce_efficiency():
    assert efficiency_score(0, {}) == AXIS_TOTALS["efficiency"]
    assert efficiency_score(1, {"headWord": 1}) == AXIS_TOTALS["efficiency"] - 5.0
    assert efficiency_score(2, {"translation": 1, "slow": 1}) == AXIS_TOTALS["efficiency"] - 15.0
    assert efficiency_score(9, {"translation": 9}) == 0.0  # 0 未満にはしない


def test_coverage_diminishes_with_replay():
    assert coverage_factor(0) == 1.0
    assert coverage_factor(1) < coverage_factor(0)
    assert coverage_factor(2) < coverage_factor(1)
    assert coverage_factor(5) == coverage_factor(3)  # 3 回以上で頭打ち


def test_tampered_word_is_flagged():
    p = pool(ANSWER_WORDS)
    result = score_assemble(
        attempt([{"poolIndex": 0, "word": "i"}, {"poolIndex": 1, "word": "dragon"}]),
        ANSWER,
        p,
    )
    assert len(result["detail"]["poolMismatch"]) >= 1
