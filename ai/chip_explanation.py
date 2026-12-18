"""Optional explanation of scored chips using validated reason codes."""

from typing import Optional, Tuple

from ai import ai_advisor
from models.chip_advice import CHIP_NAMES, ChipAssessment

CHIP_PROMPT = """Explain the supplied Fantasy Premier League chip comparisons.
Scores are projected incremental points over each stated horizon, with points
charges avoided already included. The play/hold decision is computed for you.
Only one chip may be used. Do not invent scenarios or change the decision.
Select one scored, available chip to explain. Return only
{"option_id": "<supplied chip ID>", "reason": "<reason code>"}.
For a Play decision use "projected_gain"; for Hold use "keep_chip".
No free text.
"""

REASONS = {
    ("Play", "projected_gain"): "The modeled gain makes this a play candidate.",
    ("Hold", "keep_chip"): "The comparison does not make this the preferred play.",
}


def explain(assessments: Tuple[ChipAssessment, ...]) -> Optional[str]:
    """Send derived scenario totals only; accept a matching reason for a scored chip."""
    scored = {a.availability.chip: a for a in assessments if a.scenario is not None}
    if not scored:
        return None
    payload = {
        "availability": {
            a.availability.chip: a.availability.status for a in assessments
        },
        "scenarios": [
            {
                "option_id": chip,
                "gameweeks": a.scenario.weeks,
                "comparison": a.scenario.comparison,
                "without_chip": a.scenario.without_chip,
                "with_chip": a.scenario.with_chip,
                "points_charges_avoided": a.scenario.points_savings,
                "projected_gain": a.scenario.score,
                "decision": a.decision,
                "expiry": a.availability.expiry,
                "rationale": a.rationale,
            }
            for chip, a in scored.items()
        ],
    }
    selection = ai_advisor.request_transfer_selection(payload, CHIP_PROMPT)
    if not selection or not all(type(value) is str for value in selection.values()):
        return None
    chip = selection["option_id"]
    if chip not in scored:
        return None
    reason = REASONS.get((scored[chip].decision, selection["reason"]))
    if reason:
        return f"AI note — {CHIP_NAMES[chip]}: {reason}"
    return None
