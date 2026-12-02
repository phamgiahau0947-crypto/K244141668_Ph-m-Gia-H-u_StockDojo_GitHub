"""Bù giá cuối ngày qua REST cho bảng điện ngoài giờ khi phiên ghi thiếu."""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace

from src.data.market_store import FILL_KEY, load_eod, eod_path, save_eod, write_eod
from src.data.schema import VN_TZ
from src.ssi_api import eod_fill
from src.ssi_api.eod_fill import EodFiller, needs_fill, patch_row, plan, status_of, summary_of
from src.ssi_api.live_hub import COLS, LiveHub

DAY = date(2026, 11, 27)
I = {c: i for i, c in enumerate(COLS)}


def vn(y, m, d, h=10, mi=0, s=0):
    return datetime(y, m, d, h, mi, s, tzinfo=VN_TZ)


def row(symbol, price, vol, exchange="HOSE"):
    r = [None] * len(COLS)
    r[I["s"]], r[I["ex"]], r[I["p"]], r[I["vol"]] = symbol, exchange, price, vol
    r[I["ref"]], r[I["ce"]], r[I["fl"]] = 19800, 21150, 18450
    r[I["b1"]], r[I["bv1"]], r[I["a1"]], r[I["av1"]] = price - 50, 1000, price, 2000
    r[I["q"]] = 100
    return r


def short_eod(saved="2026-11-27T13:30:08+07:00"):
    return {"trading_date": DAY.isoformat(), "saved_at": saved, "sources": ["bo_ghi"], "cols": COLS,
            "rows": {"HPG": row("HPG", 19800, 9_460_400), "VIC": row("VIC", 238600, 759_900),
                     "CVIC2614": row("CVIC2614", 1200, 50_000)},
            "updated": {}, "indices": []}


def summ(close, vol=1_000_000, value=None):
    return {"close": close, "open": close - 100, "high": close + 100, "low": close - 200,
            "volume": vol, "value": value or close * vol}


# ----- phát hiện phiên ghi thiếu -----

def test_needs_fill_chi_khi_ghi_thieu_va_ngoai_gio():
    eod = short_eod()
    assert needs_fill(eod, vn(2026, 11, 27, 20, 0))
    assert needs_fill(eod, vn(2026, 11, 28, 14, 0))                 # thứ Bảy
    assert not needs_fill(eod, vn(2026, 11, 27, 15, 5))             # cùng ngày, chưa qua 15:10
    assert not needs_fill(eod, vn(2026, 11, 30, 10, 0))             # thứ Hai đang trong phiên
    assert needs_fill(eod, vn(2026, 11, 30, 7, 0))                  # thứ Hai trước 08:45
    assert not needs_fill(short_eod("2026-11-27T15:00:11+07:00"), vn(2026, 11, 28, 14, 0))  # đủ phiên
    assert not needs_fill(short_eod("2026-11-27T19:26:00+07:00"), vn(2026, 11, 28, 14, 0))
    done = short_eod()
    done[FILL_KEY] = {"complete": True, "done": ["HPG"], "failed": []}
    assert not needs_fill(done, vn(2026, 11, 28, 14, 0))
    assert not needs_fill(None, vn(2026, 11, 28, 14, 0))
    assert not needs_fill({"trading_date": "x", "rows": {}}, vn(2026, 11, 28, 14, 0))


def test_plan_bo_chung_quyen_kl_lon_truoc_them_ma_danh_muc():
    eod = short_eod()
    extra = {"ABC": {"board": "UPCOM"}, "HPG": {"board": "HOSE"}, "CVHM2621": {"board": "HOSE"},
             "VN123456": {"board": "HNX"}, "FUEVFVND": {"board": "HOSE"}}
    assert plan(eod, extra) == ["HPG", "VIC", "ABC", "FUEVFVND"]
    eod[FILL_KEY] = {"done": ["HPG"], "failed": ["ABC"]}
    assert plan(eod, extra) == ["VIC", "FUEVFVND"]


# ----- vá dòng -----

