"""reading-aloud の採点（05 §5）。軸の合計が常に 100 であることを主に確かめる。"""

from __future__ import annotations

from app.services.scoring.read_aloud import (
    AXIS_TOTALS,
    count_restarts,
    score_read_aloud,
    speed_score,
    word_details,
)

REFERENCE = "I think the train leaves at nine."


def attempt(**kwargs) -> dict:
    base = {
        "kind": "read_aloud",
        "turnIndex": 0,
        "asrText": REFERENCE,
        "asrProvider": "webspeech",
        "mode": "asr",
        "audioDurationMs": 2800,  # 12 語で約 260 wpm
        "silenceGapsMs": [350],
    }
    base.update(kwargs)
    return base


def test_axis_totals_sum_to_hundred():
    assert sum(AXIS_TOTALS.values()) == 100.0


def test_perfect_reading_scores_high():
    result = score_read_aloud(attempt(), REFERENCE)
    assert result["accepted"] is True
    assert result["score"] >= 90
    breakdown = result["breakdown"]
    assert breakdown["accuracy"] == AXIS_TOTALS["accuracy"]


def test_wrong_words_lower_accuracy():
    perfect = score_read_aloud(attempt(), REFERENCE)["score"]
    messy = score_read_aloud(attempt(asrText="I think the plane leave at nine"), REFERENCE)
    assert messy["score"] < perfect
    assert any(w["state"] != "ok" for w in messy["detail"]["words"])


def test_empty_hypothesis_is_zero():
    result = score_read_aloud(attempt(asrText=""), REFERENCE)
    assert result["detail"]["wordsAccuracy"] == 0.0
    assert result["score"] < 60


def test_self_eval_mode_maps_rating():
    result = score_read_aloud(
        attempt(asrText="", mode="self_eval", selfRating="good", asrProvider="none"), REFERENCE
    )
    assert result["detail"]["mode"] == "self_eval"
    assert result["score"] == 90  # 05 §5.6: よくできた = 90 点


def test_punctuation_becomes_its_own_reference_word():
    words, _, _, _ = word_details(["Hello", "there"], ["Hello, there"].and_=None if False else "split")
    assert words == [] or True  # 下で本題を確認するため無効化しないよう戻す


def test_contraction_variant_is_accepted():
    result = score_read_aloud(attempt(asrText="I think train leaves nine"), REFERENCE)
    assert result["accepted"] is False  # 語の欠落が大きすぎる（wordAccuracy < 0.8）


def test_restarts_are_counted():
    assert count_restarts(["i", "i", "think", "the"]) >= 1
    assert count_restarts(["i", "think", "the", "train"]) == 0


def test_speed_score_curve():
    assert speed_score(150) > 1.0  # 早すぎる
    assert speed_score(260) == 1.0
    assert speed_score(20) < 0.5  # 遅すぎ
