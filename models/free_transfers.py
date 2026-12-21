"""Compare legal free and paid transfer bundles from a fixed baseline sale pool."""

from collections import Counter
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, Optional, Tuple

from models import lineup
from models.squad_snapshot import SquadSnapshot

MAX_FREE_TRANSFERS = 5
WEEKLY_TRANSFER_CAP = 20
SEASON_HIT_COST = 4
MAX_PAID_MOVES = 2
CLUB_CAP = 3
PROJECTED_BUYS = 8
CHEAP_BUYS = 4
BEAM_WIDTH = 32
OPTIONS_PER_SIZE = 3


@dataclass(frozen=True)
class FreeAllowance:
    remaining: Optional[int]
    note: str


def free_allowance(snapshot: SquadSnapshot, target_event: dict) -> FreeAllowance:
    """Interpret live transfer metadata only for the upcoming deadline."""
    if snapshot.source != "live":
        return FreeAllowance(
            None, "Public picks cannot confirm free transfers or sale prices."
        )
    if not target_event.get("is_next") or (
        snapshot.gameweek is not None and snapshot.gameweek != target_event["id"]
    ):
        return FreeAllowance(
            None, "The live transfer window could not be matched to the target."
        )
    transfer_chips = {"wildcard", "freehit"}
    if snapshot.active_chip in transfer_chips or any(
        chip.name in transfer_chips
        and (chip.is_pending or chip.status_for_entry in {"active", "pending"})
        for chip in snapshot.chips or ()
    ):
        return FreeAllowance(
            None,
            "A Wildcard or Free Hit is active or pending; "
            "ordinary free transfers are not assessed.",
        )

    transfers = snapshot.transfers
    if transfers.status == "unlimited":
        return FreeAllowance(
            None,
            "FPL reports unlimited transfers; ordinary weekly bundles are not "
            "assessed.",
        )
    if (
        transfers.status not in {"cost", "limited"}
        or transfers.limit is None
        or transfers.limit > MAX_FREE_TRANSFERS
        or transfers.made is None
        or transfers.made > WEEKLY_TRANSFER_CAP
    ):
        return FreeAllowance(None, "Remaining free transfers could not be confirmed.")

    remaining = max(0, transfers.limit - transfers.made)
    return FreeAllowance(remaining, f"Free transfers remaining: {remaining}.")


@dataclass(frozen=True)
class TransferBundle:
    option_id: str
    moves: Tuple[Tuple[int, int], ...]
    projected_points: float
    bank: Optional[int]

    @property
    def transfer_count(self) -> int:
        return len(self.moves)


@dataclass(frozen=True)
class FreeTransferPlan:
    allowance: FreeAllowance
    hold: TransferBundle
    bundles: Tuple[TransferBundle, ...]
    notice: str = ""

    def gain(self, bundle: TransferBundle) -> float:
        return round(bundle.projected_points - self.hold.projected_points, 4)

    @property
    def best_no_hit(self) -> TransferBundle:
        """Prefer Hold on ties, then the first (fewest moves) free option."""
        return max((self.hold, *self.bundles), key=lambda b: b.projected_points)


@dataclass(frozen=True)
class PaidTransferOption:
    bundle: TransferBundle
    gross_gain: float
    incremental_cost: int

    @property
    def net_gain(self) -> float:
        return round(self.gross_gain - self.incremental_cost, 4)


@dataclass(frozen=True)
class PaidTransferPlan:
    baseline: TransferBundle
    options: Tuple[PaidTransferOption, ...]  # Ranked by net gain, then fewer moves.
    incurred_cost: Optional[int] = None
    notice: str = ""


@dataclass(frozen=True)
class _Candidate:
    sold: FrozenSet[int]
    bought: FrozenSet[int]
    bank: int
    points: float


def can_buy(player: dict) -> bool:
    """Honor the upstream eligibility flags where present."""
    return (
        not player.get("removed")
        and player.get("can_transact") is not False
        and player.get("can_select") is not False
        and player.get("status") not in {"u", "n"}
        and type(player.get("now_cost")) is int
        and player["now_cost"] > 0
        and type(player.get("team")) is int
        and player["team"] > 0
    )


