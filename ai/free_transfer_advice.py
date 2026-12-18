"""Optional, constrained AI commentary on locally validated football options."""

import json
from typing import Optional

from ai import ai_advisor
from config import settings
from models.free_transfers import FreeTransferPlan

FREE_TRANSFER_PROMPT = """You assess Fantasy Premier League free transfer bundles.
The options have already been validated and scored for the target gameweek.
Compare them with Hold. Never propose different players, transfers, or chips.
Return only {"option_id": "<supplied ID>", "reason": "<reason code>"}.
Use "save_transfer" for Hold, or "projected_gain" for a bundle with a positive
gain over Hold. Choose Hold if the gain seems too small to justify a transfer.
Do not include free text.
"""


def explain(plan: FreeTransferPlan, gameweek: int, names: dict) -> Optional[str]:
    """Send scored options and public football data; render validated selections."""
    if not plan.bundles:
        return None
    options = (plan.hold, *plan.bundles)
    payload = {
        "target_gameweek": gameweek,
        "options": [
            {
                "option_id": bundle.option_id,
                "xi_points": bundle.projected_points,
                "gain_vs_hold": plan.gain(bundle),
                "moves": [
                    {"out": names[out], "in": names[inc]} for out, inc in bundle.moves
                ],
            }
            for bundle in options
        ],
    }
    try:
        available, client = settings.ai_client()
        if not available or not client:
            return None
        response = ai_advisor.ai_fpl_helper(
            json.dumps(payload, ensure_ascii=False),
            FREE_TRANSFER_PROMPT,
            client.with_options(timeout=8.0, max_retries=0),
            available,
        )
        selection = json.loads(response)
    except Exception:
        return None
    if not isinstance(selection, dict) or selection.keys() != {"option_id", "reason"}:
        return None
    selected = next(
        (bundle for bundle in options if bundle.option_id == selection["option_id"]),
        None,
    )
    if selected == plan.hold and selection["reason"] == "save_transfer":
        return "AI pick: Hold — the projected gains may not justify changing the squad."
    if selected and selection["reason"] == "projected_gain" and plan.gain(selected) > 0:
        return (
            f"AI pick: {selected.option_id} — projects {plan.gain(selected):+.2f} "
            f"XI points over Hold using {selected.transfer_count} free transfer(s)."
        )
    return None
