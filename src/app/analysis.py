"""Gom dữ liệu cho tab Hiệu quả đầu tư rồi gọi lớp phân tích (src/analytics/).

Đầu vào:
- Tài khoản giả lập (đọc file, chỉ đọc): sổ khớp lệnh, lệnh, vốn nạp, lãi vay, giá đối ứng lúc đặt.
- `state` của bàn giao dịch (cùng dữ liệu trang Tài sản đang hiện): giá thị trường hiện tại, tiền, dư nợ,
  Rtt — để số ở tab Hiệu quả đầu tư khớp với tab Tài sản.
- Giá đóng cửa từng ngày: `data/thi_truong/gia_ngay.csv` (SSI REST), bổ sung bằng ảnh chụp cuối phiên
  `data/thi_truong/cuoi_phien/<ngày>.json` khi REST thiếu. VN-Index lấy cùng cách.
Không gọi mạng, không dùng Streamlit (kiểm thử được). Lấy giá qua REST ở components/account_feed.py.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.analytics import behavior, costs, investment, performance, risk
from src.data.market_store import DailyPrices, eod_path, last_finished_day, load_eod
from src.data.schema import VN_TZ

INDEX = "VNINDEX"


@dataclass
class Analysis:
    start: date | None
    as_of: datetime
    symbols: tuple[str, ...] = ()
    points: list = field(default_factory=list)                 # performance.DailyPoint
    index_closes: dict[date, float] = field(default_factory=dict)
    performance: performance.PerformanceReport | None = None
    risk: risk.RiskReport | None = None
    costs: costs.CostReport | None = None
    behavior: behavior.BehaviorReport | None = None
    gaps: list[str] = field(default_factory=list)              # thiếu dữ liệu, để ghi rõ trên trang
    # Tab Hiệu quả đầu tư (src/analytics/investment.py)
    closes: dict = field(default_factory=dict)                 # {ngày: {mã: giá đóng cửa}}
    windows: list = field(default_factory=list)                # investment.Window: 1 tuần … Tất cả
    months: list = field(default_factory=list)                 # investment.MonthRow
    years: list = field(default_factory=list)                  # (năm, TWR, VN-Index)
    beta: float | None = None
    beta_days: int = 0
    risk_months: list = field(default_factory=list)            # (tháng, investment.RiskScore)
    trades: list = field(default_factory=list)                 # investment.ClosedTrade (lệnh bán đã đóng)
    by_symbol: list = field(default_factory=list)              # investment.SymbolSummary

    @property
    def empty(self) -> bool:
        return self.start is None


def start_day(account: Any) -> date | None:
    """Ngày bắt đầu tập: ngày sớm nhất có lệnh, lần khớp hoặc lần nạp vốn. Chưa làm gì thì None."""
    moments = [o.created_at for o in account.orders] + [e.time for e in account.executions]
    moments += [t for t, _ in account.deposits]
    return min(moments).astimezone(VN_TZ).date() if moments else None


def analysis_moment(now: datetime) -> datetime:
    """Thời điểm tính: hôm nay nếu là ngày làm việc; thứ Bảy/Chủ nhật thì lấy 15:00 phiên gần nhất, để
    không thêm một ngày không có giao dịch vào chuỗi tài sản."""
    if now.weekday() < 5:
        return now
    return datetime.combine(last_finished_day(now), time(15, 0), tzinfo=now.tzinfo)


def daily_closes(prices: DailyPrices, market_dir: Path | None, symbols, start: date,
                 end: date) -> tuple[dict[date, dict[str, int]], dict[date, float]]:
    """(giá đóng cửa theo ngày của các mã, VN-Index theo ngày) trong [start − 10 ngày, end].

    REST (gia_ngay.csv) trước; ngày/mã REST chưa có thì lấy giá khớp cuối trong ảnh chụp cuối phiên."""
    first = start - timedelta(days=10)
    closes: dict[date, dict[str, int]] = {}
    for symbol in symbols:
        for bar in prices.bars(symbol):
            if first <= bar.day <= end:
                closes.setdefault(bar.day, {})[symbol] = round(bar.close)
    index = {bar.day: float(bar.close) for bar in prices.bars(INDEX) if first <= bar.day <= end}
    if market_dir is not None:
        day = first
        while day <= end:
            eod = load_eod(eod_path(market_dir, day)) if day.weekday() < 5 else None
            if eod:
                cols = eod.get("cols") or []
                rows = eod.get("rows") or {}
                if "p" in cols:
                    i = cols.index("p")
                    for symbol in symbols:
                        row = rows.get(symbol)
                        if row and row[i] and symbol not in closes.get(day, {}):
                            closes.setdefault(day, {})[symbol] = int(row[i])
                for item in eod.get("indices") or []:
                    if item and item[0] == INDEX and item[1] and day not in index:
                        index[day] = float(item[1])
            day += timedelta(days=1)
    return closes, index


def _marks(state: Mapping) -> dict[str, int]:
    return {p["symbol"]: int(p["mark"]) for p in state.get("positions") or [] if p.get("mark")}


CLOSE_TIME = time(15, 0)


def analyze(account: Any, state: Mapping, prices: DailyPrices, market_dir: Path | None,
            now: datetime, replay: bool = False) -> Analysis:
    """Tính các chỉ số phân tích cho một tài khoản. `state` là trạng thái bàn giao dịch (account_feed.fetch().state).

    replay=True (tài khoản phát lại): `now` là giờ phát lại (đồng hồ tài khoản). Không dùng giá
    đóng cửa / VN-Index của chính ngày đó khi giờ phát lại còn trước 15:00 — số đó có sau thời điểm đang phát,
    dùng là nhìn trước tương lai. Ngày sau ngày phát lại vốn đã bị loại vì chỉ lấy tới `end`."""
    as_of = analysis_moment(now)
    start = start_day(account)
    if start is None:
        return Analysis(None, as_of)
    end = as_of.date()
    executions = sorted(account.executions, key=lambda e: e.time)
    symbols = tuple(sorted({e.symbol for e in executions}))
    closes, index_closes = daily_closes(prices, market_dir, symbols, start, end)
    if replay and as_of.astimezone(VN_TZ).time() < CLOSE_TIME:
        closes.pop(end, None)
        index_closes.pop(end, None)
    marks = _marks(state)
    trading_days = [d for d in index_closes if start <= d <= end]
    interest = account.interest_cost
    result = Analysis(start, as_of, symbols, index_closes=index_closes)

    perf = performance.performance_report(
        executions, initial_capital=account.initial_cash, deposits=account.deposits, start=start,
        as_of=as_of, days=trading_days, closes=closes, index_closes=index_closes, final_marks=marks,
        interest=interest, fees=account.fees)
    result.performance = perf
    result.points = performance.nav_series(
        executions, initial_capital=account.initial_cash, deposits=account.deposits, start=start,
        days=trading_days, closes=closes, as_of=end, final_marks=marks, interest=interest)
    if perf.benchmark is None:
        result.gaps.append("Chưa có VN-Index đóng cửa cho khoảng thời gian này nên chưa so được với thị trường.")
    if perf.estimated_days:
        result.gaps.append(f"{perf.estimated_days} ngày phải định giá bằng giá gần nhất trước đó (thiếu giá "
                           "đóng cửa đúng ngày).")

    margin = state.get("margin") or {}
    positions = {p["symbol"]: Decimal(str(p["value"])) for p in state.get("positions") or [] if p.get("value")}
    cash = Decimal(str(state.get("cash") or 0)) + Decimal(str(state.get("pending_cash") or 0))
    result.risk = risk.risk_report(positions, cash=cash, debt=Decimal(str(margin.get("debt") or 0)),
                                   rtt=margin.get("ratio") if margin.get("enabled") else None)

    nav = Decimal(str(state["nav"])) if state.get("nav") is not None else perf.nav
    result.costs = costs.cost_report(executions, account.orders, account.order_benchmarks(), nav=nav,
                                     contributed=account.contributed_capital, interest=interest)

    navs = [p.nav for p in result.points]
    average_nav = sum(navs, Decimal(0)) / len(navs) if navs else Decimal(0)
    result.behavior = behavior.behavior_report(executions, average_nav=average_nav, days=len(navs),
                                               closes=closes, as_of=as_of, final_marks=marks)

    # Hiệu quả đầu tư: kỳ, tháng, năm, beta, điểm rủi ro, lệnh bán đã đóng, lãi/lỗ theo mã.
    points = result.points
    result.closes = closes
    if points:
        result.windows = investment.period_windows(points, index_closes, start, end)
        result.months = investment.monthly(points, index_closes, end)
        result.years = investment.yearly(points, index_closes)
        result.beta, result.beta_days = investment.beta(points, index_closes)
        result.risk_months = investment.monthly_risk(
            executions, initial_capital=account.initial_cash, deposits=list(account.deposits), points=points,
            closes=closes, current=result.risk, today=end)
    result.trades = investment.closed_trades(executions, as_of=as_of, fees=account.fees)
    result.by_symbol = investment.by_symbol(executions, marks, as_of=as_of, fees=account.fees)
    return result


def growth_series(result: Analysis) -> list[dict]:
    """Dữ liệu biểu đồ: lợi nhuận lũy kế (%) của tài khoản (TWR) và VN-Index theo ngày, cùng mốc bắt đầu."""
    rows = []
    wealth = 1.0
    returns = performance.daily_returns(result.points)
    index = result.index_closes
    before = [d for d in index if result.start and d < result.start]
    base_day = max(before) if before else (result.start if result.start in index else None)
    base = index.get(base_day) if base_day else None
    for point, r in zip(result.points, returns):
        wealth *= 1 + r
        rows.append({"Ngày": point.day.isoformat(), "Đường": "Tài khoản của bạn",
                     "Lợi nhuận": (wealth - 1) * 100, "Ước tính": point.estimated})
        upto = [d for d in index if d <= point.day]
        if base and upto:
            rows.append({"Ngày": point.day.isoformat(), "Đường": "VN-Index",
                         "Lợi nhuận": (index[max(upto)] / base - 1) * 100, "Ước tính": False})
    return rows