def test_patch_row_thay_gia_kl_bo_du_mua_ban_giu_tham_chieu():
    old = row("HPG", 19800, 9_460_400)
    new = patch_row("HPG", old, summ(19900, 14_858_100, 294_821_355_000))
    assert new[I["p"]] == 19900 and new[I["vol"]] == 14_858_100 and new[I["val"]] == 294_821_355_000
    assert (new[I["o"]], new[I["h"]], new[I["l"]]) == (19800, 20000, 19700)
    assert new[I["ref"]] == 19800 and new[I["ce"]] == 21150 and new[I["ex"]] == "HOSE"
    assert all(new[I[c]] is None for c in ("b1", "bv1", "a1", "av1", "q"))
    assert old[I["p"]] == 19800                                     # không sửa dòng gốc
    assert patch_row("HPG", old, None) is None


def test_patch_row_ma_moi_dung_danh_muc_chi_khi_co_khop():
    ref = {"board": "UPCOM", "refPrice": 10000, "ceiling": 11500, "floor": 8500}
    new = patch_row("ABC", None, summ(10200, 5000), ref)
    assert new[I["s"]] == "ABC" and new[I["ex"]] == "UPCOM" and new[I["ref"]] == 10000
    assert new[I["p"]] == 10200 and new[I["vol"]] == 5000
    assert patch_row("ABC", None, {**summ(10000), "volume": None}, ref) is None   # cả ngày không khớp
    assert patch_row("ABC", None, summ(10200), None) is None                     # không biết sàn


def test_summary_of_doc_ket_qua_sdk():
    r = SimpleNamespace(symbol="HPG", trading_date="2026/11/27", open_price=19700.0, high_price=20000.0,
                        low_price=19700.0, close_price=19900.0, total_match=14858100,
                        total_match_value=294821355000.0)
    assert summary_of(r, DAY) == {"close": 19900, "open": 19700, "high": 20000, "low": 19700,
                                  "volume": 14858100, "value": 294821355000}
    assert summary_of(r, date(2026, 11, 26)) is None                # khác ngày
    assert summary_of(SimpleNamespace(trading_date="2026/11/27", close_price=0), DAY) is None


# ----- chạy bù -----

def run(filler, fetch, stop=None):
    return asyncio.run(filler.run(fetch, stop or asyncio.Event(), pause=0))


def test_bu_het_luu_file_lan_sau_khong_hoi_lai(tmp_path):
    eod = short_eod()
    write_eod(tmp_path, eod)
    calls, rows_changed, statuses = [], [], []
    data = {"HPG": summ(19900), "VIC": summ(235000), "ABC": None}

    async def fetch(symbol):
        calls.append(symbol)
        return data.get(symbol)

    filler = EodFiller(eod, tmp_path, {"ABC": {"board": "UPCOM"}}, on_row=rows_changed.append,
                       on_status=statuses.append, now_fn=lambda: vn(2026, 11, 27, 20))
    assert filler.status()["state"] == "dang_bu" and filler.status()["total"] == 3
    assert run(filler, fetch) == "xong"
    assert calls == ["HPG", "VIC", "ABC"] and rows_changed == ["HPG", "VIC"]
    assert statuses[-1] == {"day": "2026-11-27", "state": "xong", "done": 2, "failed": 1, "total": 3,
                            "recorded_to": "13:30"}
    saved = load_eod(eod_path(tmp_path, DAY))
    assert saved["rows"]["HPG"][I["p"]] == 19900 and saved["rows"]["VIC"][I["p"]] == 235000
    assert saved["rows"]["CVIC2614"][I["p"]] == 1200                # chứng quyền giữ nguyên
    assert saved[FILL_KEY]["complete"] and saved[FILL_KEY]["failed"] == ["ABC"]
    assert "bu_rest" in saved["sources"] and saved["saved_at"] == "2026-11-27T13:30:08+07:00"
    assert not needs_fill(saved, vn(2026, 11, 28, 14, 0))
    assert status_of(saved)["state"] == "xong"


def test_dung_giua_chung_lan_sau_lam_tiep_phan_thieu(tmp_path):
    eod = short_eod()
    stop = asyncio.Event()
    calls = []

    async def fetch(symbol):
        calls.append(symbol)
        stop.set()                                                   # tắt dịch vụ sau mã đầu
        return summ(19900)

    first = EodFiller(eod, tmp_path, now_fn=lambda: vn(2026, 11, 27, 20))
    assert run(first, fetch, stop) == "tam_dung"
    saved = load_eod(eod_path(tmp_path, DAY))
    assert saved[FILL_KEY]["done"] == ["HPG"] and not saved[FILL_KEY].get("complete")
    assert status_of(saved)["state"] == "tam_dung"
    assert needs_fill(saved, vn(2026, 11, 28, 9, 0))

    second_calls = []

    async def fetch2(symbol):
        second_calls.append(symbol)
        return summ(235000)

    again = EodFiller(saved, tmp_path, now_fn=lambda: vn(2026, 11, 28, 9))
    assert again.info["total"] == 2 and run(again, fetch2) == "xong"
    assert second_calls == ["VIC"]


