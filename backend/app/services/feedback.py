"""セッション終了時の振り返り文（05 §6 / 06 §10）。

既定は **テンプレート**。LLM に 1 回だけ頼む場合でも、LLM が無ければ
テンプレートにフォールバックする（01 §2 の不変条件）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

FOCUS_LIMIT = 3

# speaking: 軸の名前（05 §5）
AXIS_LABELS_SPEAKING = {
    "accuracy": "語の正確さ",
    "fluency": "流暢さ",
    "phrasing": "区切り方",
}
# listening: 軸の名前（06 §6）
AXIS_LABELS_LISTENING = {
    "accuracy": "語の選定",
    "order": "語順",
    "coverage": "聴解の十分さ",
    "efficiency": "自力で構成",
}


def _mean(values: Iterable[float]) -> float:
    vals = [float(v) for v in values]
    return sum(vals) / len(vals) if vals else 0.0


def _axis_weakest(breakdowns: list[dict], labels: dict[str, str]) -> tuple[str, float] | None:
    """軸別の平均が最も低い軸を (ラベル, 平均比) で返す。"""
    if not breakdowns:
        return None
    keys = [k for k in labels if any(k in b for b in breakdowns)]
    if not keys:
        return None
    scored = [(k, _mean(b.get(k, 0.0) for b in breakdowns)) for k in keys]
    key, avg = min(scored, key=lambda kv: kv[1])
    return labels[key], avg


def speaking_focus(attempts: list[dict]) -> list[str]:
    """speaking の focus 上位（05 §6 / 07 §3「focus 上位 3 つ」）。"""
    counters: dict[str, int] = {
        "脱落": 0,
        "近似（音韻・語形）": 0,
        "余剰語": 0,
        "長いポーズ": 0,
        "遅い発言": 0,
        "速すぎる発言": 0,
        "言い直し": 0,
    }
    breakdowns: list[dict] = []
    for a in attempts:
        detail = a.get("detail") or {}
        breakdowns.append(a.get("breakdown") or {})
        for w in detail.get("words") or []:
            state = w.get("state")
            if state == "missing":
                counters["脱落"] += 1
            elif state in ("near", "wrong"):
                counters["近似（音韻・語形）"] += 1
        counters["余剰語"] += int(detail.get("insertions") or 0)
        counters["長いポーズ"] += int(detail.get("longPauses") or 0)
        wpm = float(detail.get("wpm") or 0)
        if wpm:
            if wpm < 110:
                counters["遅い発言"] += 1
            elif wpm > 160:
                counters["速すぎる発言"] += 1
        parts = detail.get("fluencyParts") or {}
        if "restart" in parts and float(parts["restart"]) < 1.0:
            counters["言い直し"] += 1

    weakest = _axis_weakest(breakdowns, AXIS_LABELS_SPEAKING)
    ranked = sorted((c for c in counters.items() if c[1] > 0), key=lambda kv: -kv[1])
    focus = [name for name, _ in ranked[:FOCUS_LIMIT]]
    if len(focus) < FOCUS_LIMIT and weakest and weakest[0] not in focus:
        focus.append(weakest[0])
    return focus[:FOCUS_LIMIT]


def listening_focus(attempts: list[dict]) -> list[str]:
    """listening の focus。誤りの型を D1/D2 タイプから自動分類する（06 §10）。"""
    counters: dict[str, int] = {
        "余剰語を選んだ": 0,
        "語順": 0,
        "語の欠落": 0,
        "縮約の表記違い": 0,
        "ヒント依存": 0,
        "音声の聞き直し": 0,
    }
    breakdowns: list[dict] = []
    for a in attempts:
        detail = a.get("detail") or {}
        breakdowns.append(a.get("breakdown") or {})
        counters["余剰語を選んだ"] += int(detail.get("extraCount") or 0)
        if float(detail.get("orderScore") or 1.0) < 0.9:
            counters["語順"] += 1
        if float(detail.get("wordAccuracy") or 1.0) < 0.9:
            counters["語の欠落"] += 1
        if detail.get("acceptedVariant"):
            counters["縮約の表記違い"] += 1
        counters["ヒント依存"] += int(detail.get("hintsUsed") or 0)
        counters["音声の聞き直し"] += int(detail.get("replayCount") or 0)

    weakest = _axis_weakest(breakdowns, AXIS_LABELS_LISTENING)
    ranked = sorted((c for c in counters.items() if c[1] > 0), key=lambda kv: -kv[1])
    focus = [name for name, _ in ranked[:FOCUS_LIMIT]]
    if len(focus) < FOCUS_LIMIT and weakest and weakest[0] not in focus:
        focus.append(weakest[0])
    return focus[:FOCUS_LIMIT]


def _body(app: str, title: str, turns: int, score: float, focus: list[str]) -> str:
    """テンプレート文（LLM が無いときの既定、05 §6）。"""
    level = "よくできました" if score >= 85 else "よく頑張りました" if score >= 70 else "まずは通したことが大事です"
    where = "音読" if app == "speaking" else "語の構成"
    if focus:
        reason = f"気になったのは {'、'.join(focus)} です"
    else:
        reason = "目立った誤りはありませんでした"
    return f"{title} で {turns} ターン完了。{where}の平均は {score:.0f} 点、{level}。{reason}。"


def build_feedback(
    app: str,
    title: str,
    attempts: list[dict],
    reason: str = "complete",
    llm: Callable[[str], str] | None = None,
) -> dict:
    """`Feedback {mode, body, focus}` を作る。

    `llm` を渡すと 1 回だけ呼び、失敗・空返信ならテンプレートへ戻る。
    """
    scored = [a for a in attempts if a.get("kind") != "skip"]
    turns = len(scored)
    score = _mean(a.get("score", 0) for a in scored)
    focus = speaking_focus(scored) if app == "speaking" else listening_focus(scored)
    body = _body(app, title, turns, score, focus)
    if reason == "user":
        body += "（途中終了）"
    if llm is not None:
        try:
            generated = llm(_prompt(app, title, scored, focus))
        except Exception:  # noqa: BLE001  # LLM が失敗してもローカル文面で続ける
            generated = None
        if generated and generated.strip():
            return {"mode": "llm", "body": generated.strip(), "focus": focus}
    return {"mode": "template", "body": body, "focus": focus}


def _prompt(app: str, title: str, attempts: list[dict], focus: list[str]) -> str:
    """LLM に渡す振り返り用プロンプト。入力台本は含めず、スコアと問題語だけ（05 §6）。"""
    lines = [
        f"場面「{title}」での{'音読' if app == 'speaking' else '英作文'}練習の振り返りを日本語で 2〜3 文で。",
        f"注目点: {'、'.join(focus) if focus else '特になし'}",
    ]
    for a in attempts[:12]:
        detail = a.get("detail") or {}
        problem = [
            f"{w.get('ref')}→{w.get('hyp')}"
            for w in (detail.get("words") or [])
            if w.get("state") in ("missing", "near", "wrong", "extra")
        ][:6]
        lines.append(
            f"ターン{a.get('turnIndex')}: {a.get('score')}点"
            + (f" 問題語 {', '.join(problem)}" if problem else "")
        )
    return "\n".join(lines)
