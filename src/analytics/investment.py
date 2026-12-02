"""Hiệu quả đầu tư theo kỳ, theo tháng, thống kê giao dịch, lãi/lỗ theo mã, điểm rủi ro.

Dựng trên chuỗi tài sản ròng theo ngày (performance.nav_series) và sổ khớp lệnh. Không gọi mạng,
không dùng Streamlit. Công thức (chi tiết: docs/phan_tich.md, mục 5):

1. Lợi nhuận một khoảng (kỳ 1 tuần…3 năm, tháng, năm): TWR trong khoảng = Π(1 + r_d) − 1 trên các ngày
   trong khoảng (r_d như performance.py, tiền nạp coi vào đầu ngày). Lãi/lỗ (đồng) = Σ (NAV_d − NAV_{d−1} − vốn nạp_d).
   Một kỳ chỉ có số khi tài khoản đã có từ đầu kỳ; không thì "chưa đủ dữ liệu" (None).
2. VN-Index một khoảng: đóng cửa ngày cuối khoảng / đóng cửa phiên liền trước khoảng − 1.
3. So sánh: % số tháng có lãi, tháng cao nhất / thấp nhất, trung bình các tháng, trung bình các năm (năm
   dương lịch, năm chưa trọn vẫn tính và ghi rõ). Beta = cov(r_bạn, r_VNI) / var(r_VNI) trên lợi nhuận
   ngày khớp cặp, chỉ tính khi có ≥ MIN_BETA_DAYS cặp (Sharpe 1964, mô hình CAPM).
4. Lệnh bán đã đóng: gộp các lần khớp của cùng lệnh bán; giá vốn theo bình quân gồm phí mua (src/finance/pnl).
5. Điểm rủi ro 1–10 = 1 + 9 × (0,4·C + 0,4·L + 0,2·K), ba phần cùng thang 0..1:
   C (dồn vốn, theo luật 5/10/40 của UCITS 2009/65/EC Điều 52) = trung bình của
     min(1, max(0, (w_max − 10%) / 90%)) và min(1, max(0, (Σ w>5% − 40%) / 60%)), w tính trên tổng tài sản;
   L (vay) = min(1, dư nợ / tài sản ròng): 1 = vay bằng vốn tự có, mức tối đa khi vay theo tỷ lệ cho vay
     cao nhất 50% của danh mục ký quỹ VPBankS 21/10/2026 (docs/quy_tac_giao_dich.md); đang bị call (Rtt dưới 80%, VPBankS) thì L = 1;
   K (phơi nhiễm) = 1 − tỷ trọng tiền.
   Các mốc lấy từ nguồn trên; trọng số 0,4/0,4/0,2 và thang 1–10 là cách sản phẩm tự đặt để gộp thành một
   con số dễ đọc, không phải chuẩn của cơ quan nào.
"""
from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

from src.analytics.performance import DailyPoint, daily_returns
from src.analytics.risk import UCITS_AGGREGATE_LIMIT, UCITS_LARGE_POSITION, UCITS_SINGLE_LIMIT, RiskReport
from src.finance.account import Execution, FeeSchedule
from src.finance.orders import OrderSide
from src.finance.pnl import calculate_pnl

MIN_BETA_DAYS = 20
PERIODS = (("1 tuần", 7), ("1 tháng", "1M"), ("3 tháng", "3M"), ("6 tháng", "6M"), ("1 năm", "12M"),
           ("3 năm", "36M"))
W_CONCENTRATION, W_LEVERAGE, W_EXPOSURE = 0.4, 0.4, 0.2


# ---------- khoảng thời gian ----------

def months_before(day: date, n: int) -> date:
    month = day.month - n
    year = day.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def period_start(end: date, length) -> date:
    if isinstance(length, int):
        return end - timedelta(days=length)
    return months_before(end, int(length[:-1]))


@dataclass(frozen=True)
class Window:
    label: str
    start: date | None          # ngày mốc (NAV đầu kỳ); None = từ lúc bắt đầu
    twr: float | None
    profit: Decimal | None
    benchmark: float | None


def window_return(points: Sequence[DailyPoint], after: date | None, end: date) -> tuple[float, Decimal] | None:
    """(TWR, lãi/lỗ đồng) trên các ngày d với after < d ≤ end (after=None: từ ngày đầu). Không có ngày nào → None."""
    returns = daily_returns(points)
    growth, profit, seen = 1.0, Decimal(0), False
    previous = Decimal(0)
    for p, r in zip(points, returns):
        if (after is None or p.day > after) and p.day <= end:
            growth *= 1 + r
            profit += p.nav - previous - p.flow
            seen = True
        previous = p.nav
    return (growth - 1, profit) if seen else None


