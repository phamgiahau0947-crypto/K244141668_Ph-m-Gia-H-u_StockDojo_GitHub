"""Kiểm thử dữ liệu ngoài giờ: kho giá ngày, ảnh chụp cuối phiên, lấy giá đóng cửa, bảng điện ngoài giờ, định giá ngoài giờ."""
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.data.market_store import (DailyBar, DailyPrices, eod_close, last_finished_day, latest_eod,
                                   load_eod, eod_path, save_eod)
from src.data.schema import VN_TZ
from src.ssi_api import daily
from src.ssi_api.eod import EodSnapshotter
from src.ssi_api.live_hub import COLS, LiveHub


def vn(y, m, d, h=10, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=VN_TZ)


def bar(day, symbol="HPG", close=21050.0, fetched="t"):
    return DailyBar(day, symbol, close - 100, close + 100, close - 200, close, 1000, close * 1000,
                    "ssi_rest_summary", fetched)


@pytest.fixture(autouse=True)
def _reset_attempts():
    daily._attempts.clear()
    yield
    daily._attempts.clear()


# ----- kho giá ngày -----

def test_daily_prices_ghi_doc_lai_va_lay_gan_nhat(tmp_path):
    store = DailyPrices(tmp_path)
    assert store.upsert([bar(date(2026, 11, 13)), bar(date(2026, 11, 16), close=21100.0)]) == 2
    assert store.upsert([bar(date(2026, 11, 16), close=21100.0)]) == 0       # trùng không ghi lại
    again = DailyPrices(tmp_path)                                              # đọc từ file
    assert [b.close for b in again.bars("HPG")] == [21050.0, 21100.0]
    assert again.latest("HPG").day == date(2026, 11, 16)
    assert again.latest("HPG", on_or_before=date(2026, 11, 15)).close == 21050.0
    assert again.has("HPG", date(2026, 11, 13)) and not again.has("SSI", date(2026, 11, 13))


@pytest.mark.parametrize("now, expected", [
    (vn(2026, 11, 17, 16, 0), date(2026, 11, 17)),   # thứ Ba sau 15:00 → hôm nay
    (vn(2026, 11, 17, 10, 0), date(2026, 11, 16)),   # thứ Ba trong phiên → hôm qua
    (vn(2026, 11, 16, 8, 0), date(2026, 11, 13)),    # thứ Hai sáng → thứ Sáu
    (vn(2026, 11, 15, 12, 0), date(2026, 11, 13)),   # Chủ nhật → thứ Sáu
])
def test_last_finished_day(now, expected):
    assert last_finished_day(now) == expected


# ----- ảnh chụp cuối phiên -----

def row(symbol, price, exchange="HOSE"):
    r = [None] * len(COLS)
    r[COLS.index("s")], r[COLS.index("ex")], r[COLS.index("p")] = symbol, exchange, price
    return r


def test_save_eod_gop_theo_ma_giu_ban_moi_hon(tmp_path):
    day = date(2026, 11, 16)
    save_eod(tmp_path, day, COLS, {"HPG": row("HPG", 21000), "SSI": row("SSI", 20400)},
             {"HPG": "2026-11-16T14:59:00+07:00", "SSI": "2026-11-16T14:45:00+07:00"},
             [["VNINDEX", 1736.89]], "bo_ghi", "x")
    save_eod(tmp_path, day, COLS, {"HPG": row("HPG", 20950), "SHS": row("SHS", 13500, "HNX")},
             {"HPG": "2026-11-16T14:30:00+07:00", "SHS": "2026-11-16T14:59:30+07:00"},
             [["HNXINDEX", 254.91]], "bang_dien", "y")
    data = load_eod(eod_path(tmp_path, day))
    assert eod_close(data, "HPG") == 21000          # bản 14:59 thắng bản 14:30
    assert eod_close(data, "SHS") == 13500 and eod_close(data, "SSI") == 20400
    assert {i[0] for i in data["indices"]} == {"VNINDEX", "HNXINDEX"}
    assert data["sources"] == ["bang_dien", "bo_ghi"]
    assert latest_eod(tmp_path, date(2026, 11, 17))["trading_date"] == "2026-11-16"
    assert latest_eod(tmp_path, date(2026, 11, 15)) is None


