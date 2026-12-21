"""Write and reopen Live Wildcard comparisons in report history."""

from io import StringIO

from config.constants import POS_MAP
from models import live_wildcard
from utils.report_sections import extract_section

SUMMARY = "Fixed-squad comparison"
SEASON_PICK = "Rest-of-season pick"
RATINGS_PICK = "Ratings-based pick"
COMPARISON = "Projected XI points before captaincy and autosubs"
MOVES = "Squad and proposed moves"
CAPTIONS = {
    COMPARISON: ("Option", "XI points", "vs Hold", "Estimated bank"),
    MOVES: ("Move", "Player", "Position", "Club", "Selling / buying price"),
}


def money(units: int) -> str:
    return f"£{units / 10:.1f}m"


def write_comparison(
    output: StringIO,
    sales: dict,
    bootstrap: dict,
    comparison: live_wildcard.Comparison,
) -> None:
    """Include the inputs needed to reconcile the report with FPL."""
    players = {p["id"]: p for p in bootstrap["elements"]}
    clubs = {team["id"]: team["short_name"] for team in bootstrap["teams"]}

    def player_cells(pid: int) -> tuple:
        player = players[pid]
        name = " ".join((player.get("web_name") or f"Player {pid}").split())
        return name, POS_MAP[player["element_type"]], clubs[player["team"]]

    def write_pick(title: str, option: live_wildcard.SquadOption) -> None:
        kept = sorted(sales.keys() & set(option.ids))
        out = sorted(sales.keys() - set(option.ids))
        incoming = sorted(set(option.ids) - sales.keys())
        print(title, file=output)
        if not out:
            print("No changes to the current squad.", file=output)
        print(MOVES, file=output)
        for label, ids in (("Keep", kept), ("Out", out), ("In", incoming)):
            for pid in ids:
                price = "—"
                if label != "Keep":
                    price = money(
                        sales[pid] if label == "Out" else players[pid]["now_cost"]
                    )
                print(label, *player_cells(pid), price, sep="\t", file=output)
        print(file=output)

    hold, ratings, season = comparison.hold, comparison.ratings, comparison.season
    print(SUMMARY, COMPARISON, sep="\n", file=output)
    for label, option in (
        ("Hold", hold),
        (SEASON_PICK, season),
        (RATINGS_PICK, ratings),
    ):
        points = option.points if option else None
        delta = (
            points - hold.points
            if points is not None and hold.points is not None
            else None
        )
        print(
            label,
            f"{points:.2f}" if points is not None else "—",
            f"{delta:+.2f}" if delta is not None else "—",
            money(option.bank) if option else "—",
            sep="\t",
            file=output,
        )
    print(file=output)

    if season:
        write_pick(SEASON_PICK, season)
    if ratings:
        write_pick(RATINGS_PICK, ratings)


def extract_comparison(content: str) -> tuple:
    """Recover the live cards ahead of the four standard Wildcard tables."""
    sections = []
    legacy_ai = ""
    for title in (SUMMARY, SEASON_PICK, RATINGS_PICK):
        section, content = extract_section(content, title, CAPTIONS)
        if not section:
            continue
        if title == SUMMARY:
            section["notes"].clear()
        elif title == RATINGS_PICK:
            notes = section["notes"]
            if notes and notes[0].startswith("AI Model: "):
                legacy_ai = notes.pop(0).replace(". AI Notes: ", "\nAI Notes:\n", 1)
        sections.append(section)

    # Older saved reports stored a selling-price card and inlined AI notes.
    if sections and content.startswith("Verified selling prices\n"):
        _, _, content = content.partition("\n\n")
    if legacy_ai:
        content = f"{content.rstrip()}\n\nAI Response\n{legacy_ai}\n"
    return sections, content
