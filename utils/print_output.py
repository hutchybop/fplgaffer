from typing import Optional, TextIO

from tabulate import tabulate

PLAYER_HEADERS = (
    "Name",
    "Team",
    "Rating",
    "Pos",
    "Cost",
    "Form",
    "Exp Pts",
    "Pts",
    "Mins",
    "Pts/£m",
    "Owned",
    "Chance of PLaying",
    "News",
)


def player_row(player: dict, *, chance_of_playing: Optional[str] = None) -> list:
    """Format the shared player columns, with an optional lineup availability label."""
    cost = player.get("now_cost(m)")
    total_points = player.get("total_points")
    ppm = (
        round(total_points / cost, 2)
        if cost is not None and cost > 0 and type(total_points) is int
        else ""
    )
    owned = player.get("selected_by_percent")
    chance = player.get("chance_of_playing_next_round")
    if chance_of_playing is None:
        chance_of_playing = f"{chance}%" if chance is not None else "High"
    return [
        player.get("web_name", ""),
        player.get("team_name", ""),
        player.get("rating", ""),
        player.get("pos", ""),
        f"£{cost}m" if cost is not None else "",
        player.get("form", ""),
        player.get("ep_next", ""),
        player.get("total_points", ""),
        player.get("minutes", ""),
        ppm,
        f"{owned}%" if owned not in (None, "") else "",
        chance_of_playing,
        player.get("news", ""),
    ]


def print_players(players: list, *, file: Optional[TextIO] = None) -> None:
    """
    Print players in a formatted table.
    Args:
        players: list of player dicts
    Returns:
        print of table containing player attributes
    """
    table_data = [player_row(player) for player in players]
    print(tabulate(table_data, headers=PLAYER_HEADERS, tablefmt="grid"), file=file)


def print_replacement_impact(
    player: dict,
    candidates: list,
    *,
    selling_price: Optional[int] = None,
    file: Optional[TextIO] = None,
) -> None:
    """
    Print financial impact of replacements.
    Args:
        player: dict of player
        candidates: list of replacement player dicts
        selling_price: live sale proceeds in tenths of £m, if available
    Returns: print of replacement players cost impact
    """
    player_cost = (
        selling_price
        if selling_price is not None
        else round(player["now_cost(m)"] * 10)
    )
    for i, candidate in enumerate(candidates, 1):
        cost_diff = round(candidate["now_cost(m)"] * 10) - player_cost
        if cost_diff > 0:
            cost_str = f"£{cost_diff / 10:.1f}m more"
        elif cost_diff < 0:
            cost_str = f"£{abs(cost_diff) / 10:.1f}m less"
        else:
            cost_str = "Same price"
        print(
            f"{i}. {candidate['web_name']} - {cost_str} "
            f"(Rating: {candidate['rating']:.1f})",
            file=file,
        )
