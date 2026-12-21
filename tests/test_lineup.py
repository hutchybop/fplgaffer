from collections import Counter

import pytest

from models.lineup import LineupUnavailable, _legal_swap, recommend_lineup

TARGET = {"id": 9, "is_next": True}
IDS = tuple(range(1, 16))


@pytest.fixture
def elements() -> list:
    return [
        {
            "id": player_id,
            "web_name": f"Test player {player_id}",
            "element_type": position,
            "team": 1,
            "status": "a",
            "ep_next": "5.0",
        }
        for player_id, position in zip(IDS, [1] * 2 + [2] * 5 + [3] * 5 + [4] * 3)
    ]


@pytest.mark.parametrize(
    "formation",
    [
        (3, 4, 3),
        (3, 5, 2),
        (4, 3, 3),
        (4, 4, 2),
        (4, 5, 1),
        (5, 2, 3),
        (5, 3, 2),
        (5, 4, 1),
    ],
)
def test_legal_formations_available(elements: list, formation: tuple) -> None:
    defenders, midfielders, forwards = formation
    expected_ids = (
        1,
        *range(3, 3 + defenders),
        *range(8, 8 + midfielders),
        *range(13, 13 + forwards),
    )
    for player in elements:
        if player["id"] in expected_ids:
            player["ep_next"] = "9.0"
    result = recommend_lineup(IDS, elements, TARGET)
    assert result.starter_ids == expected_ids
    assert len(result.outfield_bench) == 3
    assert result.reserve_goalkeeper.player_id == 2
    assert all(sub.position != "GKP" for sub in result.outfield_bench)
    assert result.projected_points == 99.0
    assert (result.captain_id, result.vice_captain_id) == (1, 3)


def test_deterministic_ties_and_availability(elements: list) -> None:
    all_tied = recommend_lineup(IDS, elements, TARGET)
    assert all_tied == recommend_lineup(reversed(IDS), reversed(elements), TARGET)
    assert all_tied.starter_ids == (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13)

    elements[0].update(ep_next="30.0", status="s")
    elements[1].update(ep_next="5.0", chance_of_playing_next_round=100)
    elements[2].update(ep_next="9.0", chance_of_playing_next_round=25)
    elements[3].update(ep_next="20.0", status="d")
    result = recommend_lineup(IDS, elements, TARGET)
    assert result.reserve_goalkeeper.player_id == 1
    assert result.reserve_goalkeeper.points == 0
    assert 3 not in result.starter_ids
    assert result.captain_id == 4 and result.vice_captain_id == 2
    doubtful = next(player for player in result.starters if player.player_id == 4)
    assert doubtful.appearance_chance == 0.5 and doubtful.points == 10.0


def test_outfield_priority_skips_ineligible_subs(elements: list) -> None:
    for player in elements:
        player["ep_next"] = "10.0"
    elements[5].update(ep_next="6.0", chance_of_playing_next_round=50)
    elements[6].update(ep_next="4.0")
    elements[14].update(ep_next="5.0")
    result = recommend_lineup(IDS, elements, TARGET)
    assert [sub.player_id for sub in result.outfield_bench] == [6, 15, 7]
    counts = Counter(player.position for player in result.starters[1:])
    assert counts == {"DEF": 3, "MID": 5, "FWD": 2}
    # If sub 1 doesn't play, sub 2 can cover a midfielder but not a defender.
    assert _legal_swap("MID", "FWD", counts)
    assert not _legal_swap("DEF", "FWD", counts)
    assert _legal_swap("DEF", "DEF", counts)
    assert not _legal_swap("DEF", "MID", {"DEF": 4, "MID": 5, "FWD": 1})
    assert not _legal_swap("FWD", "DEF", {"DEF": 4, "MID": 5, "FWD": 1})


def test_gameweek_projection_fallbacks_and_fixtures(elements: list) -> None:
    elements[0].update(ep_next="7.5", form="4", points_per_game="3")
    elements[1].update(ep_next="0", form="8")
    elements[2].update(ep_next=None, form="nan", points_per_game="2.5")
    elements[3].update(ep_next="", status="d", form="6")
    elements[4].update(ep_next="bogus", status="")
    elements[5].update(team=4, ep_next="30")
    elements[6].update(chance_of_playing_next_round=0, ep_next="20", form="8")
    fixtures = [
        {"event": 9, "team_h": 1, "team_a": 2},
        {"event": 9, "team_h": 3, "team_a": 1},
        {"event": 8, "team_h": 1, "team_a": 4},
    ]
    result = recommend_lineup(IDS, elements, TARGET, fixtures)
    players = {
        p.player_id: p
        for p in (*result.starters, *result.outfield_bench, result.reserve_goalkeeper)
    }
    assert players[1].points == 7.5 and players[1].projection_source == "ep_next"
    assert players[2].points == 0 and players[2].projection_source == "ep_next"
    assert players[3].points == 5 and players[3].projection_source == "points_per_game"
    assert players[4].points == 6 and players[4].projection_source == "form"
    assert players[5].points == 0 and players[5].projection_source == "No projection"
    assert players[6].points == 0 and players[6].availability_note == "Blank gameweek"
    assert players[7].appearance_chance == 0

    fallback = recommend_lineup(IDS, elements, {"id": 10}, fixtures)
    assert fallback.gameweek == 10
    assert fallback.reserve_goalkeeper.player_id == 1
    assert fallback.reserve_goalkeeper.points == 4
    assert fallback.reserve_goalkeeper.projection_source == "form"
    assert 7 in fallback.starter_ids  # The zero chance was for a different GW.


def test_invalid_or_incomplete_squad_has_no_partial_lineup(elements: list) -> None:
    with pytest.raises(LineupUnavailable, match="15 distinct"):
        recommend_lineup(IDS[:-1], elements, TARGET)
    with pytest.raises(LineupUnavailable, match="15 distinct"):
        recommend_lineup((*IDS[:-1], 1), elements, TARGET)
    with pytest.raises(LineupUnavailable, match="matched"):
        recommend_lineup(IDS, elements[:-1], TARGET)
    with pytest.raises(LineupUnavailable, match="matched"):
        recommend_lineup(IDS, [*elements, elements[0]], TARGET)
    elements[0]["element_type"] = 3
    with pytest.raises(LineupUnavailable, match="2 goalkeepers"):
        recommend_lineup(IDS, elements, TARGET)
    elements[0]["element_type"] = None
    with pytest.raises(LineupUnavailable, match="valid FPL position"):
        recommend_lineup(IDS, elements, TARGET)
    with pytest.raises(LineupUnavailable, match="No upcoming target"):
        recommend_lineup(IDS, elements, {"id": 38, "is_current": True})
