from typing import Optional, TextIO

from tabulate import tabulate


def print_players(players: list, *, file: Optional[TextIO] = None) -> None:
    """
    Print players in a formatted table.
    Args:
        players: list of player dicts
    Returns:
        print of table containing player attributes
    """
    # Prepare table data
    table_data = []
    for player in players:
        # Calculate value for money (points per million)
        cost = player.get("now_cost(m)", 0)
        total_points = player.get("total_points", 0)
        ppm = round((total_points / cost), 2) if cost > 0 else 0.0
        # Add data for player
        table_data.append(
            [
                player.get("web_name", ""),
                player.get("team_name", ""),
                player.get("rating", ""),
                player.get("pos", ""),
                f'£{player.get("now_cost(m)", "")}m',
                player.get("form", ""),
                player.get("ep_next", ""),
                player.get("total_points", ""),
                player.get("minutes", ""),
                ppm,
                f'{player.get("selected_by_percent", "")}%',
                (
                    f"{player.get('chance_of_playing_next_round', '')}%"
                    if player.get("chance_of_playing_next_round") is not None
                    else "High"
                ),
                player.get("news", ""),
            ]
        )
    headers = [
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
    ]
    print(tabulate(table_data, headers=headers, tablefmt="grid"), file=file)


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


def print_ai_response(API_KEY, resp):
    """
    Print AI response with appropriate formatting.
    Args:
        API_KEY: boolean indicating if API key is available
        resp: AI response string
    Returns:
        None: prints formatted response to console
    """
    if API_KEY:
        print("\n" + "=" * 60)
        print("AI Response")
        print("=" * 60)
        print(resp)
        print("\n")
    else:
        print("\n" + "=" * 60)
        print("AI Response")
        print("=" * 60)
        print("AI features disabled - No API key found in .env")
        print("Read readme.md for help")
        print("\n")
