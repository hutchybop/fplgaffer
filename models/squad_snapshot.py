"""Normalized, request-local FPL data shared by analysis sources."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Tuple


class InvalidSquad(ValueError):
    """The upstream response does not contain a valid 15-player squad."""


def _integer(value: object, minimum: int = 0) -> Optional[int]:
    return value if type(value) is int and value >= minimum else None


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class SquadPick:
    player_id: int
    position: Optional[int]
    multiplier: Optional[int]
    is_captain: Optional[bool]
    is_vice_captain: Optional[bool]
    purchase_price: Optional[int]
    selling_price: Optional[int]

    @classmethod
    def from_fpl(cls, player_id: int, pick: dict, live: bool) -> "SquadPick":
        captain = pick.get("is_captain")
        vice_captain = pick.get("is_vice_captain")
        return cls(
            player_id=player_id,
            position=_integer(pick.get("position"), 1),
            multiplier=_integer(pick.get("multiplier")),
            is_captain=captain if isinstance(captain, bool) else None,
            is_vice_captain=vice_captain if isinstance(vice_captain, bool) else None,
            purchase_price=_integer(pick.get("purchase_price")) if live else None,
            selling_price=_integer(pick.get("selling_price")) if live else None,
        )


@dataclass(frozen=True)
class Chip:
    name: str
    status_for_entry: Optional[str]
    number: Optional[int]
    start_event: Optional[int]
    stop_event: Optional[int]
    played_by_entry: Optional[Tuple[int, ...]]
    is_pending: bool = False

    @classmethod
    def from_fpl(cls, chip: dict) -> "Chip":
        status = chip.get("status_for_entry")
        played = chip.get("played_by_entry")
        return cls(
            name=chip["name"],
            status_for_entry=status if isinstance(status, str) else None,
            number=_integer(chip.get("number")),
            start_event=_integer(chip.get("start_event"), 1),
            stop_event=_integer(chip.get("stop_event"), 1),
            played_by_entry=(
                tuple(played)
                if isinstance(played, list)
                and all(_integer(event, 1) is not None for event in played)
                else None
            ),
            is_pending=chip.get("is_pending") is True,
        )


@dataclass(frozen=True)
class TransferMetadata:
    """Reported FPL fields; limit and made are not interpreted as free transfers."""

    limit: Optional[int]
    made: Optional[int]
    cost: Optional[int]
    status: Optional[str]


@dataclass(frozen=True)
class SquadSnapshot:
    """Squad and available finances, with all prices in integer tenths of £m."""

    source: str
    entry_id: int
    fetched_at: float
    gameweek: Optional[int]
    picks: Tuple[SquadPick, ...]
    bank: Optional[int]
    squad_value: Optional[int]
    transfers: TransferMetadata
    chips: Optional[Tuple[Chip, ...]]
    active_chip: Optional[str]

    @property
    def player_ids(self) -> Tuple[int, ...]:
        return tuple(pick.player_id for pick in self.picks)

    @classmethod
    def from_fpl(
        cls,
        data: dict,
        source: str,
        entry_id: int,
        fetched_at: float,
        gameweek: Optional[int] = None,
    ) -> "SquadSnapshot":
        """Normalize an allowlist of upstream fields, preserving unknown values."""
        live = source == "live"
        raw_picks = data.get("picks")
        if not isinstance(raw_picks, list) or len(raw_picks) != 15:
            raise InvalidSquad

        picks = []
        seen = set()
        for raw_pick in raw_picks:
            pick = _object(raw_pick)
            player_id = _integer(pick.get("element"), 1)
            if player_id is None or player_id in seen:
                raise InvalidSquad
            seen.add(player_id)
            picks.append(SquadPick.from_fpl(player_id, pick, live))

        finances = _object(data.get("transfers" if live else "entry_history"))
        status = finances.get("status")
        chips = data.get("chips")
        active_chip = data.get("active_chip")
        return cls(
            source=source,
            entry_id=entry_id,
            fetched_at=fetched_at,
            gameweek=_integer(data.get("event"), 1) if live else gameweek,
            picks=tuple(picks),
            bank=_integer(finances.get("bank")),
            squad_value=_integer(finances.get("value")),
            transfers=TransferMetadata(
                limit=_integer(finances.get("limit")) if live else None,
                made=_integer(finances.get("made" if live else "event_transfers")),
                cost=_integer(finances.get("cost" if live else "event_transfers_cost")),
                status=status if live and isinstance(status, str) else None,
            ),
            chips=(
                tuple(
                    Chip.from_fpl(chip)
                    for chip in chips
                    if isinstance(chip, dict) and isinstance(chip.get("name"), str)
                )
                if live and isinstance(chips, list)
                else None
            ),
            active_chip=active_chip if isinstance(active_chip, str) else None,
        )


def format_sync_time(timestamp: float) -> str:
    """Format the time at which a snapshot was retrieved."""
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )
