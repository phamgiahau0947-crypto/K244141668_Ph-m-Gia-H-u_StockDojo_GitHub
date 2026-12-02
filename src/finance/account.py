"""Tài khoản GIẢ LẬP, không kết nối hoặc gửi lệnh tới công ty chứng khoán.

Tiền/cổ phiếu phong tỏa không bị trừ hai lần. Mua trừ tiền khi khớp, CP chờ
T+2; bán trừ CP đã về khi khớp, tiền ròng chờ T+2. Giờ ghi có mô hình: 13:00.
Phí/thuế làm tròn HALF_UP theo giá trị khớp lũy kế từng lệnh (đồng).
Mỗi thao tác thực hiện trên bản sao, chỉ ghi nhận khi toàn bộ thao tác hợp lệ.
UI phải gọi lớp này để kiểm tra số dư, không dùng OrderBook trực tiếp.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from functools import wraps
import re

from src.data.schema import DailyInfo, Exchange, Quote, Session, VN_TZ
from src.finance import rules
from src.finance.calendar import TradingCalendar
from src.finance.matching import (AuctionResult, ContinuousMatcher, MatchResult,
                                  close_auction as _close_auction, match_auction)
from src.finance.orders import Order, OrderBook, OrderRequest, fail
from src.finance.rules import OrderSide, OrderType


class AccountMode(str, Enum):
    LIVE = "live"  # thời gian thực nhưng mọi lệnh vẫn GIẢ LẬP
    REPLAY = "replay"


def money(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise ValueError("Tiền dùng int, chuỗi thập phân hoặc Decimal, không dùng float/bool.")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Số tiền không hợp lệ.") from exc
    if not result.is_finite():
        raise ValueError("Số tiền phải hữu hạn.")
    return result


@dataclass(frozen=True)
class FeeSchedule:
    buy_rate: Decimal = Decimal("0.0015")
    sell_rate: Decimal = Decimal("0.0015")
    sell_tax: Decimal = Decimal("0.001")

    def __post_init__(self):
        for name in ("buy_rate", "sell_rate", "sell_tax"):
            value = money(getattr(self, name))
            if not Decimal(0) <= value <= Decimal(1):
                raise ValueError("Tỷ lệ phí/thuế phải nằm trong [0, 1].")
            object.__setattr__(self, name, value)

    def charge(self, notional: int, side: OrderSide) -> tuple[Decimal, Decimal]:
        rate = self.buy_rate if side == OrderSide.BUY else self.sell_rate
        fee = (Decimal(notional) * rate).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        tax = (Decimal(notional) * self.sell_tax).quantize(Decimal(1), rounding=ROUND_HALF_UP) if side == OrderSide.SELL else Decimal(0)
        return fee, tax

    def __deepcopy__(self, memo):
        return self  # bất biến (xem orders.Order.__deepcopy__)


@dataclass(frozen=True)
class Execution:
    id: str
    order_id: str
    symbol: str
    exchange: Exchange
    side: OrderSide
    price: int
    quantity: int
    time: datetime
    fee: Decimal
    tax: Decimal
    due_at: datetime

    @property
    def notional(self) -> int:
        return self.price * self.quantity

    def __deepcopy__(self, memo):
        return self  # bất biến (xem orders.Order.__deepcopy__)


@dataclass(frozen=True)
class Settlement:
    execution_id: str
    symbol: str
    quantity: int
    cash: Decimal
    due_at: datetime

    def __deepcopy__(self, memo):
        return self  # bất biến


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: str
    mode: AccountMode
    cash: Decimal
    reserved_cash: Decimal
    available_cash: Decimal
    positions: tuple[tuple[str, int], ...]
    reserved_shares: tuple[tuple[str, int], ...]
    pending: tuple[Settlement, ...]
    updated_at: datetime | None


@dataclass(frozen=True)
class BuyingPower:
    quantity: int
    notional: int
    reserved_cash: Decimal
    reserved_credit: Decimal


def atomic(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        trial = deepcopy(self)
        result = method(trial, *args, **kwargs)
        trial._check_balances()
        self.__dict__.clear()
        self.__dict__.update(trial.__dict__)
        return result
    return wrapped


class SimAccount:
    def __init__(self, account_id: str, initial_cash: int | str | Decimal, *,
                 mode: AccountMode = AccountMode.LIVE,
                 fees: FeeSchedule | None = None,
                 calendar: TradingCalendar | None = None,
                 max_quote_age: timedelta):
        if not isinstance(account_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", account_id):
            raise ValueError("Tên tài khoản gồm 1–64 chữ/số ASCII, dấu gạch ngang hoặc gạch dưới.")
        capital = money(initial_cash)
        if capital <= 0 or capital != capital.to_integral_value():
            raise ValueError("Vốn ban đầu là số nguyên đồng dương.")
        self.account_id = account_id
        self.mode = AccountMode(mode)
        self.initial_cash = capital
        self.fees = fees or FeeSchedule()
        self._cash = capital
        self._positions: dict[str, int] = {}
        self._pending: list[Settlement] = []
        self._executions: list[Execution] = []
        self._reservations: dict[str, Decimal | int] = {}
        self._caps: dict[str, int] = {}
        self._charges: dict[str, tuple[int, Decimal, Decimal]] = {}
        self._book = OrderBook(calendar)
        self._matcher = ContinuousMatcher(self._book, max_quote_age=max_quote_age)
        self._clock: datetime | None = None
        self._margin = None
        self._credit_reservations: dict[str, Decimal] = {}
        self._margin_marks: dict[str, int] = {}
        self._margin_refs: dict[str, int] = {}
        self._credit_drawn: dict[str, Decimal] = {}
        # Lệnh mua KHÔNG được vay margin (người dùng không bật "Dùng tiền vay" khi đặt, 10/11/2026):
        # chỉ dùng tiền mặt, kể cả khi tài khoản đang bật margin. Lưu cùng tài khoản để LO nằm chờ
        # khớp sau vẫn đúng lựa chọn lúc đặt.
        self._cash_only: frozenset[str] = frozenset()
        # Bổ sung vốn: từng lần nạp thêm (thời điểm, số tiền). Không phải lãi: lãi/lỗ phải
        # tính trên tổng vốn đã nạp (contributed_capital), không phải vốn ban đầu.
        self._deposits: list[tuple[datetime, Decimal]] = []
        # Lãi margin đã trả của các lần bật margin TRƯỚC (18/11/2026). Tắt margin bỏ đối tượng
        # MarginFacility; nếu không giữ số này thì tiền lệch đúng bằng lãi đã trả (không lưu được tài
        # khoản) và tổng chi phí lãi vay bị về 0.
        self._closed_margin_interest: Decimal = Decimal(0)

    @property
    def deposits(self) -> tuple[tuple[datetime, Decimal], ...]:
        return tuple(self._deposits)

    @property
    def cash_only_orders(self) -> frozenset[str]:
        """Mã lệnh mua đặt với lựa chọn KHÔNG dùng tiền vay margin."""
        return self._cash_only

    @property
    def contributed_capital(self) -> Decimal:
        """Vốn ban đầu + mọi lần bổ sung vốn. Lãi/lỗ tổng = tài sản ròng − số này."""
        return self.initial_cash + sum((amount for _, amount in self._deposits), Decimal(0))

    @property
    def orders(self) -> tuple[Order, ...]:
        return tuple(self._book._orders.values())

    @property
    def executions(self) -> tuple[Execution, ...]:
        return tuple(self._executions)

    @property
    def history(self) -> tuple[Order, ...]:
        return self._book.history

    def order_benchmarks(self) -> dict[str, int | None]:
        """Giá đối ứng tốt nhất lúc đặt của từng lệnh (None nếu lệnh không được xử lý ngay lúc đặt).

        Chỉ đọc; dùng cho phân tích trượt giá (src/analytics/costs.py).
        """
        return dict(self._matcher._benchmarks)  # pylint: disable=protected-access

    def liquidity_left(self, symbol: str, exchange: Exchange) -> dict[str, dict[int, int]] | None:
        """Khối lượng chào công khai CÒN LẠI mà bộ khớp cho phép lệnh giả lập dùng tiếp, theo mức giá.

        Bộ khớp trừ phần lệnh giả lập đã "ăn" ở mỗi mức và không hồi lại khi sổ lệnh gửi lại
        giống cũ. Chỉ đọc; dùng để ghi bằng chứng khớp (src/app/evidence.py). None nếu mã chưa
        từng được khớp liên tục.
        """
        liquidity = self._matcher._liquidity.get((Exchange(exchange), symbol))  # pylint: disable=protected-access
        if liquidity is None:
            return None
        return {"bids": dict(liquidity.bids), "asks": dict(liquidity.asks)}

    @property
    def reserved_cash(self) -> Decimal:
        return sum((money(v) for oid, v in self._reservations.items()
                    if self._book.get(oid).side == OrderSide.BUY), Decimal(0))

    @property
    def available_cash(self) -> Decimal:
        return self._cash - self.reserved_cash

    def reserved_shares(self, symbol: str) -> int:
        return sum(int(v) for oid, v in self._reservations.items()
                   if self._book.get(oid).side == OrderSide.SELL and self._book.get(oid).symbol == symbol)

    def available_shares(self, symbol: str) -> int:
        return self._positions.get(symbol, 0) - self.reserved_shares(symbol)

    def total_shares(self, symbol: str) -> int:
        return self._positions.get(symbol, 0) + sum(s.quantity for s in self._pending if s.symbol == symbol)

    def snapshot(self) -> AccountSnapshot:
        symbols = set(self._positions) | {o.symbol for o in self.orders}
        return AccountSnapshot(self.account_id, self.mode, self._cash, self.reserved_cash,
            self.available_cash, tuple(sorted(self._positions.items())),
            tuple((s, self.reserved_shares(s)) for s in sorted(symbols) if self.reserved_shares(s)),
            tuple(self._pending), self._clock)

    def buying_power(self, price: int, *, daily_info: DailyInfo, moment: datetime,
                     market_session: Session | None, order_type: OrderType = OrderType.LO,
                     closing_price: int | None = None, use_margin: bool = True) -> BuyingPower:
        """Khối lượng mua tối đa, gồm phí và các lệnh đang giữ.

        LO giữ tiền theo giá nhập; ATO/ATC/MTL... giữ theo giá trần; PLO theo giá đóng cửa
        (`price` khi đó chỉ để tính giá trị). Chạy thử trên bản sao, không đặt lệnh thật.
        use_margin=False: chỉ tính bằng tiền mặt dù tài khoản đang bật margin.
        """
        from src.finance.orders import OrderError
        order_type = OrderType(order_type)
        market_session = self._session(daily_info.exchange,self._now(moment),market_session)
        limit = price if order_type == OrderType.LO else None
        result = rules.validate_order(symbol=daily_info.symbol,exchange=daily_info.exchange,
            side=OrderSide.BUY,order_type=order_type,quantity=100,price=limit,
            moment=moment,daily_info=daily_info,calendar=self._book.calendar,market_session=market_session,
            closing_price=closing_price)
        if not result.ok:
            raise OrderError(*result.issues)
        low,high = 0,5000
        best = BuyingPower(0,0,Decimal(0),Decimal(0))
        while low < high:
            mid = (low+high+1)//2
            trial = deepcopy(self)
            try:
                o = trial.place(OrderRequest(daily_info.symbol,daily_info.exchange,OrderSide.BUY,
                    order_type,mid*100,limit),moment=moment,daily_info=daily_info,market_session=market_session,
                    closing_price=closing_price,use_margin=use_margin)
            except OrderError as exc:
                if any(i.code not in {"INSUFFICIENT_CASH","MARGIN_INITIAL"} for i in exc.issues):
                    raise
                high = mid-1
            else:
                low = mid
                best = BuyingPower(mid*100,mid*100*price,money(trial._reservations[o.id]),
                                   trial._credit_reservations.get(o.id,Decimal(0)))
        return best

    def _now(self, moment: datetime) -> datetime:
        now = rules.local_time(moment)
        if self._clock is not None and now < self._clock:
            fail("TIME_REVERSED", "Đồng hồ tài khoản không được lùi.")
        return now

    def _session(self, exchange: Exchange, now: datetime, supplied: Session | None) -> Session:
        """None dùng lịch dự phòng; UNKNOWN/CLOSED/HALT là trạng thái thật, không thay thế."""
        return Session(supplied) if supplied is not None else rules.session_at(exchange,now,self._book.calendar)

    def _advance(self, now: datetime) -> None:
        if self._margin is not None:
            self._margin.accrue(now.date())
        self._book.expire(now)
        remaining = []
        settled_cash = Decimal(0)
        for pending in self._pending:
            if pending.due_at <= now:
                self._cash += pending.cash
                if pending.quantity:
                    self._positions[pending.symbol] = self._positions.get(pending.symbol, 0) + pending.quantity
                else:
                    settled_cash += pending.cash
            else:
                remaining.append(pending)
        self._pending = remaining
        self._clock = now
        self._sync_reservations()
        self._repay_margin(now, settled_cash=settled_cash)

    def _sync_reservations(self) -> None:
        reserved = {}
        credit_reserved = {}
        cash_left = self._cash
        # Lệnh chỉ dùng tiền mặt được giữ tiền trước, để lệnh được vay không chiếm mất tiền của chúng.
        ordered = sorted(self.orders, key=lambda o: o.id not in self._cash_only)
        for order in ordered:
            if not order.active:
                continue
            if order.side == OrderSide.SELL:
                reserved[order.id] = order.remaining_quantity
            else:
                cap = order.price if order.order_type == OrderType.LO else self._caps[order.id]
                notional, paid_fee, _ = self._charges.get(order.id, (0, Decimal(0), Decimal(0)))
                remainder = order.remaining_quantity * cap
                future_fee, _ = self.fees.charge(notional + remainder, OrderSide.BUY)
                need = Decimal(remainder) + future_fee - paid_fee
                borrows = self._margin is not None and order.id not in self._cash_only
                credit = max(Decimal(0),need-max(Decimal(0),cash_left)) if borrows else Decimal(0)
                # Hạn mức vay tính trên CẢ LỆNH (phần đã khớp theo giá khớp + phần chờ theo giá đặt)
                # trừ phần đã vay, giống lúc khớp (_record). Trước 18/11/2026 chỉ tính phần chờ nên lệnh
                # khớp một phần bằng tiền mặt rồi nằm chờ phần còn lại bị từ chối oan.
                if credit:
                    allowance = (sum((self._margin.credit_limit(order.symbol,f.price,f.quantity)
                                      for f in order.fills),Decimal(0))
                                 + self._margin.credit_limit(order.symbol,cap,order.remaining_quantity)
                                 - self._credit_drawn.get(order.id,Decimal(0)))
                    if credit > allowance:
                        fail("INSUFFICIENT_CASH", "Sức mua vượt tiền khả dụng và hạn mức vay mô phỏng của mã.")
                reserved[order.id] = need-credit
                cash_left -= need-credit
                if credit:
                    credit_reserved[order.id] = credit
        self._reservations = reserved
        self._credit_reservations = credit_reserved
        if self._margin:
            self._margin.check_credit(self)

    def _repay_margin(self, now: datetime, settled_cash: Decimal = Decimal(0)) -> None:
        if self._margin and self.available_cash > 0:
            used = self._margin.repay(self.available_cash,now.date())
            self._cash -= used
            if used > 0 and settled_cash > 0:
                # Ghi lại lần tiền bán về (T+2) tự trả nợ để giao diện báo đúng một lần, dù đồng hồ tài khoản
                # được cho chạy ở đâu (kiểm tra margin định kỳ, khớp lệnh, xem trạng thái). Chỉ giữ trong bộ
                # nhớ, không lưu file; tiền nạp thêm có thông báo riêng nên không ghi ở đây.
                events = self.__dict__.setdefault("_repay_events", [])
                events.append((now, settled_cash, used, self._margin.principal + self._margin.interest))

    def take_repay_events(self) -> list[tuple[datetime, Decimal, Decimal, Decimal]]:
        """Lấy (và xóa) các lần tiền bán về tự trả nợ margin: (lúc, tiền bán về, đã trả nợ, dư nợ còn)."""
        return self.__dict__.pop("_repay_events", [])

    def _check_balances(self) -> None:
        if self.available_cash < 0:
            fail("INSUFFICIENT_CASH", "Không đủ tiền khả dụng để giữ lệnh và trả phí.")
        if any(self.available_shares(s) < 0 for s in set(self._positions) | {o.symbol for o in self.orders}):
            fail("INSUFFICIENT_SHARES", "Không đủ cổ phiếu đã về và chưa bị phong tỏa.")

    @atomic
    def deposit(self, amount: int | str | Decimal, *, moment: datetime) -> Decimal:
        """Bổ sung tiền giả lập vào tài khoản đang dùng; lệnh, danh mục, lịch sử giữ nguyên.

        Tiền vào ngay (không chờ T+). Nếu đang vay margin, tiền rảnh tự trả lãi rồi gốc như mọi
        khoản tiền vào khác. Trả về tổng vốn đã nạp sau lần này.
        """
        now = self._now(moment)
        self._advance(now)
        value = money(amount)
        if value <= 0 or value != value.to_integral_value():
            raise ValueError("Số tiền bổ sung là số nguyên đồng dương.")
        self._deposits.append((now, value))
        self._cash += value
        self._sync_reservations()
        self._repay_margin(now)
        return self.contributed_capital

    @atomic
    def advance(self, moment: datetime) -> AccountSnapshot:
        self._advance(self._now(moment))
        return self.snapshot()

    @atomic
    def place(self, request: OrderRequest, *, moment: datetime, daily_info: DailyInfo,
              market_session: Session | None, closing_price: int | None = None,
              use_margin: bool = True) -> Order:
        """Nhận lệnh giả lập. Phiên định kỳ: lệnh nằm chờ kết quả đợt (settle_auction).

        closing_price chỉ cần cho PLO (HNX): giá đóng cửa của ngày, dùng để kiểm tra và giữ tiền.
        use_margin=False: lệnh mua chỉ dùng tiền mặt, không vay kể cả khi tài khoản bật margin
        (lựa chọn đi theo lệnh tới khi kết thúc). Mặc định True giữ hành vi cũ cho nơi gọi sẵn có.
        """
        now = self._now(moment)
        self._advance(now)
        market_session = self._session(daily_info.exchange,now,market_session)
        # BREAK: quy ước của app (10/11/2026), nhận LO nằm chờ tới 13:00; xem rules.allowed_order_types.
        if market_session not in (Session.CONTINUOUS, Session.BREAK, Session.ATO, Session.ATC, Session.PLO):
            fail("WRONG_SESSION", "Phiên hiện tại không nhận lệnh (ngoài giờ, thỏa thuận hoặc tạm ngừng).")
        order = self._book.place(request, moment=now, daily_info=daily_info, market_session=market_session,
                                 closing_price=closing_price)
        # Giữ tiền lệnh mua không ghi giá: PLO biết trước giá (đóng cửa), các lệnh khác giữ theo trần.
        if order.side == OrderSide.BUY and not use_margin:
            self._cash_only = self._cash_only | {order.id}
        self._caps[order.id] = closing_price if order.order_type == OrderType.PLO else daily_info.ceiling
        self._margin_refs[order.symbol] = daily_info.ref_price
        self._margin_marks.setdefault(order.symbol,order.price or daily_info.ref_price)
        self._sync_reservations()
        self._repay_margin(now)
        return order

    @atomic
    def amend(self, order_id: str, *, moment: datetime, daily_info: DailyInfo,
              market_session: Session | None, quantity: int | None = None, price: int | None = None) -> Order:
        now = self._now(moment)
        self._advance(now)
        market_session = self._session(daily_info.exchange,now,market_session)
        order = self._book.amend(order_id, moment=now, daily_info=daily_info,
                                 market_session=market_session, quantity=quantity, price=price)
        self._sync_reservations()
        return order

    @atomic
    def cancel(self, order_id: str, *, moment: datetime, daily_info: DailyInfo,
               market_session: Session | None) -> Order:
        now = self._now(moment)
        self._advance(now)
        market_session = self._session(daily_info.exchange,now,market_session)
        order = self._book.cancel(order_id, moment=now, daily_info=daily_info, market_session=market_session)
        self._sync_reservations()
        self._repay_margin(now)
        return order

    def _record(self, result: MatchResult) -> None:
        order = result.order
        start = order.filled_quantity - sum(f.quantity for f in result.new_fills)
        old_value, old_fee, old_tax = self._charges.get(order.id, (0, Decimal(0), Decimal(0)))
        counted = len(order.fills)-len(result.new_fills)
        for fill in result.new_fills:
            value = fill.price * fill.quantity
            cumulative = old_value + value
            fee, tax = self.fees.charge(cumulative, order.side)
            due_date = self._book.calendar.settlement_date(fill.time.date())
            due_at = datetime.combine(due_date, time(13), tzinfo=VN_TZ)
            start += fill.quantity
            execution = Execution(f"{order.id}:{start}", order.id, order.symbol, order.exchange,
                order.side, fill.price, fill.quantity, fill.time, fee-old_fee, tax-old_tax, due_at)
            self._executions.append(execution)
            if order.side == OrderSide.BUY:
                cost = Decimal(value)+execution.fee
                protected = sum((money(v) for oid,v in self._reservations.items()
                    if oid != order.id and self._book.get(oid).side == OrderSide.BUY
                    and self._book.get(oid).active),Decimal(0))
                spendable = max(Decimal(0),self._cash-protected)
                if self._margin and spendable < cost and order.id not in self._cash_only:
                    amount = cost-spendable
                    counted += 1
                    cumulative_limit = sum((self._margin.credit_limit(order.symbol,f.price,f.quantity)
                        for f in order.fills[:counted]),Decimal(0))
                    drawn = self._credit_drawn.get(order.id,Decimal(0))
                    if drawn+amount > cumulative_limit:
                        fail("MARGIN_LIMIT", "Lần khớp vượt tỷ lệ vay mô phỏng của mã.")
                    self._margin.borrow(amount,fill.time.date(),self._book.calendar)
                    self._cash += amount
                    self._credit_drawn[order.id] = drawn+amount
                else:
                    counted += 1
                self._cash -= Decimal(value) + execution.fee
                pending = Settlement(execution.id, order.symbol, fill.quantity, Decimal(0), due_at)
            else:
                self._positions[order.symbol] = self._positions.get(order.symbol, 0) - fill.quantity
                pending = Settlement(execution.id, order.symbol, 0, Decimal(value)-execution.fee-execution.tax, due_at)
            self._pending.append(pending)
            old_value, old_fee, old_tax = cumulative, fee, tax
        self._charges[order.id] = old_value, old_fee, old_tax

    @atomic
    def process(self, quote: Quote, *, daily_info: DailyInfo, moment: datetime,
                market_session: Session | None) -> tuple[MatchResult, ...]:
        now = self._now(moment)
        self._advance(now)
        market_session = self._session(daily_info.exchange,now,market_session)
        self._margin_refs[daily_info.symbol] = daily_info.ref_price
        # Giá tính TSBĐ trong phiên theo VPBankS là giá tham chiếu (không phải giá đang khớp).
        self._margin_marks[daily_info.symbol] = daily_info.ref_price
        previous_debt = self._margin.principal if self._margin else Decimal(0)
        results = self._matcher.process(quote, daily_info=daily_info, moment=now, market_session=market_session)
        for result in results:
            self._record(result)
        self._check_new_credit(previous_debt)
        self._sync_reservations()
        self._repay_margin(now)
        return results

    def _check_new_credit(self, previous_debt: Decimal) -> None:
        if self._margin and self._margin.principal > previous_debt:
            assets = self._margin.collateral(self,self._margin_marks)
            debt = self._margin.net_debt(self)
            if debt and assets*100 < debt*self._margin.policy.initial:
                fail("MARGIN_INITIAL", "Tỷ lệ tài sản quy đổi không đủ cho khoản vay mới.")

    @atomic
    def settle_auction(self, result: AuctionResult, *, daily_info: DailyInfo,
                       moment: datetime) -> tuple[MatchResult, ...]:
        """Ghi nhận kết quả đợt định kỳ THẬT của sàn cho các lệnh giả lập của mã đó.

        Phí, thuế, T+2, margin đi qua đúng luồng như khớp liên tục (_record). Lỗi thì hoàn tác.
        """
        now = self._now(moment)
        self._advance(now)
        self._margin_refs[daily_info.symbol] = daily_info.ref_price
        self._margin_marks[daily_info.symbol] = daily_info.ref_price
        previous_debt = self._margin.principal if self._margin else Decimal(0)
        results = match_auction(self._book, result, daily_info=daily_info, moment=now)
        for item in results:
            if item.new_fills:
                self._record(item)
        self._check_new_credit(previous_debt)
        self._sync_reservations()
        self._repay_margin(now)
        return results

    @atomic
    def close_auction(self, *, symbol: str, exchange: Exchange, session: Session,
                      moment: datetime) -> tuple[Order, ...]:
        """Đợt ATO/ATC đã qua, sàn không công bố khớp cho mã → ATO/ATC của mã hết hiệu lực."""
        now = self._now(moment)
        self._advance(now)
        closed = _close_auction(self._book, symbol=symbol, exchange=exchange, session=session, moment=now)
        self._sync_reservations()
        self._repay_margin(now)
        return closed

    @atomic
    def enable_margin(self, policy, *, moment: datetime) -> None:
        from src.finance.margin import MarginFacility, MarginPolicy
        if not isinstance(policy,MarginPolicy) or self._margin is not None:
            raise ValueError("Chỉ bật một chính sách margin hợp lệ cho mỗi tài khoản.")
        now = self._now(moment)
        self._advance(now)
        self._margin = MarginFacility(policy)
        self._margin.accrue(now.date())

    @atomic
    def disable_margin(self, *, moment: datetime) -> None:
        """Tắt margin: chỉ khi đã trả hết nợ và không còn lệnh đang giữ hạn mức vay."""
        now = self._now(moment)
        self._advance(now)
        if self._margin is None:
            return
        if self.margin_debt > 0 or self._credit_reservations:
            fail("MARGIN_DEBT_OPEN", "Còn dư nợ margin hoặc lệnh đang dùng hạn mức vay; trả hết nợ/hủy lệnh trước khi tắt.")
        self._closed_margin_interest += self._margin.paid_interest
        self._margin = None
        self._credit_reservations = {}
        self._credit_drawn = {}

    @property
    def margin(self):
        """Chỉ để đọc chính sách/khoản vay đang dùng (None nếu chưa bật)."""
        return self._margin

    def margin_in_session(self, now: datetime) -> bool:
        """VPBankS: trong phiên giá tính TSBĐ là tham chiếu; ngoài phiên là giá đóng cửa gần nhất."""
        return rules.session_at(Exchange.HOSE, now, self._book.calendar) not in (Session.PRE, Session.CLOSED)

    def _margin_prices(self, refs: dict[str,int] | None) -> None:
        for symbol, ref in (refs or {}).items():
            if type(ref) is int and ref > 0:
                self._margin_refs[symbol] = ref

    @atomic
    def margin_status(self, marks: dict[str,int], *, moment: datetime, refs: dict[str,int] | None = None):
        """marks: giá đóng cửa/khớp gần nhất (dùng ngoài phiên); refs: giá tham chiếu hôm nay."""
        if not self._margin:
            raise ValueError("Tài khoản chưa bật margin.")
        now = self._now(moment)
        self._advance(now)
        self._margin_prices(refs)
        return self._margin.status(self,marks,now.date(),in_session=self.margin_in_session(now))

    @property
    def margin_debt(self) -> Decimal:
        return self._margin.principal+self._margin.interest if self._margin else Decimal(0)

    @property
    def interest_cost(self) -> Decimal:
        """Tổng lãi vay margin: lần bật hiện tại + các lần bật trước đã tắt."""
        return self._closed_margin_interest + (self._margin.total_interest if self._margin else Decimal(0))

    @atomic
    def liquidation_plan(self, marks: dict[str,int], *, moment: datetime, refs: dict[str,int] | None = None,
                         sale_prices: dict[str,int] | None = None):
        if not self._margin:
            raise ValueError("Tài khoản chưa bật margin.")
        now = self._now(moment)
        self._advance(now)
        self._margin_prices(refs)
        return self._margin.liquidation_plan(self,marks,now.date(),in_session=self.margin_in_session(now),
                                             sale_prices=sale_prices)

    @atomic
    def liquidate(self, marks: dict[str,int], quotes: dict[str,Quote],
                  daily_infos: dict[str,DailyInfo], *, moment: datetime,
                  market_sessions: dict[str,Session],
                  sale_prices: dict[str,int] | None = None) -> tuple[Order,...]:
        """Bán giải chấp GIẢ LẬP theo kế hoạch: lệnh LO giá sàn (bán ngay vào bên mua thật),
        vẫn qua phiên, sổ giá thật và T+2.

        Thiếu CP đã về hoặc thanh khoản thì không hứa đã khôi phục tỷ lệ.
        Đây chỉ là đường mô phỏng, không có API đặt lệnh thật.
        """
        plan = self.liquidation_plan(marks,moment=moment,refs={s: i.ref_price for s, i in daily_infos.items()},
                                     sale_prices=sale_prices)
        results = []
        for item in plan.items:
            info = daily_infos[item.symbol]
            request = OrderRequest(item.symbol,info.exchange,OrderSide.SELL,OrderType.LO,item.quantity,info.floor)
            results.append(self.submit(request,quotes[item.symbol],daily_info=info,moment=moment,
                                       market_session=market_sessions[item.symbol]))
        return tuple(results)

    @atomic
    def submit(self, request: OrderRequest, quote: Quote, *, daily_info: DailyInfo,
               moment: datetime, market_session: Session | None, use_margin: bool = True) -> Order:
        """Đặt rồi khớp ngay trong một giao dịch; dùng cổng này cho lệnh thị trường.

        Bảng giá lỗi làm lệnh mới và mọi thay đổi khác cùng bị hoàn tác.
        """
        order = self.place(request, moment=moment, daily_info=daily_info, market_session=market_session,
                           use_margin=use_margin)
        self.process(quote, daily_info=daily_info, moment=moment, market_session=market_session)
        return self._book.get(order.id)
