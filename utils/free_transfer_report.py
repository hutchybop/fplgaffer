"""Persist and render gameweek transfer comparisons alongside the lineup."""

from io import StringIO
from typing import Optional, Tuple

from ai.live_commentary import Commentary
from models import free_transfers
from utils.report_sections import extract_section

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


def format_moves(bundle: free_transfers.TransferBundle, names: dict) -> str:
    """Return player names for each outgoing → incoming move."""
    return "; ".join(
        f"{' '.join(names[out].split())} → {' '.join(names[inc].split())}"
        for out, inc in bundle.moves
    )


def _bank(bundle: free_transfers.TransferBundle) -> str:
    return f"£{bundle.bank / 10:.1f}m" if bundle.bank is not None else "Unknown"


def write_no_free_transfers(output: StringIO, gameweek: int) -> None:
    """Write the entire free card when the live allowance is zero."""
    print(
        TITLE,
        f"0 free transfers left for GW {gameweek} — nothing to show.",
        "",
        sep="\n",
        file=output,
    )


def write_comparison(
    output: StringIO,
    plan: free_transfers.FreeTransferPlan,
    gameweek: int,
    names: dict,
    explanation: Optional[Commentary],
) -> None:
    """Write the recommendation and the independently scored free options."""
    if plan.allowance.remaining == 0:
        write_no_free_transfers(output, gameweek)
        return
    print(TITLE, file=output)
    if explanation is not None:
        best = plan.best_no_hit
        gain = plan.gain(best)
        summary = (
            f"{format_moves(best, names)} — {gain:+.2f} projected pts vs Hold."
            if best.moves
            else plan.notice or "Hold — no displayed free move improves the projection."
        )
        print(explanation.render_recommendation(summary, on_new_line=True), file=output)
    else:
        print(
            f"One-week comparison: GW {gameweek}. Uses the same XI policy as Hold, "
            "with FPL's next-GW projections where available and form or points per "
            "game as fallbacks. Scores exclude captaincy and autosubs.",
            plan.allowance.note,
            "Hold is the only option displayed.",
            sep="\n",
            file=output,
        )
    print(CAPTION, file=output)
    for bundle in (plan.hold, *plan.bundles):
        print(
            bundle.option_id,
            format_moves(bundle, names) or "Keep current squad",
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
    names: dict,
    explanation: Optional[Commentary],
) -> None:
    """Write the recommendation and the independently scored paid options."""
    print(PAID_TITLE, file=output)
    if plan.incurred_cost is not None:
        print(
            f"Estimated points already incurred: {plan.incurred_cost}. "
            "This applies to both plans and is excluded from the comparison.",
            file=output,
        )
    if not plan.options:
        print(plan.notice or "No legal, affordable paid bundle was found.", file=output)
    if explanation is not None:
        no_hit = format_moves(plan.baseline, names) or "Hold"
        print(
            explanation.render_recommendation(f"Best no-hit plan: {no_hit}."),
            file=output,
        )
    if plan.options:
        print(PAID_CAPTION, file=output)
        for option in plan.options:
            bundle = option.bundle
            print(
                bundle.option_id,
                format_moves(bundle, names),
                f"{bundle.projected_points:.4f}",
                f"{option.gross_gain:+.4f}",
                str(option.incremental_cost),
                f"{option.net_gain:+.4f}",
                _bank(bundle),
                sep="\t",
                file=output,
            )
    print(file=output)


def extract_comparison(content: str) -> Tuple[Optional[dict], str]:
    """Read the free comparison, skipping the retired preview in older reports."""
    return extract_section(
        content,
        TITLE,
        {CAPTION: HEADERS},
        retired_caption="Free transfer horizon preview",
        retired_notes=(
            "Preview (",
            "Preview:",
            "Preview unavailable:",
            "Preview horizon:",
            "Horizon comparison unavailable:",
            "The preview adds horizon-ranked",
            "Recent form is missing",
            "Hold is reasonable: the forecasts disagree",
        ),
    )


def extract_paid_comparison(content: str) -> Tuple[Optional[dict], str]:
    """Read the paid comparison, skipping the retired preview in older reports."""
    return extract_section(
        content,
        PAID_TITLE,
        {PAID_CAPTION: PAID_HEADERS},
        retired_caption="Paid transfer horizon preview",
        retired_notes=(
            "Preview (",
            "Horizon evidence incomplete:",
            "Primary no-hit plan:",
            "Recent-form no-hit plan:",
            "AI horizon preview:",
            "AI commentary: Horizon evidence incomplete:",
            "AI commentary: The four-week forecast comparison",
            "AI commentary: No displayed hit has a confirmed positive net gain",
        ),
    )
