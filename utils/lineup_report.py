"""Write and read the lineup section of a weekly text report."""

from io import StringIO
from typing import Optional, Tuple

from models.lineup import LineupRecommendation, PlayerProjection
from utils.print_output import PLAYER_HEADERS, player_row

TITLE = "Lineup recommendation"
LEGACY_HEADERS = (
    "Role",
    "Name",
    "Position",
    "Projected pts",
    "Projection",
    "Availability",
)
PLAYER_HEADER_LINE = "\t".join(PLAYER_HEADERS)
EXPECTED_POINTS_COLUMN = PLAYER_HEADERS.index("Exp Pts")


def _write_player(
    output: StringIO,
    role: str,
    player: PlayerProjection,
    players_by_id: dict[int, dict],
) -> None:
    availability = f"{player.appearance_chance:.0%} ({player.availability_note})"
    expected_points = f"{player.points:.2f}"
    if player.projection_source != "ep_next":
        expected_points += f" ({player.projection_source})"
    row = player_row(
        {
            **players_by_id.get(player.player_id, {}),
            "web_name": f"{player.name} ({role})" if role else player.name,
            "pos": player.position,
            "ep_next": expected_points,
        },
        chance_of_playing=availability,
    )
    print(
        *("" if cell is None else " ".join(str(cell).split()) for cell in row),
        sep="\t",
        file=output,
    )


def write_lineup(
    output: StringIO,
    recommendation: Optional[LineupRecommendation],
    unavailable_reason: str,
    players_by_id: dict[int, dict],
) -> None:
    """Write a standalone section with a blank line before legacy report sections."""
    print(TITLE, file=output)
    if recommendation is None:
        print(f"Lineup unavailable: {unavailable_reason}\n", file=output)
        return

    print(
        f"GW {recommendation.gameweek} · XI projection: "
        f"{recommendation.projected_points:.2f} pts before captaincy or autosubs.",
        file=output,
    )
    print("Starting XI", PLAYER_HEADER_LINE, sep="\n", file=output)
    roles = {
        recommendation.captain_id: "Captain",
        recommendation.vice_captain_id: "Vice-captain",
    }
    for player in recommendation.starters:
        _write_player(output, roles.get(player.player_id, ""), player, players_by_id)
    print("Bench", PLAYER_HEADER_LINE, sep="\n", file=output)
    _write_player(
        output, "Reserve goalkeeper", recommendation.reserve_goalkeeper, players_by_id
    )
    for priority, player in enumerate(recommendation.outfield_bench, start=1):
        _write_player(output, f"Outfield sub {priority}", player, players_by_id)
    print(file=output)


def extract_lineup(content: str) -> Tuple[Optional[dict], str]:
    """Extract optional lineup information without changing older report parsing."""
    if not content.startswith(f"{TITLE}\n"):
        return None, content

    block, _, rest = content.partition("\n\n")
    notes = []
    tables = []
    for line in block.splitlines()[1:]:
        if line in {"Starting XI", "Bench"}:
            tables.append({"caption": line, "headers": LEGACY_HEADERS, "rows": []})
        elif tables and line == PLAYER_HEADER_LINE:
            tables[-1]["headers"] = PLAYER_HEADERS
        elif tables:
            table = tables[-1]
            row = line.split("\t")
            if table["headers"] == PLAYER_HEADERS and len(row) == len(PLAYER_HEADERS):
                row[EXPECTED_POINTS_COLUMN] = row[EXPECTED_POINTS_COLUMN].removesuffix(
                    " (ep_next)"
                )
            table["rows"].append(row)
        elif not line.startswith("Projected points account for availability."):
            notes.append(line)
    return {"title": TITLE, "notes": notes, "tables": tables}, rest
