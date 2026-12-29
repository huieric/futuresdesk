"""CLI: run a simulated trading day, emit JSON report + HTML dashboard."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .dashboard import render_dashboard
from .engine import TradingSystem


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="futuresdesk",
        description="Simulated overseas futures trading system (paper only).")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run-day", help="run one simulated trading day")
    run.add_argument("--minutes", type=int, default=390)
    run.add_argument("--ticks-per-minute", type=int, default=20)
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--out", default="out")
    run.add_argument("--no-disconnect", action="store_true",
                     help="skip the simulated feed disconnect/backfill")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    system = TradingSystem(seed=args.seed,
                           journal_path=str(out / "journal.jsonl"))
    report = system.run_simulated_day(
        minutes=args.minutes, ticks_per_minute=args.ticks_per_minute,
        disconnect_at_minute=None if args.no_disconnect else 120)
    (out / "report.json").write_text(json.dumps(report, indent=2),
                                     encoding="utf-8")
    (out / "dashboard.html").write_text(render_dashboard(report),
                                        encoding="utf-8")
    p, m = report["portfolio"], report["metrics"]
    print(f"equity {p['equity']:,.2f}  realized {p['realized_pnl']:,.2f}  "
          f"unrealized {p['unrealized_pnl']:,.2f}  fees {p['fees_paid']:,.2f}")
    print(f"ticks {m['ticks_processed']:,}  orders {m['orders_submitted']}  "
          f"rejected {m['orders_rejected']}  fills {m['fills']}")
    print(f"wrote {out}/report.json, {out}/dashboard.html, {out}/journal.jsonl")
    print("Simulated market / paper trading only — not investment advice.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
