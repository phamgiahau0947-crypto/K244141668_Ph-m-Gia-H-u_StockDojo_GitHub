"""Mô phỏng giao dịch ký quỹ (margin) theo chính sách công bố của VPBankS.

KHÔNG phải sản phẩm chính thức. Căn cứ (đọc lại 09/11/2026):
- "Chính sách giao dịch ký quỹ (eMargin)", hiệu lực từ 13/02/2025:
  https://s3.vpbanks.com.vn/vpbanks/san-pham/emargin/attachment/chinh_sach.pdf
- "Hướng dẫn giao dịch ký quỹ" (công thức Rtt, ví dụ HPG):
  https://s3.vpbanks.com.vn/vpbanks/san-pham/emargin/attachment/huong_dan_giao_dich.pdf
- Danh mục chứng khoán ký quỹ áp dụng từ 21/10/2026 (tỷ lệ cho vay từng mã): margin_catalog.py.

Quy tắc mô phỏng theo chính sách:
- Rtt = tài sản bảo đảm quy đổi / dư nợ quy đổi × 100%.
  Tài sản quy đổi = Σ số lượng × giá tính TSBĐ × tỷ lệ tính TSBĐ.
  Giá tính TSBĐ: TRONG phiên = min(giá tham chiếu, giá chặn); NGOÀI phiên = min(giá đóng cửa
  gần nhất, giá chặn). Vì vậy Rtt không nhảy theo từng lần khớp trong phiên.
  Dư nợ quy đổi = dư nợ (gốc + lãi) − tiền mặt − tiền bán chờ về.
- Ngưỡng: ban đầu 100%, cảnh báo 85%, duy trì 80%, xử lý 75%, đảm bảo 85%.
- Rtt dưới duy trì (call): có tối đa 3 ngày làm việc để bổ sung; hết hạn mà Rtt < 85% thì bán
  để đưa Rtt về ≥ 85% (mục 15.1).
- Rtt ≤ 75%: bán để Rtt ≥ 85% từ ngày làm việc liền sau ngày Rtt ≤ 75% (mục 15.2), không chờ
  hết hạn bổ sung.
- Khoản vay 90 ngày kể từ ngày giải ngân (rơi vào ngày nghỉ thì lùi sang ngày làm việc sau);
  quá hạn: lãi 150% lãi trong hạn và bán để thu nợ từ ngày làm việc liền sau ngày đến hạn (15.3).
- Lãi trong hạn mặc định 13,5%/năm (biểu lãi chuẩn VPBankS), tính theo ngày lịch /365 trên dư nợ
  thực dùng; thu nợ tự động khi tài khoản có tiền (lãi trước, gốc sau, khoản vay cũ trước).
- Hạn mức mặc định 50 tỷ đồng/khách hàng.
Giả định của mô hình (không có trong tài liệu công khai, ghi ở phần hạn chế):
- Tỷ lệ tính TSBĐ từng mã = tỷ lệ cho vay tối đa trong danh mục (ví dụ của VPBankS: HPG 50%/50%).
- Giá chặn từng mã không công bố → không áp giá chặn (price_cap None) trừ khi cấu hình.
- Không mô phỏng gia hạn khoản vay, gói ưu đãi lãi suất, thay đổi danh mục giữa chừng.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from enum import Enum
from typing import Mapping, TYPE_CHECKING

from src.finance.account import money
from src.finance.calendar import CalendarError, DayKind
from src.finance.orders import fail
from src.finance.rules import OrderSide

if TYPE_CHECKING:
    from src.finance.account import SimAccount
    from src.finance.calendar import TradingCalendar


@dataclass(frozen=True)
class SecurityMargin:
    symbol: str
    loan_ratio: Decimal
    collateral_ratio: Decimal
    price_cap: int | None = None   # giá chặn tính TSBĐ; None = không chặn (VPBankS không công bố)

    def __post_init__(self):
        if not self.symbol or self.symbol != self.symbol.strip().upper():
            raise ValueError("Mã margin phải viết hoa.")
        for name in ("loan_ratio", "collateral_ratio"):
            ratio = money(getattr(self,name))
            if not Decimal(0) <= ratio <= Decimal("0.5"):
                raise ValueError("Mô hình dùng tỷ lệ từ 0 đến 50%.")
            object.__setattr__(self,name,ratio)
        if self.price_cap is not None and (type(self.price_cap) is not int or self.price_cap <= 0):
            raise ValueError("Giá chặn phải là số nguyên đồng dương hoặc để trống.")

    def capped(self, price: int) -> int:
        return price if self.price_cap is None else min(price, self.price_cap)

    def __deepcopy__(self, memo):
        # Bất biến (frozen, mọi trường là giá trị bất biến): bản sao dùng chung, không phải chép.
        return self


@dataclass(frozen=True)
class MarginPolicy:
    securities: tuple[SecurityMargin, ...]
    annual_rate: Decimal = Decimal("0.135")
    initial: Decimal = Decimal("100")
    warning: Decimal = Decimal("85")
    maintenance: Decimal = Decimal("80")
    liquidation: Decimal = Decimal("75")
    restore: Decimal = Decimal("85")
    grace_days: int = 3
    name: str = "Mô phỏng tiêu chuẩn lấy cảm hứng từ VPBankS"
    credit_cap: int = 50_000_000_000      # hạn mức mặc định 50 tỷ/khách hàng
    term_days: int = 90                    # thời hạn mỗi khoản giải ngân
    overdue_multiplier: Decimal = Decimal("1.5")  # lãi quá hạn = 150% lãi trong hạn

    def __post_init__(self):
        object.__setattr__(self,"securities",tuple(self.securities))
        symbols = [s.symbol for s in self.securities]
        if len(symbols) != len(set(symbols)):
            raise ValueError("Danh mục margin bị trùng mã.")
        for name in ("annual_rate","initial","warning","maintenance","liquidation","restore","overdue_multiplier"):
            object.__setattr__(self,name,money(getattr(self,name)))
        if not 0 <= self.annual_rate <= 1:
            raise ValueError("Lãi suất phải nằm trong [0,1].")
        if not 0 < self.liquidation < self.maintenance <= self.warning <= self.restore < self.initial:
            raise ValueError("Các ngưỡng margin sai thứ tự.")
        if type(self.grace_days) is not int or self.grace_days < 0:
            raise ValueError("Số ngày bổ sung phải nguyên không âm.")
        if type(self.credit_cap) is not int or self.credit_cap <= 0:
            raise ValueError("Hạn mức vay phải là số nguyên dương.")
        if type(self.term_days) is not int or self.term_days <= 0:
            raise ValueError("Thời hạn khoản vay phải là số ngày dương.")
        if self.overdue_multiplier < 1:
            raise ValueError("Hệ số lãi quá hạn phải ≥ 1.")
        object.__setattr__(self,"_index",{s.symbol:s for s in self.securities})

    def security(self, symbol: str) -> SecurityMargin | None:
        return self._index.get(symbol)

    def __deepcopy__(self, memo):
        """Chính sách bất biến sau khi tạo (frozen; `_index` chỉ đọc), nên bản sao dùng chung.

        SimAccount sao chép sâu cả tài khoản ở MỖI thao tác (`account.atomic`, để lỗi giữa chừng không làm
        hỏng tài khoản). Chép lại danh mục ký quỹ 265 mã mỗi lần tốn ~1 ms, chiếm phần lớn thời gian khi phòng
        phát lại chạy nhanh (đo 19/11/2026: 20 phút phiên có một lệnh chờ từ 42 xuống ~20 giây máy)."""
        return self


class MarginLevel(str, Enum):
    SAFE = "SAFE"
    WARNING = "WARNING"
    CALL = "CALL"
    LIQUIDATION_DUE = "LIQUIDATION_DUE"


@dataclass(frozen=True)
class MarginStatus:
    collateral: Decimal
    net_debt: Decimal
    ratio: Decimal | None
    level: MarginLevel
    call_since: date | None
    deadline: date | None                  # hạn bổ sung khi bị call (mục 13)
    principal: Decimal
    interest: Decimal
    liquidation_from: date | None = None   # Rtt ≤ 75%: bị xử lý từ ngày này (mục 15.2)
    reasons: tuple[str, ...] = ()          # vì sao đang/sẽ bị xử lý
    next_due: date | None = None           # ngày đến hạn của khoản vay sớm nhất
    overdue_principal: Decimal = Decimal(0)
    required_cash: Decimal = Decimal(0)    # nộp thêm bao nhiêu để Rtt về tỷ lệ đảm bảo 85%


@dataclass(frozen=True)
class LiquidationItem:
    symbol: str
    quantity: int


@dataclass(frozen=True)
class LiquidationPlan:
    items: tuple[LiquidationItem, ...]
    projected_ratio: Decimal | None
    shortfall: bool
    status: MarginStatus


def _business_day(calendar: "TradingCalendar | None", day: date) -> bool:
    if calendar is None:
        return day.weekday() < 5
    try:
        return calendar.is_business_day(day, DayKind.SETTLEMENT)
    except CalendarError:
        return day.weekday() < 5  # ngoài khoảng lịch đã xác minh: chỉ bỏ cuối tuần


def next_business_day(calendar, day: date) -> date:
    day += timedelta(days=1)
    while not _business_day(calendar, day):
        day += timedelta(days=1)
    return day


def add_business_days(calendar, day: date, count: int) -> date:
    for _ in range(count):
        day = next_business_day(calendar, day)
    return day


def loan_due_date(calendar, start: date, term_days: int) -> date:
    """Ngày đến hạn = ngày giải ngân + thời hạn; rơi vào ngày nghỉ thì là ngày làm việc tiếp theo."""
    due = start + timedelta(days=term_days)
    while not _business_day(calendar, due):
        due += timedelta(days=1)
    return due


class MarginFacility:
    def __init__(self, policy: MarginPolicy):
        self.policy = policy
        self.principal = Decimal(0)
        self.interest = Decimal(0)
        self.paid_interest = Decimal(0)
        self.last_date: date | None = None
        self.call_since: date | None = None
        self.liquidation_since: date | None = None
        # Các khoản giải ngân còn nợ, cũ trước: (ngày giải ngân, ngày đến hạn, gốc còn lại).
        self.tranches: list[tuple[date, date, Decimal]] = []

    @property
    def total_interest(self) -> Decimal:
        return self.interest+self.paid_interest

    def overdue_principal(self, day: date) -> Decimal:
        return sum((amount for _, due, amount in self.tranches if day > due), Decimal(0))

    def next_due(self) -> date | None:
        return min((due for _, due, _ in self.tranches), default=None)

    def accrue(self, day: date) -> None:
        """Cộng lãi từng ngày lịch tới `day`; phần gốc quá hạn chịu lãi × overdue_multiplier."""
        if self.last_date is not None:
            if day < self.last_date:
                fail("TIME_REVERSED", "Ngày tính lãi không được lùi.")
            current = self.last_date
            while current < day:
                current += timedelta(days=1)
                base = Decimal(0)
                for _, due, amount in self.tranches:
                    base += amount * (self.policy.overdue_multiplier if current > due else 1)
                self.interest += (base*self.policy.annual_rate/365).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        self.last_date = day

    def borrow(self, amount: Decimal, day: date, calendar=None) -> None:
        self.accrue(day)
        if self.principal + amount > self.policy.credit_cap:
            fail("MARGIN_CREDIT_CAP", f"Vượt hạn mức vay {self.policy.credit_cap:,} đồng/khách hàng.")
        self.principal += amount
        self.tranches.append((day, loan_due_date(calendar, day, self.policy.term_days), amount))

    def repay(self, amount: Decimal, day: date) -> Decimal:
        """Thu nợ tự động: lãi trước, rồi gốc của khoản vay cũ nhất trước."""
        self.accrue(day)
        used = min(amount,self.principal+self.interest)
        interest_paid = min(used,self.interest)
        self.interest -= interest_paid
        self.paid_interest += interest_paid
        principal_paid = used-interest_paid
        self.principal -= principal_paid
        left, kept = principal_paid, []
        for start, due, tranche in self.tranches:
            take = min(left, tranche)
            left -= take
            if tranche - take > 0:
                kept.append((start, due, tranche - take))
        self.tranches = kept
        return used

    def credit_limit(self, symbol: str, price: int, quantity: int) -> Decimal:
        security = self.policy.security(symbol)
        return (Decimal(security.capped(price))*quantity*security.loan_ratio if security else Decimal(0))

    def collateral(self, account: SimAccount, marks: Mapping[str,int], *, include_orders=False,
                   in_session: bool = True) -> Decimal:
        """Tài sản bảo đảm quy đổi. Giá tính TSBĐ: trong phiên = tham chiếu; ngoài phiên = giá
        đóng cửa gần nhất (marks; thiếu thì tham chiếu); cả hai đều qua giá chặn nếu có."""
        quantities = {s:account.total_shares(s) for s in
                      set(account._positions)|{p.symbol for p in account._pending}}
        if include_orders:
            for o in account.orders:
                if o.active and o.side == OrderSide.BUY:
                    quantities[o.symbol] = quantities.get(o.symbol,0)+o.remaining_quantity
        total = Decimal(0)
        for symbol,qty in quantities.items():
            security = self.policy.security(symbol)
            if not qty or security is None or security.collateral_ratio == 0:
                continue
            total += Decimal(self.collateral_price(account, symbol, marks, in_session))*qty*security.collateral_ratio
        return total

    def collateral_price(self, account: SimAccount, symbol: str, marks: Mapping[str,int],
                         in_session: bool) -> int:
        security = self.policy.security(symbol)
        reference = account._margin_refs.get(symbol)
        mark = marks.get(symbol)
        base = reference if in_session else (mark if type(mark) is int and mark > 0 else reference)
        if type(base) is not int or base <= 0:
            fail("MISSING_MARGIN_PRICE", f"Thiếu giá tham chiếu/đóng cửa để tính tài sản bảo đảm của {symbol}.")
        return security.capped(base) if security else base

    def net_debt(self, account: SimAccount) -> Decimal:
        pending_cash = sum((p.cash for p in account._pending),Decimal(0))
        return max(Decimal(0),self.principal+self.interest-account._cash-pending_cash)

    def check_credit(self, account: SimAccount) -> None:
        credit = sum(account._credit_reservations.values(),Decimal(0))
        if credit:
            if self.principal + credit > self.policy.credit_cap:
                fail("MARGIN_CREDIT_CAP", f"Vượt hạn mức vay {self.policy.credit_cap:,} đồng/khách hàng.")
            # Phần tiền đang giữ không còn dùng để giảm nợ dự kiến.
            debt = max(Decimal(0),self.principal+self.interest+credit
                       -max(Decimal(0),account._cash-account.reserved_cash))
            assets = self.collateral(account,account._margin_marks,include_orders=True)
            if debt and assets*100 < debt*self.policy.initial:
                fail("MARGIN_INITIAL", "Không đủ tài sản quy đổi cho tỷ lệ margin ban đầu.")

    def status(self, account: SimAccount, marks: Mapping[str,int], day: date, *,
               in_session: bool = True) -> MarginStatus:
        self.accrue(day)
        calendar = account._book.calendar
        assets = self.collateral(account,marks,in_session=in_session)
        debt = self.net_debt(account)
        ratio = assets/debt*100 if debt else None
        if ratio is None or ratio > self.policy.warning:
            level = MarginLevel.SAFE
        elif ratio > self.policy.maintenance:
            level = MarginLevel.WARNING
        else:
            level = MarginLevel.CALL
        # Khỏi call / khỏi xử lý khi Rtt về tỷ lệ đảm bảo (85%).
        if ratio is None or ratio >= self.policy.restore:
            self.call_since = None
            self.liquidation_since = None
        else:
            if level == MarginLevel.CALL and self.call_since is None:
                self.call_since = day
            if ratio <= self.policy.liquidation and self.liquidation_since is None:
                self.liquidation_since = day
        deadline = (add_business_days(calendar, self.call_since, self.policy.grace_days)
                    if self.call_since is not None else None)
        liquidation_from = (next_business_day(calendar, self.liquidation_since)
                            if self.liquidation_since is not None else None)
        overdue = self.overdue_principal(day)
        reasons = []
        below_restore = ratio is not None and ratio < self.policy.restore
        if liquidation_from is not None and day >= liquidation_from and below_restore:
            reasons.append(f"Rtt đã xuống ≤ {self.policy.liquidation:.0f}% từ "
                           f"{self.liquidation_since:%d/%m}: xử lý tài sản để Rtt về ≥ {self.policy.restore:.0f}%.")
        if deadline is not None and day > deadline and below_restore:
            reasons.append(f"Hết hạn bổ sung ký quỹ ngày {deadline:%d/%m} mà Rtt vẫn dưới "
                           f"{self.policy.restore:.0f}%: xử lý tài sản.")
        if overdue > 0:
            reasons.append(f"Có {overdue:,.0f} đồng gốc vay quá hạn: xử lý tài sản để thu nợ quá hạn.")
        if reasons:
            level = MarginLevel.LIQUIDATION_DUE
        required = (max(Decimal(0), debt - assets*100/self.policy.restore).quantize(Decimal(1), rounding=ROUND_CEILING)
                    if below_restore else Decimal(0))
        return MarginStatus(assets,debt,ratio,level,self.call_since,deadline,self.principal,self.interest,
                            liquidation_from,tuple(reasons),self.next_due(),overdue,required)

    def liquidation_plan(self, account: SimAccount, marks: Mapping[str,int], day: date, *,
                         in_session: bool = True,
                         sale_prices: Mapping[str,int] | None = None) -> LiquidationPlan:
        """Bán bao nhiêu để Rtt về ≥ 85% và thu đủ nợ quá hạn. sale_prices: giá dự kiến bán
        (giá thị trường); marks: giá tính TSBĐ ngoài phiên. Chỉ bán CP đã về, chưa bị giữ."""
        status = self.status(account,marks,day,in_session=in_session)
        if status.level != MarginLevel.LIQUIDATION_DUE:
            return LiquidationPlan((),status.ratio,False,status)
        sale_prices = sale_prices or marks
        assets,debt = status.collateral,status.net_debt
        # Nợ quá hạn phải thu bằng tiền bán (gốc quá hạn + toàn bộ lãi đang nợ).
        overdue_need = status.overdue_principal + self.interest if status.overdue_principal else Decimal(0)
        target = self.policy.restore/100

        def satisfied(a: Decimal, d: Decimal, need: Decimal) -> bool:
            return (d == 0 or a*100 >= d*self.policy.restore) and need <= 0

        items = []
        for symbol in sorted(account._positions):
            if satisfied(assets, debt, overdue_need):
                break
            available = account.available_shares(symbol)//100*100
            if not available:
                continue
            price = sale_prices.get(symbol)
            if type(price) is not int or price <= 0:
                fail("MISSING_MARGIN_PRICE", f"Thiếu giá để lập kế hoạch bán {symbol}.")
            sec = self.policy.security(symbol)
            per_share = (Decimal(self.collateral_price(account,symbol,marks,in_session))*sec.collateral_ratio
                         if sec else Decimal(0))
            net_unit = Decimal(price)*(1-account.fees.sell_rate-account.fees.sell_tax)
            denominator = target*net_unit-per_share
            required = max(Decimal(0),(target*debt-assets)/denominator) if denominator > 0 else Decimal(available)
            if overdue_need > 0:
                required = max(required, overdue_need/net_unit)
            qty = min(available,int((required/100).to_integral_value(rounding=ROUND_CEILING))*100)
            qty = max(qty, 100)
            while True:
                fee,tax = account.fees.charge(qty*price,OrderSide.SELL)
                proceeds = Decimal(qty*price)-fee-tax
                new_assets = assets-per_share*qty
                new_debt = max(Decimal(0),debt-proceeds)
                if satisfied(new_assets, new_debt, overdue_need-proceeds) or qty == available:
                    break
                qty = min(available,qty+100)
            items.append(LiquidationItem(symbol,qty))
            assets,debt,overdue_need = new_assets,new_debt,overdue_need-proceeds
        projected = assets/debt*100 if debt else None
        return LiquidationPlan(tuple(items),projected,not satisfied(assets,debt,overdue_need),status)
