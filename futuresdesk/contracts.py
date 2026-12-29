"""Simulated futures contract specifications and session calendars.

All contracts are fictional simulations (SIM-*). Specs are loosely inspired by
well-known overseas futures (index / metal / energy) but are NOT exchange
specifications and must not be used for real trading.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Session:
    """One trading session in exchange-local time. end <= start crosses midnight."""

    start: time
    end: time

    def contains(self, local: datetime) -> bool:
        t = local.time()
        if self.start <= self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end


@dataclass(frozen=True)
class ContractSpec:
    symbol: str
    name: str
    tick_size: float
    multiplier: float          # currency units per 1.0 price point, per contract
    margin_rate: float         # fraction of notional required as margin
    timezone: str
    sessions: tuple[Session, ...]
    start_price: float
    volatility: float          # per-tick stdev as fraction of price

    def round_to_tick(self, price: float) -> float:
        ticks = round(price / self.tick_size)
        return round(ticks * self.tick_size, 10)

    def notional(self, price: float, qty: int) -> float:
        return abs(price * self.multiplier * qty)

    def margin_required(self, price: float, qty: int) -> float:
        return self.notional(price, qty) * self.margin_rate

    def is_open(self, when: datetime) -> bool:
        """Session check incl. weekend close (Sat all day, Sun before evening)."""
        local = when.astimezone(ZoneInfo(self.timezone))
        wd = local.weekday()  # Mon=0 .. Sun=6
        if wd == 5:  # Saturday
            return False
        if wd == 6 and local.time() < time(17, 0):  # Sunday daytime closed
            return False
        if wd == 4 and local.time() >= time(16, 0):  # Friday evening close
            return False
        return any(s.contains(local) for s in self.sessions)

    def next_open(self, when: datetime) -> datetime:
        probe = when
        for _ in range(60 * 24 * 4):  # scan up to 4 days, minute steps
            if self.is_open(probe):
                return probe
            probe += timedelta(minutes=1)
        raise RuntimeError("no session open found within 4 days")


# Day session + night session with a daily break, Chicago time (simulated).
_CHICAGO_SESSIONS = (
    Session(time(17, 0), time(16, 0)),  # overnight session crossing midnight
)

CONTRACTS: dict[str, ContractSpec] = {
    "SIM-ES": ContractSpec(
        symbol="SIM-ES", name="Simulated equity index future",
        tick_size=0.25, multiplier=50.0, margin_rate=0.08,
        timezone="America/Chicago", sessions=_CHICAGO_SESSIONS,
        start_price=5400.0, volatility=0.00012,
    ),
    "SIM-GC": ContractSpec(
        symbol="SIM-GC", name="Simulated gold future",
        tick_size=0.10, multiplier=100.0, margin_rate=0.06,
        timezone="America/New_York",
        sessions=(Session(time(18, 0), time(17, 0)),),
        start_price=2380.0, volatility=0.00015,
    ),
    "SIM-CL": ContractSpec(
        symbol="SIM-CL", name="Simulated crude oil future",
        tick_size=0.01, multiplier=1000.0, margin_rate=0.10,
        timezone="America/Chicago", sessions=_CHICAGO_SESSIONS,
        start_price=78.50, volatility=0.00035,
    ),
}
