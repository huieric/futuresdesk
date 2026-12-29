"""Trading system engine: feed -> gateway -> strategy -> risk -> OMS/book
-> portfolio, with journaling and monitoring metrics. Simulated only."""
from __future__ import annotations

import logging
import time as time_mod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .contracts import CONTRACTS, ContractSpec
from .feed import FeedGateway, SimulatedFeed, Tick
from .journal import Journal
from .oms import Fill, Order, OrderBook, OrderState, OrderType, Side
from .portfolio import Portfolio
from .risk import RiskEngine, RiskLimits
from .strategy import EmaCrossStrategy

log = logging.getLogger("futuresdesk")
MM_ACCOUNT = "SIM-MM"
STRATEGY_ACCOUNT = "STRATEGY"


@dataclass
class Metrics:
    ticks_processed: int = 0
    orders_submitted: int = 0
    orders_rejected: int = 0
    fills: int = 0
    contracts_traded: int = 0
    started_at: float = field(default_factory=time_mod.monotonic)

    def snapshot(self) -> dict:
        elapsed = max(time_mod.monotonic() - self.started_at, 1e-9)
        return {
            "ticks_processed": self.ticks_processed,
            "ticks_per_sec": round(self.ticks_processed / elapsed),
            "orders_submitted": self.orders_submitted,
            "orders_rejected": self.orders_rejected,
            "orders_per_sec": round(self.orders_submitted / elapsed, 2),
            "fills": self.fills,
            "contracts_traded": self.contracts_traded,
        }


