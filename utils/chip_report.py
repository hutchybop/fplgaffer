"""Write and reopen a chip section in weekly reports."""

from io import StringIO
from typing import Optional, Tuple

from models.chip_advice import CHIP_NAMES, PLAY_MARGIN, ChipAssessment

TITLE = "Chip advice"
CAPTION = "Chip status and opportunity scores"


def write_chips(
    output: StringIO,
    assessments: Tuple[ChipAssessment, ...],
    names: dict,
    explanation: Optional[str],
) -> None:
    """Store the deterministic inputs and scores independently of optional AI."""
    print(TITLE, file=output)
    if any(a.scenario is not None for a in assessments):
        print(
            "Score: projected incremental points over the stated horizon. "
            "Positive favors using the chip. Play margins: Bench Boost "
            f"{PLAY_MARGIN['bboost']}, Triple Captain {PLAY_MARGIN['3xc']}, Free Hit "
            f"{PLAY_MARGIN['freehit']}, Wildcard {PLAY_MARGIN['wildcard']}. "
            "At expiry any positive gain can qualify. Only one chip can be played.",
            "Projections account for blanks and doubles and discount uncertain "
            "appearances. Rebuilds compare XI points with the best displayed "
            "ordinary option over the same weeks, plus avoided points charges. "
            "Later weeks use form or points per game; future transfers, captain "
            "bonuses and autosubs are outside the rebuild comparison.",
            sep="\n",
            file=output,
        )
    for assessment in assessments:
        availability = assessment.availability
        scenario = assessment.scenario
        if scenario is None:
            continue
        name = CHIP_NAMES[availability.chip]
        weekly = "; ".join(
            f"GW {week}: {without:.2f} → {with_chip:.2f}"
            for week, without, with_chip in zip(
                scenario.weeks, scenario.without_chip, scenario.with_chip
            )
        )
        print(
            f"{name} vs {scenario.comparison}: {weekly}. "
            f"Points charges avoided: {scenario.points_savings}. {scenario.inputs}",
            file=output,
        )
        if scenario.squad:
            squad = ", ".join(" ".join(names[pid].split()) for pid in scenario.squad)
            print(f"{name} scenario squad: {squad}.", file=output)
        if availability.chip == "freehit" and scenario.weeks == (19,):
            print(
                "Playing Free Hit in GW 19 blocks the new Free Hit in GW 20.",
                file=output,
            )
    if explanation:
        print(explanation, file=output)
    print(CAPTION, file=output)
    for assessment in assessments:
        entry = assessment.availability
        scenario = assessment.scenario
        print(
            CHIP_NAMES[entry.chip],
            entry.status,
            f"GW {entry.expiry}" if entry.expiry else "—",
            f"{scenario.score:+.2f}" if scenario else "—",
            assessment.decision or "—",
            f"{entry.note} {assessment.rationale}".strip(),
            sep="\t",
            file=output,
        )
    print(file=output)


def extract_chips(content: str) -> Tuple[Optional[dict], str]:
    """Read the optional chip block; older reports have no chip section."""
    if not content.startswith(f"{TITLE}\n"):
        return None, content
    block, _, rest = content.partition("\n\n")
    notes, _, rows = block.partition(f"\n{CAPTION}\n")
    table = {
        "caption": CAPTION,
        "headers": ("Chip", "Status", "Expires", "Score (pts)", "Decision", "Why"),
        "rows": [line.split("\t") for line in rows.splitlines()],
    }
    return {"title": TITLE, "notes": notes.splitlines()[1:], "tables": [table]}, rest