def index_return(index: Mapping[date, float], after: date | None, end: date) -> float | None:
    """VN-Index từ đóng cửa phiên cuối ≤ after (after=None: phiên đầu tiên có) tới đóng cửa phiên cuối ≤ end."""
    upto = [d for d in index if d <= end]
    if not upto:
        return None
    if after is None:
        base_day = min(index)
    else:
        before = [d for d in index if d <= after]
        if not before:
            return None
        base_day = max(before)
    base = index[base_day]
    return index[max(upto)] / base - 1 if base and base > 0 else None


def period_windows(points: Sequence[DailyPoint], index: Mapping[date, float], start: date,
                   end: date) -> list[Window]:
    """Các kỳ 1 tuần … 3 năm và "Tất cả". Kỳ bắt đầu trước ngày có tài khoản → chưa đủ dữ liệu (None)."""
    out = []
    for label, length in PERIODS:
        after = period_start(end, length)
        result = window_return(points, after, end) if after >= start else None
        out.append(Window(label, after, *(result or (None, None)), index_return(index, after, end)))
    before = [d for d in index if d < start]
    total = window_return(points, None, end)
    out.append(Window("Tất cả", None, *(total or (None, None)),
                      index_return(index, max(before) if before else None, end)))
    return out


# ---------- theo tháng, theo năm ----------

@dataclass(frozen=True)
class MonthRow:
    month: date                  # ngày 1 của tháng
    twr: float
    profit: Decimal
    benchmark: float | None
    partial: bool                # tháng chưa trọn (tháng đầu bắt đầu giữa tháng / tháng hiện tại)


def monthly(points: Sequence[DailyPoint], index: Mapping[date, float], today: date) -> list[MonthRow]:
    months = sorted({date(p.day.year, p.day.month, 1) for p in points})
    out = []
    first = points[0].day if points else None
    for m in months:
        last_day = date(m.year, m.month, calendar.monthrange(m.year, m.month)[1])
        result = window_return(points, m - timedelta(days=1), last_day)
        if result is None:
            continue
        partial = (first is not None and first > m) or (today <= last_day)
        # Tháng bắt đầu tập: VN-Index tính từ phiên liền trước ngày bắt đầu (như performance.py), không từ đầu tháng.
        base = max(m, first) - timedelta(days=1) if first else m - timedelta(days=1)
        out.append(MonthRow(m, result[0], result[1], index_return(index, base, last_day), partial))
    return out


def yearly(points: Sequence[DailyPoint], index: Mapping[date, float]) -> list[tuple[int, float, float | None]]:
    years = sorted({p.day.year for p in points})
    first = points[0].day if points else None
    out = []
    for y in years:
        result = window_return(points, date(y - 1, 12, 31), date(y, 12, 31))
        base = max(date(y, 1, 1), first) - timedelta(days=1) if first else date(y - 1, 12, 31)
        if result:
            out.append((y, result[0], index_return(index, base, date(y, 12, 31))))
    return out


def beta(points: Sequence[DailyPoint], index: Mapping[date, float]) -> tuple[float | None, int]:
    """(Beta, số cặp ngày). Lợi nhuận ngày của chỉ số = đóng cửa ngày / đóng cửa phiên trước − 1."""
    days = sorted(index)
    prev = {d: days[i - 1] for i, d in enumerate(days) if i}
    mine = dict(zip((p.day for p in points), daily_returns(points)))
    pairs = [(mine[d], index[d] / index[prev[d]] - 1) for d in list(mine)[1:] if d in prev and index[prev[d]]]
    n = len(pairs)
    if n < MIN_BETA_DAYS:
        return None, n
    mx = sum(m for _, m in pairs) / n
    my = sum(p for p, _ in pairs) / n
    var = sum((m - mx) ** 2 for _, m in pairs) / (n - 1)
    cov = sum((p - my) * (m - mx) for p, m in pairs) / (n - 1)
    return (cov / var if var > 0 else None), n


@dataclass(frozen=True)
class Compare:
    months: int
    win_months: float | None
    best: tuple[date, float] | None
    worst: tuple[date, float] | None
    average_month: float | None
    average_year: float | None
    years: int