def test_bo_chup_chi_luu_tho_hose_nhung_chup_ca_3_san(tmp_path):
    raw, market = tmp_path / "raw", tmp_path / "thi_truong"
    folder = raw / "2026-11-16"
    folder.mkdir(parents=True)
    (folder / "masterdata.json").write_text(json.dumps({"rows": [
        {"board": "HOSE", "symbol": "HPG", "tradingDate": "2026/11/16", "ceiling": 22500, "floor": 19600, "refPrice": 21050},
        {"board": "HNX", "symbol": "SHS", "tradingDate": "2026/11/16", "ceiling": 14800, "floor": 12200, "refPrice": 13500}]}),
        encoding="utf-8")
    snap = EodSnapshotter(raw, market)
    t = vn(2026, 11, 16, 14, 50)
    frames = [{"topic": f"trade.{s}", "data": {"s": s, "t": "2026/11/16 14:50:00", "p": str(p), "q": "100",
                                                "v": "100", "si": "B"}} for s, p in (("HPG", 21100), ("SHS", 13600))]
    for frame in frames:
        snap.observe(frame, t)
    assert snap.keep(frames[0]) and not snap.keep(frames[1])                     # HPG lưu, SHS không
    assert snap.keep({"topic": "indexsummary.VNINDEX"}) and not snap.keep({"topic": "indexsummary.HNXINDEX"})
    assert snap.keep({"topic": "trade.ABCXYZ"})                                   # chưa biết sàn → vẫn lưu
    snap.close()
    data = latest_eod(market, date(2026, 11, 16))
    assert eod_close(data, "HPG") == 21100 and eod_close(data, "SHS") == 13600
    assert data["rows"]["HPG"][COLS.index("ref")] == 21050


def _masterdata(folder, day_text, ref=21050):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "masterdata.json").write_text(json.dumps({"rows": [
        {"board": "HOSE", "symbol": "HPG", "tradingDate": day_text, "ceiling": ref + 1450,
         "floor": ref - 1450, "refPrice": ref}]}), encoding="utf-8")


def _trade(snap, t, price=21100):
    snap.observe({"topic": "trade.HPG", "data": {"s": "HPG", "t": t.strftime("%Y/%m/%d %H:%M:%S"),
                                                 "p": str(price), "q": "100", "v": "100", "si": "B"}}, t)


def test_bo_chup_nap_lai_tham_chieu_khi_danh_muc_dau_ngay_con_cu(tmp_path):
    """Dữ liệu thật 17–18/11: 08:50 SSI trả danh mục ngày trước; 12:55 mới đúng ngày."""
    raw, market = tmp_path / "raw", tmp_path / "thi_truong"
    folder = raw / "2026-11-18"
    _masterdata(folder, "2026/11/17", ref=20000)                 # bản cũ: chỉ cho biết sàn
    snap = EodSnapshotter(raw, market)
    t = vn(2026, 11, 18, 9, 30)
    _trade(snap, t)
    assert snap.keep({"topic": "trade.HPG"})                     # vẫn biết HPG thuộc HOSE
    snap.tick(t)
    data = latest_eod(market, date(2026, 11, 18))
    assert data["rows"]["HPG"][COLS.index("ref")] is None
    _masterdata(folder, "2026/11/18")                             # bản đúng ngày (lấy lúc 12:55)
    import os
    os.utime(folder / "masterdata.json", (1, 1))                  # chắc chắn mtime khác
    snap.tick(t + timedelta(minutes=1))                           # nạp lại ngay khi file đổi
    snap.tick(t + timedelta(minutes=6))                           # tới lượt lưu 5 phút
    data = latest_eod(market, date(2026, 11, 18))
    assert data["rows"]["HPG"][COLS.index("ref")] == 21050
    assert data["rows"]["HPG"][COLS.index("ce")] == 22500