def test_bam_ma_duoc_hoi_truoc(tmp_path):
    eod = short_eod()
    eod["rows"]["SHS"] = row("SHS", 12500, 3_857_100, "HNX")
    filler = EodFiller(eod, tmp_path, now_fn=lambda: vn(2026, 11, 27, 20))
    filler.prioritize("SHS")
    filler.prioritize("XYZ")                                         # không có trong hàng chờ: bỏ qua
    assert [filler.next_symbol() for _ in range(3)] == ["SHS", "HPG", "VIC"]
    assert filler.next_symbol() is None


def test_loi_lien_tiep_thi_tam_dung_khong_danh_dau_that_bai(tmp_path):
    eod = short_eod()

    async def fetch(symbol):
        raise ConnectionError("mất mạng")

    filler = EodFiller(eod, tmp_path, now_fn=lambda: vn(2026, 11, 27, 20))
    assert run(filler, fetch) == "tam_dung"
    assert eod[FILL_KEY]["failed"] == [] and eod[FILL_KEY]["done"] == []
    assert list(filler.queue) == ["HPG", "VIC"]


def test_vao_gio_ban_thi_dung(tmp_path):
    clock = [vn(2026, 11, 30, 8, 44)]
    calls = []

    async def fetch(symbol):
        calls.append(symbol)
        clock[0] = vn(2026, 11, 30, 8, 46)                           # tới giờ bộ ghi chuẩn bị chạy
        return summ(19900)

    filler = EodFiller(short_eod(), tmp_path, now_fn=lambda: clock[0])
    assert run(filler, fetch) == "tam_dung" and calls == ["HPG"]


def test_save_eod_noi_khac_luu_cung_ngay_van_giu_dau_bu(tmp_path):
    eod = short_eod()
    eod[FILL_KEY] = {"done": ["HPG"], "failed": [], "complete": True}
    write_eod(tmp_path, eod)
    save_eod(tmp_path, DAY, COLS, {"SSI": row("SSI", 30000, 100)}, {"SSI": "2026-11-27T13:31:00+07:00"},
             [], "bang_dien", "2026-11-27T13:31:00+07:00")
    saved = load_eod(eod_path(tmp_path, DAY))
    assert saved[FILL_KEY]["complete"] and set(saved["rows"]) == {"HPG", "VIC", "CVIC2614", "SSI"}


def test_day_refs_chi_lay_danh_muc_dung_ngay(tmp_path, monkeypatch):
    from src.ssi_api import refdata
    monkeypatch.setattr(refdata, "load", lambda folder: [
        {"symbol": "ABC", "board": "UPCOM", "tradingDate": "2026/11/27"},
        {"symbol": "OLD", "board": "HOSE", "tradingDate": "2026/11/26"}])
    assert set(eod_fill.day_refs(tmp_path, DAY)) == {"ABC"}
    assert eod_fill.day_refs(None, DAY) == {}


# ----- bảng điện nhận dòng vừa bù -----

def test_bang_dien_gui_dong_vua_bu_ngoai_gio():
    clock = [vn(2026, 11, 28, 14, 0)]
    eod = short_eod()
    hub = LiveHub(date(2026, 11, 28), {"kinds": ["co_phieu"]}, eod=eod, now_fn=lambda: clock[0])
    hub.delta()
    eod["rows"]["HPG"] = patch_row("HPG", eod["rows"]["HPG"], summ(19900))
    hub.mark_eod_dirty("HPG")
    eod["rows"]["CVIC2614"] = patch_row("CVIC2614", eod["rows"]["CVIC2614"], summ(1300))
    hub.mark_eod_dirty("CVIC2614")                                   # chứng quyền đang ẩn: không gửi
    msg = hub.delta()
    assert [r[0] for r in msg["rows"]] == ["HPG"] and msg["rows"][0][I["p"]] == 19900
    assert hub.delta() is None                                       # đã gửi rồi thì thôi
    clock[0] = vn(2026, 11, 30, 10, 0)                               # trong phiên: không dùng số cũ
    hub.mark_eod_dirty("VIC")
    assert hub.delta()["rows"] == []