def compare(rows: Sequence[tuple[date, float]], years: Sequence[float]) -> Compare:
    n = len(rows)
    return Compare(
        n, sum(1 for _, r in rows if r > 0) / n if n else None,
        max(rows, key=lambda x: x[1]) if rows else None, min(rows, key=lambda x: x[1]) if rows else None,
        sum(r for _, r in rows) / n if n else None,
        sum(years) / len(years) if years else None, len(years))


# ---------- sổ khớp: trạng thái theo ngày ----------

def holdings_on(executions: Sequence[Execution], deposits_until: Decimal, day: date) -> tuple[Decimal, dict[str, int]]:
    """(tiền theo ngày khớp, số CP từng mã) cuối ngày `day`. Tiền âm = đang vay."""
    cash = Decimal(deposits_until)
    shares: dict[str, int] = {}
    for e in executions:
        if e.time.date() > day:
            break
        if e.side == OrderSide.BUY:
            cash -= Decimal(e.notional) + e.fee
            shares[e.symbol] = shares.get(e.symbol, 0) + e.quantity
        else:
            cash += Decimal(e.notional) - e.fee - e.tax
            shares[e.symbol] = shares.get(e.symbol, 0) - e.quantity
    return cash, {s: q for s, q in shares.items() if q}


# ---------- điểm rủi ro ----------

@dataclass(frozen=True)
class RiskScore:
    score: float                 # 1..10
    concentration: float         # C 0..1
    leverage: float              # L 0..1
    exposure: float              # K 0..1


def risk_score(weights: Sequence[float], cash_weight: float, debt: Decimal, nav: Decimal,
               in_call: bool = False) -> RiskScore:
    """weights: tỷ trọng từng mã trên tổng tài sản (0..1)."""
    w_max = max(weights, default=0.0)
    large = sum(w for w in weights if w > UCITS_LARGE_POSITION)
    c1 = min(1.0, max(0.0, (w_max - UCITS_SINGLE_LIMIT) / (1 - UCITS_SINGLE_LIMIT)))
    c2 = min(1.0, max(0.0, (large - UCITS_AGGREGATE_LIMIT) / (1 - UCITS_AGGREGATE_LIMIT)))
    c = (c1 + c2) / 2
    if in_call:
        lev = 1.0
    elif debt > 0:
        lev = 1.0 if nav <= 0 else min(1.0, float(debt / nav))
    else:
        lev = 0.0
    k = min(1.0, max(0.0, 1 - cash_weight))
    score = 1 + 9 * (W_CONCENTRATION * c + W_LEVERAGE * lev + W_EXPOSURE * k)
    return RiskScore(round(score, 1), c, lev, k)


def score_from_report(report: RiskReport) -> RiskScore:
    nav = report.total_assets - report.debt
    return risk_score([w for _, w in report.weights], report.cash_weight or 0.0, report.debt, nav,
                      in_call=report.drop_to_call is not None and report.drop_to_call <= 0)


def monthly_risk(executions: Sequence[Execution], *, initial_capital: Decimal | int,
                 deposits: Sequence[tuple[datetime, Decimal]], points: Sequence[DailyPoint],
                 closes: Mapping[date, Mapping[str, int]], current: RiskReport | None,
                 today: date) -> list[tuple[date, RiskScore]]:
    """Điểm rủi ro ở ngày định giá cuối mỗi tháng. Tháng hiện tại dùng danh mục đang có (giá tab Tài sản,
    Rtt thật); tháng trước dựng lại từ sổ khớp với giá đóng cửa (dư nợ = phần tiền âm)."""
    execs = sorted(executions, key=lambda e: e.time)
    last_of: dict[date, date] = {}
    for p in points:
        last_of[date(p.day.year, p.day.month, 1)] = p.day
    out = []
    for month, day in sorted(last_of.items()):
        if current is not None and month == date(today.year, today.month, 1):
            out.append((month, score_from_report(current)))
            continue
        flows = Decimal(initial_capital) + sum((Decimal(a) for t, a in deposits if t.date() <= day), Decimal(0))
        cash, shares = holdings_on(execs, flows, day)
        last: dict[str, int] = {}
        for d in sorted(closes):
            if d <= day:
                last.update(closes[d])
        values = {s: Decimal(last.get(s, 0)) * q for s, q in shares.items() if q > 0}
        stock = sum(values.values(), Decimal(0))
        debt = max(Decimal(0), -cash)
        total = stock + max(cash, Decimal(0))
        if total <= 0:
            continue
        weights = [float(v / total) for v in values.values()]
        out.append((month, risk_score(weights, float(max(cash, Decimal(0)) / total), debt, total - debt)))
    return out


