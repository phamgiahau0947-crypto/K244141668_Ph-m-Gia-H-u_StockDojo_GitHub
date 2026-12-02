"""Tab Phân tích: gom dữ liệu (src/app/analysis.py), lấy giá theo khoảng ngày (daily.ensure_range),
trang chạy được (AppTest). Số liệu giả, không gọi mạng."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.app import analysis
from src.data.market_store import DailyBar, DailyPrices, save_eod
from src.data.schema import VN_TZ, Exchange
from src.finance.account import Execution, FeeSchedule
from src.finance.rules import OrderSide, OrderType
from src.ssi_api import daily
from src.ssi_api.live_hub import COLS

D1, D2, D3 = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18)


def vn(day, hh=10, mm=0):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=VN_TZ)


def bar(day, symbol, close):
    return DailyBar(day, symbol, close, close, close, close, 1000, close * 1000, "ssi_rest_summary", "t")


@pytest.fixture(autouse=True)
def _reset_attempts():
    daily._attempts.clear()
    yield
    daily._attempts.clear()


# ---------- lấy giá theo khoảng ngày ----------

def test_ensure_range_chi_hoi_ma_thieu_khoang(tmp_path):
    store = DailyPrices(tmp_path)
    store.upsert([bar(date(2026, 11, 13), "SSI", 20000), bar(D2, "SSI", 20500)])   # đã đủ khoảng
    calls = []

    def fake(key, secret, symbols, start, end):
        calls.append((list(symbols), start, end))
        return [bar(d, s, 1000) for s in symbols for d in (date(2026, 11, 13), D1, D2)]

    now = vn(D3, 10)                                         # trong phiên 18/11 → ngày xong gần nhất 17/11
    assert daily.ensure_range(store, {"SSI", "HPG", "VNINDEX"}, D1, "k", "s", now=now, fetch=fake) == 6
    assert calls == [(["HPG", "VNINDEX"], D1 - timedelta(days=10), D2)]
    assert daily.ensure_range(store, {"SSI", "HPG", "VNINDEX"}, D1, "k", "s", now=now, fetch=fake) == 0
    assert len(calls) == 1
    # Bắt đầu hôm nay, phiên chưa xong: chưa có gì để lấy.
    assert daily.ensure_range(store, {"VCB"}, D3, "k", "s", now=now, fetch=fake) == 0


def test_gia_ngay_lay_rest_truoc_roi_bo_sung_bang_anh_chup_cuoi_phien(tmp_path):
    store = DailyPrices(tmp_path)
    store.upsert([bar(D1, "HPG", 21000), bar(D1, "VNINDEX", 1736.89)])
    row = [None] * len(COLS)
    row[COLS.index("s")], row[COLS.index("ex")], row[COLS.index("p")] = "HPG", "HOSE", 21300
    save_eod(tmp_path, D2, COLS, {"HPG": row}, {"HPG": "x"}, [["VNINDEX", 1726.72]], "bo_ghi", "x")
    row2 = list(row)
    row2[COLS.index("p")] = 99999                             # REST đã có ngày 16/11 → không lấy ảnh chụp
    save_eod(tmp_path, D1, COLS, {"HPG": row2}, {"HPG": "x"}, [["VNINDEX", 1.0]], "bo_ghi", "x")
    closes, index = analysis.daily_closes(store, tmp_path, ("HPG",), D1, D2)
    assert closes == {D1: {"HPG": 21000}, D2: {"HPG": 21300}}
    assert index == {D1: 1736.89, D2: 1726.72}


def test_cuoi_tuan_tinh_toi_15h_thu_sau():
    assert analysis.analysis_moment(vn(date(2026, 11, 21), 10)) == vn(date(2026, 11, 20), 15)
    assert analysis.analysis_moment(vn(D3, 10)) == vn(D3, 10)


# ---------- phân tích cả tài khoản (ví dụ tính tay) ----------

def ex(i, side, symbol, price, qty, when, fee=0, tax=0, order=None):
    return Execution(f"e{i}", order or f"o{i}", symbol, Exchange.HOSE,
                     OrderSide.BUY if side == "B" else OrderSide.SELL, price, qty, when,
                     Decimal(fee), Decimal(tax), when + timedelta(days=2))


def fake_account():
    """Vốn 10 tr. 16/11 mua 100 AAA @ 50.000 (phí 7.500), khớp ngay, giá bán tốt nhất lúc đặt 49.900.
    18/11 bán 100 @ 52.000 (phí 7.800, thuế 5.200), lệnh LO nằm chờ (không tính trượt giá)."""
    execs = [ex(1, "B", "AAA", 50_000, 100, vn(D1), fee=7_500),
             ex(2, "S", "AAA", 52_000, 100, vn(D3, 11), fee=7_800, tax=5_200)]
    orders = [SimpleNamespace(id="o1", created_at=vn(D1), original_type=OrderType.MTL),
              SimpleNamespace(id="o2", created_at=vn(D3, 9), original_type=OrderType.LO)]
    return SimpleNamespace(
        orders=orders, executions=execs, deposits=(), initial_cash=Decimal(10_000_000),
        contributed_capital=Decimal(10_000_000), interest_cost=Decimal(0), fees=FeeSchedule(),
        order_benchmarks=lambda: {"o1": 49_900, "o2": None})


def test_phan_tich_tai_khoan_tinh_tay(tmp_path):
    store = DailyPrices(tmp_path)
    store.upsert([bar(D1, "AAA", 51_000), bar(D2, "AAA", 49_000),
                  bar(date(2026, 11, 13), "VNINDEX", 1000.0), bar(D1, "VNINDEX", 1010.0),
                  bar(D2, "VNINDEX", 990.0), bar(D3, "VNINDEX", 1020.0)])
    nav_end = 10_000_000 - 5_007_500 + 5_200_000 - 7_800 - 5_200     # = 10.179.500
    state = {"positions": [], "cash": nav_end, "pending_cash": 0, "nav": nav_end, "margin": {"enabled": False}}
    result = analysis.analyze(fake_account(), state, store, tmp_path, vn(D3, 15, 30))
    perf = result.performance
    assert result.start == D1 and result.symbols == ("AAA",)
    # NAV: 16/11 = 4.992.500 + 5.100.000; 17/11 = 4.992.500 + 4.900.000; 18/11 = 10.179.500
    assert [p.nav for p in result.points] == [Decimal(10_092_500), Decimal(9_892_500), Decimal(nav_end)]
    assert perf.profit == Decimal(179_500)
    assert perf.benchmark == pytest.approx(0.02)                     # 1.020 / 1.000 (phiên trước 16/11)
    assert perf.max_drawdown == pytest.approx(1 - 9_892_500 / 10_092_500)
    assert perf.wins.closed_orders == 1 and perf.wins.wins == 1
    # Chi phí: phí 15.300, thuế 5.200, trượt giá (50.000 − 49.900) × 100 = 10.000 → tổng 30.500.
    assert result.costs.fees == Decimal(15_300) and result.costs.slippage == Decimal(10_000)
    assert result.costs.total == Decimal(30_500) and result.costs.slippage_measured == 1
    assert result.risk.cash_weight == 1.0 and result.risk.largest is None
    assert result.behavior.turnover.provisional                       # 3 ngày < 21 phiên
    assert not result.gaps
    rows = analysis.growth_series(result)
    mine = [r["Lợi nhuận"] for r in rows if r["Đường"] == "Tài khoản của bạn"]
    vni = [r["Lợi nhuận"] for r in rows if r["Đường"] == "VN-Index"]
    assert mine[0] == pytest.approx(0.925) and vni[-1] == pytest.approx(2.0)


def test_phat_lai_chua_toi_15h_khong_dung_gia_dong_cua_cung_ngay(tmp_path):
    """Tài khoản phát lại đang ở 10:00 ngày 17/11: giá đóng cửa 17/11 (49.000) và VN-Index 17/11 có sau thời điểm
    đang phát → không được dùng; định giá bằng đóng cửa 16/11 (51.000, đánh dấu ước tính)."""
    store = DailyPrices(tmp_path)
    store.upsert([bar(D1, "AAA", 51_000), bar(D2, "AAA", 49_000), bar(date(2026, 11, 13), "VNINDEX", 1000.0),
                  bar(D1, "VNINDEX", 1010.0), bar(D2, "VNINDEX", 990.0)])
    account = fake_account()
    account.executions = account.executions[:1]                        # mới mua 16/11, chưa bán
    account.orders = account.orders[:1]
    state = {"positions": [], "nav": None, "margin": {"enabled": False}}
    replay = analysis.analyze(account, state, store, tmp_path, vn(D2, 10), replay=True)
    assert replay.points[-1].day == D2 and replay.points[-1].estimated
    assert replay.points[-1].nav == Decimal(10_000_000 - 5_007_500 + 5_100_000)
    assert D2 not in replay.index_closes and D2 not in replay.closes
    # Tài khoản trực tiếp (hoặc phát lại sau 15:00) thì dùng giá đóng cửa của ngày.
    live = analysis.analyze(account, state, store, tmp_path, vn(D2, 15, 30), replay=True)
    assert live.points[-1].nav == Decimal(10_000_000 - 5_007_500 + 4_900_000)


def test_trang_hieu_qua_xem_duoc_tai_khoan_phat_lai(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from src.app.components import account_feed
    store = DailyPrices(tmp_path)
    store.upsert([bar(D1, "AAA", 51_000), bar(D2, "AAA", 49_000), bar(date(2026, 11, 13), "VNINDEX", 1000.0),
                  bar(D1, "VNINDEX", 1010.0), bar(D2, "VNINDEX", 990.0)])
    seen = []
    state = {"account_id": "phat_lai", "accounts": [], "positions": [], "nav": 10_179_500, "profit": 179_500,
             "profit_pct": 1.795, "realized": 179_500, "unrealized": 0, "margin": {"enabled": False},
             "as_of": vn(D3, 15, 30).isoformat()}

    def fetch(*a, **k):
        seen.append(account_feed.source())
        return account_feed.AccountView(state, live=False)
    monkeypatch.setattr(account_feed, "fetch", fetch)
    monkeypatch.setattr(account_feed, "load_account", lambda account_id: fake_account())
    monkeypatch.setattr(account_feed, "refresh_history", lambda *a, **k: 0)
    monkeypatch.setattr(account_feed, "refresh_industries", lambda symbols: {})
    import src.app.trading_desk as desk
    monkeypatch.setattr(desk, "MARKET_DIR", tmp_path)
    at = AppTest.from_file("../src/app/views/hieu_qua.py", default_timeout=30)
    at.session_state[account_feed.SOURCE_KEY] = account_feed.REPLAY
    at.run()
    assert not at.exception, at.exception
    assert seen and set(seen) == {account_feed.REPLAY}
    assert any("phát lại" in i.value and "18/11/2026" in i.value for i in at.info)
    assert "Không tính Sharpe" not in " ".join(c.value for c in at.caption)


def test_tai_khoan_chua_lam_gi_thi_rong(tmp_path):
    empty = SimpleNamespace(orders=[], executions=[], deposits=())
    assert analysis.analyze(empty, {}, DailyPrices(tmp_path), tmp_path, vn(D3)).empty


def test_thieu_vn_index_thi_ghi_ro(tmp_path):
    store = DailyPrices(tmp_path)
    store.upsert([bar(D1, "AAA", 51_000)])
    result = analysis.analyze(fake_account(), {"positions": [], "nav": None}, store, tmp_path, vn(D3, 15, 30))
    assert any("VN-Index" in g for g in result.gaps)
    assert result.performance.benchmark is None


# ---------- trang chạy được ----------

def _page(tmp_path, monkeypatch, positions=()):
    from streamlit.testing.v1 import AppTest

    from src.app.components import account_feed
    store = DailyPrices(tmp_path)
    store.upsert([bar(D1, "AAA", 51_000), bar(D2, "AAA", 49_000), bar(D1, "VNINDEX", 1010.0),
                  bar(D2, "VNINDEX", 990.0), bar(date(2026, 11, 13), "VNINDEX", 1000.0)])
    state = {"account_id": "live", "account_name": "Tài khoản chính", "accounts": [],
             "positions": list(positions), "cash": 10_179_500, "pending_cash": 0, "nav": 10_179_500,
             "profit": 179_500, "profit_pct": 1.795, "realized": 179_500, "unrealized": 0,
             "margin": {"enabled": False}}
    monkeypatch.setattr(account_feed, "fetch", lambda *a, **k: account_feed.AccountView(state, live=False))
    monkeypatch.setattr(account_feed, "load_account", lambda account_id: fake_account())
    monkeypatch.setattr(account_feed, "refresh_history", lambda *a, **k: 0)
    monkeypatch.setattr(account_feed, "refresh_industries", lambda symbols: {s: "Ngân hàng" for s in symbols})
    import src.app.trading_desk as desk
    monkeypatch.setattr(desk, "MARKET_DIR", tmp_path)
    return AppTest.from_file("../src/app/views/hieu_qua.py", default_timeout=30).run()


def test_trang_hieu_qua_dau_tu_chay_duoc(tmp_path, monkeypatch):
    at = _page(tmp_path, monkeypatch)
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    for title in ("Lợi nhuận theo kỳ", "Lợi nhuận theo tháng", "Điểm rủi ro danh mục theo tháng",
                  "Hiệu quả đầu tư cổ phiếu", "Danh mục", "Thống kê giao dịch", "Lãi/lỗ tổng hợp"):
        assert title in text, title
    assert "chưa đủ dữ liệu" in text                       # kỳ 1 tháng … 3 năm dài hơn thời gian đã tập
    # Bảng So sánh không có dòng Sharpe/Treynor/Jensen (bỏ vì cần lãi suất phi rủi ro); Beta còn.
    assert "Beta <span" in text and not any(f">{n} <span" in text for n in ("Sharpe", "Treynor", "Jensen Alpha"))
    assert [t.label for t in at.tabs] == ["Hiệu quả", "Lợi nhuận", "So sánh"]
    assert any("Phương pháp và giới hạn" in e.label for e in at.expander)
    # Bảng lệnh bán đã đóng có lệnh bán AAA ngày 18/11; không có cột cổ tức.
    frames = [df.value for df in at.dataframe]
    sold = next(f for f in frames if "Ngày bán" in getattr(f, "columns", []))
    assert list(sold["Mã"]) == ["AAA"] and float(sold["Lãi/lỗ (đ)"].iloc[0]) == pytest.approx(179_500)
    assert not any("Cổ tức" in c for f in frames for c in getattr(f, "columns", []))


def test_trang_hieu_qua_co_danh_muc_theo_nganh(tmp_path, monkeypatch):
    positions = [{"symbol": "AAA", "quantity": 100, "value": 4_900_000, "avg_cost": 50_075, "mark": 49_000,
                  "pnl": -107_500 - 7_350 - 4_900, "pnl_pct": -2.4}]
    at = _page(tmp_path, monkeypatch, positions)
    assert not at.exception, at.exception
    at.segmented_control(key="hq_dm_by").set_value("Ngành").run()
    assert not at.exception, at.exception
    frames = [df.value for df in at.dataframe]
    assert any("Ngân hàng" in list(getattr(f, "Mục", [])) for f in frames if "Mục" in getattr(f, "columns", []))
