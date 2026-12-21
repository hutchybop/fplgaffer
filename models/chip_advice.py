"""Eligibility and deterministic chip comparisons for the 2026/27 FPL rules."""

from collections import Counter
from dataclasses import dataclass, replace
from math import prod
from typing import Dict, Iterable, Optional, Tuple

from models import lineup, wildcard_optimizer
from models.free_transfers import FreeTransferPlan, PaidTransferPlan, can_buy
from models.squad_snapshot import Chip, SquadSnapshot

CHIP_NAMES = {
    "bboost": "Bench Boost",
    "3xc": "Triple Captain",
    "freehit": "Free Hit",
    "wildcard": "Wildcard",
}
TRANSFER_CHIPS = {"freehit", "wildcard"}
FIRST_EXPIRY = 19
FINAL_EXPIRY = 38
WILDCARD_WEEKS = 4
PLAY_MARGIN = {"bboost": 8, "3xc": 6, "freehit": 10, "wildcard": 12}


class ComparisonUnavailable(ValueError):
    """A safe, user-facing reason why an eligible chip could not be scored."""


@dataclass(frozen=True)
class ChipAvailability:
    chip: str
    status: str
    expiry: Optional[int]
    note: str


@dataclass(frozen=True)
class ChipScenario:
    weeks: Tuple[int, ...]
    comparison: str
    without_chip: Tuple[float, ...]
    with_chip: Tuple[float, ...]
    points_savings: int = 0
    squad: Tuple[int, ...] = ()
    inputs: str = ""

    @property
    def score(self) -> float:
        return round(
            sum(self.with_chip) - sum(self.without_chip) + self.points_savings, 4
        )


@dataclass(frozen=True)
class ChipAssessment:
    availability: ChipAvailability
    scenario: Optional[ChipScenario] = None
    decision: str = ""
    rationale: str = ""


def _active(chip: Chip, target: int) -> bool:
    return target in (chip.played_by_entry or ()) or (
        (chip.start_event is None or chip.start_event <= target)
        and (chip.stop_event is None or target <= chip.stop_event)
        and (chip.is_pending or chip.status_for_entry in {"active", "pending"})
    )


def chip_availability(
    snapshot: SquadSnapshot, event: dict
) -> Tuple[ChipAvailability, ...]:
    """Check current-window live statuses; deadline picks describe the past."""
    target = event.get("id")
    if snapshot.source != "live":
        return tuple(
            ChipAvailability(chip, "Unknown", None, "Public deadline picks only.")
            for chip in CHIP_NAMES
        )
    if (
        type(target) is not int
        or not 1 <= target <= FINAL_EXPIRY
        or not event.get("is_next")
        or event.get("is_current")
        or event.get("finished")
        or snapshot.gameweek not in (None, target)
    ):
        return tuple(
            ChipAvailability(chip, "Unknown", None, "Unconfirmed live target window.")
            for chip in CHIP_NAMES
        )
    chips = snapshot.chips or ()
    active = {chip.name for chip in chips if _active(chip, target)}
    if snapshot.active_chip:
        active.add(snapshot.active_chip)
    expiry = FIRST_EXPIRY if target <= FIRST_EXPIRY else FINAL_EXPIRY
    return tuple(
        _availability(chip, target, expiry, chips, active, snapshot.transfers.status)
        for chip in CHIP_NAMES
    )


def _availability(
    name: str,
    target: int,
    expiry: int,
    chips: tuple,
    active: set,
    window: Optional[str],
) -> ChipAvailability:
    """Resolve one chip from its live rows; number is not an instance ID."""
    rows = [chip for chip in chips if chip.name == name]
    if name in active:
        return ChipAvailability(name, "Active", expiry, "Active or pending in FPL.")
    if active:
        return ChipAvailability(
            name, "Unavailable", expiry, "Another chip is active or pending."
        )
    if name in TRANSFER_CHIPS and (target == 1 or window == "unlimited"):
        return ChipAvailability(
            name, "Unavailable", expiry, "Opening unlimited-transfer window."
        )
    if name == "freehit" and any(
        target - 1 in (chip.played_by_entry or ()) for chip in rows
    ):
        return ChipAvailability(
            name, "Unavailable", expiry, "Free Hit was played last gameweek."
        )

    current = [
        chip
        for chip in rows
        if chip.start_event is not None
        and chip.stop_event == expiry
        and (FIRST_EXPIRY + 1 if expiry == FINAL_EXPIRY else 1)
        <= chip.start_event
        <= target
    ]
    if len(current) == 1:
        chip = current[0]
        if chip.status_for_entry == "played" or chip.played_by_entry:
            return ChipAvailability(
                name, "Unavailable", expiry, "Already used in this window."
            )
        if chip.status_for_entry == "unavailable":
            return ChipAvailability(
                name, "Unavailable", expiry, "FPL marks this chip unavailable."
            )
        if chip.status_for_entry == "available" and chip.played_by_entry == ():
            return ChipAvailability(
                name, "Available", expiry, "Confirmed by live FPL status."
            )
    if rows and all(
        chip.stop_event is not None and chip.stop_event < target for chip in rows
    ):
        note = "Reported window expired; replacement chip unconfirmed."
    else:
        note = "Current-window availability could not be confirmed."
    return ChipAvailability(name, "Unknown", None, note)


