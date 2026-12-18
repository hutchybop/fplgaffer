from typing import Collection


def find_replacements(player, bank, sorted_players, current_team, num_replacements=4):
    """
    Find replacement candidates for a player.
    Args:
        player: dict of player to replace
        bank: current team bank in millions
        sorted_players: dict of players per position (sort_players)
        current_team: list of current team player dicts
        num_replacements: num of number of replacements to give (default = 4)
    Returns:
        list: replacement player dicts up to num_replacements
    """
    budget = round((bank + player.get("now_cost(m)", 0)) * 10)
    return find_affordable_replacements(
        player,
        budget,
        sorted_players,
        {p["id"] for p in current_team},
        num_replacements,
    )


def find_affordable_replacements(
    player: dict,
    budget: int,
    sorted_players: dict,
    owned_ids: Collection[int],
    num_replacements: int = 4,
) -> list:
    """Filter single-player options against a budget in tenths of £m."""
    candidates = [
        p
        for p in sorted_players[player["pos"]]
        if (
            40 <= round(p["now_cost(m)"] * 10) <= budget
            and p["id"] not in owned_ids
            and p["status"] == "available"
            and p["chance_of_playing_next_round"] == 100
        )
    ]
    # Sort replacements best rated first
    sorted_candidates = sorted(candidates, key=lambda x: x["rating"], reverse=True)
    return sorted_candidates[:num_replacements]