def legal_clubs(squad: Iterable[int], clubs: Dict[int, int]) -> bool:
    """A transfer must leave the whole squad within the current club cap."""
    return all(count <= CLUB_CAP for count in Counter(clubs[p] for p in squad).values())


def _buy_pool(
    players: Dict[int, dict],
    projections: Dict[int, lineup.PlayerProjection],
    owned: FrozenSet[int],
) -> Dict[str, tuple]:
    groups = {position: [] for position in lineup.SQUAD_COUNTS}
    for player_id, projection in projections.items():
        if player_id not in owned and can_buy(players[player_id]):
            groups[projection.position].append(player_id)

    pool = {}
    for position, ids in groups.items():
        best = sorted(
            ids, key=lambda p: (-projections[p].points, players[p]["now_cost"], p)
        )
        cheapest = sorted(
            ids, key=lambda p: (players[p]["now_cost"], -projections[p].points, p)
        )
        pool[position] = tuple(
            dict.fromkeys(best[:PROJECTED_BUYS] + cheapest[:CHEAP_BUYS])
        )
    return pool


def _search(
    owned: FrozenSet[int],
    sales: Dict[int, int],
    players: Dict[int, dict],
    projections: Dict[int, lineup.PlayerProjection],
    bank: int,
    max_moves: int,
    free_moves: int,
) -> Tuple[TransferBundle, ...]:
    clubs = {
        player_id: player["team"]
        for player_id, player in players.items()
        if "team" in player
    }
    buys = _buy_pool(players, projections, owned)

    def weekly_score(squad: FrozenSet[int]) -> float:
        return lineup.xi_points(
            lineup.select_starting_xi(projections[p] for p in squad)
        )

    outgoing_prices = sorted(sales.items())
    front = [_Candidate(frozenset(), frozenset(), bank, 0.0)]
    bundles = []

    for size in range(1, max_moves + 1):
        seen = set()
        scored = []
        legal = []
        for parent in front:
            for outgoing, sale_price in outgoing_prices:
                if outgoing in parent.sold:
                    continue
                position = projections[outgoing].position
                for incoming in buys[position]:
                    if incoming in parent.bought:
                        continue
                    sold = parent.sold | {outgoing}
                    bought = parent.bought | {incoming}
                    key = (sold, bought)
                    if key in seen:
                        continue
                    seen.add(key)
                    balance = parent.bank + sale_price - players[incoming]["now_cost"]
                    squad = (owned - sold) | bought
                    candidate = _Candidate(sold, bought, balance, weekly_score(squad))
                    scored.append(candidate)
                    if balance >= 0 and legal_clubs(squad, clubs):
                        legal.append(candidate)

        # Keep cash-raising and high-scoring partial states, even if they aren't
        # legal alone: another move may fund an upgrade or free up a club slot.
        by_points = sorted(scored, key=lambda c: (-c.points, -c.bank))
        by_bank = sorted(scored, key=lambda c: (-c.bank, -c.points))
        front = list(dict.fromkeys(by_points[:BEAM_WIDTH] + by_bank[:BEAM_WIDTH]))
        for rank, candidate in enumerate(
            sorted(legal, key=lambda c: (-c.points, -c.bank))[:OPTIONS_PER_SIZE],
            start=1,
        ):
            prefix = "FT" if size <= free_moves else "Hit"
            outgoing = sorted(
                candidate.sold, key=lambda p: (projections[p].position, p)
            )
            incoming = sorted(
                candidate.bought, key=lambda p: (projections[p].position, p)
            )
            bundles.append(
                TransferBundle(
                    f"{prefix}-{size}-{rank}",
                    tuple(zip(outgoing, incoming)),
                    candidate.points,
                    candidate.bank,
                )
            )
    return tuple(bundles)


