"""ROI Engine + Executive Agent.

Ranks findings by expected value adjusted for confidence and effort, and
distills them into the Top Five Actions executive summary.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

CONFIDENCE_WEIGHT = {"high": 1.0, "medium": 0.7, "low": 0.45}


def priority_score(finding: dict) -> float:
    weight = CONFIDENCE_WEIGHT.get(finding.get("confidence", "medium"), 0.7)
    effort = max(int(finding.get("effort", 2)), 1)
    return round(finding.get("expected_value", 0.0) * weight / effort, 2)


def rank(findings: list[dict]) -> list[dict]:
    ranked = []
    for f in findings:
        item = dict(f)
        item["priority_score"] = priority_score(item)
        ranked.append(item)
    ranked.sort(key=lambda x: x["priority_score"], reverse=True)
    return ranked


def executive_summary(ranked: list[dict], currency: str) -> str:
    if not ranked:
        return "No findings in this run. Connect more data sources or wait for new records."
    top = ranked[:5]
    # Totals are per currency: never sum across currencies and label the
    # result with one currency (v1.2 rule, same as compute_totals).
    totals_by_currency: dict[str, float] = {}
    for f in ranked:
        cur = (f.get("currency") or currency).upper()
        totals_by_currency[cur] = totals_by_currency.get(cur, 0.0) + f["expected_value"]
    total_str = "; ".join(
        f"{cur} {amount:,.2f}"
        for cur, amount in sorted(totals_by_currency.items()))
    lines = [
        f"{len(ranked)} findings worth an expected {total_str}. "
        f"Top {len(top)} actions by ROI:",
    ]
    for i, f in enumerate(top, start=1):
        roi = (f["expected_value"] / f["amount_at_stake"] * 100) if f["amount_at_stake"] else 0
        lines.append(
            f"{i}. {f['title']} - expected {f['currency']} {f['expected_value']:,.2f} "
            f"(confidence {f['confidence']}, effort {f['effort']}/3, "
            f"~{f['days_to_value']} days to value, recovery assumption {roi:.0f}% of amount at stake)."
        )
    return "\n".join(lines)
