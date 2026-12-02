"""Sổ lệnh giả lập trong bộ nhớ, chưa tích hợp tiền/chứng khoán (account.py làm việc đó).

Mọi lần nhận/sửa/hủy đều qua bộ kiểm tra quy định (rules.py).
Thời gian do nơi gọi cấp để dùng chung trực tiếp và phát lại. Một sổ thuộc
một tài khoản/phòng; không dùng chung sổ giữa hai nguồn.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from enum import Enum
from fractions import Fraction

from src.data.schema import DailyInfo, Exchange, Session
from src.finance import rules
from src.finance.calendar import TradingCalendar
from src.finance.rules import OrderSide, OrderType, RuleIssue


class OrderStatus(str, Enum):
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class OrderError(ValueError):
    def __init__(self, *issues: RuleIssue):
        self.issues = issues
        super().__init__("; ".join(issue.message for issue in issues))


def fail(code: str, message: str) -> None:
    raise OrderError(RuleIssue(code, message))


# Kết quả đợt định kỳ do nguồn gửi tới chậm vài giây sau giờ kết thúc đợt (dữ liệu SSI thật
# 09/11/2026: lần khớp ATO mang giờ sàn 09:15:00.031 tới máy lúc 09:15:04.8). Lệnh còn chờ kết quả
# đợt nên chưa bị dọn ngay ở mốc kết thúc phiên mà sau khoảng chờ này. Trong khoảng chờ không có
# khớp liên tục cho các lệnh đó (xem khớp định kỳ trong matching.py).
AUCTION_RESULT_GRACE = timedelta(minutes=2)


def _plus(moment: time, delta: timedelta) -> time:
    return (datetime.combine(datetime.min, moment) + delta).time()


def expiry_cutoff(order: "Order") -> time:
    """Giờ lệnh hết hiệu lực trong ngày đặt (đã cộng khoảng chờ kết quả đợt định kỳ).

    - ATO: sau đợt mở cửa 09:15. - PLO: sau phiên sau giờ 15:00.
    - UPCoM: hết phiên liên tục 15:00 (không có đợt định kỳ).
    - LO/ATC/MTL đã chuyển LO ở HOSE, HNX: sau đợt đóng cửa 14:45.
    """
    if order.order_type == OrderType.ATO:
        return _plus(time(9, 15), AUCTION_RESULT_GRACE)
    if order.order_type == OrderType.PLO:
        return _plus(time(15), AUCTION_RESULT_GRACE)
    if order.exchange == Exchange.UPCOM:
        return time(15)
    return _plus(time(14, 45), AUCTION_RESULT_GRACE)


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    exchange: Exchange
    side: OrderSide
    order_type: OrderType
    quantity: int
    price: int | None = None

    def __deepcopy__(self, memo):
        return self  # bất biến: dùng chung khi SimAccount chép sâu tài khoản (xem Order.__deepcopy__)


@dataclass(frozen=True)
class Rejection:
    request: OrderRequest
    time: datetime
    issues: tuple[RuleIssue, ...]

    def __deepcopy__(self, memo):
        return self  # bất biến


@dataclass(frozen=True)
class Fill:
    price: int
    quantity: int
    time: datetime

    def __deepcopy__(self, memo):
        return self  # bất biến


@dataclass(frozen=True)
class Order:
    id: str
    symbol: str
    exchange: Exchange
    side: OrderSide
    original_type: OrderType
    order_type: OrderType
    quantity: int  # tổng khối lượng đặt, bao gồm phần đã khớp
    price: int | None
    created_at: datetime
    updated_at: datetime
    priority: int
    status: OrderStatus = OrderStatus.OPEN
    fills: tuple[Fill, ...] = ()
    cancelled_quantity: int = 0

    def __deepcopy__(self, memo):
        """Lệnh là bản ghi bất biến (frozen, mọi trường là giá trị bất biến): bản sao dùng chung.

        SimAccount chép sâu cả tài khoản ở MỖI thao tác (account.atomic) để lỗi giữa chừng không làm hỏng
        tài khoản. Chép lại từng lệnh, lần khớp, lần khớp thật... là thừa và chiếm phần lớn thời gian khi
        phát lại nhanh (đo 20/11/2026: ~50% thời gian chạy nhanh hết phiên). Kết quả không đổi."""
        return self

    @property
    def filled_quantity(self) -> int:
        return sum(fill.quantity for fill in self.fills)

    @property
    def remaining_quantity(self) -> int:
        return self.quantity - self.filled_quantity - self.cancelled_quantity

    @property
    def active(self) -> bool:
        return self.status in (OrderStatus.OPEN, OrderStatus.PARTIAL)

    @property
    def average_price(self) -> Fraction | None:
        if not self.fills:
            return None
        return Fraction(sum(f.price * f.quantity for f in self.fills), self.filled_quantity)


class OrderBook:
    """Snapshot bất biến, thứ tự ưu tiên tăng đơn điệu ngay cả khi cùng timestamp.

    Lệnh sai bị từ chối bằng OrderError và lưu ở rejections; không đưa vào
    hàng chờ. Chưa kiểm tra số dư vì phần đó thuộc account.py. Không gọi bất kỳ API nào.
    """

    def __init__(self, calendar: TradingCalendar | None = None):
        self.calendar = calendar or TradingCalendar()
        self._orders: dict[str, Order] = {}
        self._history: list[Order] = []
        self._rejections: list[Rejection] = []
        self._sequence = 0
        self._clock: datetime | None = None

    @property
    def history(self) -> tuple[Order, ...]:
        return tuple(self._history)

    @property
    def rejections(self) -> tuple[Rejection, ...]:
        return tuple(self._rejections)

    def get(self, order_id: str) -> Order:
        if order_id not in self._orders:
            fail("ORDER_NOT_FOUND", "Không tìm thấy lệnh trong sổ này.")
        return self._orders[order_id]

    def _now(self, moment: datetime) -> datetime:
        now = rules.local_time(moment)
        if self._clock is not None and now < self._clock:
            fail("TIME_REVERSED", "Đồng hồ sổ lệnh không được lùi về quá khứ.")
        return now

    def _next(self) -> int:
        self._sequence += 1
        return self._sequence

    def _save(self, order: Order) -> Order:
        self._orders[order.id] = order
        self._history.append(order)
        self._clock = order.updated_at
        return order

    def _validate(self, request: OrderRequest, now: datetime, info: DailyInfo | None,
                  market_session: Session | None, normal_security: bool,
                  closing_price: int | None = None) -> None:
        result = rules.validate_order(
            symbol=request.symbol, exchange=request.exchange, side=request.side,
            order_type=request.order_type, quantity=request.quantity, price=request.price,
            moment=now, daily_info=info, calendar=self.calendar,
            market_session=market_session, normal_security=normal_security,
            closing_price=closing_price,
        )
        if not result.ok:
            self._rejections.append(Rejection(request, now, result.issues))
            raise OrderError(*result.issues)

    def place(self, request: OrderRequest, *, moment: datetime, daily_info: DailyInfo | None,
              market_session: Session | None = None, normal_security: bool = True,
              closing_price: int | None = None) -> Order:
        now = self._now(moment)
        self._validate(request, now, daily_info, market_session, normal_security, closing_price)
        seq = self._next()
        return self._save(Order(
            id=f"SIM-{seq:08d}", symbol=request.symbol, exchange=Exchange(request.exchange),
            side=OrderSide(request.side), original_type=OrderType(request.order_type),
            order_type=OrderType(request.order_type), quantity=request.quantity,
            price=request.price, created_at=now, updated_at=now, priority=seq,
        ))

    def pending(self, *, symbol: str, exchange: Exchange, side: OrderSide) -> tuple[Order, ...]:
        """Thị trường trước LO; LO ưu tiên giá rồi thời gian, riêng từng chiều.

        Chỉ dùng cho khớp liên tục; lệnh ATO/ATC/PLO không nằm trong danh sách này.
        Khớp định kỳ xếp lệnh riêng ở matching.match_auction.
        """
        exchange, side = Exchange(exchange), OrderSide(side)
        orders = [o for o in self._orders.values() if o.active and o.symbol == symbol
                  and o.exchange == exchange and o.side == side
                  and o.order_type in (OrderType.LO, OrderType.MTL, OrderType.MOK, OrderType.MAK)]
        def key(o: Order) -> tuple[int, int, int]:
            return (0 if o.order_type != OrderType.LO else 1,
                    (-(o.price or 0) if side == OrderSide.BUY else (o.price or 0)), o.priority)
        return tuple(sorted(orders, key=key))

    def _editable(self, order_id: str, now: datetime, market_session: Session | None) -> Order:
        order = self.get(order_id)
        if not order.active:
            fail("ORDER_CLOSED", "Lệnh đã kết thúc, không thể sửa/hủy.")
        if order.created_at.date() != now.date():
            fail("ORDER_EXPIRED", "Lệnh chỉ có hiệu lực trong ngày đặt.")
        session = Session(market_session) if market_session is not None else rules.session_at(order.exchange, now, self.calendar)
        # BREAK: quy ước của app (10/11/2026) — lệnh nhập/giữ lúc nghỉ trưa được hủy/sửa trước 13:00.
        if (session not in (Session.CONTINUOUS, Session.BREAK)
                or (market_session is not None and market_session != session)):
            fail("EDIT_WRONG_SESSION", "Chỉ sửa/hủy trong phiên liên tục hoặc giờ nghỉ trưa, "
                                       "khi nguồn xác nhận đúng phiên.")
        if order.order_type != OrderType.LO:
            fail("EDIT_NOT_LO", "Chỉ sửa/hủy phần chưa khớp của lệnh LO.")
        return order

    def amend(self, order_id: str, *, moment: datetime, daily_info: DailyInfo,
              quantity: int | None = None, price: int | None = None,
              market_session: Session | None = None) -> Order:
        now = self._now(moment)
        order = self._editable(order_id, now, market_session)
        if (quantity is None) == (price is None):
            fail("AMEND_ONE_FIELD", "Mỗi lần chỉ sửa giá HOẶC tổng khối lượng.")
        new_qty = order.quantity if quantity is None else quantity
        new_price = order.price if price is None else price
        if type(new_qty) is not int or new_qty <= order.filled_quantity:
            fail("AMEND_QUANTITY", "Tổng khối lượng mới phải lớn hơn phần đã khớp; dùng hủy để bỏ toàn bộ phần dư.")
        if (new_qty, new_price) == (order.quantity, order.price):
            fail("NO_CHANGE", "Giá hoặc khối lượng sửa phải khác lệnh hiện tại.")
        self._validate(OrderRequest(order.symbol, order.exchange, order.side, OrderType.LO,
                                    new_qty, new_price), now, daily_info, market_session, True)
        priority = self._next() if new_price != order.price or new_qty > order.quantity else order.priority
        return self._save(replace(order, quantity=new_qty, price=new_price,
                                  priority=priority, updated_at=now))

    def cancel(self, order_id: str, *, moment: datetime, daily_info: DailyInfo,
               market_session: Session | None = None) -> Order:
        now = self._now(moment)
        order = self._editable(order_id, now, market_session)
        self._validate(OrderRequest(order.symbol, order.exchange, order.side, order.order_type,
                                    order.quantity, order.price), now, daily_info, market_session, True)
        return self._save(replace(order, status=OrderStatus.CANCELLED, updated_at=now,
                                  cancelled_quantity=order.remaining_quantity))

    def expire(self, moment: datetime) -> tuple[Order, ...]:
        """Dọn cuối phiên/ngày theo expiry_cutoff (đã gồm khoảng chờ kết quả đợt định kỳ).

        Không khớp định kỳ và không tự hủy LO vào giờ nghỉ trưa.
        """
        now = self._now(moment)
        expired = []
        for order in tuple(self._orders.values()):
            if not order.active:
                continue
            if now.date() > order.created_at.date() or now.time() >= expiry_cutoff(order):
                expired.append(self._save(replace(order, status=OrderStatus.EXPIRED,
                    cancelled_quantity=order.remaining_quantity, updated_at=now)))
        self._clock = now
        return tuple(expired)

    def _close(self, order_id: str, *, moment: datetime) -> Order:
        """Cổng nội bộ cho khớp định kỳ: lệnh ATO/ATC hết hiệu lực ngay sau đợt định kỳ của nó.

        Phần chưa khớp chuyển EXPIRED (không phải người dùng hủy). Không gọi từ UI.
        """
        now = self._now(moment)
        order = self.get(order_id)
        if not order.active:
            fail("ORDER_CLOSED", "Lệnh đã kết thúc.")
        return self._save(replace(order, status=OrderStatus.EXPIRED, updated_at=now,
                                  cancelled_quantity=order.remaining_quantity))

    def _execute(self, order_id: str, fills: tuple[Fill, ...], *, moment: datetime,
                 cancel_remainder: bool = False, limit_price: int | None = None) -> Order:
        """Cổng nội bộ cho bộ khớp liên tục sau kiểm tra quy định và lập kế hoạch; không gọi từ UI."""
        now = self._now(moment)
        order = self.get(order_id)
        if not order.active or order.created_at.date() != now.date():
            fail("ORDER_CLOSED", "Lệnh không còn hiệu lực để khớp.")
        for fill in fills:
            if (type(fill.quantity) is not int or fill.quantity <= 0 or fill.quantity % 100
                    or type(fill.price) is not int or fill.price <= 0 or fill.time != now):
                fail("INVALID_FILL", "Lần khớp phải có lô chẵn, giá dương và đúng thời điểm xử lý.")
            if order.order_type == OrderType.LO and (
                (order.side == OrderSide.BUY and fill.price > order.price)
                or (order.side == OrderSide.SELL and fill.price < order.price)
            ):
                fail("LIMIT_VIOLATION", "Giá khớp vượt giới hạn lệnh LO.")
        total = sum(f.quantity for f in fills)
        if total > order.remaining_quantity:
            fail("OVERFILL", "Không thể khớp quá khối lượng còn lại.")
        left = order.remaining_quantity - total
        status = (OrderStatus.FILLED if left == 0 else OrderStatus.CANCELLED if cancel_remainder
                  else OrderStatus.PARTIAL if order.filled_quantity + total else OrderStatus.OPEN)
        return self._save(replace(order, fills=order.fills + fills, updated_at=now, status=status,
            cancelled_quantity=left if cancel_remainder else 0,
            order_type=OrderType.LO if limit_price is not None else order.order_type,
            price=limit_price if limit_price is not None else order.price,
            priority=self._next() if limit_price is not None else order.priority))