def test_bo_chup_tu_hoi_lai_ssi_khi_chua_co_tham_chieu(tmp_path):
    raw, market = tmp_path / "raw", tmp_path / "thi_truong"
    folder = raw / "2026-11-18"
    _masterdata(folder, "2026/11/17")
    calls = []

    def refresh(day_folder, now):
        calls.append(now)
        _masterdata(day_folder, "2026/11/18")
        import os
        os.utime(day_folder / "masterdata.json", (1, 1))       # giờ sửa file khác hẳn bản cũ

    snap = EodSnapshotter(raw, market, refresh=refresh)
    t = vn(2026, 11, 18, 9, 0)
    _trade(snap, t)
    snap.tick(t)                                                  # mốc đầu: chưa hỏi lại
    snap.tick(t + timedelta(minutes=5))
    assert calls == []
    snap.tick(t + timedelta(minutes=10))                          # đủ 10 phút: hỏi lại (luồng riêng)
    for _ in range(200):
        if not snap._refreshing:
            break
        import time
        time.sleep(0.01)
    assert len(calls) == 1
    snap.tick(t + timedelta(minutes=10, seconds=1))               # thấy file mới → nạp
    assert snap._ref_loaded == 1
    snap.tick(t + timedelta(minutes=30))
    assert len(calls) == 1                                        # đã có tham chiếu: thôi hỏi


# ----- lấy giá đóng cửa qua REST (giả) -----

def test_ensure_closes_chi_hoi_ma_thieu_va_khong_hoi_lai_ngay(tmp_path):
    store = DailyPrices(tmp_path)
    store.upsert([bar(date(2026, 11, 16), "SSI", 20450.0)])
    calls = []

    def fake(key, secret, symbols, start, end):
        calls.append((list(symbols), start, end))
        return [bar(end, s, 1000.0) for s in symbols if s != "VNINDEX"]

    now = vn(2026, 11, 17, 8, 0)
    assert daily.ensure_closes(store, {"SSI", "HPG", "VNINDEX"}, "k", "s", now=now, fetch=fake) == 1
    assert calls == [(["HPG", "VNINDEX"], date(2026, 11, 6), date(2026, 11, 16))]
    # VNINDEX chưa có (SSI chưa trả) → 30 phút sau mới thử lại; HPG đã có → không hỏi.
    assert daily.ensure_closes(store, {"SSI", "HPG", "VNINDEX"}, "k", "s", now=now, fetch=fake) == 0
    assert len(calls) == 1


def test_to_bars_doc_ket_qua_sdk():
    rows = [SimpleNamespace(symbol="HPG", trading_date="2026/11/16", open_price=21000, high_price=21200,
                            low_price=20900, close_price=21050, total_match=1_000_000, total_match_value=2.1e10),
            SimpleNamespace(symbol="X", trading_date="", close_price=1)]
    bars = daily.to_bars(rows, "t")
    assert len(bars) == 1 and bars[0].day == date(2026, 11, 16) and bars[0].close == 21050


# ----- bảng điện ngoài giờ -----

def eod_doc():
    return {"trading_date": "2026-11-16", "cols": COLS, "rows": {"HPG": row("HPG", 21050)},
            "indices": [["VNINDEX", 1736.89, 1.9, 0.11, 1, 2, 3, 0, 0, 8.5e12]]}


def master(hub):
    hub.load_masterdata([{"board": "HOSE", "symbol": "HPG", "tradingDate": "2026/11/17", "ceiling": 22500,
                          "floor": 19600, "refPrice": 21050}])


def test_bang_dien_ngoai_gio_hien_du_lieu_cuoi_phien():
    clock = [vn(2026, 11, 17, 7, 30)]
    hub = LiveHub(date(2026, 11, 17), eod=eod_doc(), now_fn=lambda: clock[0])
    master(hub)
    full = hub.full()
    assert full["eod"] == {"date": "2026-11-16"}
    hpg = next(r for r in full["rows"] if r[0] == "HPG")
    assert hpg[COLS.index("p")] == 21050
    assert [i[0] for i in full["indices"]] == ["VNINDEX"]
    # Sau nửa đêm danh mục chưa sang ngày mới (bộ chuẩn hóa chưa có mã nào): vẫn hiện dòng cuối phiên.
    empty = LiveHub(date(2026, 11, 17), eod=eod_doc(), now_fn=lambda: clock[0]).full()
    assert [r[0] for r in empty["rows"]] == ["HPG"]
    hidden = LiveHub(date(2026, 11, 17), {"exchanges": ["HNX"]}, eod=eod_doc(), now_fn=lambda: clock[0])
    assert hidden.full()["rows"] == []                       # cài đặt ẩn HOSE thì không hiện
    clock[0] = vn(2026, 11, 17, 9, 30)                       # trong phiên: không dùng số cũ
    full = hub.full()
    assert full["eod"] is None
    assert next(r for r in full["rows"] if r[0] == "HPG")[COLS.index("p")] is None