# ---------- lệnh bán đã đóng ----------

@dataclass(frozen=True)
class ClosedTrade:
    order_id: str
    symbol: str
    sold_on: date
    quantity: int
    average_cost: float          # đồng/CP, gồm phí mua
    average_sell: float          # đồng/CP (giá khớp)
    profit: Decimal              # lãi ròng sau phí, thuế bán
    profit_pct: float            # profit / giá vốn phân bổ
    holding_days: float


def closed_trades(executions: Sequence[Execution], *, as_of: datetime,
                  fees: FeeSchedule | None = None) -> list[ClosedTrade]:
    execs = sorted(executions, key=lambda e: e.time)
    report = calculate_pnl(execs, {}, as_of=as_of, fees=fees)
    by_id = {e.id: e for e in execs}
    groups: dict[str, dict] = {}
    for sale in report.sales:
        e = by_id[sale.execution_id]
        g = groups.setdefault(e.order_id, {"symbol": e.symbol, "day": e.time.date(), "qty": 0,
                                           "cost": Fraction(0), "notional": 0, "profit": Fraction(0),
                                           "days": Fraction(0)})
        g["day"] = max(g["day"], e.time.date())
        g["qty"] += sale.quantity
        g["cost"] += sale.allocated_cost
        g["notional"] += e.notional
        g["profit"] += sale.profit
        g["days"] += sale.holding_days * sale.quantity
    out = []
    for oid, g in groups.items():
        q = g["qty"]
        out.append(ClosedTrade(oid, g["symbol"], g["day"], q, float(g["cost"] / q), g["notional"] / q,
                               Decimal(g["profit"].numerator) / g["profit"].denominator,
                               float(g["profit"] / g["cost"]) if g["cost"] else 0.0, float(g["days"] / q)))
    return sorted(out, key=lambda t: t.sold_on, reverse=True)


@dataclass(frozen=True)
class TradeStats:
    trades: int
    wins: int
    win_rate: float | None
    average_days: float | None
    average_win_pct: float | None
    average_loss_pct: float | None
    total_profit: Decimal


def trade_stats(trades: Sequence[ClosedTrade]) -> TradeStats:
    wins = [t for t in trades if t.profit > 0]
    losses = [t for t in trades if t.profit < 0]
    n = len(trades)
    return TradeStats(
        n, len(wins), len(wins) / n if n else None,
        sum(t.holding_days for t in trades) / n if n else None,
        sum(t.profit_pct for t in wins) / len(wins) if wins else None,
        sum(t.profit_pct for t in losses) / len(losses) if losses else None,
        sum((t.profit for t in trades), Decimal(0)))


# ---------- lãi/lỗ tổng hợp theo mã ----------

@dataclass
class SymbolSummary:
    symbol: str
    quantity: int = 0
    average_cost: float | None = None
    market_value: int | None = None
    unrealized: Decimal | None = None
    realized: Decimal = Decimal(0)
    buy_qty: int = 0
    buy_value: int = 0
    sell_qty: int = 0
    sell_value: int = 0
    orders: set = field(default_factory=set)

    @property
    def traded_value(self) -> int:
        return self.buy_value + self.sell_value


def by_symbol(executions: Sequence[Execution], marks: Mapping[str, int], *, as_of: datetime,
              fees: FeeSchedule | None = None) -> list[SymbolSummary]:
    execs = sorted(executions, key=lambda e: e.time)
    report = calculate_pnl(execs, {s: int(p) for s, p in marks.items() if p}, as_of=as_of, fees=fees)
    rows: dict[str, SymbolSummary] = {}
    for e in execs:
        row = rows.setdefault(e.symbol, SymbolSummary(e.symbol))
        row.orders.add(e.order_id)
        if e.side == OrderSide.BUY:
            row.buy_qty += e.quantity
            row.buy_value += e.notional
        else:
            row.sell_qty += e.quantity
            row.sell_value += e.notional
    sym_of = {e.id: e.symbol for e in execs}
    for sale in report.sales:
        rows[sym_of[sale.execution_id]].realized += Decimal(sale.profit.numerator) / sale.profit.denominator
    for p in report.positions:
        row = rows[p.symbol]
        row.quantity, row.average_cost, row.market_value = p.quantity, float(p.average_cost), p.market_value
        if p.unrealized_net is not None:
            row.unrealized = Decimal(p.unrealized_net.numerator) / p.unrealized_net.denominator
    return sorted(rows.values(), key=lambda r: (-(r.market_value or 0), -r.traded_value))