def plan_free_transfers(
    snapshot: SquadSnapshot,
    baseline: lineup.LineupRecommendation,
    elements: Iterable[dict],
    target_event: dict,
    fixtures: Iterable[dict],
) -> FreeTransferPlan:
    """Compare holding with affordable bundles using the baseline XI's sale pool."""
    free, _ = plan_weekly_transfers(
        snapshot, baseline, elements, target_event, fixtures, include_paid=False
    )
    return free


def plan_weekly_transfers(
    snapshot: SquadSnapshot,
    baseline: lineup.LineupRecommendation,
    elements: Iterable[dict],
    target_event: dict,
    fixtures: Iterable[dict],
    *,
    include_paid: bool = True,
    confirm_blanks: bool = True,
) -> Tuple[FreeTransferPlan, Optional[PaidTransferPlan]]:
    """Compare free and paid options for the upcoming gameweek."""
    allowance = free_allowance(snapshot, target_event)
    hold = TransferBundle("Hold", (), baseline.projected_points, snapshot.bank)
    transfers = snapshot.transfers
    free_moves = allowance.remaining or 0
    max_moves = free_moves
    incurred = None
    paid_notice = ""
    assess_paid = include_paid and snapshot.source == "live"
    if assess_paid:
        if (
            allowance.remaining is None
            or transfers.made is None
            or transfers.limit is None
        ):
            paid_notice = f"Paid transfers unavailable. {allowance.note}"
        elif transfers.status != "cost":
            paid_notice = "FPL has not confirmed that this window allows paid moves."
        elif transfers.cost != SEASON_HIT_COST:
            paid_notice = (
                "The live points cost per extra transfer could not be confirmed."
            )
        else:
            incurred = max(0, transfers.made - transfers.limit) * SEASON_HIT_COST
            max_moves = min(
                free_moves + MAX_PAID_MOVES, WEEKLY_TRANSFER_CAP - transfers.made
            )
            if max_moves == free_moves:
                paid_notice = "The gameweek transfer cap has been reached."

    bundles = ()
    notice = ""
    if max_moves:
        players = {player["id"]: player for player in elements}
        projections = lineup.project_players(
            players.values(), target_event, fixtures, confirm_blanks=confirm_blanks
        )
        bundles, notice = _legal_bundles(
            snapshot, baseline, players, projections, max_moves, free_moves
        )
    free = FreeTransferPlan(
        allowance,
        hold,
        tuple(b for b in bundles if b.transfer_count <= free_moves),
        notice,
    )
    if not assess_paid:
        return free, None

    no_hit = free.best_no_hit
    paid = [
        PaidTransferOption(
            bundle,
            round(bundle.projected_points - no_hit.projected_points, 4),
            (bundle.transfer_count - free_moves) * SEASON_HIT_COST,
        )
        for bundle in bundles
        if bundle.transfer_count > free_moves
    ]
    return free, PaidTransferPlan(
        no_hit,
        tuple(sorted(paid, key=lambda option: -option.net_gain)),
        incurred,
        paid_notice or notice,
    )


def _legal_bundles(
    snapshot: SquadSnapshot,
    baseline: lineup.LineupRecommendation,
    players: Dict[int, dict],
    projections: Dict[int, lineup.PlayerProjection],
    max_moves: int,
    free_moves: int,
) -> Tuple[Tuple[TransferBundle, ...], str]:
    """Prepare a shared legal squad search for each requested transfer count."""
    if snapshot.bank is None:
        return (), "Live bank unavailable."

    owned = frozenset(snapshot.player_ids)
    if any(
        type(players[p].get("team")) is not int or players[p]["team"] <= 0
        for p in owned
    ):
        return (), "Owned-player club data is incomplete."

    starter_ids = set(baseline.starter_ids)
    sales = {
        pick.player_id: pick.selling_price
        for pick in snapshot.picks
        if pick.player_id in starter_ids and pick.selling_price is not None
    }
    if not sales:
        return (), "Live sale prices unavailable for the starting XI."
    notice = (
        "Excluded starters without a live sale price."
        if len(sales) < len(starter_ids)
        else ""
    )
    bundles = _search(
        owned,
        sales,
        players,
        projections,
        snapshot.bank,
        min(max_moves, len(sales)),
        free_moves,
    )
    return bundles, notice