# ----- định giá danh mục ngoài giờ -----

def test_ban_giao_dich_dinh_gia_theo_gia_dong_cua_khi_tat_bang_dien(tmp_path):
    from src.app.trading_desk import TradingDesk
    from src.finance.account import AccountMode, Execution  # noqa: F401
    from tests.test_evidence import FakeMarket, Clock

    clock = Clock()
    market = FakeMarket(clock)
    market.book("SSI", [(20400, 1000)], [(20450, 300)])
    desk = TradingDesk(market, tmp_path / "accounts", now_fn=clock, initial_cash=100_000_000)
    assert desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                        "quantity": 300, "price": 20450})["ok"]

    class Off:
        def snapshot(self, symbol): return None
        def session(self, exchange): return None
        def is_live(self): return False

    clock.now = vn(2026, 11, 9, 20, 0)
    market_dir = tmp_path / "thi_truong"
    DailyPrices(market_dir).upsert([bar(date(2026, 11, 9), "SSI", 20800.0)])
    later = TradingDesk(Off(), tmp_path / "accounts", now_fn=clock, market_dir=market_dir)
    state = later.state()
    pos = state["positions"][0]
    assert pos["mark"] == 20800 and pos["mark_source"] == "dong_cua" and pos["mark_date"] == "09/11"
    assert state["market_value"] == 300 * 20800 and not state["missing_prices"]
    # Không có kho giá thì như cũ: thiếu giá.
    assert TradingDesk(Off(), tmp_path / "accounts", now_fn=clock).state()["missing_prices"] == ["SSI"]


def test_phat_lai_dinh_gia_theo_gia_dong_cua_phien_da_dong(tmp_path):
    """Tài khoản phát lại, bảng điện chưa có giá: dùng giá đóng cửa đã lưu nhưng không nhìn trước tương lai.
    Trước 15:00 ngày D chỉ dùng phiên trước D; từ 15:00 dùng phiên D; không bao giờ dùng ngày sau D."""
    from src.app.trading_desk import TradingDesk
    from src.finance.account import AccountMode
    from tests.test_evidence import FakeMarket, Clock

    clock = Clock()   # 09/11 10:00
    market = FakeMarket(clock)
    market.book("SSI", [(20400, 1000)], [(20450, 300)])
    desk = TradingDesk(market, tmp_path / "accounts", now_fn=clock, initial_cash=100_000_000,
                       mode=AccountMode.REPLAY)
    assert desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                        "quantity": 300, "price": 20450})["ok"]

    class Off:
        def snapshot(self, symbol): return None
        def session(self, exchange): return None
        def is_live(self): return False

    market_dir = tmp_path / "thi_truong"
    DailyPrices(market_dir).upsert([bar(date(2026, 11, 6), "SSI", 20000.0), bar(date(2026, 11, 9), "SSI", 20800.0),
                                    bar(date(2026, 11, 10), "SSI", 21500.0)])

    def mark_at(h, mi):
        clock.now = vn(2026, 11, 9, h, mi)
        replay = TradingDesk(Off(), tmp_path / "accounts", now_fn=clock, market_dir=market_dir,
                             mode=AccountMode.REPLAY)
        pos = replay.state()["positions"][0]
        return pos["mark"], pos["mark_source"], pos["mark_date"]

    assert mark_at(10, 30) == (20000, "dong_cua", "06/11")   # phiên 09/11 chưa đóng cửa
    assert mark_at(15, 0) == (20800, "dong_cua", "09/11")    # đã đóng cửa, không lấy 10/11
