"""Presentation-only diagnostics for Intraday Telegram alerts.

These helpers explain the existing risk-gate result. They do not change
signal generation, risk thresholds, or the READ_ONLY execution policy.
"""


def execution_label(item):
    """Label the analytical risk gate without implying an order can execute."""
    ready = item.get(
        "execution_ready",
        item.get("execution_candidate", False),
    )
    if ready is True:
        return "🟢 RISK GATE: PASS (READ_ONLY)"
    return "⏸ RISK GATE: BLOCKED (READ_ONLY)"


def execution_blocker_summary(item):
    """Return actual risk-check reasons, with safe explicit fallbacks."""
    if item.get("execution_ready", item.get("execution_candidate")) is True:
        return "Risk gate passed; READ_ONLY still prevents order submission."

    risk_check = item.get("risk_check")
    reasons = []
    if isinstance(risk_check, dict):
        raw = risk_check.get("reasons", [])
        if isinstance(raw, str):
            reasons = [raw.strip()] if raw.strip() else []
        elif isinstance(raw, list):
            reasons = [
                str(value).strip()
                for value in raw
                if value is not None and str(value).strip()
            ]

    if not reasons:
        if item.get("entry_ready") is not True:
            reasons = ["Entry timing is not confirmed."]
        elif item.get("direction") != "BUY":
            reasons = ["Only BUY direction is eligible."]
        else:
            reasons = ["Risk-gate result was not supplied by the scan."]

    return " | ".join(reasons[:3])[:420]
