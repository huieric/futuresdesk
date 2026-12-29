"""Append-only event journal with state recovery by replay."""
from __future__ import annotations

import json
from pathlib import Path

from .contracts import ContractSpec
from .oms import Side
from .portfolio import Portfolio


class Journal:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.events: list[dict] = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: dict) -> None:
        self.events.append(event)
        if self.path:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event) + "\n")

    @staticmethod
    def load(path: str | Path) -> list[dict]:
        return [json.loads(line) for line in
                Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def recover_portfolio(events: list[dict], specs: dict[str, ContractSpec],
                      account: str, start_cash: float = 250_000.0) -> Portfolio:
    """Rebuild portfolio state by replaying journaled fills for an account."""
    portfolio = Portfolio(specs, cash=start_cash)
    for event in events:
        if event.get("type") != "FILL":
            continue
        if event["aggressor_account"] == account:
            portfolio.apply_fill(event["symbol"], Side(event["aggressor_side"]),
                                 event["qty"], event["price"])
        elif event["resting_account"] == account:
            portfolio.apply_fill(event["symbol"],
                                 Side(event["aggressor_side"]).opposite,
                                 event["qty"], event["price"])
    return portfolio
