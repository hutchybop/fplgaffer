"""Persist and render a free-transfer comparison alongside the lineup."""

from io import StringIO
from typing import Optional, Tuple

from models import free_transfers

TITLE = "Free transfer comparison"
CAPTION = "Hold and free transfer bundles"
HEADERS = ("Option", "Outgoing → Incoming", "XI points", "Gain vs Hold", "Bank left")


def write_comparison(
    output: StringIO,
    plan: free_transfers.FreeTransferPlan,
    gameweek: int,
    names: dict,
    explanation: Optional[str],
) -> None:
    """Write deterministic options first, with optional validated AI commentary."""
    print(TITLE, file=output)
    print(
        f"Horizon: GW {gameweek} only. Uses the same XI policy as Hold, with FPL's "
        "next-GW projections where available and form or points per game as fallbacks. "
        "Later weeks, captaincy and autosubs are not scored.",
        plan.allowance.note,
        sep="\n",
        file=output,
    )
    if plan.notice:
        print(plan.notice, file=output)
    if plan.allowance.remaining:
        print(
            f"Approximate search: up to {free_transfers.PROJECTED_BUYS} top-projected "
            f"and {free_transfers.CHEAP_BUYS} cheapest buys per position. At each size "
            f"it retains up to {free_transfers.BEAM_WIDTH} partial squads by points "
            f"and {free_transfers.BEAM_WIDTH} by bank. "
            f"Shows up to {free_transfers.OPTIONS_PER_SIZE} legal bundles per size.",
            file=output,
        )
    best = max(plan.bundles, key=plan.gain, default=plan.hold)
    if not plan.bundles:
        print("Hold is the only option displayed.", file=output)
    elif plan.gain(best) <= 0:
        print(
            "Hold keeps your squad; no displayed bundle improves the XI projection.",
            file=output,
        )
    else:
        print(
            f"Best projected gain found: {best.option_id} "
            f"({plan.gain(best):+.2f} pts). Hold preserves flexibility; "
            "a small projected gain may not justify a move.",
            file=output,
        )
    if explanation:
        print(explanation, file=output)

    print(CAPTION, file=output)
    for bundle in (plan.hold, *plan.bundles):
        moves = "; ".join(
            f"{' '.join(names[out].split())} → {' '.join(names[inc].split())}"
            for out, inc in bundle.moves
        )
        bank = f"£{bundle.bank / 10:.1f}m" if bundle.bank is not None else "Unknown"
        print(
            bundle.option_id,
            moves or "Keep current squad",
            f"{bundle.projected_points:.2f}",
            f"{plan.gain(bundle):+.2f}",
            bank,
            sep="\t",
            file=output,
        )
    print(file=output)


def extract_comparison(content: str) -> Tuple[Optional[dict], str]:
    """Read the optional section; older reports are passed through as-is."""
    if not content.startswith(f"{TITLE}\n"):
        return None, content

    block, _, rest = content.partition("\n\n")
    notes, _, rows = block.split("\n", 1)[1].partition(f"\n{CAPTION}\n")
    table = {
        "caption": CAPTION,
        "headers": HEADERS,
        "rows": [line.split("\t") for line in rows.splitlines()],
    }
    return {"title": TITLE, "notes": notes.splitlines(), "tables": [table]}, rest
