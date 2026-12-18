"""Write and read the lineup section of a weekly text report."""

from io import StringIO
from typing import Optional, Tuple

from models.lineup import LineupRecommendation, PlayerProjection

TITLE = "Lineup recommendation"
HEADERS = ("Role", "Name", "Position", "Projected pts", "Projection", "Availability")


def _write_player(output: StringIO, role: str, player: PlayerProjection) -> None:
    print(
        role,
        " ".join(player.name.split()),
        player.position,
        f"{player.points:.2f}",
        player.projection_source,
        f"{player.appearance_chance:.0%} ({player.availability_note})",
        sep="\t",
        file=output,
    )


def write_lineup(
    output: StringIO,
    recommendation: Optional[LineupRecommendation],
    unavailable_reason: str,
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
    print(
        "Projected points account for availability. Form and points per game are "
        "fallbacks; no projection means zero for ranking. "
        "Outfield autosubs enter in bench order only when the formation stays legal.",
        file=output,
    )
    print("Starting XI", file=output)
    roles = {
        recommendation.captain_id: "Captain",
        recommendation.vice_captain_id: "Vice-captain",
    }
    for player in recommendation.starters:
        _write_player(output, roles.get(player.player_id, "Starter"), player)
    print("Bench", file=output)
    _write_player(output, "Reserve goalkeeper", recommendation.reserve_goalkeeper)
    for priority, player in enumerate(recommendation.outfield_bench, start=1):
        _write_player(output, f"Outfield sub {priority}", player)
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
            tables.append({"caption": line, "headers": HEADERS, "rows": []})
        elif tables:
            tables[-1]["rows"].append(line.split("\t"))
        else:
            notes.append(line)
    return {"title": TITLE, "notes": notes, "tables": tables}, rest
