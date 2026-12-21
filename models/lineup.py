"""Deterministic lineup selection using the Premier League's FPL formation rules."""

from collections import Counter
from dataclasses import dataclass
from itertools import permutations, product
from math import isfinite
from typing import Dict, Iterable, Optional, Tuple

from config.constants import POS_MAP

SQUAD_COUNTS = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
MIN_STARTERS = {"DEF": 3, "MID": 2, "FWD": 1}


class LineupUnavailable(ValueError):
    """The available squad or schedule cannot produce a valid recommendation."""


@dataclass(frozen=True)
class PlayerProjection:
    player_id: int
    name: str
    position: str
    points: float
    appearance_chance: float
    projection_source: str
    availability_note: str


@dataclass(frozen=True)
class LineupRecommendation:
    """The baseline XI and scores, before transfers, captain bonus or autosubs."""

    gameweek: int
    starters: Tuple[PlayerProjection, ...]
    reserve_goalkeeper: PlayerProjection
    outfield_bench: Tuple[PlayerProjection, ...]
    captain_id: int
    vice_captain_id: int

    @property
    def starter_ids(self) -> Tuple[int, ...]:
        """Return the only eligible outgoing IDs for weekly transfer planning."""
        return tuple(player.player_id for player in self.starters)

    @property
    def projected_points(self) -> float:
        """Sum the XI's availability-adjusted points before bonuses or autosubs."""
        return xi_points(self.starters)


def _number(value: object) -> Optional[float]:
    try:
        number = float(str(value))
    except ValueError:
        return None
    return number if isfinite(number) else None


def _appearance(
    player: dict, is_next: bool, fixture_count: Optional[int]
) -> Tuple[float, str]:
    if fixture_count == 0:
        return 0.0, "Blank gameweek"
    status = player.get("status")
    if status in ("u", "n"):
        return 0.0, "Unavailable"
    chance = _number(player.get("chance_of_playing_next_round")) if is_next else None
    if chance is not None and 0 <= chance <= 100:
        return chance / 100, "FPL next-round chance"
    if status == "a":
        return 1.0, "Assumed fit from FPL status"
    if status in ("i", "s"):
        return 0.0, "Injured or suspended; no target-round chance"
    return 0.5, "Uncertain; no target-round chance"


def _project(
    player: dict, position: str, is_next: bool, fixture_count: Optional[int]
) -> PlayerProjection:
    chance, availability_note = _appearance(player, is_next, fixture_count)
    points = 0.0
    source = "No projection"
    for field in ("ep_next", "form", "points_per_game"):
        if field == "ep_next" and not is_next:
            continue
        value = _number(player.get(field))
        if value is not None:
            points = value if field == "ep_next" else value * (fixture_count or 1)
            source = field
            break
    return PlayerProjection(
        player["id"],
        player.get("web_name") or f"Player {player['id']}",
        position,
        round(points * chance, 4),
        chance,
        source,
        availability_note,
    )


def _player_order(player: PlayerProjection) -> tuple:
    return -player.points, -player.appearance_chance, player.player_id


def _starting_outfield(
    groups: Dict[str, list],
) -> Tuple[PlayerProjection, ...]:
    formations = product(
        *(
            range(minimum, SQUAD_COUNTS[pos] + 1)
            for pos, minimum in MIN_STARTERS.items()
        )
    )
    lineups = (
        tuple(
            player
            for pos, count in zip(MIN_STARTERS, formation)
            for player in groups[pos][:count]
        )
        for formation in formations
        if sum(formation) == 10
    )
    return min(
        lineups,
        key=lambda xi: (
            -round(sum(player.points for player in xi), 4),
            -round(sum(player.appearance_chance for player in xi), 4),
            sorted(player.player_id for player in xi),
        ),
    )


def _legal_swap(outgoing: str, incoming: str, counts: Counter) -> bool:
    return outgoing == incoming or (
        counts[outgoing] > MIN_STARTERS[outgoing]
        and counts[incoming] < SQUAD_COUNTS[incoming]
    )


