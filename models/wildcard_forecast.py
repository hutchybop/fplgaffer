"""Fixture coverage and fixed-squad Wildcard projections."""

from collections import Counter
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from config.constants import FINAL_GAMEWEEK, POS_MAP
from models.lineup import PlayerProjection, _appearance, _number


class ForecastUnavailable(ValueError):
    """A full-horizon forecast cannot be supported by the public data."""


@dataclass(frozen=True)
class Schedule:
    weeks: Tuple[int, ...]
    matches: Dict[int, Counter]
    played: Counter


def complete_fixture_inventory(teams: set, fixtures: list) -> bool:
    """Check that the feed includes every ordered home-away pairing."""
    expected = {(home, away) for home in teams for away in teams if home != away}
    actual = [(f.get("team_h"), f.get("team_a")) for f in fixtures]
    return (
        len(teams) == 20
        and len(actual) == len(expected)
        and all(type(club) is int for match in actual for club in match)
        and set(actual) == expected
    )


def season_schedule(target: int, bootstrap: dict, fixtures: list) -> Schedule:
    """Verify the season fixture inventory before assigning zero for a blank."""
    weeks = tuple(range(target, FINAL_GAMEWEEK + 1))
    if not set(weeks) <= {event["id"] for event in bootstrap["events"]}:
        raise ForecastUnavailable("The remaining gameweeks are missing from FPL.")

    teams = {team["id"] for team in bootstrap["teams"]}
    if not complete_fixture_inventory(teams, fixtures):
        raise ForecastUnavailable(
            "The season fixture list is incomplete; blanks cannot be verified."
        )
    if any(
        type(f.get("event")) is not int or not 1 <= f["event"] <= FINAL_GAMEWEEK
        for f in fixtures
    ):
        raise ForecastUnavailable(
            "At least one fixture has no confirmed gameweek; blanks cannot be verified."
        )

    matches = {week: Counter() for week in weeks}
    played = Counter()
    for fixture in fixtures:
        week = fixture["event"]
        clubs = (fixture["team_h"], fixture["team_a"])
        if week in matches:
            matches[week].update(clubs)
        elif fixture.get("finished"):
            played.update(clubs)
    if len(weeks) > 1 and not played:
        raise ForecastUnavailable(
            "No completed season matches for later-round estimates."
        )
    return Schedule(weeks, matches, played)


def expected_minutes(player: dict, played: int) -> Optional[float]:
    """Estimate minutes per scheduled match from season usage."""
    minutes = _number(player.get("minutes"))
    if minutes is None or minutes < 0 or played <= 0:
        return None
    return min(90, minutes / played)


def _per_match_points(player: dict, played: int) -> Optional[float]:
    minutes = _number(player.get("minutes"))
    points = _number(player.get("total_points"))
    usage = expected_minutes(player, played)
    if points is None or usage is None:
        return None
    if minutes == 0:
        return 0.0 if points == 0 else None
    return points / minutes * usage


def project_horizon(players: dict, schedule: Schedule) -> Tuple[dict, ...]:
    """Project weekly points; omit unknown values rather than scoring them zero."""
    projections = tuple({} for _ in schedule.weeks)
    for pid, player in players.items():
        club = player["team"]
        position = POS_MAP[player["element_type"]]
        per_match = _per_match_points(player, schedule.played[club])
        departed = player.get("removed") or (
            player.get("status") in {"u", "n"} and player.get("can_select") is False
        )
        for index, (week, scores) in enumerate(zip(schedule.weeks, projections)):
            count = schedule.matches[week][club]
            chance, _ = _appearance(player, True, count) if index == 0 else (1.0, "")
            ep_next = _number(player.get("ep_next")) if index == 0 else None
            if count == 0 or departed:
                points, chance = 0.0, 0.0
            elif ep_next is not None:
                # FPL supplies a round total: don't multiply it by fixtures or chance.
                points = ep_next
            elif chance == 0:
                points = 0.0
            elif per_match is not None:
                points = per_match * count * chance
            else:
                continue
            scores[pid] = PlayerProjection(
                pid,
                player.get("web_name", ""),
                position,
                round(points, 4),
                chance,
                "",
                "",
            )
    return projections
