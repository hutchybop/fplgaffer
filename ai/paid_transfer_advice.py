"""Optional AI commentary on verified paid-transfer comparisons."""

from typing import Optional

from ai import ai_advisor
from models.free_transfers import PaidTransferPlan, TransferBundle

PAID_TRANSFER_PROMPT = """Assess Fantasy Premier League points hits for this gameweek.
Use only the supplied validated scenarios and their computed comparisons to the
best no-hit plan. Net gain already deducts the new points charge; projections are
uncertain. Never propose new transfers, chips, or a hit with zero or negative net gain.
Return only {"option_id": "<supplied ID>", "reason": "<reason code>"}.
Use "net_gain" with the first (highest-ranked) paid option only if its positive
net gain seems worth the risk. Otherwise use "avoid_hit" with the no-hit option.
Do not include free text.
"""


def _scenario(bundle: TransferBundle, names: dict) -> dict:
    return {
        "option_id": bundle.option_id,
        "xi_points": bundle.projected_points,
        "moves": [{"out": names[out], "in": names[inc]} for out, inc in bundle.moves],
    }


def explain(plan: PaidTransferPlan, gameweek: int, names: dict) -> Optional[str]:
    """Use public player names and computed scores, then validate the AI choice."""
    if not plan.options:
        return None
    payload = {
        "target_gameweek": gameweek,
        "best_no_hit": _scenario(plan.baseline, names),
        "paid_options": [
            {
                **_scenario(option.bundle, names),
                "gross_gain_vs_no_hit": option.gross_gain,
                "incremental_cost": option.incremental_cost,
                "net_gain_vs_no_hit": option.net_gain,
            }
            for option in plan.options
        ],
    }
    selection = ai_advisor.request_transfer_selection(payload, PAID_TRANSFER_PROMPT)
    if selection is None:
        return None
    best = plan.options[0]
    if selection == {"option_id": best.bundle.option_id, "reason": "net_gain"}:
        if best.net_gain > 0:
            return (
                f"AI hit assessment: {best.bundle.option_id} could justify its points "
                "cost if the projected improvement materializes."
            )
    if selection == {"option_id": plan.baseline.option_id, "reason": "avoid_hit"}:
        return f"AI hit assessment: Prefer {plan.baseline.option_id} to taking a hit."
    return None
