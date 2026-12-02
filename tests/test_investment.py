"""Hiệu quả đầu tư (src/analytics/investment.py) và ngành SSI (src/ssi_api/industry.py).
Số liệu giả tính tay, không gọi mạng."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.analytics import investment as inv
from src.analytics.performance import DailyPoint
from src.data.schema import VN_TZ, Exchange
from src.finance.account import Execution
from src.finance.rules import OrderSide
from src.ssi_api import industry

D1, D2, D3 = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18)


def pts(*rows):
    return [DailyPoint(d, Decimal(n), Decimal(f), False) for d, n, f in rows]


POINTS = pts((D1, 10_092_500, 10_000_000), (D2, 9_892_500, 0), (D3, 10_179_500, 0))


def test_lai_trong_khoang_tinh_tay():
    twr, profit = inv.window_return(POINTS, D1, D3)          # bỏ ngày 16/11: từ NAV cuối 16/11
    assert twr == pytest.approx(10_179_500 / 10_092_500 - 1) and profit == Decimal(87_000)
    twr, profit = inv.window_return(POINTS, None, D3)         # cả thời gian: mốc là vốn nạp
    assert twr == pytest.approx(0.01795) and profit == Decimal(179_500)
    assert inv.window_return(POINTS, D3, D3) is None


def test_ky_dai_hon_thoi_gian_da_tap_thi_chua_du():
    index = {date(2026, 11, 13): 1000.0, D1: 1010.0, D2: 990.0, D3: 1020.0}
    windows = {w.label: w for w in inv.period_windows(POINTS, index, D1, D3)}
    assert windows["1 tuần"].twr is None and windows["3 năm"].twr is None   # 11/11 < ngày bắt đầu 16/11
    assert windows["Tất cả"].twr == pytest.approx(0.01795)
    assert windows["Tất cả"].benchmark == pytest.approx(0.02)               # mốc phiên trước 16/11
    assert inv.months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)


def test_theo_thang_va_vn_index_thang_dau_tinh_tu_phien_truoc_ngay_bat_dau():
    points = pts((date(2026, 10, 30), 1_000_000, 1_000_000), (date(2026, 10, 31), 1_100_000, 0),
                 (date(2026, 11, 3), 1_045_000, 0))
    index = {date(2026, 10, 29): 100.0, date(2026, 10, 31): 110.0, date(2026, 11, 3): 99.0}
    rows = inv.monthly(points, index, date(2026, 11, 20))
    assert [r.month for r in rows] == [date(2026, 10, 1), date(2026, 11, 1)]
    assert rows[0].twr == pytest.approx(0.10) and rows[0].partial              # bắt đầu giữa tháng 10
    assert rows[0].benchmark == pytest.approx(0.10)                            # 110 / 100 (29/10)
    assert rows[1].twr == pytest.approx(-0.05) and rows[1].profit == Decimal(-55_000) and rows[1].partial
    assert rows[1].benchmark == pytest.approx(-0.10)
    c = inv.compare([(r.month, r.twr) for r in rows], [])
    assert c.win_months == 0.5 and c.best[1] == pytest.approx(0.10) and c.worst[1] == pytest.approx(-0.05)
    assert c.average_month == pytest.approx(0.025) and c.average_year is None


def test_beta_bang_2_khi_tai_khoan_bien_dong_gap_doi():
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(30)]
    moves = [0.01 * ((i * 7) % 5 - 2) for i in range(30)]
    index, nav, level = {}, [], 1000.0
    wealth = 1_000_000.0
    for i, d in enumerate(days):
        if i:
            level *= 1 + moves[i]
            wealth *= 1 + 2 * moves[i]
        index[d] = level
        nav.append((d, round(wealth, 6), 1_000_000 if i == 0 else 0))
    beta, n = inv.beta(pts(*nav), index)
    assert n == 29 and beta == pytest.approx(2.0, rel=1e-6)
    assert inv.beta(pts(*nav[:10]), index) == (None, 9)                        # dưới 20 ngày: không tính


def test_diem_rui_ro_tinh_tay():
    # 2 mã 50% và 30% tổng tài sản, 20% tiền, không vay.
    r = inv.risk_score([0.5, 0.3], 0.2, Decimal(0), Decimal(100))
    assert r.concentration == pytest.approx(((0.4 / 0.9) + (0.4 / 0.6)) / 2)
    assert r.leverage == 0 and r.exposure == pytest.approx(0.8)
    assert r.score == pytest.approx(round(1 + 9 * (0.4 * r.concentration + 0.2 * 0.8), 1))
    assert inv.risk_score([], 1.0, Decimal(0), Decimal(100)).score == 1.0          # toàn tiền
    assert inv.risk_score([1.0], 0.0, Decimal(100), Decimal(100)).score == 10.0    # 1 mã, vay bằng vốn
    assert inv.risk_score([0.05], 0.95, Decimal(1), Decimal(100), in_call=True).leverage == 1.0


def ex(i, side, symbol, price, qty, when, fee=0, tax=0, order=None):
    return Execution(f"e{i}", order or f"o{i}", symbol, Exchange.HOSE,
                     OrderSide.BUY if side == "B" else OrderSide.SELL, price, qty, when,
                     Decimal(fee), Decimal(tax), when + timedelta(days=2))


def vn(day, hh=10):
    return datetime(day.year, day.month, day.day, hh, tzinfo=VN_TZ)


def test_lenh_ban_gop_cac_lan_khop_va_tong_hop_theo_ma():
    execs = [ex(1, "B", "AAA", 10_000, 200, vn(D1), fee=3_000),
             ex(2, "S", "AAA", 11_000, 100, vn(D3, 10), fee=1_650, tax=1_100, order="s1"),
             ex(3, "S", "AAA", 12_000, 100, vn(D3, 11), fee=1_800, tax=1_200, order="s1"),
             ex(4, "B", "BBB", 20_000, 100, vn(D2), fee=3_000)]
    trades = inv.closed_trades(execs, as_of=vn(D3, 15))
    assert len(trades) == 1
    t = trades[0]
    # Giá vốn 2.003.000 cho 200 CP; bán 200 CP thu 2.300.000 − 3.450 phí − 2.300 thuế.
    assert t.quantity == 200 and t.average_cost == pytest.approx(10_015) and t.average_sell == 11_500
    assert t.profit == Decimal(2_300_000 - 3_450 - 2_300 - 2_003_000)
    assert t.profit_pct == pytest.approx(float(t.profit) / 2_003_000) and t.holding_days == 2
    s = inv.trade_stats(trades)
    assert s.trades == 1 and s.win_rate == 1.0 and s.average_loss_pct is None
    rows = {r.symbol: r for r in inv.by_symbol(execs, {"BBB": 21_000}, as_of=vn(D3, 15))}
    assert rows["AAA"].quantity == 0 and rows["AAA"].realized == t.profit
    assert rows["AAA"].sell_qty == 200 and rows["AAA"].sell_value == 2_300_000 and len(rows["AAA"].orders) == 2
    assert rows["BBB"].market_value == 2_100_000 and rows["BBB"].unrealized is not None


def test_diem_rui_ro_thang_cu_dung_lai_tu_so_khop():
    execs = [ex(1, "B", "AAA", 10_000, 100, vn(date(2026, 10, 20)))]
    points = pts((date(2026, 10, 20), 1_000_000, 1_000_000), (date(2026, 10, 30), 1_000_000, 0))
    closes = {date(2026, 10, 30): {"AAA": 10_000}}
    rows = inv.monthly_risk(execs, initial_capital=1_000_000, deposits=[], points=points, closes=closes,
                            current=None, today=date(2026, 11, 19))
    (month, r), = rows
    assert month == date(2026, 10, 1) and r.exposure == pytest.approx(1.0)        # toàn bộ vào 1 mã
    assert r.concentration == 1.0 and r.leverage == 0 and r.score == pytest.approx(6.4)   # 1 + 9 × 0,6


# ---------- ngành (SSI) ----------

def test_nganh_chi_hoi_ma_chua_co_va_luu_lai(tmp_path):
    calls = []

    def fake(key, secret, symbols):
        calls.append(list(symbols))
        return {"VCB": ("8355", "Ngân hàng")}

    assert industry.ensure(tmp_path, ["VCB", "XYZ"], "k", "s", fetch=fake) == 1
    assert industry.names(tmp_path, ["VCB", "XYZ"]) == {"VCB": "Ngân hàng", "XYZ": industry.UNKNOWN}
    assert industry.ensure(tmp_path, ["VCB", "XYZ"], "k", "s", fetch=fake) == 0     # XYZ hỏi rồi, chờ 24 giờ
    assert calls == [["VCB", "XYZ"]]


def test_nganh_doc_dung_phan_hoi_ssi():
    class Resp:
        def __init__(self, body, ok=True):
            self.body, self.ok, self.status_code = body, ok, 200 if ok else 500

        def json(self):
            return self.body

    class Session:
        def post(self, *a, **k):
            return Resp({"data": {"accessToken": "t"}})

        def get(self, url, headers, params, timeout):
            assert url.endswith("/securitiesByBoard") and headers["User-Agent"]
            return Resp({"data": [{"symbol": params["symbol"], "icbCode": "8777", "icbName": "Môi giới chứng khoán"}]})

    out = industry.fetch_industries("k", "s", ["SSI"], session=Session(), sleep=lambda _s: None)
    assert out == {"SSI": ("8777", "Môi giới chứng khoán")}
