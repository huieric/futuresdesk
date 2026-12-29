"""Pre-trade risk checks and daily-loss kill switch."""
from __future__ import annotations

from dataclasses import dataclass, field

from .contracts import ContractSpec
from .oms import Order, OrderType, Side
from .portfolio import Portfolio


@dataclass
class RiskLimits:
    max_order_qty: int = 10
    max_position_qty: int = 20
    price_collar_pct: float = 0.02     # reject limit >2% away from last
    daily_loss_limit: float = 5_000.0
    max_margin_utilization: float = 0.80


@dataclass
class RiskEngine:
    specs: dict[str, ContractSpec]
    limits: RiskLimits = field(default_factory=RiskLimits)
    killed: bool = False
    events: list[dict] = field(default_factory=list)
    rejects: int = 0

    def _reject(self, order: Order, reason: str) -> str:
        self.rejects += 1
        self.events.append({"type": "REJECT", "client_order_id": order.client_order_id,
                            "symbol": order.symbol, "reason": reason})
        return reason

    def check(self, order: Order, portfolio: Portfolio,
              marks: dict[str, float]) -> str | None:
        """Return reject reason, or None if the order may proceed."""
        spec = self.specs[order.symbol]
        if self.killed:
            return self._reject(order, "kill switch active (daily loss limit)")
        if order.qty <= 0:
            return self._reject(order, "qty must be positive")
        if order.qty > self.limits.max_order_qty:
            return self._reject(
                order, f"order qty {order.qty} > max {self.limits.max_order_qty}")
        projected = portfolio.position(order.symbol).qty + order.side.sign * order.qty
        if abs(projected) > self.limits.max_position_qty:
            return self._reject(
                order, f"projected position {projected} exceeds "
                       f"max {self.limits.max_position_qty}")
        last = marks.get(order.symbol)
        if last and order.order_type is OrderType.LIMIT and order.limit_price:
            if abs(order.limit_price / last - 1) > self.limits.price_collar_pct:
                return self._reject(
                    order, f"limit price {order.limit_price} outside "
                           f"{self.limits.price_collar_pct:.0%} collar of last {last}")
        ref_price = order.limit_price or last or spec.start_price
        add_margin = spec.margin_required(ref_price, order.qty)
        equity = portfolio.equity(marks)
        if equity <= 0 or (portfolio.margin_used(marks) + add_margin) \
                > equity * self.limits.max_margin_utilization:
            return self._reject(order, "insufficient margin")
        return None

    def check_daily_loss(self, portfolio: Portfolio,
                         marks: dict[str, float], start_equity: float) -> bool:
        """Trip kill switch if equity fell beyond the daily loss limit."""
        if self.killed:
            return True
        drawdown = start_equity - portfolio.equity(marks)
        if drawdown >= self.limits.daily_loss_limit:
            self.killed = True
            self.events.append({"type": "KILL_SWITCH",
                                "drawdown": round(drawdown, 2),
                                "limit": self.limits.daily_loss_limit})
            return True
        return False
