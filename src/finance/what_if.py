"""Mô phỏng "nếu như": mua một mã với số tiền cho trước (có thể vay margin), giữ N ngày, bán một lần
ở giá tăng/giảm x% → lãi/lỗ bao nhiêu. Độc lập với tài khoản giả lập: không đặt lệnh, không ghi file.

Quy ước (cùng bộ giả lập, docs/quy_tac_giao_dich.md và src/finance/margin.py):
- Lô 100 cổ phiếu; phí mua/bán và thuế bán theo FeeSchedule (mặc định 0,15% / 0,15% / 0,1%).
- Giá bán quy về đúng bước giá của sàn (rules.tick_size), làm tròn tới bước gần nhất.
- T+2: cổ phiếu mua ngày T về tài khoản ngày làm việc thứ 2 sau đó, sớm nhất bán được ngày đó. Ngày bán
  rơi vào thứ Bảy/Chủ nhật/ngày nghỉ thì bán ngày làm việc kế tiếp.
- Margin (chính sách VPBankS mô phỏng): vay tối đa giá trị mua × tỷ lệ cho vay của mã; vay VỪA ĐỦ phần
  thiếu (giá trị mua + phí mua − số tiền). Lãi tính theo ngày lịch /365 trên gốc vay, từ ngày mua tới
  ngày tiền bán về (T+2 của ngày bán) vì tới lúc đó mới trả được nợ; quá 90 ngày thì phần quá hạn chịu
  lãi 150%. Giá bị call / bán giải chấp: giá mà Rtt = 80% / 75%,
  Rtt = số CP × giá × tỷ lệ tính TSBĐ / (gốc + lãi − tiền thừa không dùng).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import cached_property
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from src.data.schema import Exchange
from src.finance.account import FeeSchedule
from src.finance.calendar import TradingCalendar
from src.finance.margin import MarginFacility, MarginPolicy, _business_day, add_business_days
from src.finance.rules import OrderSide, tick_size

LOT = 100
SETTLEMENT_DAYS = 2
_CALENDAR = TradingCalendar()


def business_on_or_after(day: date) -> date:
    while not _business_day(_CALENDAR, day):
        day += timedelta(days=1)
    return day


def earliest_sell_day(buy_day: date) -> date:
    """Ngày cổ phiếu về (T+2), sớm nhất bán được."""
    return add_business_days(_CALENDAR, buy_day, SETTLEMENT_DAYS)


def min_hold_days(buy_day: date) -> int:
    return (earliest_sell_day(buy_day) - buy_day).days


def round_tick(exchange: Exchange, price: float) -> int:
    """Giá gần nhất đúng bước giá (tối thiểu một bước)."""
    rough = max(1, int(round(price)))
    step = tick_size(exchange, rough)
    snapped = int((Decimal(rough) / step).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * step
    return max(step, snapped)


def max_quantity(cash: Decimal | int, price: int, fees: FeeSchedule, loan_ratio: Decimal | int = 0) -> int:
    """Số CP (bội số 100) mua được nhiều nhất bằng `cash`; có margin thì phần vay ≤ giá trị × loan_ratio."""
    cash, loan_ratio = Decimal(cash), Decimal(loan_ratio)
    per_share = Decimal(price) * (1 + fees.buy_rate - loan_ratio)
    if cash <= 0 or per_share <= 0:
        return 0
    qty = int((cash / per_share / LOT).to_integral_value(rounding=ROUND_FLOOR)) * LOT
    while qty > 0:  # phí làm tròn có thể lệch một chút: lùi từng lô tới khi đủ tiền
        value = price * qty
        cost = value + fees.charge(value, OrderSide.BUY)[0]
        if cost - cash <= Decimal(value) * loan_ratio:
            return qty
        qty -= LOT
    return 0


@dataclass(frozen=True)
class Plan:
    symbol: str
    exchange: Exchange
    buy_price: int
    quantity: int
    cash: Decimal                      # số tiền đưa vào kịch bản (tiền của bạn)
    buy_day: date
    hold_days: int                     # ngày lịch từ ngày mua tới ngày định bán
    fees: FeeSchedule = FeeSchedule()
    policy: MarginPolicy | None = None  # có = dùng margin
    annual_rate: Decimal | None = None  # None = lãi của policy

    def __post_init__(self):
        object.__setattr__(self, "cash", Decimal(self.cash))
        if self.buy_price <= 0 or self.quantity <= 0 or self.quantity % LOT:
            raise ValueError("Giá mua phải dương, khối lượng là bội số 100 cổ phiếu.")
        if self.cash <= 0:
            raise ValueError("Số tiền phải lớn hơn 0.")
        if self.sell_day < earliest_sell_day(self.buy_day):
            raise ValueError(f"Theo T+2, sớm nhất bán được ngày {earliest_sell_day(self.buy_day):%d/%m/%Y}.")
        if self.policy is not None and self.security is None:
            raise ValueError(f"Mã {self.symbol} không có trong danh mục cho vay ký quỹ.")
        shortfall = self.cost - self.cash
        if self.policy is None and shortfall > 0:
            raise ValueError(f"Thiếu {shortfall:,.0f} đồng để mua (đã tính phí mua). Giảm khối lượng hoặc bật margin.")
        if self.policy is not None and shortfall > self.loan_limit:
            raise ValueError(f"Cần vay {shortfall:,.0f} đồng, vượt hạn mức vay của vị thế "
                             f"({self.loan_limit:,.0f} đồng). Giảm khối lượng hoặc tăng số tiền.")

    # ----- mua -----
    @property
    def value(self) -> int:
        return self.buy_price * self.quantity

    @property
    def buy_fee(self) -> Decimal:
        return self.fees.charge(self.value, OrderSide.BUY)[0]

    @property
    def cost(self) -> Decimal:
        return self.value + self.buy_fee

    @property
    def security(self):
        return self.policy.security(self.symbol) if self.policy is not None else None

    @property
    def loan_limit(self) -> Decimal:
        if self.security is None:
            return Decimal(0)
        return min(Decimal(self.policy.credit_cap), Decimal(self.value) * self.security.loan_ratio)

    @property
    def loan(self) -> Decimal:
        return max(Decimal(0), self.cost - self.cash) if self.policy is not None else Decimal(0)

    @property
    def own(self) -> Decimal:
        """Tiền của bạn thực bỏ vào vị thế."""
        return self.cost - self.loan

    @property
    def spare(self) -> Decimal:
        """Tiền còn thừa không dùng."""
        return self.cash - self.own

    # ----- thời gian -----
    @property
    def sell_day(self) -> date:
        return business_on_or_after(self.buy_day + timedelta(days=self.hold_days))

    @property
    def cash_back_day(self) -> date:
        """Tiền bán về (T+2 của ngày bán): lúc này mới trả được nợ vay."""
        return add_business_days(_CALENDAR, self.sell_day, SETTLEMENT_DAYS)

    @property
    def rate(self) -> Decimal:
        if self.annual_rate is not None:
            return Decimal(self.annual_rate)
        return self.policy.annual_rate if self.policy is not None else Decimal(0)

    def interest_until(self, day: date) -> Decimal:
        if not self.loan:
            return Decimal(0)
        facility = MarginFacility(replace(self.policy, annual_rate=self.rate))
        facility.borrow(self.loan, self.buy_day, _CALENDAR)
        facility.accrue(max(day, self.buy_day))
        return facility.interest.quantize(Decimal(1), rounding=ROUND_HALF_UP)

    @cached_property
    def interest(self) -> Decimal:
        """Lãi vay tới ngày tiền bán về (tính một lần cho mỗi kịch bản; kịch bản bất biến)."""
        return self.interest_until(self.cash_back_day)

    @property
    def loan_due(self) -> date | None:
        return self.buy_day + timedelta(days=self.policy.term_days) if self.loan else None

    # ----- bán -----
    def sell_price(self, change_pct: float) -> int:
        return round_tick(self.exchange, self.buy_price * (1 + change_pct / 100))

    def outcome(self, sell_price: int) -> dict:
        proceeds = sell_price * self.quantity
        sell_fee, tax = self.fees.charge(proceeds, OrderSide.SELL)
        interest = self.interest
        profit = proceeds - sell_fee - tax - interest - self.cost
        net_debt = self.loan + interest - self.spare
        rtt = None
        if self.loan and self.security is not None and net_debt > 0:
            rtt = Decimal(sell_price) * self.quantity * self.security.collateral_ratio * 100 / net_debt
        return {
            "sell_price": sell_price, "change": (sell_price / self.buy_price - 1) * 100,
            "proceeds": proceeds, "sell_fee": float(sell_fee), "tax": float(tax), "buy_fee": float(self.buy_fee),
            "interest": float(interest), "loan": float(self.loan), "own": float(self.own),
            "profit": float(profit), "return_own": float(profit / self.own) * 100,
            "cash_after": float(self.spare + proceeds - sell_fee - tax - self.loan - interest),
            "rtt": None if rtt is None else float(rtt),
        }

    def break_even(self) -> float:
        """Giá bán hòa vốn (chưa làm tròn bước giá): bù được giá mua, phí, thuế bán và lãi vay."""
        keep = 1 - self.fees.sell_rate - self.fees.sell_tax
        return float((self.cost + self.interest) / (self.quantity * keep))

    def threshold_price(self, level: Decimal | float) -> float | None:
        """Giá cổ phiếu làm Rtt chạm `level` (%), với dư nợ tại ngày tiền bán về; None nếu không vay."""
        net_debt = self.loan + self.interest - self.spare
        if not self.loan or self.security is None or net_debt <= 0 or not self.security.collateral_ratio:
            return None
        return float(Decimal(str(level)) / 100 * net_debt / (self.quantity * self.security.collateral_ratio))

    def without_margin(self) -> Plan | None:
        """Cùng số tiền, không vay: mua được ít cổ phiếu hơn. None nếu không đủ tiền mua 1 lô."""
        qty = max_quantity(self.cash, self.buy_price, self.fees)
        if not qty:
            return None
        return replace(self, quantity=min(qty, self.quantity), policy=None, annual_rate=None)

    def with_hold(self, days: int) -> Plan:
        return replace(self, hold_days=days)


def curve(plan: Plan, changes) -> list[dict]:
    return [plan.outcome(plan.sell_price(c)) | {"step": c} for c in changes]


def interest_by_days(plan: Plan, days) -> list[dict]:
    """Lãi vay và giá hòa vốn nếu bán sau từng số ngày giữ (để thấy giữ càng lâu càng tốn)."""
    rows = []
    for d in days:
        p = plan.with_hold(d)
        rows.append({"days": d, "sell_day": p.sell_day, "cash_back_day": p.cash_back_day,
                     "interest": float(p.interest), "break_even": p.break_even(),
                     "need_pct": (p.break_even() / p.buy_price - 1) * 100,
                     "overdue": bool(p.loan_due and p.cash_back_day > p.loan_due)})
    return rows


def heatmap(plan: Plan, changes, days) -> list[dict]:
    rows = []
    for d in days:
        p = plan.with_hold(d)
        for c in changes:
            rows.append(p.outcome(p.sell_price(c)) | {"step": c, "days": d, "sell_day": p.sell_day})
    return rows
