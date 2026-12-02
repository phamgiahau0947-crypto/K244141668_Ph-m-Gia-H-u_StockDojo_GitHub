"""Máy tính "nếu như" (src/finance/what_if.py) và tab Mô phỏng. Ví dụ tính tay, không gọi mạng."""
from datetime import date
from decimal import Decimal

import pytest

from src.data.schema import Exchange
from src.finance import what_if as w
from src.finance.account import FeeSchedule
from src.finance.margin_catalog import vpbanks_policy

POLICY = vpbanks_policy()
THU5 = date(2026, 11, 19)          # thứ Năm


def plan(**kw):
    base = dict(symbol="HPG", exchange=Exchange.HOSE, buy_price=20_450, quantity=4_800,
                cash=Decimal(100_000_000), buy_day=THU5, hold_days=10)
    return w.Plan(**(base | kw))


def test_t2_qua_cuoi_tuan_va_ngay_nghi_thanh_toan_24_11():
    assert w.earliest_sell_day(THU5) == date(2026, 11, 23)                  # T+2: thứ Sáu, thứ Hai
    assert w.min_hold_days(THU5) == 4
    assert w.earliest_sell_day(date(2026, 11, 20)) == date(2026, 11, 25)   # 24/11 nghỉ thanh toán
    with pytest.raises(ValueError, match="T\\+2"):
        plan(hold_days=1)                    # bán thứ Sáu 20/11: cổ phiếu chưa về
    assert plan(hold_days=3).sell_day == date(2026, 11, 23)  # Chủ nhật → bán thứ Hai (đúng T+2)


def test_lam_tron_buoc_gia():
    assert w.round_tick(Exchange.HOSE, 20_450 * 1.05) == 21_450             # 21.472,5 → bước 50
    assert w.round_tick(Exchange.HOSE, 9_876) == 9_880                      # dưới 10.000: bước 10
    assert w.round_tick(Exchange.HNX, 13_249) == 13_200                     # HNX: bước 100
    assert w.round_tick(Exchange.HOSE, 3) == 10                            # tối thiểu một bước


def test_khong_vay_tinh_tay():
    """4.800 HPG @ 20.450 = 98.160.000; phí mua 0,15% = 147.240. Bán +5% = 21.450:
    tiền bán 102.960.000, phí 154.440, thuế 102.960 → lãi 102.960.000 − 154.440 − 102.960 − 98.307.240 = 4.395.360."""
    assert w.max_quantity(100_000_000, 20_450, FeeSchedule()) == 4_800
    p = plan()
    assert p.cost == Decimal(98_307_240) and p.loan == 0 and p.interest == 0
    r = p.outcome(p.sell_price(5))
    assert r["sell_price"] == 21_450 and r["profit"] == 4_395_360
    assert r["return_own"] == pytest.approx(4_395_360 / 98_307_240 * 100)
    assert r["cash_after"] == pytest.approx(100_000_000 + 4_395_360)
    # Bán đúng giá hòa vốn thì lãi ≈ 0 (trước khi làm tròn bước giá).
    be = p.break_even()
    assert be * 4_800 * (1 - 0.0015 - 0.001) == pytest.approx(98_307_240)
    assert p.threshold_price(80) is None
    # Không vay thì giữ lâu hay mau lãi/lỗ như nhau.
    assert p.with_hold(60).outcome(21_450)["profit"] == r["profit"]


def test_thieu_tien_khi_khong_vay():
    with pytest.raises(ValueError, match="Thiếu"):
        plan(quantity=5_000)


