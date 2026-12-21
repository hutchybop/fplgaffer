from typing import Collection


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