def _has_projection(player: lineup.PlayerProjection) -> bool:
    return player.appearance_chance == 0 or player.projection_source != "No projection"


def _baseline_scenario(
    chip: str, baseline: lineup.LineupRecommendation
) -> Optional[ChipScenario]:
    """Use the selected bench and captain without making any squad changes."""
    starters = baseline.starters
    if chip == "bboost":
        reserve = baseline.reserve_goalkeeper
        bench = baseline.outfield_bench
        if not all(_has_projection(p) for p in (reserve, *bench)):
            return None
        # Upper bound on positive autosub credit under independent appearances.
        # This discounts BB by all possible cover, even if formation/order prevents it.
        blank_slots = 1 - prod(
            p.appearance_chance for p in starters if p.position != "GKP"
        )
        keeper = next(p for p in starters if p.position == "GKP")
        normal = max(0, reserve.points) * (1 - keeper.appearance_chance)
        normal += sum(max(0, p.points) for p in bench) * blank_slots
        boosted = sum(p.points for p in (reserve, *bench))
        inputs = (
            "Bench points: "
            + "; ".join(
                f"{' '.join(p.name.split())} {p.points:.2f} "
                f"({p.appearance_chance:.0%} appearance)"
                for p in (reserve, *bench)
            )
            + ". Without chip uses a conservative upper estimate of autosub cover."
        )
    else:
        by_id = {p.player_id: p for p in starters}
        captain, vice = by_id[baseline.captain_id], by_id[baseline.vice_captain_id]
        if not _has_projection(captain) or (
            captain.appearance_chance < 1 and not _has_projection(vice)
        ):
            return None
        normal = captain.points + (1 - captain.appearance_chance) * vice.points
        boosted = 2 * normal
        inputs = (
            f"Extra captain bonus: {' '.join(captain.name.split())} "
            f"{captain.points:.2f} "
            f"({captain.appearance_chance:.0%} appearance), with "
            f"{' '.join(vice.name.split())} as vice-captain ({vice.points:.2f} "
            "points weighted by captain absence)."
        )
    return ChipScenario(
        (baseline.gameweek,), "Baseline lineup", (normal,), (boosted,), inputs=inputs
    )


def _fixture_counts(fixtures: Iterable[dict], week: int) -> Counter:
    return Counter(
        fixture[side]
        for fixture in fixtures
        if fixture.get("event") == week
        for side in ("team_h", "team_a")
        if type(fixture.get(side)) is int and fixture[side] > 0
    )


def _xi_scores(squad: Iterable[int], projections: tuple) -> Tuple[float, ...]:
    return tuple(
        lineup.xi_points(lineup.select_starting_xi(week[p] for p in squad))
        for week in projections
    )


