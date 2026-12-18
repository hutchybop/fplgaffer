import statistics
import sys
import time
from typing import Optional

import requests
from openai import OpenAI

from config import constants
from models.squad_snapshot import InvalidSquad, SquadSnapshot


def validate_team_id():
    """
    Validate that FPL team ID is configured in environment variables.
    Args:
        None
    Returns:
        None: exits program if team ID not found
    """
    # Validate TEAM_ID is in .env
    if not constants.TEAM_ID:
        print("No FPL team ID found in .env file")
        print("Please add: FPL_TEAM_ID=<your_team_id> to your .env file")
        print("Refer to README.md for setup instructions")
        sys.exit(1)


def ai_client():
    """
    Initialize and configure AI API client based on available key.
    Args:
        None
    Returns:
        tuple: (API_KEY, client) - API availability flag and client instance
    """
    # Create client
    API_KEY = True
    print("\n")
    print("=" * 60)
    print("AI API KEY STATUS")
    print("=" * 60)
    if constants.ZEN_API_KEY:
        client = OpenAI(base_url=constants.AI_BASE_URL, api_key=constants.ZEN_API_KEY)
        print("ZEN API key available")
    else:
        client = None
        API_KEY = False
        print("No AI API key available, AI function disabled")
    print("=" * 60)
    return API_KEY, client


def fetch_fixture_data():
    """
    "Fetch fixture data from FPL API.
    Returns:
        response: json of all FPL fixture data
    """
    response = requests.get(constants.FIXTURE_URL)
    response.raise_for_status()  # Stops code if error in response
    return response.json()


def fetch_bootstrap_data():
    """
    Fetch bootstrap data from FPL API.
    Returns:
        response: json of all FPL bootstrap data
    """
    response = requests.get(constants.BOOTSTRAP_URL)
    response.raise_for_status()  # Stops code if error in response
    return response.json()


def team_stats(bootstrap_data, fixture_data, num_fix=3):
    """
    Pre-calculate fixture difficulties for all teams to avoid repeated calculations.
    Args:
        bootstrap_data: json of all the FPL bootstrap data (fetch_bootstrap_data)
        fixture_data: json of all the FPL fixture data (fetch_fixture_data)
        num_fix: num of fixtures to assess (default = 3)
    Returns:
        dict: {team_id: {"name": str, "strength": int, "fix_diff": float}}
    """
    team_data = {}
    # Initialize with team names and strengths
    for team in bootstrap_data["teams"]:
        team_id = team["id"]
        team_data[team_id] = {"name": team["short_name"], "strength": team["strength"]}
    # Calculate fixture difficulties for each team
    for team_id in team_data.keys():
        team_fixtures = []
        for fixture in fixture_data:
            if (
                fixture["team_h"] == team_id or fixture["team_a"] == team_id
            ) and not fixture["finished"]:
                team_fixtures.append(fixture)
        # Sort by kickoff time and take next N fixtures
        team_fixtures.sort(key=lambda x: x["kickoff_time"] or "")
        next_fixtures = team_fixtures[:num_fix]
        # Calculate average difficulty
        difficulties = []
        for fixture in next_fixtures:
            if fixture["team_h"] == team_id:
                difficulties.append(fixture["team_h_difficulty"])
            else:
                difficulties.append(fixture["team_a_difficulty"])
        team_data[team_id]["fix_diff"] = (
            statistics.mean(difficulties) if difficulties else 2.5
        )
    return team_data


def safe_chance(v):
    """
    Convert chance of playing value to safe float.
    Args:
        v: value representing chance of playing (can be None, string, or number)
    Returns:
        float: safe float value (100.0 default for missing/invalid values)
    """
    if v in [None, "None", ""]:
        return float(100)  # assume 100% if missing
    try:
        return float(v)
    except Exception:
        return 100.0  # fallback


