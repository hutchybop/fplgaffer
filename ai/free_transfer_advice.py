"""Ground live free-transfer recommendations in the upcoming gameweek."""

from ai import live_commentary
from models.free_transfers import FreeTransferPlan
from utils.free_transfer_report import format_moves

FREE_TRANSFER_PROMPT = """Recommend a Fantasy Premier League free transfer option.
Consider the gain this gameweek and the value of keeping free transfers.
"""


def explain(
    plan: FreeTransferPlan, gameweek: int, names: dict
) -> live_commentary.Commentary:
    """Offer Hold and displayed moves with a positive gain as eligible picks."""
    best = plan.best_no_hit
    save_transfer = (
        f"Save your free transfers for later ({plan.allowance.remaining} available)."
    )
    facts = {
        "hold_projection": (
            f"Hold projects {plan.hold.projected_points:.2f} XI points "
            f"in GW {gameweek}."
        ),
        "save_transfer": save_transfer,
    }
    if best.moves:
        facts["weekly_leader"] = (
            f"{format_moves(best, names)} leads this week at "
            f"{plan.gain(best):+.2f} projected points vs Hold."
        )
    else:
        facts["no_weekly_gain"] = "No displayed free move improves on Hold."
    picks = {plan.hold.option_id: ("save_transfer", f"Hold\n{save_transfer}")}
    for bundle in plan.bundles:
        gain = plan.gain(bundle)
        if gain > 0:
            picks[bundle.option_id] = (
                "projected_gain",
                f"{format_moves(bundle, names)}\n"
                f"Projects {gain:+.2f} points vs Hold in GW {gameweek}, "
                f"using {bundle.transfer_count} of {plan.allowance.remaining} free.",
            )
    return live_commentary.explain(
        FREE_TRANSFER_PROMPT,
        facts,
        picks,
        {bundle.option_id for bundle in (plan.hold, *plan.bundles)},
        gameweek=gameweek,
    )
