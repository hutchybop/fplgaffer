import numpy as np

# Local imports
from config import constants


def sort_players(players):
    """
    Sort players into positions and by rating, while cleaning and formatting each
    player dict.
    Args:
        players: list of player dicts (format_all_players)
    Ruturns:
        dict: {GKP: [{player}], DEF: [{player}], MID: [{player}], FWD: [{player}],}
    """
    positions = {"GKP": [], "DEF": [], "MID": [], "FWD": []}
    for p in players:
        element_type = p.get("element_type")
        if type(element_type) is not int or element_type not in constants.POS_MAP:
            continue  # skip unknown element types
        pos_key = constants.POS_MAP[element_type]
        player = p.copy()  # avoid mutating the original dict
        # Defining the new key values
        now_cost = player.get("now_cost")
        team_fix_dif = round(player.get("team_fix_dif", 0), 2)
        status = constants.STATUS_MAP.get(str(player.get("status", "a")), "available")
        # Apply transformations
        player["pos"] = pos_key
        player["now_cost(m)"] = (
            round(now_cost / 10, 1) if now_cost is not None else None
        )
        player["team_fix_dif"] = team_fix_dif
        player["status"] = status
        # Remove unwanted keys
        player.pop("now_cost", None)
        player.pop("value_form", None)
        player.pop("value_season", None)
        positions[pos_key].append(player)

    # --- NORMALISE 'rating' PER POSITION ---
    for pos, group in positions.items():
        if not group:
            continue

        ratings = np.array([p["rating"] for p in group], dtype=float)
        r_min, r_max = ratings.min(), ratings.max()

        # Avoid division by zero when all ratings identical
        if r_max == r_min:
            for p in group:
                p["rating"] = 50.0
            continue

        # Min-max scale → 0–100
        scaled = (ratings - r_min) / (r_max - r_min)
        scaled = np.clip(scaled * 100, 0, 100)

        # Write back into SAME 'rating' key
        for p, new_rating in zip(group, scaled):
            p["rating"] = round(float(new_rating), 2)

    # --- SORT BY UPDATED RATING ---
    return {
        pos: sorted(players_list, key=lambda x: x["rating"], reverse=True)
        for pos, players_list in positions.items()
    }


def sort_current_team(sorted_players, picks_pids):
    """
    Sort current team players by rating.
    Args:
        sorted_players: dict of players per position (sort_players)
        picks_pids: list of current team player IDs
    Returns:
        list: current team player dicts sorted by rating (ascending)
    """
    # Add rated players from current team into a list and sort
    current_team = [
        p
        for players_list in sorted_players.values()
        for p in players_list
        if p["id"] in picks_pids
    ]
    sorted_current = sorted(current_team, key=lambda x: x["rating"])
    return sorted_current