def format_all_players(
    bootstrap_data: dict, fixture_data: Optional[list] = None
) -> list:
    """
    Format all player data with team statistics.
    Args:
        bootstrap_data: json of all the FPL bootstrap data (fetch_bootstrap_data)
        fixture_data: already fetched public fixtures, if supplied
    Returns:
        player: List of player dict with team stats
    """
    if fixture_data is None:
        fixture_data = fetch_fixture_data()
    team_data = team_stats(bootstrap_data, fixture_data)
    players = []
    for el in bootstrap_data["elements"]:
        team_id = el.get("team")
        team_info = team_data.get(team_id, {"name": "", "strength": 0, "fix_diff": 2.5})
        player = {
            "web_name": el.get("web_name", ""),
            "element_type": el.get("element_type", ""),
            "id": el.get("id", ""),
            "now_cost": el.get("now_cost", ""),
            "team_name": team_info["name"],
            "team_strength": team_info["strength"],
            "team_fix_dif": team_info["fix_diff"],
            "status": el.get("status", ""),
            "chance_of_playing_next_round": safe_chance(
                el.get("chance_of_playing_next_round")
            ),
            "news": el.get("news", ""),
            "minutes": el.get("minutes", ""),
            "goals_scored": el.get("goals_scored", ""),
            "assists": el.get("assists", ""),
            "bonus": el.get("bonus", ""),
            "bps": el.get("bps", ""),
            "total_points": el.get("total_points", ""),
            "points_per_game": el.get("points_per_game", ""),
            "form": el.get("form", ""),
            "ep_next": el.get("ep_next", ""),
            "value_form": el.get("value_form", ""),
            "value_season": el.get("value_season", ""),
            "expected_goals": el.get("expected_goals", ""),
            "expected_assists": el.get("expected_assists", ""),
            "expected_goal_involvements": el.get("expected_goal_involvements", ""),
            "ict_index": el.get("ict_index", ""),
            "influence": el.get("influence", ""),
            "creativity": el.get("creativity", ""),
            "threat": el.get("threat", ""),
            "clean_sheets": el.get("clean_sheets", ""),
            "saves": el.get("saves", ""),
            "penalties_saved": el.get("penalties_saved", ""),
            "goals_conceded": el.get("goals_conceded", ""),
            "expected_goals_conceded": el.get("expected_goals_conceded", ""),
            "expected_goal_involvements_per_90": el.get(
                "expected_goal_involvements_per_90", ""
            ),
            "clean_sheets_per_90": el.get("clean_sheets_per_90", ""),
            "selected_by_percent": el.get("selected_by_percent", ""),
        }
        players.append(player)
    return players


def get_current_gameweek(bootstrap_data):
    """
    Get current gameweek from bootstrap data.
    Args:
        bootstrap_data: json of all the FPL bootstrap data (fetch_bootstrap_data)
    Returns:
        game week: num of actual game week or 1 if not found
    """
    for event in bootstrap_data["events"]:
        if event.get("is_current"):
            return event["id"]
    return 1  # Default to GW1 if no current GW found


def get_next_gameweek_event(bootstrap_data):
    """
    Get next gameweek event object from bootstrap data.
    Args:
        bootstrap_data: json of all the FPL bootstrap data (fetch_bootstrap_data)
    Returns:
        dict: next gameweek event data
    """
    events = bootstrap_data.get("events", [])

    for event in events:
        if event.get("is_next"):
            return event

    current_gw = get_current_gameweek(bootstrap_data)
    for event in events:
        if event.get("id") == current_gw + 1:
            return event

    for event in events:
        if not event.get("finished"):
            return event

    return {"id": current_gw}


class PublicSquadError(Exception):
    """A safe error for public squad lookup."""


def fetch_public_snapshot(entry_id: int, gameweek: int) -> SquadSnapshot:
    """Read the entry's public deadline picks for the given gameweek."""
    base_url = "https://fantasy.premierleague.com/api/entry"
    squad_url = f"{base_url}/{entry_id}/event/{gameweek}/picks/"
    try:
        response = requests.get(squad_url, timeout=15)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise InvalidSquad
        return SquadSnapshot.from_fpl(data, "public", entry_id, time.time(), gameweek)
    except InvalidSquad:
        raise PublicSquadError(
            "Lineup unavailable: FPL returned incomplete or invalid public picks."
        ) from None
    except (requests.RequestException, ValueError):
        raise PublicSquadError(
            "Could not read public deadline picks. Check the Team ID and "
            "that the gameweek deadline has passed."
        ) from None
