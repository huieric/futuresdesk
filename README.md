# FuturesDesk — simulated overseas futures trading system

A clean-room, personal open-source model of an automated futures trading
stack: market-data gateway, matching engine, order management, pre-trade
risk, strategy layer, event journal with recovery, and monitoring.
Pure Python 3.12 standard library, zero dependencies.

> **Disclaimer — read first.** This is a **simulated market with paper
> trading only**. It contains **no employer code, data, or strategies**, it
> never connects to a broker or exchange, and it **never places real
> orders**. Contract specs (`SIM-ES`, `SIM-GC`, `SIM-CL`) are fictional.
> Nothing here is investment advice, and simulated PnL says nothing about
> real-world returns. The reference strategy loses money in the demo run
> below — that is the honest, expected result for a naive EMA crossover on
> a random walk, and it exists to exercise the plumbing, not to make money.

## Why this shape

A backtester answers "what would this signal have done?" A trading system
has to answer harder questions: What happens when the feed drops? When an
order is submitted twice? When margin runs out, a fat-finger price arrives,
or the day's loss limit is hit mid-session? FuturesDesk is built around
those failure modes:

- **Feed gateway** — seeded simulated feed with per-instrument sequence
  numbers; tick cleaning (duplicates, bad ticks), 1-minute bar aggregation,
  data-quality stats, and **disconnect/reconnect with sequence-gap
  detection and backfill** from the feed journal.
- **Session calendar** — contract specs with tick size, multiplier, margin
  rate, exchange timezone, day/night sessions, daily break and weekend
  close (`zoneinfo`-based).
- **Matching engine** — price-time priority limit order book per
  instrument; market / limit / stop orders; partial fills; resting-price
  execution; stop triggering on trade price; IOC semantics for unfilled
  market remainders. A simulated market maker refreshes two-sided quotes
  around the last price so strategy orders meet real book liquidity.
- **OMS** — full order lifecycle state machine
  (`NEW → ACCEPTED → PARTIALLY_FILLED → FILLED / CANCELLED / REJECTED`),
  **client-order-ID idempotency** (duplicate submission is a no-op),
  cancel handling.
- **Risk engine** — pre-trade checks: max order qty, projected max
  position, **margin check** against equity utilization, **price collar**
  (fat-finger protection), and a **daily-loss kill switch** that stops
  strategies, cancels open orders, and flattens positions at market.
- **Portfolio** — futures-style accounting: signed positions, average
  price, realized/unrealized PnL with contract multipliers, fees, margin
  usage, mark-to-market equity.
- **Strategy layer** — EMA-crossover trend follower per instrument with
  start/stop and parameters. Strategies only submit orders through
  risk + OMS; there is no direct-fill path. A rejected signal is not
  retried until it flips (no order spam).
- **Journal & recovery** — append-only JSONL event journal
  (orders / rejects / cancels / fills). Portfolio state can be rebuilt by
  replay; a test kills the system and verifies the recovered snapshot is
  identical.
- **Monitoring** — metrics snapshot (ticks/sec, orders, rejects, fills),
  structured logging, JSON report, and a self-contained HTML dashboard
  (equity curve, positions, orders, risk events, feed stats).

## Architecture

```
                 ┌──────────────────── TradingSystem ────────────────────┐
                 │                                                       │
 SimulatedFeed ─►│ FeedGateway ──bars──► Strategy ──orders──► Risk ──┐   │
 (seeded ticks,  │  clean/dedupe        (EMA cross)      pre-trade   │   │
  seq numbers,   │  gap detect +            ▲              checks    ▼   │
  journal)       │  backfill                │                   OMS / Book │
                 │      │              positions               matching  │
                 │      ▼                   │                      │     │
                 │  last price ──► MM quotes│                      ▼     │
                 │      │                   └──── Portfolio ◄── fills    │
                 │      ▼                          │  PnL/margin        │
                 │  kill-switch check ◄────────────┘                     │
                 │                                                       │
                 │  Journal (JSONL) ◄── every order/reject/cancel/fill   │
                 │  Metrics + report.json + dashboard.html               │
                 └───────────────────────────────────────────────────────┘
```