class TradingSystem:
    def __init__(self, specs: dict[str, ContractSpec] | None = None,
                 seed: int = 42, start_cash: float = 250_000.0,
                 risk_limits: RiskLimits | None = None,
                 journal_path: str | None = None):
        self.specs = specs or CONTRACTS
        self.feed = SimulatedFeed(self.specs, seed=seed)
        self.gateway = FeedGateway(self.specs)
        self.books = {s: OrderBook(s) for s in self.specs}
        self.portfolio = Portfolio(self.specs, cash=start_cash)
        self.start_cash = start_cash
        self.risk = RiskEngine(self.specs, risk_limits or RiskLimits())
        self.journal = Journal(journal_path)
        self.metrics = Metrics()
        self.orders: dict[str, Order] = {}   # client_order_id -> order (idempotency)
        self.strategies = {s: EmaCrossStrategy(s) for s in self.specs}
        self.equity_curve: list[dict] = []
        self._mm_counter = 0
        self._kill_handled = False
        self._last_bar_count: dict[str, int] = {s: 0 for s in self.specs}

    # -- order entry -------------------------------------------------------
    def submit(self, order: Order, ts: datetime, bypass_risk: bool = False) -> Order:
        """Idempotent order submission through risk into the book."""
        existing = self.orders.get(order.client_order_id)
        if existing is not None:
            return existing  # duplicate client order id: no-op
        self.orders[order.client_order_id] = order
        if order.account != MM_ACCOUNT:
            self.metrics.orders_submitted += 1
        self.journal.append({
            "type": "ORDER", "client_order_id": order.client_order_id,
            "account": order.account, "symbol": order.symbol,
            "side": order.side.value, "order_type": order.order_type.value,
            "qty": order.qty, "limit_price": order.limit_price,
            "stop_price": order.stop_price, "ts": ts.isoformat()})
        if order.account != MM_ACCOUNT and not bypass_risk:
            reason = self.risk.check(order, self.portfolio, self.marks())
            if reason:
                order.state = OrderState.REJECTED
                order.reject_reason = reason
                self.metrics.orders_rejected += 1
                self.journal.append({"type": "REJECT",
                                     "client_order_id": order.client_order_id,
                                     "reason": reason, "ts": ts.isoformat()})
                log.info("order rejected %s: %s", order.client_order_id, reason)
                return order
        order.state = OrderState.ACCEPTED
        fills = self.books[order.symbol].add(order, ts)
        self._process_fills(fills)
        return order

    def cancel(self, client_order_id: str, ts: datetime) -> bool:
        order = self.orders.get(client_order_id)
        if order is None:
            return False
        ok = self.books[order.symbol].cancel(order)
        if ok:
            self.journal.append({"type": "CANCEL",
                                 "client_order_id": client_order_id,
                                 "ts": ts.isoformat()})
        return ok

    def _process_fills(self, fills: list[Fill]) -> None:
        for fill in fills:
            self.metrics.fills += 1
            self.metrics.contracts_traded += fill.qty
            self.journal.append({
                "type": "FILL", "symbol": fill.symbol, "price": fill.price,
                "qty": fill.qty, "ts": fill.ts.isoformat(),
                "aggressor_id": fill.aggressor_id, "resting_id": fill.resting_id,
                "aggressor_account": fill.aggressor_account,
                "resting_account": fill.resting_account,
                "aggressor_side": fill.aggressor_side.value})
            if fill.aggressor_account == STRATEGY_ACCOUNT:
                self.portfolio.apply_fill(fill.symbol, fill.aggressor_side,
                                          fill.qty, fill.price)
            if fill.resting_account == STRATEGY_ACCOUNT:
                self.portfolio.apply_fill(fill.symbol,
                                          fill.aggressor_side.opposite,
                                          fill.qty, fill.price)

    # -- market data -------------------------------------------------------
    def marks(self) -> dict[str, float]:
        return {s: self.gateway.last_price.get(s, spec.start_price)
                for s, spec in self.specs.items()}

    def _refresh_mm_quotes(self, symbol: str, ts: datetime) -> None:
        """Simulated market maker: replace two-sided quotes around last price."""
        book = self.books[symbol]
        for order in list(book.open_orders()):
            if order.account == MM_ACCOUNT:
                book.cancel(order)
                self.orders.pop(order.client_order_id, None)
        spec = self.specs[symbol]
        last = self.gateway.last_price[symbol]
        self._mm_counter += 1
        for side, offset in ((Side.BUY, -1), (Side.SELL, 1)):
            price = spec.round_to_tick(last + offset * spec.tick_size)
            self.submit(Order(
                client_order_id=f"MM-{symbol}-{self._mm_counter}-{side.value}",
                account=MM_ACCOUNT, symbol=symbol, side=side,
                order_type=OrderType.LIMIT, qty=20, limit_price=price), ts)

    def on_tick(self, tick: Tick) -> None:
        accepted = self.gateway.on_tick(tick)
        if accepted is None:
            return
        self.metrics.ticks_processed += 1
        self._refresh_mm_quotes(tick.symbol, tick.ts)
        fills = self.books[tick.symbol].on_trade_price(tick.price, tick.ts)
        self._process_fills(fills)
        self._run_strategy(tick.symbol)
        if self.risk.check_daily_loss(self.portfolio, self.marks(),
                                       self.start_cash):
            self._kill_switch(tick.ts)

    def _run_strategy(self, symbol: str) -> None:
        bars = self.gateway.completed_bars(symbol)
        if len(bars) == self._last_bar_count[symbol]:
            return
        self._last_bar_count[symbol] = len(bars)
        bar = bars[-1]
        order = self.strategies[symbol].on_bar(
            bar, self.portfolio.position(symbol).qty)
        if order is not None:
            self.submit(order, bar.start)

    def _kill_switch(self, ts: datetime) -> None:
        if self._kill_handled:
            return
        self._kill_handled = True
        for order in list(self.orders.values()):
            if order.is_open and order.account == STRATEGY_ACCOUNT:
                self.cancel(order.client_order_id, ts)
        for strategy in self.strategies.values():
            strategy.stop()
        # Flatten all positions at market (risk-bypass liquidation orders).
        for symbol, pos in list(self.portfolio.positions.items()):
            if pos.qty:
                self.submit(Order(
                    client_order_id=f"KILL-FLATTEN-{symbol}",
                    account=STRATEGY_ACCOUNT, symbol=symbol,
                    side=Side.SELL if pos.qty > 0 else Side.BUY,
                    order_type=OrderType.MARKET, qty=abs(pos.qty)),
                    ts, bypass_risk=True)
        log.warning("kill switch: strategies stopped, orders cancelled, "
                    "positions flattened")

    # -- simulated day -----------------------------------------------------
    def run_simulated_day(self, minutes: int = 390, ticks_per_minute: int = 20,
                          start: datetime | None = None,
                          disconnect_at_minute: int | None = 120) -> dict:
        """Run one simulated session. Default start: a Monday 14:30 UTC
        (Chicago morning session). Includes one feed disconnect/reconnect
        with gap backfill unless disabled."""
        ts = start or datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc)  # Monday
        for strategy in self.strategies.values():
            strategy.start()
        step = timedelta(seconds=60 / ticks_per_minute)
        for minute in range(minutes):
            if disconnect_at_minute is not None and minute == disconnect_at_minute:
                self.gateway.disconnect()
                log.warning("feed disconnected (simulated) at minute %d", minute)
            if disconnect_at_minute is not None and minute == disconnect_at_minute + 3:
                recovered = self.gateway.reconnect(self.feed)
                log.warning("feed reconnected, backfilled %d ticks", len(recovered))
            for _ in range(ticks_per_minute):
                for symbol, spec in self.specs.items():
                    if not spec.is_open(ts):
                        continue
                    tick = self.feed.next_tick(symbol, ts)
                    self.on_tick(tick)
                ts += step
            self.equity_curve.append({
                "ts": ts.isoformat(),
                "equity": round(self.portfolio.equity(self.marks()), 2)})
        self.gateway.flush_bars()
        return self.report()

    def report(self) -> dict:
        marks = self.marks()
        return {
            "disclaimer": "Simulated market, paper trading only. No real orders, "
                          "no employer code/data/strategies, not investment advice.",
            "portfolio": self.portfolio.snapshot(marks),
            "marks": marks,
            "feed_stats": vars(self.gateway.stats),
            "metrics": self.metrics.snapshot(),
            "risk_events": self.risk.events,
            "kill_switch": self.risk.killed,
            "strategy_signals": {s: st.signals
                                 for s, st in self.strategies.items()},
            "equity_curve": self.equity_curve,
            "orders": [
                {"client_order_id": o.client_order_id, "account": o.account,
                 "symbol": o.symbol, "side": o.side.value,
                 "type": o.order_type.value, "qty": o.qty,
                 "filled": o.filled_qty, "state": o.state.value,
                 "avg_fill_price": round(o.avg_fill_price, 4),
                 "reject_reason": o.reject_reason}
                for o in self.orders.values() if o.account != MM_ACCOUNT],
        }