def _rebuild(
    chip: str,
    snapshot: SquadSnapshot,
    players: Dict[int, dict],
    events: Dict[int, dict],
    fixtures: tuple,
    target: int,
    free: Optional[FreeTransferPlan],
    paid: Optional[PaidTransferPlan],
    *,
    confirm_blanks: bool,
) -> ChipScenario:
    """Compare legal rebuys against the strongest displayed no-chip plan found."""
    sales = {p.player_id: p.selling_price for p in snapshot.picks}
    if snapshot.bank is None or any(
        price is None or price <= 0 for price in sales.values()
    ):
        raise ComparisonUnavailable("Live bank or squad selling prices are incomplete.")
    if any(
        type(players[p].get("team")) is not int or players[p]["team"] <= 0
        for p in sales
    ):
        raise ComparisonUnavailable("Owned-player clubs are incomplete.")
    if free is None or free.allowance.remaining is None or free.notice:
        raise ComparisonUnavailable(
            "The ordinary transfer comparison could not be verified."
        )
    if chip == "freehit" and snapshot.transfers.made != 0:
        raise ComparisonUnavailable(
            "Free Hit needs the pre-transfer squad and bank; moves are already made."
        )
    incurred = max(0, snapshot.transfers.made - snapshot.transfers.limit)
    if incurred and (paid is None or paid.incurred_cost is None):
        raise ComparisonUnavailable(
            "Already incurred transfer charges could not be verified."
        )
    last = (
        target if chip == "freehit" else min(FINAL_EXPIRY, target + WILDCARD_WEEKS - 1)
    )
    weeks = tuple(range(target, last + 1))
    if any(gw not in events or not _fixture_counts(fixtures, gw) for gw in weeks):
        raise ComparisonUnavailable("Fixture coverage is incomplete for this horizon.")
    projections = tuple(
        lineup.project_players(
            players.values(), events[gw], fixtures, confirm_blanks=confirm_blanks
        )
        for gw in weeks
    )

    no_chip = [(bundle, 0) for bundle in (free.hold, *free.bundles)]
    if paid:
        no_chip.extend(
            (option.bundle, option.incremental_cost) for option in paid.options
        )
    comparators = []
    for bundle, charge in no_chip:
        ids = (sales.keys() - {out for out, _ in bundle.moves}) | {
            inc for _, inc in bundle.moves
        }
        if any(not _has_projection(week[p]) for week in projections for p in ids):
            raise ComparisonUnavailable(
                "Projections are incomplete for an ordinary transfer plan."
            )
        scores = _xi_scores(ids, projections)
        comparators.append((bundle.option_id, charge, scores))
    comparison, charge, without = max(
        comparators, key=lambda plan: sum(plan[2]) - plan[1]
    )

    # bank + proceeds from sold players >= purchase cost of new players.
    # In a total-budget constraint, a retained player therefore consumes their
    # foregone sale proceeds, with no sale or buyback assumed.
    pool = [
        {
            "id": pid,
            "team_name": str(player["team"]),
            "pos": projections[0][pid].position,
            "cost_units": sales[pid] if pid in sales else player["now_cost"],
        }
        for pid, player in sorted(players.items())
        if (pid in sales or can_buy(player))
        and all(pid in week and _has_projection(week[pid]) for week in projections)
    ]
    squad = wildcard_optimizer.optimize_chip_squad(
        pool,
        snapshot.bank + sum(sales.values()),
        tuple({pid: p.points for pid, p in week.items()} for week in projections),
    )
    if squad is None:
        raise ComparisonUnavailable(
            "No verified affordable squad was found within the solver limit."
        )
    restored = (
        "Temporary squad; original squad and bank return next week."
        if chip == "freehit"
        else (
            "Permanent squad; both plans keep their resulting squad over the horizon."
        )
    )
    changes = len(set(squad) - sales.keys())
    return ChipScenario(
        weeks,
        comparison,
        without,
        _xi_scores(squad, projections),
        charge + (paid.incurred_cost if incurred else 0),
        squad,
        f"{restored} New signings: {changes}. "
        "Uses live bank, sale proceeds for departures and market prices for buys.",
    )


def assess_chips(
    snapshot: SquadSnapshot,
    target_event: dict,
    events: Iterable[dict],
    elements: Iterable[dict],
    fixtures: tuple,
    baseline: Optional[lineup.LineupRecommendation],
    free: Optional[FreeTransferPlan],
    paid: Optional[PaidTransferPlan],
    *,
    confirm_blanks: bool = True,
) -> Tuple[ChipAssessment, ...]:
    """Score only eligible chips and select at most one play case."""
    availability = chip_availability(snapshot, target_event)
    assessments = []
    event_map = {event["id"]: event for event in events}
    players = {player["id"]: player for player in elements}
    for entry in availability:
        if entry.status != "Available":
            assessments.append(ChipAssessment(entry))
            continue
        if baseline is None or not _fixture_counts(fixtures, baseline.gameweek):
            assessments.append(
                ChipAssessment(
                    entry, rationale="Lineup or target fixtures unavailable."
                )
            )
            continue
        try:
            if entry.chip in TRANSFER_CHIPS:
                scenario = _rebuild(
                    entry.chip,
                    snapshot,
                    players,
                    event_map,
                    fixtures,
                    baseline.gameweek,
                    free,
                    paid,
                    confirm_blanks=confirm_blanks,
                )
            else:
                scenario = _baseline_scenario(entry.chip, baseline)
        except ComparisonUnavailable as error:
            assessments.append(ChipAssessment(entry, rationale=str(error)))
            continue
        if scenario is None:
            assessments.append(
                ChipAssessment(
                    entry, rationale="Baseline player projections are incomplete."
                )
            )
            continue
        reason = (
            "Gain is below the play threshold."
            if scenario.score > 0
            else ("The chip does not improve the comparison.")
        )
        assessments.append(ChipAssessment(entry, scenario, "Hold", reason))

    scored = [a for a in assessments if a.scenario is not None]
    if not scored:
        return tuple(assessments)
    target = baseline.gameweek
    contenders = [
        a
        for a in scored
        if a.scenario.score > 0
        and (
            target == a.availability.expiry
            or a.scenario.score >= PLAY_MARGIN[a.availability.chip]
        )
    ]
    if not contenders:
        return tuple(assessments)
    best = max(
        contenders, key=lambda a: a.scenario.score / PLAY_MARGIN[a.availability.chip]
    )
    index = assessments.index(best)
    assessments[index] = replace(
        best,
        decision="Play",
        rationale=(
            "Positive gain and this chip expires at this deadline."
            if target == best.availability.expiry
            else "Gain meets the play threshold."
        ),
    )
    for other in contenders:
        if other != best:
            index = assessments.index(other)
            preferred = CHIP_NAMES[best.availability.chip]
            assessments[index] = replace(
                other,
                rationale=f"Only one chip can be played; prefer {preferred}.",
            )
    return tuple(assessments)