## Quick start

```bash
cd futuresdesk
python3 -m futuresdesk run-day --out out/     # one simulated session
python3 -m unittest discover -s tests -v      # 16 tests
python3 scripts/benchmark.py                  # throughput benchmark
```

`run-day` simulates a 390-minute session across three contracts
(20 ticks/minute/instrument), including one feed disconnect with gap
backfill at minute 120 (`--no-disconnect` to skip). It writes
`out/report.json`, `out/dashboard.html`, and `out/journal.jsonl`.

## Measured results (2026-12-29, Linux x86_64, 4 vCPU, Python 3.12.3)

Demo simulated day (seed 42, start equity 250,000):

| Metric | Value |
|---|---|
| Ticks processed | 23,220 |
| Strategy orders / fills | 12 / 12 (36 contracts) |
| Feed disconnects / gaps / backfilled ticks | 1 / 3 / 180 |
| Realized PnL | **−5,050** (fees 90) |
| Kill switch | **Tripped** at 5,060 drawdown vs 5,000 limit; positions flattened, final equity 244,860 |

The kill switch firing is the demo working as designed: the naive strategy
bled into the daily loss limit and the risk engine shut it down and
flattened, instead of letting it ride.

Benchmark (`python3 scripts/benchmark.py`):

```
order book: 200,000 orders (100,000 fills) in 0.51s = 389,953 orders/sec
simulated day: 390 min, 23,220 ticks in 0.48s = 48,756 ticks/sec end-to-end
(feed+cleaning+bars+MM quotes+matching+risk+strategy)
```

Single process, single thread, in-memory (journal file I/O excluded from
the benchmark; the `run-day` report's ticks/sec includes it). These are
honest single-machine numbers for a clarity-first Python implementation,
not a claim about production HFT throughput.

## Tests

16 tests, all passing, covering: price-time priority, partial fills,
non-crossing limits, stop triggering, cancel, idempotent submission,
max-qty / price-collar / margin rejects, kill-switch flattening, session
calendar (weekend, daily break, night session), tick rounding and margin
math, disconnect gap backfill, duplicate/bad-tick cleaning, journal
recovery state equality, and report shape.

## Design decisions

- **Simulated market maker instead of fill-at-last-price.** Strategy orders
  cross a real book with spread and finite depth, so partial fills and
  price improvement are exercised, not assumed away.
- **Idempotency at the OMS boundary.** Client order IDs are the dedupe
  key; a retry after a timeout returns the original order.
- **Risk before the book, kill switch above the strategy.** Strategies
  cannot bypass checks, and liquidation orders are the only risk-bypass
  path, clearly labeled `KILL-FLATTEN-*`.
- **Journal as source of truth.** State recovery is replay, tested for
  exact snapshot equality.
- **No retry spam.** A risk-rejected signal waits for a flip; real systems
  that resubmit every bar get throttled or banned.

## Honest limitations

- Single process, single thread, in-memory books; no networking, no FIX,
  no broker/exchange connectivity of any kind.
- Simulated feed is a seeded random walk — useless for strategy research.
- Market maker is a single two-sided quote, not a realistic depth model;
  no queue position, latency, or slippage beyond spread crossing.
- Margin model is a flat rate on notional (no SPAN, no variation-margin
  settlement cycle, no contract expiry/roll).
- Session calendar approximates holidays as weekends only.
- Recovery replays portfolio state; open-order recovery across restart is
  journaled but not yet re-booked.

## Layout

```
futuresdesk/
  contracts.py   contract specs + session calendar
  feed.py        simulated feed, gateway cleaning, bars, backfill
  oms.py         order lifecycle + price-time priority book
  risk.py        pre-trade checks + kill switch
  portfolio.py   positions, PnL, margin
  strategy.py    EMA crossover strategy
  journal.py     append-only journal + recovery replay
  engine.py      system orchestration, simulated day, metrics
  dashboard.py   self-contained HTML report
  cli.py         run-day command
tests/           16 unittest cases
scripts/         benchmark.py
```

MIT licensed. Simulated/paper trading only — not investment advice.
