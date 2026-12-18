"""Persist and render weekly transfer comparisons alongside the lineup."""

from io import StringIO
from typing import Optional, Tuple

from models import free_transfers

TITLE = "Free transfer comparison"
CAPTION = "Hold and free transfer bundles"
HEADERS = ("Option", "Outgoing → Incoming", "XI points", "Gain vs Hold", "Bank left")
PAID_TITLE = "Paid transfer assessment"
PAID_CAPTION = "Paid bundles compared with the best no-hit plan"
PAID_HEADERS = (
    "Option",
    "Outgoing → Incoming",
    "XI points",
    "Gross gain vs no hit",
    "New points charge",
    "Net gain vs no hit",
    "Bank left",
)


def _moves(bundle: free_transfers.TransferBundle, names: dict) -> str:
    return "; ".join(
        f"{' '.join(names[out].split())} → {' '.join(names[inc].split())}"
        for out, inc in bundle.moves
    )


def _bank(bundle: free_transfers.TransferBundle) -> str:
    return f"£{bundle.bank / 10:.1f}m" if bundle.bank is not None else "Unknown"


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
    best = plan.best_no_hit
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
        print(
            bundle.option_id,
            _moves(bundle, names) or "Keep current squad",
            f"{bundle.projected_points:.2f}",
            f"{plan.gain(bundle):+.2f}",
            _bank(bundle),
            sep="\t",
            file=output,
        )
    print(file=output)


def write_paid_comparison(
    output: StringIO,
    plan: free_transfers.PaidTransferPlan,
    gameweek: int,
    names: dict,
    explanation: Optional[str],
) -> None:
    """Write the best paid result and its arithmetic independently of AI."""
    print(PAID_TITLE, file=output)
    if plan.incurred_cost is not None:
        print(
            f"Estimated points already incurred: {plan.incurred_cost}. "
            "This applies to both plans and is excluded from the comparison.",
            file=output,
        )
    if not plan.options:
        print(
            plan.notice
            or "No legal, affordable paid bundle found in the bounded search.",
            file=output,
        )
        print(file=output)
        return

    baseline = plan.baseline
    best = plan.options[0]
    print(
        f"Best no-hit plan found: {baseline.option_id} "
        f"({baseline.projected_points:.4f} XI points).",
        f"Best paid plan found: {best.bundle.option_id} "
        f"({best.net_gain:+.4f} net points vs {baseline.option_id}).",
        (
            "The best hit is projected to pay off."
            if best.net_gain > 0
            else "No displayed hit is projected to beat the no-hit plan. Keep it."
        ),
        f"GW {gameweek} only. Projections are uncertain and gains are not guaranteed. "
        "The search uses a limited shortlist of buys and partial squads, and checks "
        f"up to {free_transfers.MAX_PAID_MOVES} moves beyond the free allowance.",
        sep="\n",
        file=output,
    )
    if explanation:
        print(explanation, file=output)

    print(PAID_CAPTION, file=output)
    for option in plan.options:
        bundle = option.bundle
        print(
            bundle.option_id,
            _moves(bundle, names),
            f"{bundle.projected_points:.4f}",
            f"{option.gross_gain:+.4f}",
            str(option.incremental_cost),
            f"{option.net_gain:+.4f}",
            _bank(bundle),
            sep="\t",
            file=output,
        )
    print(file=output)


def _extract(
    content: str, title: str, caption: str, headers: tuple
) -> Tuple[Optional[dict], str]:
    if not content.startswith(f"{title}\n"):
        return None, content

    block, _, rest = content.partition("\n\n")
    notes, separator, rows = block.split("\n", 1)[1].partition(f"\n{caption}\n")
    tables = []
    if separator:
        tables.append(
            {
                "caption": caption,
                "headers": headers,
                "rows": [line.split("\t") for line in rows.splitlines()],
            }
        )
    return {"title": title, "notes": notes.splitlines(), "tables": tables}, rest


def extract_comparison(content: str) -> Tuple[Optional[dict], str]:
    """Read the optional free-transfer section; pass through older reports."""
    return _extract(content, TITLE, CAPTION, HEADERS)


def extract_paid_comparison(content: str) -> Tuple[Optional[dict], str]:
    """Read paid-transfer notes and any table when present in the report."""
    return _extract(content, PAID_TITLE, PAID_CAPTION, PAID_HEADERS)
