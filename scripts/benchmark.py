"""Benchmark: order-book matching throughput and end-to-end tick processing.

Usage: python3 scripts/benchmark.py [--orders 200000] [--minutes 390]
"""
import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from futuresdesk.engine import TradingSystem
from futuresdesk.oms import Order, OrderBook, OrderType, Side

TS = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)


def bench_book(n_orders: int) -> None:
    book = OrderBook("SIM-ES")
    start = time.perf_counter()
    fills = 0
    for i in range(n_orders // 2):
        price = 5400.0 + (i % 40) * 0.25
        book.add(Order(f"mm-{i}", "SIM-MM", "SIM-ES", Side.SELL,
                       OrderType.LIMIT, 5, limit_price=price), TS)
        fills += len(book.add(Order(f"tk-{i}", "STRATEGY", "SIM-ES", Side.BUY,
                                    OrderType.MARKET, 5), TS))
    elapsed = time.perf_counter() - start
    print(f"order book: {n_orders:,} orders ({fills:,} fills) in "
          f"{elapsed:.2f}s = {n_orders / elapsed:,.0f} orders/sec")


def bench_day(minutes: int) -> None:
    system = TradingSystem(seed=42)
    start = time.perf_counter()
    report = system.run_simulated_day(minutes=minutes)
    elapsed = time.perf_counter() - start
    ticks = report["metrics"]["ticks_processed"]
    print(f"simulated day: {minutes} min, {ticks:,} ticks in {elapsed:.2f}s "
          f"= {ticks / elapsed:,.0f} ticks/sec end-to-end "
          f"(feed+cleaning+bars+MM quotes+matching+risk+strategy)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--orders", type=int, default=200_000)
    parser.add_argument("--minutes", type=int, default=390)
    args = parser.parse_args()
    bench_book(args.orders)
    bench_day(args.minutes)
