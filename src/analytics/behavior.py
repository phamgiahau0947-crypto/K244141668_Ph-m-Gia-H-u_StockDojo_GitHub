"""Nhận xét hành vi giao dịch. Mỗi ngưỡng có nguồn (chi tiết: docs/phan_tich.md).

1. Giao dịch quá dày (overtrading) — Barber & Odean (2000), "Trading Is Hazardous to Your Wealth",
   Journal of Finance 55(2): hộ giao dịch dày (vòng quay > 8,8%/tháng) có lợi nhuận ròng 11,4%/năm so
   với thị trường 17,9%/năm, vì chi phí giao dịch ăn mất lợi nhuận.
   Vòng quay tháng = (giá trị mua + giá trị bán) / 2 / tài sản ròng bình quân × (21 / số ngày quan sát).
   (Barber & Odean tính theo giá trị danh mục đầu tháng; ở đây dùng tài sản ròng bình quân và quy đổi
   21 ngày giao dịch ≈ 1 tháng.) Dưới 21 ngày dữ liệu thì kết quả là TẠM TÍNH.
2. Chốt lãi sớm, gồng lỗ (hiệu ứng disposition) — Odean (1998), "Are Investors Reluctant to Realize
   Their Losses?", Journal of Finance 53(5). Mỗi ngày có bán, với từng mã đang giữ:
     lãi đã chốt (RG) / lỗ đã chốt (RL): mã được bán, giá bán cao hơn / thấp hơn giá vốn bình quân;
     lãi trên giấy (PG) / lỗ trên giấy (PL): mã không bán, giá đóng cửa ngày đó cao hơn / thấp hơn giá vốn.
   PGR = RG / (RG + PG), PLR = RL / (RL + PL). Odean đo được PGR 0,148 > PLR 0,098.
   Kết luận bằng kiểm định hai tỷ lệ (z, mức ý nghĩa 5%, |z| > 1,96); chỉ kết luận khi mỗi ô kỳ vọng
   ≥ 5 (điều kiện xấp xỉ chuẩn thông thường), không thì báo chưa đủ dữ liệu.
   Khác Odean: dùng giá đóng cửa thay cho giá cao/thấp trong ngày, giá vốn gồm phí mua.
3. Thời gian giữ: số ngày giữ bình quân của lần bán có lãi so với có lỗ (Odean 1998 cũng so sánh);
   chỉ để tham khảo, không kết luận.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction

from src.finance.account import Execution
from src.finance.orders import OrderSide
from src.finance.pnl import calculate_pnl

OVERTRADING_MONTHLY_TURNOVER = 0.088   # Barber & Odean (2000)
TRADING_DAYS_PER_MONTH = 21
Z_CRITICAL = 1.96                      # kiểm định hai phía, mức ý nghĩa 5%
MIN_EXPECTED = 5                       # điều kiện xấp xỉ chuẩn cho kiểm định tỷ lệ


@dataclass(frozen=True)
class TurnoverResult:
    buy_value: Decimal
    sell_value: Decimal
    average_nav: Decimal
    days: int
    monthly: float | None
    provisional: bool              # dưới 21 ngày dữ liệu
    overtrading: bool | None


@dataclass(frozen=True)
class DispositionResult:
    realized_gains: int
    realized_losses: int
    paper_gains: int
    paper_losses: int
    pgr: float | None
    plr: float | None
    z: float | None
    enough_data: bool
    verdict: str                   # "chot_lai_som" · "giu_lai_ca_lo" (ngược) · "khong_khac_biet" · "chua_du"


@dataclass(frozen=True)
class HoldingResult:
    winners: int
    losers: int
    winner_days: float | None
    loser_days: float | None


@dataclass(frozen=True)
class BehaviorReport:
    turnover: TurnoverResult
    disposition: DispositionResult
    holding: HoldingResult

    @property
    def remarks(self) -> tuple[str, ...]:
        out = []
        t = self.turnover
        if t.overtrading:
            note = " (tạm tính, chưa đủ 1 tháng dữ liệu)" if t.provisional else ""
            out.append(f"Giao dịch dày: vòng quay khoảng {t.monthly:.0%}/tháng, cao hơn mốc 8,8%/tháng mà "
                       f"Barber & Odean (2000) thấy làm lợi nhuận ròng kém thị trường{note}.")
        d = self.disposition
        if d.verdict == "chot_lai_som":
            out.append(f"Có dấu hiệu chốt lãi sớm, gồng lỗ: tỷ lệ chốt lãi {d.pgr:.0%} cao hơn có ý nghĩa "
                       f"thống kê so với tỷ lệ cắt lỗ {d.plr:.0%} (Odean 1998).")
        h = self.holding
        if h.winner_days is not None and h.loser_days is not None and h.loser_days > h.winner_days:
            out.append(f"Lệnh lỗ được giữ lâu hơn lệnh lãi ({h.loser_days:.1f} so với {h.winner_days:.1f} ngày) — "
                       "tham khảo, chưa phải kết luận.")
        return tuple(out)


def turnover(executions: Sequence[Execution], *, average_nav: Decimal | int, days: int) -> TurnoverResult:
    buys = Decimal(sum(e.notional for e in executions if e.side == OrderSide.BUY))
    sells = Decimal(sum(e.notional for e in executions if e.side == OrderSide.SELL))
    average_nav = Decimal(average_nav)
    if average_nav <= 0 or days <= 0:
        return TurnoverResult(buys, sells, average_nav, days, None, True, None)
    monthly = float((buys + sells) / 2 / average_nav) * TRADING_DAYS_PER_MONTH / days
    return TurnoverResult(buys, sells, average_nav, days, monthly, days < TRADING_DAYS_PER_MONTH,
                          monthly > OVERTRADING_MONTHLY_TURNOVER)


def _two_proportion_z(x1: int, n1: int, x2: int, n2: int) -> tuple[float | None, bool]:
    if not n1 or not n2:
        return None, False
    pooled = (x1 + x2) / (n1 + n2)
    enough = all(v >= MIN_EXPECTED for v in (n1 * pooled, n1 * (1 - pooled), n2 * pooled, n2 * (1 - pooled)))
    if pooled in (0, 1):
        return None, False
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    return (x1 / n1 - x2 / n2) / se, enough


def disposition(executions: Sequence[Execution], closes: Mapping[date, Mapping[str, int]],
                final_marks: Mapping[str, int] | None = None, as_of: date | None = None) -> DispositionResult:
    """Đếm RG/RL/PG/PL theo Odean (1998) trên sổ khớp lệnh, rồi kiểm định PGR − PLR."""
    execs = sorted(executions, key=lambda e: e.time)
    qty: dict[str, int] = {}
    cost: dict[str, Fraction] = {}
    rg = rl = pg = pl = 0
    i = 0
    while i < len(execs):
        day = execs[i].time.date()
        sold_today: dict[str, int] = {}   # mã → +1 lãi / −1 lỗ / 0 hòa (lần bán đầu tiên trong ngày)
        held_before_sale: set[str] = set()
        while i < len(execs) and execs[i].time.date() == day:
            e = execs[i]
            q, c = qty.get(e.symbol, 0), cost.get(e.symbol, Fraction(0))
            if e.side == OrderSide.BUY:
                qty[e.symbol], cost[e.symbol] = q + e.quantity, c + e.notional + Fraction(e.fee)
            else:
                if not sold_today:
                    held_before_sale = {s for s, n in qty.items() if n > 0}
                if q > 0 and e.symbol not in sold_today:
                    avg = c / q
                    sold_today[e.symbol] = (e.price > avg) - (e.price < avg)
                if q > 0:
                    allocated = c * min(e.quantity, q) / q
                    qty[e.symbol], cost[e.symbol] = q - min(e.quantity, q), c - allocated
            i += 1
        if not sold_today:
            continue
        rg += sum(1 for v in sold_today.values() if v > 0)
        rl += sum(1 for v in sold_today.values() if v < 0)
        prices = dict(closes.get(day, {}))
        if final_marks and as_of == day:
            prices.update(final_marks)
        for symbol in held_before_sale - sold_today.keys():
            if qty.get(symbol, 0) <= 0 or symbol not in prices:
                continue
            avg = cost[symbol] / qty[symbol]
            pg += prices[symbol] > avg
            pl += prices[symbol] < avg
    pgr = rg / (rg + pg) if rg + pg else None
    plr = rl / (rl + pl) if rl + pl else None
    z, enough = _two_proportion_z(rg, rg + pg, rl, rl + pl)
    if not enough or z is None:
        verdict = "chua_du"
    elif z > Z_CRITICAL:
        verdict = "chot_lai_som"
    elif z < -Z_CRITICAL:
        verdict = "giu_lai_ca_lo"
    else:
        verdict = "khong_khac_biet"
    return DispositionResult(rg, rl, pg, pl, pgr, plr, z, enough, verdict)


def holding_periods(executions: Sequence[Execution], *, as_of: datetime) -> HoldingResult:
    sales = calculate_pnl(executions, {}, as_of=as_of).sales
    win = [float(s.holding_days) for s in sales if s.profit > 0]
    lose = [float(s.holding_days) for s in sales if s.profit < 0]
    return HoldingResult(len(win), len(lose), sum(win) / len(win) if win else None,
                         sum(lose) / len(lose) if lose else None)


def behavior_report(executions: Sequence[Execution], *, average_nav: Decimal | int, days: int,
                    closes: Mapping[date, Mapping[str, int]], as_of: datetime,
                    final_marks: Mapping[str, int] | None = None) -> BehaviorReport:
    return BehaviorReport(
        turnover(executions, average_nav=average_nav, days=days),
        disposition(executions, closes, final_marks, as_of.date()),
        holding_periods(executions, as_of=as_of))
