"""Simulated market-data gateway: feed, cleaning, bars, gap backfill."""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .contracts import ContractSpec


@dataclass
class Tick:
    symbol: str
    seq: int
    ts: datetime
    price: float
    size: int


@dataclass
class Bar:
    symbol: str
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int = 0
    ticks: int = 0


@dataclass
class FeedStats:
    received: int = 0
    duplicates: int = 0
    bad_ticks: int = 0
    out_of_order: int = 0
    gaps_detected: int = 0
    backfilled: int = 0
    disconnects: int = 0


class SimulatedFeed:
    """Seeded random-walk feed. Keeps a full journal so gaps can backfill."""

    def __init__(self, specs: dict[str, ContractSpec], seed: int = 42):
        self.specs = specs
        self.rng = random.Random(seed)
        self.prices = {s: spec.start_price for s, spec in specs.items()}
        self.seq = {s: 0 for s in specs}
        self.journal: list[Tick] = []

    def next_tick(self, symbol: str, ts: datetime) -> Tick:
        spec = self.specs[symbol]
        shock = self.rng.gauss(0, spec.volatility)
        price = spec.round_to_tick(self.prices[symbol] * (1 + shock))
        price = max(price, spec.tick_size)
        self.prices[symbol] = price
        self.seq[symbol] += 1
        tick = Tick(symbol, self.seq[symbol], ts, price, self.rng.randint(1, 50))
        self.journal.append(tick)
        return tick

    def backfill(self, symbol: str, from_seq: int, to_seq: int) -> list[Tick]:
        return [t for t in self.journal
                if t.symbol == symbol and from_seq <= t.seq <= to_seq]


class FeedGateway:
    """Cleans ticks, detects sequence gaps, backfills, aggregates 1m bars."""

    def __init__(self, specs: dict[str, ContractSpec]):
        self.specs = specs
        self.stats = FeedStats()
        self.last_seq: dict[str, int] = {}
        self.last_price: dict[str, float] = {}
        self.bars: dict[str, list[Bar]] = {s: [] for s in specs}
        self._open_bar: dict[str, Bar | None] = {s: None for s in specs}
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False
        self.stats.disconnects += 1

    def reconnect(self, feed: SimulatedFeed) -> list[Tick]:
        """On reconnect, backfill any sequence gap from the feed journal."""
        self.connected = True
        recovered: list[Tick] = []
        for symbol in self.specs:
            expected = self.last_seq.get(symbol, 0) + 1
            latest = feed.seq[symbol]
            if latest >= expected:
                missing = feed.backfill(symbol, expected, latest)
                if missing:
                    self.stats.gaps_detected += 1
                    self.stats.backfilled += len(missing)
                    for tick in missing:
                        self._accept(tick)
                    recovered.extend(missing)
        return recovered

    def on_tick(self, tick: Tick) -> Tick | None:
        if not self.connected:
            return None  # dropped while disconnected; recovered via backfill
        self.stats.received += 1
        last = self.last_seq.get(tick.symbol, 0)
        if tick.seq <= last:
            self.stats.duplicates += 1
            return None
        spec = self.specs[tick.symbol]
        prev = self.last_price.get(tick.symbol, spec.start_price)
        if tick.price <= 0 or abs(tick.price / prev - 1) > 0.05:
            self.stats.bad_ticks += 1
            self.last_seq[tick.symbol] = tick.seq  # consume seq, drop tick
            return None
        if tick.seq > last + 1 and last > 0:
            self.stats.gaps_detected += 1
        self._accept(tick)
        return tick

    def _accept(self, tick: Tick) -> None:
        self.last_seq[tick.symbol] = tick.seq
        self.last_price[tick.symbol] = tick.price
        self._aggregate(tick)

    def _aggregate(self, tick: Tick) -> None:
        minute = tick.ts.replace(second=0, microsecond=0)
        bar = self._open_bar[tick.symbol]
        if bar is None or bar.start != minute:
            if bar is not None:
                self.bars[tick.symbol].append(bar)
            bar = Bar(tick.symbol, minute, tick.price, tick.price,
                      tick.price, tick.price)
            self._open_bar[tick.symbol] = bar
        bar.high = max(bar.high, tick.price)
        bar.low = min(bar.low, tick.price)
        bar.close = tick.price
        bar.volume += tick.size
        bar.ticks += 1

    def flush_bars(self) -> None:
        for symbol, bar in self._open_bar.items():
            if bar is not None:
                self.bars[symbol].append(bar)
                self._open_bar[symbol] = None

    def completed_bars(self, symbol: str) -> list[Bar]:
        return self.bars[symbol]
