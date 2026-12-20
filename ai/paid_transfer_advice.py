"""Ground live paid-transfer recommendations in the upcoming gameweek."""

from ai import live_commentary
from models.free_transfers import PaidTransferPlan
from utils.free_transfer_report import format_moves

PAID_TRANSFER_PROMPT = """Recommend a Fantasy Premier League paid transfer option.
Compare taking a hit to the best no-hit option for this gameweek only.
Net gain already deducts the new points charge.
"""


def explain(
    plan: PaidTransferPlan, gameweek: int, names: dict
) -> live_commentary.Commentary:
    """Offer the no-hit plan and the leading hit only if its net gain is positive."""
    best = plan.options[0]
    move = format_moves(best.bundle, names)
    forecast = (
        f"{best.incremental_cost}-pt hit, {best.net_gain:+.2f} projected pts net "
        f"vs no hit in GW {gameweek}."
    )
    no_hit = format_moves(plan.baseline, names) or "Hold"
    facts = {"one_week_charge": f"{move}: {forecast}"}
    picks = {plan.baseline.option_id: ("avoid_hit", f"Avoid a hit — {no_hit}.")}
    if best.net_gain > 0:
        picks[best.bundle.option_id] = ("net_gain", f"{move} — {forecast}")
    return live_commentary.explain(
        PAID_TRANSFER_PROMPT,
        facts,
        picks,
        {plan.baseline.option_id, *(o.bundle.option_id for o in plan.options)},
        gameweek=gameweek,
    )
