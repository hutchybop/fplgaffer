import logging
import statistics
import time
from math import isfinite
from typing import Collection, Optional

import requests
from openai import OpenAI

from config import constants
from models.squad_snapshot import InvalidSquad, SquadSnapshot

logger = logging.getLogger(__name__)
AI_TIMEOUT = 8.0


class FPLDataError(Exception):
    """Public FPL data was unavailable or invalid."""


def ai_client():
    """Create the optional AI client with a request time limit and no retries."""
    if not constants.ZEN_API_KEY:
        return False, None
    return True, OpenAI(
        base_url=constants.AI_BASE_URL,
        api_key=constants.ZEN_API_KEY,
        timeout=AI_TIMEOUT,
        max_retries=0,
    )


def _read_public_data(url: str, resource: str, timeout: int) -> object:
    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as error:
        logger.warning("FPL %s request failed (%s)", resource, type(error).__name__)
        raise FPLDataError(f"Could not retrieve FPL's {resource}.") from None


def fetch_fixture_data() -> list:
    fixtures = _read_public_data(constants.FIXTURE_URL, "fixtures", timeout=10)
    if not isinstance(fixtures, list) or not all(
        isinstance(fixture, dict)
        and all(
            type(fixture.get(side)) is int and fixture[side] > 0
            for side in ("team_h", "team_a")
        )
        and fixture["team_h"] != fixture["team_a"]
        and (
            fixture.get("event") is None
            or (
                type(fixture["event"]) is int
                and 1 <= fixture["event"] <= constants.FINAL_GAMEWEEK
            )
        )
        for fixture in fixtures
    ):
        logger.warning("FPL returned an invalid fixture list")
        raise FPLDataError("FPL returned an invalid fixture list.")
    return fixtures


def fetch_bootstrap_data(*, timeout: int = 10) -> dict:
    data = _read_public_data(
        constants.BOOTSTRAP_URL, "player and gameweek data", timeout
    )
    if isinstance(data, dict) and all(
        _valid_records(data.get(key)) for key in ("events", "teams", "elements")
    ):
        return data
    logger.warning("FPL returned invalid player or gameweek data")
    raise FPLDataError("FPL returned invalid player or gameweek data.")


def _valid_records(rows: object) -> bool:
    return (
        isinstance(rows, list)
        and all(
            isinstance(row, dict) and type(row.get("id")) is int and row["id"] > 0
            for row in rows
        )
        and len({row["id"] for row in rows}) == len(rows)
    )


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
        team_data[team_id] = {
            "name": team.get("short_name", ""),
            "strength": team.get("strength", 0),
        }
    # Calculate fixture difficulties for each team
    for team_id in team_data.keys():
        team_fixtures = []
        for fixture in fixture_data:
            if (
                (fixture["team_h"] == team_id or fixture["team_a"] == team_id)
                and fixture.get("finished") is False
                and all(
                    type(fixture.get(key)) is int
                    for key in ("team_h_difficulty", "team_a_difficulty")
                )
            ):
                team_fixtures.append(fixture)
        # Sort by kickoff time and take next N fixtures
        team_fixtures.sort(
            key=lambda f: (not f.get("kickoff_time"), str(f.get("kickoff_time") or ""))
        )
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
        chance = float(v)
        return chance if isfinite(chance) and 0 <= chance <= 100 else 100.0
    except (TypeError, ValueError):
        return 100.0  # fallback


def format_all_players(
    bootstrap_data: dict,
    fixture_data: Optional[list] = None,
    *,
    owned_ids: Collection[int] = (),
) -> list:
    """
    Format all player data with team statistics.
    Args:
        bootstrap_data: json of all the FPL bootstrap data (fetch_bootstrap_data)
        fixture_data: already fetched public fixtures, if supplied
        owned_ids: squad players to retain even if their market price is unknown
    Returns:
        player: List of player dict with team stats
    """
    if fixture_data is None:
        fixture_data = fetch_fixture_data()
    team_data = team_stats(bootstrap_data, fixture_data)
    players = []
    for el in bootstrap_data["elements"]:
        market_price = el.get("now_cost")
        if type(market_price) is not int or market_price <= 0:
            if el["id"] not in owned_ids:
                continue
            market_price = None
        team_id = el.get("team")
        team_info = team_data.get(
            team_id if type(team_id) is int else None,
            {"name": "", "strength": 0, "fix_diff": 2.5},
        )
        player = {
            "web_name": el.get("web_name", ""),
            "element_type": el.get("element_type", ""),
            "id": el.get("id", ""),
            "now_cost": market_price,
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


def gameweeks(bootstrap_data: dict) -> tuple[tuple[int, ...], dict]:
    """Find up to two closed rounds to check for picks, and the upcoming target."""
    events = bootstrap_data["events"]
    now = time.time()
    closed = []
    upcoming = []
    for event in events:
        deadline = event.get("deadline_time_epoch")
        known_deadline = type(deadline) is int and deadline > 0
        if event.get("finished") or (known_deadline and deadline <= now):
            closed.append(event["id"])
            continue
        if event.get("is_current"):
            if not known_deadline:
                closed.append(event["id"])
            continue
        if event.get("is_next") or known_deadline:
            upcoming.append(event)

    picks_weeks = tuple(sorted(closed, reverse=True)[:2])
    candidates = [
        event for event in upcoming if not picks_weeks or event["id"] > picks_weeks[0]
    ]
    flagged = [event for event in candidates if event.get("is_next")]
    if flagged:
        return picks_weeks, flagged[0] if len(flagged) == 1 else {}
    return picks_weeks, min(candidates, key=lambda event: event["id"], default={})


class PublicSquadError(Exception):
    """A safe error for public squad lookup."""


class PublicPicksNotFound(PublicSquadError):
    """FPL has no public picks at the requested entry and round."""


def fetch_public_snapshot(entry_id: int, gameweek: int) -> SquadSnapshot:
    """Read the entry's public deadline picks for the given gameweek."""
    base_url = "https://fantasy.premierleague.com/api/entry"
    squad_url = f"{base_url}/{entry_id}/event/{gameweek}/picks/"
    unavailable = (
        "Could not read public deadline picks. Check the Team ID and "
        "that the gameweek deadline has passed."
    )
    try:
        response = requests.get(squad_url, timeout=15)
        if response.status_code == 404:
            raise PublicPicksNotFound(unavailable)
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
        raise PublicSquadError(unavailable) from None
