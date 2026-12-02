"""Kiểm thử lớp phân tích bằng ví dụ tính tay (số liệu giả, không phải giá thật)."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.analytics import behavior, costs, performance, risk
from src.data.schema import VN_TZ, Exchange
from src.finance.account import Execution
from src.finance.orders import Order
from src.finance.rules import OrderSide, OrderType

D1, D2, D3, D4 = date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)


def t(day: date, hh=10, mm=0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=VN_TZ)


def ex(i, side, symbol, price, qty, when, fee=0, tax=0, order=None):
    return Execution(f"e{i}", order or f"o{i}", symbol, Exchange.HOSE,
                     OrderSide.BUY if side == "B" else OrderSide.SELL, price, qty, when,
                     Decimal(fee), Decimal(tax), when + timedelta(days=2))


# ---------------- Hiệu quả ----------------

def test_nav_series_va_twr_tinh_tay():
    """Vốn 10 tr. D1 mua 100 AAA @ 50.000 phí 7.500. Đóng cửa D1 52.000, D2 49.000.
    D2 nạp thêm 5 tr. D3 bán 100 @ 51.000 phí 7.650 thuế 5.100.

    NAV D1 = 10.000.000 − 5.007.500 + 5.200.000 = 10.192.500 → r1 = 1,925%
    NAV D2 = 4.992.500 + 5.000.000 + 4.900.000 = 14.892.500
           → r2 = 14.892.500 / (10.192.500 + 5.000.000) − 1 = −1,974%
    NAV D3 = 9.992.500 + 5.087.250 = 15.079.750 → r3 = 15.079.750 / 14.892.500 − 1 = 1,257%
    """
    execs = [ex(1, "B", "AAA", 50_000, 100, t(D1), fee=7_500),
             ex(2, "S", "AAA", 51_000, 100, t(D3), fee=7_650, tax=5_100)]
    closes = {D1: {"AAA": 52_000}, D2: {"AAA": 49_000}, D3: {"AAA": 51_500}}
    points = performance.nav_series(execs, initial_capital=10_000_000, deposits=[(t(D2, 9), Decimal(5_000_000))],
                                    start=D1, days=[D1, D2, D3], closes=closes, as_of=D3)
    assert [p.nav for p in points] == [Decimal(10_192_500), Decimal(14_892_500), Decimal(15_079_750)]
    assert [p.flow for p in points] == [Decimal(10_000_000), Decimal(5_000_000), Decimal(0)]
    r = performance.daily_returns(points)
    assert r[0] == pytest.approx(0.01925)
    assert r[1] == pytest.approx(14_892_500 / 15_192_500 - 1)
    twr = performance.time_weighted_return(points)
    assert twr == pytest.approx((1 + r[0]) * (1 + r[1]) * (1 + r[2]) - 1)
    # Tiền nạp không bị tính là lãi: lợi nhuận đơn giản = 15.079.750 − 15.000.000
    report = performance.performance_report(
        execs, initial_capital=10_000_000, deposits=[(t(D2, 9), Decimal(5_000_000))], start=D1,
        as_of=t(D3, 15), days=[D1, D2, D3], closes=closes,
        index_closes={date(2026, 10, 30): 1_000.0, D1: 1_010.0, D3: 1_020.0})
    assert report.profit == Decimal(79_750)
    assert report.simple_return == pytest.approx(79_750 / 15_000_000)
    assert report.benchmark == pytest.approx(0.02)        # 1.020 / 1.000 (mốc phiên trước D1)
    assert report.excess == pytest.approx(twr - 0.02)
    assert report.max_drawdown == pytest.approx(-r[1])     # đỉnh D1, đáy D2
    assert (report.drawdown_peak, report.drawdown_trough) == (D1, D2)


def test_nav_thieu_gia_dong_cua_dung_gia_truoc_va_danh_dau():
    execs = [ex(1, "B", "AAA", 10_000, 100, t(D1))]
    points = performance.nav_series(execs, initial_capital=2_000_000, deposits=[], start=D1,
                                    days=[D1, D2], closes={D1: {"AAA": 11_000}}, as_of=D2)
    assert points[1].nav == Decimal(1_000_000 + 1_100_000) and points[1].estimated
    live = performance.nav_series(execs, initial_capital=2_000_000, deposits=[], start=D1, days=[D1, D2],
                                  closes={D1: {"AAA": 11_000}}, as_of=D2, final_marks={"AAA": 12_000},
                                  interest=500)
    assert live[1].nav == Decimal(1_000_000 + 1_200_000 - 500) and not live[1].estimated


def test_benchmark_va_win_rate():
    assert performance.benchmark_return({}, D1, D2) is None
    assert performance.benchmark_return({D1: 100.0, D2: 90.0}, D1, D2) == pytest.approx(-0.1)  # không có phiên trước
    execs = [ex(1, "B", "AAA", 10_000, 300, t(D1)),
             ex(2, "S", "AAA", 11_000, 100, t(D2), order="s1"),
             ex(3, "S", "AAA", 11_000, 100, t(D2, 11), order="s1"),   # cùng lệnh: tính 1 lần
             ex(4, "S", "AAA", 9_000, 100, t(D3), order="s2")]
    w = performance.win_stats(execs, as_of=t(D4))
    assert (w.closed_orders, w.wins, w.losses) == (2, 1, 1)
    assert w.rate == 0.5 and w.average_win == Decimal(200_000) and w.average_loss == Decimal(-100_000)


# ---------------- Rủi ro ----------------

def test_risk_tap_trung_ucits_tinh_tay():
    """Tổng tài sản = 60 + 30 + 6 + 4 (tiền) = 100. AAA 60% > 10%; BBB 30%; CCC 6%.
    Các mã > 5%: 96% > 40%. HHI cổ phiếu = (60/96)² + (30/96)² + (6/96)² = 0,4922 → 2,03 mã hiệu dụng."""
    r = risk.risk_report({"AAA": 60, "BBB": 30, "CCC": 6}, cash=4)
    assert r.largest == ("AAA", pytest.approx(0.6))
    assert r.over_single_limit == ("AAA", "BBB")
    assert r.large_positions_total == pytest.approx(0.96) and r.over_aggregate_limit
    assert r.hhi == pytest.approx((60 / 96) ** 2 + (30 / 96) ** 2 + (6 / 96) ** 2)
    assert r.effective_holdings == pytest.approx(1 / r.hhi)
    assert r.cash_weight == pytest.approx(0.04)
    assert r.drop_to_call is None and len(r.warnings) == 2


def test_risk_chia_deu_khong_canh_bao_va_margin():
    even = risk.risk_report({f"M{i}": 10 for i in range(10)}, cash=0)
    assert even.effective_holdings == pytest.approx(10) and not even.over_single_limit
    # Mỗi mã đúng 10% (không vượt 10%) nhưng các mã > 5% cộng lại 100% > 40%: vẫn vi phạm luật 5/10/40.
    assert even.large_positions_total == pytest.approx(1.0) and even.over_aggregate_limit
    # Margin: Rtt 125% → TSBĐ giảm tối đa 1 − 80/125 = 36% thì bị call, 1 − 75/125 = 40% thì bị xử lý.
    m = risk.risk_report({"AAA": 150}, cash=0, debt=100, rtt=125.0)
    assert m.drop_to_call == pytest.approx(0.36) and m.drop_to_liquidation == pytest.approx(0.40)
    assert m.leverage == pytest.approx(3.0)      # 150 / (150 − 100)
    assert risk.risk_report({"AAA": 100}, cash=0, debt=90, rtt=78.0).drop_to_call == 0.0


# ---------------- Chi phí ẩn ----------------

def _order(oid, side, kind, when):
    return Order(oid, "AAA", Exchange.HOSE, side, kind, kind, 1_000, None, when, when, 1)


def test_cost_report_tinh_tay():
    """MTL mua 300 @ 20.100 khi giá bán tốt nhất lúc đặt 20.000 → trượt giá 30.000.
    LO bán 300 @ 21.000 khớp sau khi nằm chờ → không tính trượt giá.
    Phí 9.045 + 9.450 = 18.495; thuế 6.300; lãi 1.205. Tổng chi phí = 56.000.
    Lợi nhuận sau chi phí 244.000 → trước chi phí 300.000 → chi phí ăn 18,67%."""
    buy, sell = t(D1), t(D2)
    execs = [ex(1, "B", "AAA", 20_100, 300, buy, fee=9_045, order="b"),
             ex(2, "S", "AAA", 21_000, 300, sell + timedelta(minutes=5), fee=9_450, tax=6_300, order="s")]
    orders = [_order("b", OrderSide.BUY, OrderType.MTL, buy), _order("s", OrderSide.SELL, OrderType.LO, sell)]
    r = costs.cost_report(execs, orders, {"b": 20_000, "s": 20_900}, nav=10_244_000,
                          contributed=10_000_000, interest=1_205)
    assert (r.fees, r.tax, r.interest, r.slippage) == (Decimal(18_495), Decimal(6_300), Decimal(1_205), Decimal(30_000))
    assert r.total == Decimal(56_000) and r.profit_before_costs == Decimal(300_000)
    assert r.cost_share == pytest.approx(56_000 / 300_000)
    assert r.cost_per_turnover == pytest.approx(56_000 / (6_030_000 + 6_300_000))
    assert r.by_type == (("MTL", Decimal(30_000), 1),)
    assert (r.slippage_measured, r.slippage_unmeasured) == (1, 0)


def test_cost_lo_khi_lo_va_thieu_gia_luc_dat():
    when = t(D1)
    execs = [ex(1, "S", "AAA", 19_900, 100, when, fee=2_985, tax=1_990, order="s")]
    r = costs.cost_report(execs, [_order("s", OrderSide.SELL, OrderType.ATO, when)], {"s": None},
                          nav=9_000_000, contributed=10_000_000)
    assert r.cost_share is None and r.slippage_unmeasured == 1     # lỗ trước chi phí: không chia tỷ lệ
    assert costs.slippage_of(execs[0], 20_000) == Decimal(10_000)  # bán thấp hơn giá mua tốt nhất 100đ × 100


# ---------------- Hành vi ----------------

def test_turnover_barber_odean():
    """Mua 5 tr + bán 5 tr trong 10 ngày, NAV bình quân 50 tr:
    (10 tr / 2) / 50 tr = 10% trong 10 ngày → × 21/10 = 21%/tháng > 8,8%."""
    execs = [ex(1, "B", "AAA", 50_000, 100, t(D1)), ex(2, "S", "AAA", 50_000, 100, t(D2))]
    r = behavior.turnover(execs, average_nav=50_000_000, days=10)
    assert r.monthly == pytest.approx(0.21) and r.overtrading and r.provisional
    calm = behavior.turnover(execs, average_nav=500_000_000, days=21)
    assert calm.monthly == pytest.approx(0.01) and calm.overtrading is False and not calm.provisional


def _odean_book(n_days, sell_winner):
    """Mỗi ngày: mua A và B giá 10.000; hôm sau giá A 11.000 (lãi), B 9.000 (lỗ); bán một mã."""
    execs, closes, k = [], {}, 0
    for i in range(n_days):
        d0, d1 = date(2026, 1, 5) + timedelta(days=2 * i), date(2026, 1, 6) + timedelta(days=2 * i)
        for s in ("A", "B"):
            k += 1
            execs.append(ex(k, "B", f"{s}{i}", 10_000, 100, t(d0)))
        k += 1
        sold = f"A{i}" if sell_winner else f"B{i}"
        execs.append(ex(k, "S", sold, 11_000 if sell_winner else 9_000, 100, t(d1)))
        closes[d1] = {f"A{i}": 11_000, f"B{i}": 9_000}
    return execs, closes


def test_disposition_chot_lai_som_co_y_nghia():
    """12 ngày đều bán mã lãi, giữ mã lỗ: RG 12, PG 0, RL 0, PL 12 (+ các mã cũ còn giữ)."""
    execs, closes = _odean_book(12, sell_winner=True)
    d = behavior.disposition(execs, closes)
    assert d.realized_gains == 12 and d.realized_losses == 0
    assert d.pgr > d.plr and d.verdict == "chot_lai_som"


def test_disposition_nguoc_lai_va_thieu_du_lieu():
    execs, closes = _odean_book(12, sell_winner=False)
    assert behavior.disposition(execs, closes).verdict == "giu_lai_ca_lo"
    few, few_closes = _odean_book(2, sell_winner=True)
    d = behavior.disposition(few, few_closes)
    assert d.verdict == "chua_du" and not d.enough_data


def test_disposition_dem_tinh_tay():
    """Giữ A (vốn 10.000) và B (vốn 10.000). Ngày bán A @ 12.000; đóng cửa B 9.500.
    → RG = 1, PL = 1, PG = RL = 0 → PGR = 1, PLR = 0."""
    execs = [ex(1, "B", "A", 10_000, 100, t(D1)), ex(2, "B", "B", 10_000, 100, t(D1, 11)),
             ex(3, "S", "A", 12_000, 100, t(D2))]
    d = behavior.disposition(execs, {D2: {"A": 12_000, "B": 9_500}})
    assert (d.realized_gains, d.realized_losses, d.paper_gains, d.paper_losses) == (1, 0, 0, 1)
    assert d.pgr == 1.0 and d.plr == 0.0


def test_behavior_report_nhan_xet():
    execs, closes = _odean_book(12, sell_winner=True)
    r = behavior.behavior_report(execs, average_nav=2_000_000, days=24, closes=closes, as_of=t(date(2026, 2, 1)))
    assert r.turnover.overtrading
    assert any("chốt lãi sớm" in s for s in r.remarks) and any("Giao dịch dày" in s for s in r.remarks)
