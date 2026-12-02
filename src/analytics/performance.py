"""Hiệu quả đầu tư của tài khoản giả lập.

Công thức (chi tiết và nguồn: docs/phan_tich.md):

1. Tài sản ròng cuối mỗi ngày (NAV) dựng lại từ sổ khớp lệnh:
   NAV_d = tiền_d + Σ số CP_d × giá đóng cửa_d.
   tiền_d = vốn đã nạp tới ngày d − Σ mua (giá × KL + phí) + Σ bán (giá × KL − phí − thuế).
   Ghi nhận theo NGÀY KHỚP (kế toán theo ngày giao dịch): tiền bán chờ T+2 vẫn là tài sản của bạn.
   Lãi vay margin chỉ có tổng nên trừ vào ngày cuối.
   Vay margin không làm đổi NAV (tiền vay vào = nợ tăng), nên tiền âm ở đây chính là dư nợ.
2. Lợi nhuận theo thời gian (TWR, time-weighted return — chuẩn GIPS của CFA Institute):
   r_d = NAV_d / (NAV_{d−1} + vốn nạp_d) − 1 (coi tiền nạp vào đầu ngày), TWR = Π(1 + r_d) − 1.
   TWR không bị tiền nạp thêm làm méo, nên so được với chỉ số.
3. VN-Index cùng kỳ: chỉ số đóng cửa ngày cuối / chỉ số đóng cửa phiên liền TRƯỚC ngày bắt đầu − 1
   (tức mốc chỉ số lúc bạn bắt đầu). Chênh lệch = TWR − lợi nhuận VN-Index.
4. Mức sụt giảm lớn nhất (max drawdown) trên chuỗi TWR lũy kế:
   MDD = max_t (đỉnh trước t − giá trị t) / đỉnh trước t.
5. Tỷ lệ lệnh lãi = số lệnh bán có lãi ròng (sau phí, thuế, theo giá vốn bình quân) / số lệnh bán.

Giá trị là ước tính của mô hình giả lập, không phải khuyến nghị đầu tư.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from src.finance.account import Execution, FeeSchedule
from src.finance.orders import OrderSide
from src.finance.pnl import calculate_pnl


@dataclass(frozen=True)
class DailyPoint:
    day: date
    nav: Decimal       # tài sản ròng cuối ngày (đồng)
    flow: Decimal      # vốn nạp trong ngày (ngày đầu gồm vốn ban đầu)
    estimated: bool    # có mã phải dùng giá thay thế (thiếu giá đóng cửa ngày đó)


@dataclass(frozen=True)
class WinStats:
    closed_orders: int
    wins: int
    losses: int
    rate: float | None          # None khi chưa có lệnh bán nào
    average_win: Decimal | None
    average_loss: Decimal | None


@dataclass(frozen=True)
class PerformanceReport:
    start: date
    end: date
    days: int                     # số ngày có định giá
    contributed: Decimal          # tổng vốn đã nạp
    nav: Decimal                  # tài sản ròng ngày cuối
    profit: Decimal               # NAV − vốn đã nạp
    simple_return: float          # profit / vốn đã nạp
    twr: float                    # lợi nhuận theo thời gian
    benchmark: float | None       # VN-Index cùng kỳ
    excess: float | None          # twr − benchmark
    max_drawdown: float           # 0..1
    drawdown_peak: date | None
    drawdown_trough: date | None
    wins: WinStats
    estimated_days: int           # số ngày phải dùng giá thay thế


def _day(moment: datetime) -> date:
    return moment.date()


def nav_series(executions: Iterable[Execution], *, initial_capital: Decimal | int,
               deposits: Iterable[tuple[datetime, Decimal]], start: date, days: Iterable[date],
               closes: Mapping[date, Mapping[str, int]], as_of: date,
               final_marks: Mapping[str, int] | None = None,
               interest: Decimal | int = 0) -> list[DailyPoint]:
    """Tài sản ròng cuối từng ngày từ `start` tới `as_of`.

    days: các ngày giao dịch cần định giá (thường là các ngày có chỉ số đóng cửa); luôn thêm `start`,
    `as_of`, ngày có khớp lệnh và ngày nạp vốn. Thiếu giá đóng cửa của một mã thì dùng giá đóng
    cửa gần nhất trước đó, chưa có nữa thì giá khớp gần nhất của chính bạn (đánh dấu estimated).
    final_marks: giá dùng cho ngày `as_of` (ví dụ giá đang khớp trong phiên), ưu tiên hơn closes.
    """
    execs = sorted(executions, key=lambda e: e.time)
    flows_by_day: dict[date, Decimal] = {start: Decimal(initial_capital)}
    for moment, amount in deposits:
        d = max(_day(moment), start)
        flows_by_day[d] = flows_by_day.get(d, Decimal(0)) + Decimal(amount)
    calendar = {d for d in days if start <= d <= as_of} | {start, as_of}
    calendar |= {_day(e.time) for e in execs if start <= _day(e.time) <= as_of}
    calendar |= {d for d in flows_by_day if d <= as_of}

    cash = Decimal(0)
    shares: dict[str, int] = {}
    last_close: dict[str, int] = {}
    last_fill: dict[str, int] = {}
    points: list[DailyPoint] = []
    i = 0
    for d in sorted(calendar):
        flow = flows_by_day.get(d, Decimal(0))
        cash += flow
        while i < len(execs) and _day(execs[i].time) <= d:
            e = execs[i]
            if e.side == OrderSide.BUY:
                cash -= Decimal(e.notional) + e.fee
                shares[e.symbol] = shares.get(e.symbol, 0) + e.quantity
            else:
                cash += Decimal(e.notional) - e.fee - e.tax
                shares[e.symbol] = shares.get(e.symbol, 0) - e.quantity
            last_fill[e.symbol] = e.price
            i += 1
        last_close.update(closes.get(d, {}))
        estimated = False
        value = Decimal(0)
        for symbol, qty in shares.items():
            if not qty:
                continue
            price = None
            if d == as_of and final_marks and final_marks.get(symbol):
                price = final_marks[symbol]
            elif symbol in closes.get(d, {}):
                price = closes[d][symbol]
            else:
                estimated = True
                price = last_close.get(symbol) or last_fill.get(symbol)
            value += Decimal(price or 0) * qty
        nav = cash + value - (Decimal(interest) if d == as_of else Decimal(0))
        points.append(DailyPoint(d, nav, flow, estimated))
    return points


def daily_returns(points: Sequence[DailyPoint]) -> list[float]:
    """r_d = NAV_d / (NAV_{d−1} + vốn nạp_d) − 1; tiền nạp coi như vào đầu ngày."""
    out: list[float] = []
    previous = Decimal(0)
    for p in points:
        base = previous + p.flow
        out.append(float(p.nav / base) - 1 if base > 0 else 0.0)
        previous = p.nav
    return out


def time_weighted_return(points: Sequence[DailyPoint]) -> float:
    growth = 1.0
    for r in daily_returns(points):
        growth *= 1 + r
    return growth - 1


def max_drawdown(points: Sequence[DailyPoint]) -> tuple[float, date | None, date | None]:
    """(MDD, ngày đỉnh, ngày đáy) trên chuỗi TWR lũy kế; 0 nếu chưa từng giảm."""
    wealth, peak, peak_day = 1.0, 1.0, None
    worst, worst_peak, worst_trough = 0.0, None, None
    for p, r in zip(points, daily_returns(points)):
        wealth *= 1 + r
        if wealth >= peak:
            peak, peak_day = wealth, p.day
        elif peak > 0 and (peak - wealth) / peak > worst:
            worst, worst_peak, worst_trough = (peak - wealth) / peak, peak_day, p.day
    return worst, worst_peak, worst_trough


def benchmark_return(index_closes: Mapping[date, float], start: date, end: date) -> float | None:
    """Lợi nhuận chỉ số từ mốc lúc bắt đầu (đóng cửa phiên liền trước `start`) tới đóng cửa `end`.

    Không có phiên trước `start` thì dùng đóng cửa ngày `start`. Thiếu dữ liệu thì None.
    """
    before = [d for d in index_closes if d < start]
    base_day = max(before) if before else (start if start in index_closes else None)
    upto = [d for d in index_closes if d <= end]
    if base_day is None or not upto:
        return None
    base, last = index_closes[base_day], index_closes[max(upto)]
    if not base or base <= 0:
        return None
    return last / base - 1


def win_stats(executions: Sequence[Execution], *, as_of: datetime,
              fees: FeeSchedule | None = None) -> WinStats:
    """Thắng/thua theo LỆNH bán (gộp các lần khớp của cùng lệnh), lãi ròng sau phí, thuế."""
    report = calculate_pnl(executions, {}, as_of=as_of, fees=fees)
    order_of = {e.id: e.order_id for e in executions}
    by_order: dict[str, Decimal] = {}
    for sale in report.sales:
        oid = order_of[sale.execution_id]
        by_order[oid] = by_order.get(oid, Decimal(0)) + Decimal(sale.profit.numerator) / sale.profit.denominator
    wins = [p for p in by_order.values() if p > 0]
    losses = [p for p in by_order.values() if p < 0]
    n = len(by_order)
    return WinStats(
        n, len(wins), len(losses), len(wins) / n if n else None,
        (sum(wins, Decimal(0)) / len(wins)).quantize(Decimal(1)) if wins else None,
        (sum(losses, Decimal(0)) / len(losses)).quantize(Decimal(1)) if losses else None)


def performance_report(executions: Sequence[Execution], *, initial_capital: Decimal | int,
                       deposits: Iterable[tuple[datetime, Decimal]], start: date, as_of: datetime,
                       days: Iterable[date], closes: Mapping[date, Mapping[str, int]],
                       index_closes: Mapping[date, float],
                       final_marks: Mapping[str, int] | None = None,
                       interest: Decimal | int = 0, fees: FeeSchedule | None = None) -> PerformanceReport:
    deposits = list(deposits)
    end = as_of.date()
    points = nav_series(executions, initial_capital=initial_capital, deposits=deposits, start=start,
                        days=days, closes=closes, as_of=end, final_marks=final_marks, interest=interest)
    contributed = sum((p.flow for p in points), Decimal(0))
    nav = points[-1].nav
    profit = nav - contributed
    twr = time_weighted_return(points)
    bench = benchmark_return(index_closes, start, end)
    mdd, peak, trough = max_drawdown(points)
    return PerformanceReport(
        start=start, end=end, days=len(points), contributed=contributed, nav=nav, profit=profit,
        simple_return=float(profit / contributed) if contributed else 0.0, twr=twr, benchmark=bench,
        excess=None if bench is None else twr - bench, max_drawdown=mdd, drawdown_peak=peak,
        drawdown_trough=trough, wins=win_stats(executions, as_of=as_of, fees=fees),
        estimated_days=sum(p.estimated for p in points))
