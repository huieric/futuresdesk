"""Automated strategy layer. Strategies only submit orders via the engine
(OMS + risk); they never receive direct fills."""
from __future__ import annotations

from dataclasses import dataclass, field

from .feed import Bar
from .oms import Order, OrderType, Side


@dataclass
class EmaCrossStrategy:
    """EMA crossover trend follower, one target position per instrument."""

    symbol: str
    fast: int = 5
    slow: int = 20
    target_qty: int = 2
    running: bool = False
    _ema_fast: float | None = None
    _ema_slow: float | None = None
    _bars_seen: int = 0
    _order_counter: int = 0
    signals: int = 0
    _last_desired: int | None = None

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def _ema(self, prev: float | None, price: float, period: int) -> float:
        if prev is None:
            return price
        k = 2 / (period + 1)
        return price * k + prev * (1 - k)

    def on_bar(self, bar: Bar, current_qty: int) -> Order | None:
        """Return an order to reach target position, or None."""
        self._ema_fast = self._ema(self._ema_fast, bar.close, self.fast)
        self._ema_slow = self._ema(self._ema_slow, bar.close, self.slow)
        self._bars_seen += 1
        if not self.running or self._bars_seen < self.slow:
            return None
        desired = self.target_qty if self._ema_fast > self._ema_slow \
            else -self.target_qty
        delta = desired - current_qty
        if delta == 0 or desired == self._last_desired:
            # Already targeted this position; do not spam retries after a
            # risk reject — wait for the signal to flip.
            self._last_desired = desired
            return None
        self._last_desired = desired
        self.signals += 1
        self._order_counter += 1
        return Order(
            client_order_id=f"EMA-{self.symbol}-{self._order_counter}",
            account="STRATEGY", symbol=self.symbol,
            side=Side.BUY if delta > 0 else Side.SELL,
            order_type=OrderType.MARKET, qty=abs(delta))