def _bench_order(
    outfield: Tuple[PlayerProjection, ...], substitutes: list
) -> Tuple[PlayerProjection, ...]:
    """Compare priorities for each possible single outfield absence."""
    counts = Counter(player.position for player in outfield)

    def order_score(order: tuple) -> tuple:
        risk_weighted = 0.0
        all_absences = 0.0
        for starter in outfield:
            expected_cover = 0.0
            need_cover = 1.0
            for sub in order:
                if _legal_swap(starter.position, sub.position, counts):
                    expected_cover += need_cover * sub.points
                    need_cover *= 1 - sub.appearance_chance
            risk_weighted += (1 - starter.appearance_chance) * expected_cover
            all_absences += expected_cover
        return round(risk_weighted, 8), round(all_absences, 8)

    return max(permutations(sorted(substitutes, key=_player_order)), key=order_score)


def project_players(
    elements: Iterable[dict],
    target_event: dict,
    fixtures: Iterable[dict],
    *,
    confirm_blanks: bool = True,
) -> Dict[int, PlayerProjection]:
    """Project public player records once for the target gameweek."""
    fixture_counts = Counter(
        fixture[side]
        for fixture in fixtures
        if fixture.get("event") == target_event["id"]
        for side in ("team_h", "team_a")
    )
    projections = {}
    for player in elements:
        element_type = player.get("element_type")
        if type(element_type) is not int or element_type not in POS_MAP:
            continue
        position = POS_MAP[element_type]
        fixtures_for_player = None
        if fixture_counts and type(player.get("team")) is int:
            count = fixture_counts[player["team"]]
            fixtures_for_player = count if count or confirm_blanks else None
        projections[player["id"]] = _project(
            player, position, bool(target_event.get("is_next")), fixtures_for_player
        )
    return projections


def select_starting_xi(
    squad: Iterable[PlayerProjection],
) -> Tuple[PlayerProjection, ...]:
    """Select the optimal XI for an already validated 15-player squad."""
    groups = {pos: [] for pos in SQUAD_COUNTS}
    for player in squad:
        groups[player.position].append(player)
    for players in groups.values():
        players.sort(key=_player_order)
    return (groups["GKP"][0], *_starting_outfield(groups))


def xi_points(starters: Iterable[PlayerProjection]) -> float:
    """Sum availability-adjusted XI points before captaincy or autosubs."""
    return round(sum(player.points for player in starters), 4)


def recommend_lineup(
    player_ids: Iterable[int],
    elements: Iterable[dict],
    target_event: dict,
    fixtures: Iterable[dict] = (),
    *,
    confirm_blanks: bool = True,
) -> LineupRecommendation:
    """Pick a legal XI from raw FPL elements. See docs/LINEUP.md for the policy.

    Args:
        player_ids: IDs of the 15 owned players, regardless of saved lineup.
        elements: Public bootstrap-static player records, before rating or cleaning.
        target_event: The selected upcoming event from the same bootstrap response.
        fixtures: Public season fixtures; an absent target schedule means unknown.
        confirm_blanks: Whether absence from a populated round confirms a blank.

    Returns:
        The baseline lineup, captaincy and ordered bench for the target gameweek.
    """
    gameweek = target_event.get("id")
    if (
        type(gameweek) is not int
        or gameweek < 1
        or target_event.get("is_current")
        or target_event.get("finished")
    ):
        raise LineupUnavailable("No upcoming target gameweek is available.")

    ids = tuple(player_ids)
    if (
        len(ids) != 15
        or any(type(player_id) is not int or player_id <= 0 for player_id in ids)
        or len(set(ids)) != 15
    ):
        raise LineupUnavailable("The squad must contain 15 distinct players.")
    owned = set(ids)
    squad = [player for player in elements if player.get("id") in owned]
    if len(squad) != 15 or {player["id"] for player in squad} != owned:
        raise LineupUnavailable("The squad could not be matched to the player data.")

    projections = project_players(
        squad, target_event, fixtures, confirm_blanks=confirm_blanks
    )
    if len(projections) != 15:
        raise LineupUnavailable("A squad player is missing a valid FPL position.")
    if Counter(p.position for p in projections.values()) != SQUAD_COUNTS:
        raise LineupUnavailable(
            "The squad must have 2 goalkeepers, 5 defenders, "
            "5 midfielders and 3 forwards."
        )

    starters = select_starting_xi(projections.values())
    substitutes = [player for player in projections.values() if player not in starters]
    reserve = next(player for player in substitutes if player.position == "GKP")
    captain, vice = sorted(starters, key=_player_order)[:2]
    bench = _bench_order(
        starters[1:], [player for player in substitutes if player != reserve]
    )
    return LineupRecommendation(
        gameweek, starters, reserve, bench, captain.player_id, vice.player_id
    )