def test_vay_margin_tinh_tay():
    """100 tr, HPG vay tối đa 50%: mua tối đa 9.700 CP (198.365.000 + phí 297.548), vay vừa đủ 98.662.548.
    Mua 19/11, giữ 10 ngày → 29/11 Chủ nhật nên bán 30/11, tiền về 02/12: 13 ngày lãi
    = 98.662.548 × 13,5% / 365 ≈ 36.491,7/ngày × 13 ≈ 474.391."""
    qty = w.max_quantity(100_000_000, 20_450, FeeSchedule(), Decimal("0.5"))
    assert qty == 9_700
    p = plan(quantity=qty, policy=POLICY)
    assert p.loan == Decimal(98_662_548) and p.own == Decimal(100_000_000) and p.spare == 0
    assert (p.sell_day, p.cash_back_day) == (date(2026, 11, 30), date(2026, 12, 2))
    assert p.interest == Decimal(474_391)
    r = p.outcome(21_450)
    assert r["profit"] == pytest.approx(9_700 * 21_450 - 312_098 - 208_065 - 474_391 - 198_662_548)
    # Rtt = 9.700 × 21.450 × 50% / (98.662.548 + 474.391)
    assert r["rtt"] == pytest.approx(9_700 * 21_450 * 0.5 / (98_662_548 + 474_391) * 100)
    call, liq = p.threshold_price(80), p.threshold_price(75)
    assert call == pytest.approx(0.8 * (98_662_548 + 474_391) / (9_700 * 0.5))
    assert liq < call < 20_450
    # So sánh: cùng 100 tr không vay thì chỉ mua được 4.800 CP.
    assert p.without_margin().quantity == 4_800 and p.without_margin().loan == 0
    # Vay vượt hạn mức của vị thế thì báo lỗi.
    with pytest.raises(ValueError, match="hạn mức"):
        plan(quantity=10_000, policy=POLICY)


def test_ma_khong_duoc_vay():
    with pytest.raises(ValueError, match="danh mục"):
        plan(symbol="ZZZZ", policy=POLICY)


def test_lai_vay_tang_theo_ngay_va_qua_han_90_ngay():
    p = plan(quantity=9_700, policy=POLICY)
    rows = w.interest_by_days(p, [4, 10, 30, 89, 120])
    interests = [r["interest"] for r in rows]
    assert interests == sorted(interests) and interests[0] > 0
    assert [r["overdue"] for r in rows] == [False, False, False, True, True]  # 89 ngày + T+2 tiền về đã quá 90
    assert rows[-1]["break_even"] > rows[0]["break_even"]
    # Lãi suất tự nhập: 0% thì không tốn lãi.
    assert plan(quantity=9_700, policy=POLICY, annual_rate=Decimal(0)).interest == 0


def test_ban_do_nhiet_du_o():
    p = plan(quantity=9_700, policy=POLICY)
    cells = w.heatmap(p, [-10, 0, 10], [4, 30])
    assert len(cells) == 6
    same_price = {c["days"]: c["profit"] for c in cells if c["step"] == 10}
    assert same_price[30] < same_price[4]       # cùng giá, giữ lâu hơn → tốn thêm lãi vay


# ---------- trang ----------

@pytest.mark.parametrize("margin", [False, True])
def test_trang_mo_phong_chay_duoc(monkeypatch, margin):
    from streamlit.testing.v1 import AppTest

    from src.app.components import account_feed
    state = {"account_id": "live", "account_name": "Tài khoản chính", "accounts": [],
             "available_cash": 100_000_000}
    monkeypatch.setattr(account_feed, "fetch", lambda *a, **k: account_feed.AccountView(state, live=False))
    monkeypatch.setattr(account_feed, "last_price", lambda s: (20_450, "HOSE", "giá đóng cửa 18/11/2026"))
    at = AppTest.from_file("../src/app/views/mo_phong.py", default_timeout=60).run()
    assert not at.exception, at.exception
    if margin:
        next(t for t in at.toggle if "margin" in t.label).set_value(True).run()
        assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "9.700" in text if margin else "4.800" in text          # mua tối đa theo số tiền
    charts = at.get("vega_lite_chart")
    assert len(charts) == (3 if margin else 2)                      # lãi/lỗ, (lãi vay theo ngày), bản đồ nhiệt
    assert any("Lãi / lỗ ròng" in m.value for m in at.markdown)
