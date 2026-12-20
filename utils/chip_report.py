"""Write and reopen a chip section in weekly reports."""

from io import StringIO
from typing import Optional, Tuple

from ai.live_commentary import Commentary
from models.chip_advice import CHIP_NAMES, PLAY_MARGIN, ChipAssessment, ChipScenario
from utils.report_sections import extract_section

TITLE = "Chip advice"
CAPTION = "Chip status and opportunity scores"
HEADERS = ("Chip", "Status", "Expires", "Score (pts)", "Decision", "Why")
NOTE_HEADINGS = (
    "Recommendation",
    "What using it means",
    "Comparisons",
    "AI Commentary",
)
FREE_HIT_WARNING = "Playing Free Hit in GW 19 blocks the new Free Hit in GW 20."


def _write_play_details(
    output: StringIO,
    chip: str,
    scenario: ChipScenario,
    names: dict,
    squad_ids: tuple,
    captain_id: Optional[int],
) -> None:
    print("What using it means", file=output)
    if chip == "bboost":
        print("All four bench players can score for your team.", file=output)
        if scenario.inputs:
            print(scenario.inputs, file=output)
    elif chip == "3xc":
        captain = names.get(captain_id)
        print(
            f"{captain or 'Your captain'} gets triple captain points.",
            file=output,
        )
    else:
        if chip == "freehit":
            print(
                "Suggested temporary squad: your original squad and bank "
                "return next week.",
                file=output,
            )
        else:
            print("Suggested permanent squad rebuild:", file=output)
        outgoing = set(squad_ids) - set(scenario.squad)
        incoming = set(scenario.squad) - set(squad_ids)
        for label, players in (("Out", outgoing), ("In", incoming)):
            players_text = ", ".join(sorted(names[player] for player in players))
            print(f"{label}: {players_text or 'None'}", file=output)
        if chip == "freehit" and scenario.weeks == (19,):
            print(FREE_HIT_WARNING, file=output)


def write_chips(
    output: StringIO,
    assessments: Tuple[ChipAssessment, ...],
    names: dict,
    explanation: Optional[Commentary],
    *,
    squad_ids: tuple = (),
    captain_id: Optional[int] = None,
) -> None:
    """Store the deterministic inputs and scores independently of optional AI."""
    print(TITLE, file=output)
    ordered = assessments
    if explanation is not None:
        ordered = tuple(sorted(assessments, key=lambda a: a.decision != "Play"))
        play = next((a for a in ordered if a.decision == "Play"), None)
        rows = []
        shown_facts = []
        for assessment in ordered:
            entry = assessment.availability
            name = CHIP_NAMES[entry.chip]
            scenario = assessment.scenario
            if entry.status not in {"Available", "Active"}:
                shown_facts.append(entry.chip)
                continue
            expiry = f" · expires GW {entry.expiry}" if entry.expiry else ""
            if not scenario:
                decision = (
                    "Already active or pending"
                    if entry.status == "Active"
                    else f"Can’t assess — {assessment.rationale}"
                )
                rows.append(f"{name}: {decision}{expiry}")
                shown_facts.append(entry.chip)
                continue
            weeks = (
                f"GW {scenario.weeks[0]}–{scenario.weeks[-1]}"
                if len(scenario.weeks) > 1
                else f"GW {scenario.weeks[0]}"
            )
            rows.append(
                f"{name}: {assessment.decision} · {scenario.score:+.2f} extra pts "
                f"({weeks}){expiry}"
            )
        print("Recommendation", file=output)
        if not rows:
            print("No chip is confirmed available to play.", file=output)
        elif play is None:
            print("No chip recommended.", file=output)
        for row in rows:
            print(row, file=output)
        if play is not None and play.scenario is not None:
            _write_play_details(
                output,
                play.availability.chip,
                play.scenario,
                names,
                squad_ids,
                captain_id,
            )
        if any(a.scenario is not None for a in ordered):
            print("Comparisons", file=output)
    elif any(a.scenario is not None for a in assessments):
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
    for assessment in ordered:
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
        detail = f"{name} vs {scenario.comparison}: {weekly}."
        if explanation is None:
            detail += (
                f" Points charges avoided: {scenario.points_savings}. {scenario.inputs}"
            )
        elif scenario.points_savings:
            detail += f" Avoids {scenario.points_savings} pts in transfer charges."
        print(detail, file=output)
        if scenario.squad and (explanation is None or assessment.decision != "Play"):
            squad = ", ".join(" ".join(names[pid].split()) for pid in scenario.squad)
            print(f"{name} scenario squad: {squad}.", file=output)
        if (
            (explanation is None or assessment.decision != "Play")
            and availability.chip == "freehit"
            and scenario.weeks == (19,)
        ):
            print(FREE_HIT_WARNING, file=output)
    if explanation is not None:
        ai_notes = explanation.notes(shown_facts=shown_facts)
        if ai_notes:
            print("AI Commentary", *ai_notes, sep="\n", file=output)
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
            (
                entry.note
                if explanation is not None
                else f"{entry.note} {assessment.rationale}".strip()
            ),
            sep="\t",
            file=output,
        )
    print(file=output)


def extract_chips(content: str) -> Tuple[Optional[dict], str]:
    """Read the optional chip block; older reports have no chip section."""
    section, rest = extract_section(content, TITLE, {CAPTION: HEADERS})
    if section is not None:
        section["note_headings"] = NOTE_HEADINGS
    return section, rest
