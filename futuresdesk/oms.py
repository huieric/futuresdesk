"""Order management: lifecycle state machine + price-time priority book."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderType(Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class OrderState(Enum):
    NEW = "NEW"
    ACCEPTED = "ACCEPTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


TERMINAL = {OrderState.FILLED, OrderState.CANCELLED, OrderState.REJECTED}

_id_counter = itertools.count(1)


@dataclass
class Order:
    client_order_id: str
    account: str
    symbol: str
    side: Side
    order_type: OrderType
    qty: int
    limit_price: float | None = None
    stop_price: float | None = None
    filled_qty: int = 0
    avg_fill_price: float = 0.0
    state: OrderState = OrderState.NEW
    reject_reason: str = ""
    exchange_id: int = field(default_factory=lambda: next(_id_counter))
    seq: int = 0  # arrival sequence for time priority, set by book

    @property
    def remaining(self) -> int:
        return self.qty - self.filled_qty

    @property
    def is_open(self) -> bool:
        return self.state not in TERMINAL

    def apply_fill(self, qty: int, price: float) -> None:
        total = self.avg_fill_price * self.filled_qty + price * qty
        self.filled_qty += qty
        self.avg_fill_price = total / self.filled_qty
        self.state = (OrderState.FILLED if self.remaining == 0
                      else OrderState.PARTIALLY_FILLED)


@dataclass
class Fill:
    symbol: str
    price: float
    qty: int
    ts: datetime
    aggressor_id: str   # client_order_id
    resting_id: str
    aggressor_account: str
    resting_account: str
    aggressor_side: Side


class OrderBook:
    """Price-time priority limit order book for one instrument."""

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.bids: list[Order] = []
        self.asks: list[Order] = []
        self.stops: list[Order] = []
        self.last_price: float | None = None
        self._arrival = itertools.count(1)

    def _side_list(self, side: Side) -> list[Order]:
        return self.bids if side is Side.BUY else self.asks

    def best(self, side: Side) -> Order | None:
        resting = [o for o in self._side_list(side) if o.is_open and o.remaining > 0]
        if not resting:
            return None
        if side is Side.BUY:   # highest bid, earliest first
            return min(resting, key=lambda o: (-o.limit_price, o.seq))
        return min(resting, key=lambda o: (o.limit_price, o.seq))

    def add(self, order: Order, ts: datetime) -> list[Fill]:
        """Match incoming order; rest any unfilled limit remainder."""
        order.seq = next(self._arrival)
        if order.order_type is OrderType.STOP:
            order.state = OrderState.ACCEPTED
            self.stops.append(order)
            return self._check_stops(ts)
        fills = self._match(order, ts)
        if order.remaining > 0 and order.order_type is OrderType.LIMIT:
            order.state = (OrderState.PARTIALLY_FILLED if order.filled_qty
                           else OrderState.ACCEPTED)
            self._side_list(order.side).append(order)
        elif order.remaining > 0 and order.order_type is OrderType.MARKET:
            # No liquidity left: cancel remainder (IOC semantics).
            order.state = (OrderState.PARTIALLY_FILLED if order.filled_qty
                           else OrderState.CANCELLED)
            if order.filled_qty:
                order.state = OrderState.CANCELLED
        fills += self._check_stops(ts)
        return fills

    def _crosses(self, order: Order, resting: Order) -> bool:
        if order.order_type is OrderType.MARKET:
            return True
        if order.side is Side.BUY:
            return order.limit_price >= resting.limit_price
        return order.limit_price <= resting.limit_price

    def _match(self, order: Order, ts: datetime) -> list[Fill]:
        fills: list[Fill] = []
        while order.remaining > 0:
            resting = self.best(order.side.opposite)
            if resting is None or not self._crosses(order, resting):
                break
            qty = min(order.remaining, resting.remaining)
            price = resting.limit_price  # resting price (price improvement)
            order.apply_fill(qty, price)
            resting.apply_fill(qty, price)
            self.last_price = price
            fills.append(Fill(self.symbol, price, qty, ts,
                              order.client_order_id, resting.client_order_id,
                              order.account, resting.account, order.side))
            if resting.remaining == 0:
                self._side_list(resting.side).remove(resting)
        return fills

    def _check_stops(self, ts: datetime) -> list[Fill]:
        fills: list[Fill] = []
        if self.last_price is None:
            return fills
        triggered = [o for o in self.stops if o.is_open and (
            (o.side is Side.BUY and self.last_price >= o.stop_price) or
            (o.side is Side.SELL and self.last_price <= o.stop_price))]
        for order in triggered:
            self.stops.remove(order)
            order.order_type = OrderType.MARKET
            order.seq = next(self._arrival)
            fills += self._match(order, ts)
            if order.remaining > 0:
                order.state = OrderState.CANCELLED
        return fills

    def on_trade_price(self, price: float, ts: datetime) -> list[Fill]:
        """Feed last price update; may trigger resting stops."""
        self.last_price = price
        return self._check_stops(ts)

    def cancel(self, order: Order) -> bool:
        if not order.is_open:
            return False
        for lst in (self.bids, self.asks, self.stops):
            if order in lst:
                lst.remove(order)
        order.state = OrderState.CANCELLED
        return True

    def open_orders(self) -> list[Order]:
        return [o for o in self.bids + self.asks + self.stops if o.is_open]
