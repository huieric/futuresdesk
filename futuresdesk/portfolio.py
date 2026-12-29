"""Positions, PnL and margin accounting (futures-style, marked to market)."""
from __future__ import annotations

from dataclasses import dataclass, field

from .contracts import ContractSpec
from .oms import Side


@dataclass
class Position:
    symbol: str
    qty: int = 0               # signed contracts
    avg_price: float = 0.0
    realized_pnl: float = 0.0

    def apply(self, side: Side, qty: int, price: float,
              spec: ContractSpec) -> float:
        """Apply a fill; returns realized PnL from this fill."""
        signed = side.sign * qty
        realized = 0.0
        if self.qty == 0 or (self.qty > 0) == (signed > 0):
            total = self.avg_price * abs(self.qty) + price * qty
            self.qty += signed
            self.avg_price = total / abs(self.qty) if self.qty else 0.0
        else:
            closing = min(qty, abs(self.qty))
            direction = 1 if self.qty > 0 else -1
            realized = (price - self.avg_price) * direction * closing \
                * spec.multiplier
            self.realized_pnl += realized
            self.qty += signed
            if self.qty == 0:
                self.avg_price = 0.0
            elif (self.qty > 0) != (direction > 0):
                self.avg_price = price  # flipped through zero
        return realized

    def unrealized(self, mark: float, spec: ContractSpec) -> float:
        if self.qty == 0:
            return 0.0
        return (mark - self.avg_price) * self.qty * spec.multiplier


@dataclass
class Portfolio:
    specs: dict[str, ContractSpec]
    cash: float = 250_000.0
    positions: dict[str, Position] = field(default_factory=dict)
    fees_paid: float = 0.0
    fee_per_contract: float = 2.50

    def position(self, symbol: str) -> Position:
        return self.positions.setdefault(symbol, Position(symbol))

    def apply_fill(self, symbol: str, side: Side, qty: int, price: float) -> None:
        spec = self.specs[symbol]
        realized = self.position(symbol).apply(side, qty, price, spec)
        fee = self.fee_per_contract * qty
        self.fees_paid += fee
        self.cash += realized - fee

    def unrealized_pnl(self, marks: dict[str, float]) -> float:
        return sum(p.unrealized(marks.get(s, p.avg_price), self.specs[s])
                   for s, p in self.positions.items())

    def realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self.positions.values())

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + self.unrealized_pnl(marks)

    def margin_used(self, marks: dict[str, float]) -> float:
        total = 0.0
        for symbol, pos in self.positions.items():
            if pos.qty:
                mark = marks.get(symbol, pos.avg_price)
                total += self.specs[symbol].margin_required(mark, pos.qty)
        return total

    def snapshot(self, marks: dict[str, float]) -> dict:
        return {
            "cash": round(self.cash, 2),
            "realized_pnl": round(self.realized_pnl(), 2),
            "unrealized_pnl": round(self.unrealized_pnl(marks), 2),
            "fees_paid": round(self.fees_paid, 2),
            "equity": round(self.equity(marks), 2),
            "margin_used": round(self.margin_used(marks), 2),
            "positions": {
                s: {"qty": p.qty, "avg_price": round(p.avg_price, 4),
                    "realized_pnl": round(p.realized_pnl, 2)}
                for s, p in self.positions.items() if p.qty or p.realized_pnl
            },
        }
