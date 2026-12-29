"""FuturesDesk tests: matching, risk, sessions, journal recovery, feed gaps."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from futuresdesk.contracts import CONTRACTS
from futuresdesk.engine import TradingSystem
from futuresdesk.journal import Journal, recover_portfolio
from futuresdesk.oms import Order, OrderBook, OrderState, OrderType, Side
from futuresdesk.risk import RiskLimits

TS = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)  # Monday


def order(cid, side, qty, otype=OrderType.LIMIT, price=None, stop=None,
          account="STRATEGY", symbol="SIM-ES"):
    return Order(client_order_id=cid, account=account, symbol=symbol,
                 side=side, order_type=otype, qty=qty,
                 limit_price=price, stop_price=stop)


class TestMatching(unittest.TestCase):
    def test_price_time_priority(self):
        book = OrderBook("SIM-ES")
        book.add(order("a1", Side.SELL, 5, price=100.0, account="MM"), TS)
        book.add(order("a2", Side.SELL, 5, price=99.0, account="MM"), TS)
        book.add(order("a3", Side.SELL, 5, price=99.0, account="MM"), TS)
        fills = book.add(order("b1", Side.BUY, 7, OrderType.MARKET), TS)
        # Best price first (99), then time priority a2 before a3.
        self.assertEqual([f.resting_id for f in fills], ["a2", "a3"])
        self.assertEqual([f.qty for f in fills], [5, 2])
        self.assertTrue(all(f.price == 99.0 for f in fills))

    def test_partial_fill_and_rest(self):
        book = OrderBook("SIM-ES")
        book.add(order("a1", Side.SELL, 3, price=100.0, account="MM"), TS)
        buy = order("b1", Side.BUY, 10, price=100.0)
        fills = book.add(buy, TS)
        self.assertEqual(sum(f.qty for f in fills), 3)
        self.assertEqual(buy.state, OrderState.PARTIALLY_FILLED)
        self.assertEqual(buy.remaining, 7)
        self.assertIn(buy, book.open_orders())

    def test_limit_no_cross_rests(self):
        book = OrderBook("SIM-ES")
        book.add(order("a1", Side.SELL, 5, price=101.0, account="MM"), TS)
        buy = order("b1", Side.BUY, 5, price=100.0)
        self.assertEqual(book.add(buy, TS), [])
        self.assertEqual(buy.state, OrderState.ACCEPTED)

    def test_stop_triggers_on_trade_price(self):
        book = OrderBook("SIM-ES")
        book.add(order("a1", Side.SELL, 5, price=105.0, account="MM"), TS)
        stop = order("s1", Side.BUY, 2, OrderType.STOP, stop=105.0)
        self.assertEqual(book.add(stop, TS), [])
        fills = book.on_trade_price(105.0, TS)
        self.assertEqual(len(fills), 1)
        self.assertEqual(stop.state, OrderState.FILLED)

    def test_cancel(self):
        book = OrderBook("SIM-ES")
        resting = order("a1", Side.SELL, 5, price=100.0, account="MM")
        book.add(resting, TS)
        self.assertTrue(book.cancel(resting))
        self.assertEqual(resting.state, OrderState.CANCELLED)
        self.assertFalse(book.cancel(resting))


class TestRiskAndOms(unittest.TestCase):
    def setUp(self):
        self.system = TradingSystem(seed=1)
        # Seed a mark + MM liquidity via one tick.
        tick = self.system.feed.next_tick("SIM-ES", TS)
        self.system.on_tick(tick)
        self.last = self.system.gateway.last_price["SIM-ES"]

    def test_idempotent_submission(self):
        o = order("dup-1", Side.BUY, 1, OrderType.MARKET)
        first = self.system.submit(o, TS)
        fills_after_first = self.system.metrics.fills
        again = self.system.submit(
            order("dup-1", Side.BUY, 1, OrderType.MARKET), TS)
        self.assertIs(first, again)
        self.assertEqual(self.system.metrics.fills, fills_after_first)
        self.assertEqual(self.system.portfolio.position("SIM-ES").qty, 1)

    def test_max_order_qty_reject(self):
        o = self.system.submit(order("big", Side.BUY, 999, OrderType.MARKET), TS)
        self.assertEqual(o.state, OrderState.REJECTED)
        self.assertIn("max", o.reject_reason)

    def test_price_collar_reject(self):
        o = self.system.submit(
            order("fat", Side.BUY, 1, price=self.last * 1.10), TS)
        self.assertEqual(o.state, OrderState.REJECTED)
        self.assertIn("collar", o.reject_reason)

    def test_margin_reject(self):
        poor = TradingSystem(seed=1, start_cash=1_000.0)
        tick = poor.feed.next_tick("SIM-ES", TS)
        poor.on_tick(tick)
        o = poor.submit(order("m1", Side.BUY, 2, OrderType.MARKET), TS)
        self.assertEqual(o.state, OrderState.REJECTED)
        self.assertIn("margin", o.reject_reason)

    def test_kill_switch_flattens(self):
        system = TradingSystem(
            seed=1, risk_limits=RiskLimits(daily_loss_limit=1.0))
        tick = system.feed.next_tick("SIM-ES", TS)
        system.on_tick(tick)
        system.submit(order("k1", Side.BUY, 2, OrderType.MARKET), TS)
        self.assertEqual(system.portfolio.position("SIM-ES").qty, 2)
        # Force a mark far below entry, then a tick triggers loss check.
        system.gateway.last_price["SIM-ES"] = tick.price - 100
        tick2 = system.feed.next_tick("SIM-GC", TS)
        system.on_tick(tick2)
        self.assertTrue(system.risk.killed)
        self.assertEqual(system.portfolio.position("SIM-ES").qty, 0)
        rejected = system.submit(order("k2", Side.BUY, 1, OrderType.MARKET), TS)
        self.assertEqual(rejected.state, OrderState.REJECTED)


class TestSessions(unittest.TestCase):
    def test_weekend_and_night_session(self):
        spec = CONTRACTS["SIM-ES"]  # America/Chicago, 17:00-16:00 session
        saturday = datetime(2026, 12, 26, 15, 0, tzinfo=timezone.utc)
        self.assertFalse(spec.is_open(saturday))
        monday_morning = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
        self.assertTrue(spec.is_open(monday_morning))  # 09:00 Chicago
        # Daily break 16:00-17:00 Chicago = 22:00-23:00 UTC (CST).
        break_time = datetime(2026, 12, 28, 22, 30, tzinfo=timezone.utc)
        self.assertFalse(spec.is_open(break_time))
        night = datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc)
        self.assertTrue(spec.is_open(night))  # 20:00 Chicago night session

    def test_tick_rounding_and_margin(self):
        spec = CONTRACTS["SIM-ES"]
        self.assertEqual(spec.round_to_tick(5400.13), 5400.25)
        self.assertAlmostEqual(spec.margin_required(5400, 2),
                               5400 * 50 * 2 * 0.08)


class TestFeedAndRecovery(unittest.TestCase):
    def test_disconnect_gap_backfill(self):
        system = TradingSystem(seed=7)
        ts = TS
        from datetime import timedelta
        for _ in range(10):
            system.on_tick(system.feed.next_tick("SIM-ES", ts))
            ts += timedelta(seconds=3)
        system.gateway.disconnect()
        dropped = [system.feed.next_tick("SIM-ES", ts + timedelta(seconds=3 * i))
                   for i in range(5)]
        for tick in dropped:
            self.assertIsNone(system.gateway.on_tick(tick))
        recovered = system.gateway.reconnect(system.feed)
        self.assertEqual(len(recovered), 5)
        self.assertEqual(system.gateway.stats.backfilled, 5)
        self.assertEqual(system.gateway.last_seq["SIM-ES"],
                         system.feed.seq["SIM-ES"])

    def test_duplicate_and_bad_tick_cleaning(self):
        system = TradingSystem(seed=7)
        tick = system.feed.next_tick("SIM-ES", TS)
        self.assertIsNotNone(system.gateway.on_tick(tick))
        self.assertIsNone(system.gateway.on_tick(tick))  # duplicate seq
        self.assertEqual(system.gateway.stats.duplicates, 1)

    def test_journal_recovery_rebuilds_state(self):
        system = TradingSystem(seed=3)
        report = system.run_simulated_day(minutes=90, disconnect_at_minute=30)
        recovered = recover_portfolio(system.journal.events, system.specs,
                                      "STRATEGY", start_cash=system.start_cash)
        marks = system.marks()
        self.assertEqual(recovered.snapshot(marks),
                         system.portfolio.snapshot(marks))
        self.assertGreater(report["metrics"]["fills"], 0)

    def test_simulated_day_report_shape(self):
        system = TradingSystem(seed=42)
        report = system.run_simulated_day(minutes=120)
        self.assertIn("paper trading", report["disclaimer"])
        self.assertEqual(len(report["equity_curve"]), 120)
        self.assertGreater(report["metrics"]["ticks_processed"], 0)


if __name__ == "__main__":
    unittest.main()
