"""Kiểm thử chuẩn hóa khung tin SSI. Tin mẫu dựng theo khóa của ssi-sdk 3.3.2.

Chưa phải mẫu thật: sau phiên 09/11 thêm tin thật vào data_sample/ và kiểm thử ở cuối file.
"""
from datetime import date, datetime, timedelta

import pytest

from src.data.schema import VN_TZ, DailyInfo, Exchange, Quote, Session, SessionStatus, Side, Trade
from src.ssi_api import normalize
from src.ssi_api.normalize import SsiNormalizer, parse_time

DAY = date(2026, 11, 9)
RECV = datetime(2026, 11, 9, 10, 0, 0, tzinfo=VN_TZ)


def at(seconds=0):
    return RECV + timedelta(seconds=seconds)


def market(symbol="SSI", board="HOSE", ref=20_400, ce=21_800, fl=19_000, t="08:55:00"):
    return {"topic": f"market.{symbol}", "data": {"s": symbol, "b": board, "t": t,
                                                  "ce": ce, "fl": fl, "ref": ref}}


def quote(symbol="SSI", t="10:00:00", bids=((20_400, 1000), (20_350, 500)),
          asks=((20_450, 800),)):
    return {"topic": f"quote.{symbol}", "data": {"t": t, "s": symbol,
                                                 "bids": [list(b) for b in bids],
                                                 "asks": [list(a) for a in asks]}}


def trade(symbol="SSI", t="10:00:01", p=20_450, q=300, v=1300, si="B", **extra):
    return {"topic": f"trade.{symbol}",
            "data": {"t": t, "s": symbol, "p": p, "q": q, "v": v, "si": si, **extra}}


@pytest.fixture
def norm():
    n = SsiNormalizer(DAY)
    n.feed(market(), at(-3600))
    return n


# ---------- Từng loại tin ----------

def test_market_data_becomes_daily_info_and_sets_exchange(norm):
    snap = norm.snapshot("SSI")
    assert snap.exchange is Exchange.HOSE
    assert snap.info == DailyInfo("SSI", Exchange.HOSE, DAY, 20_400, 21_800, 19_000, "ssi")


def test_quote_levels_best_first_and_empty_slots_dropped(norm):
    events = norm.feed(quote(bids=((20_400, 1000), (20_350, 500), (0, 0)), asks=((20_450, 800),)),
                       at())
    assert len(events) == 1 and isinstance(events[0], Quote)
    q = norm.snapshot("SSI").quote
    assert [lv.price for lv in q.bids] == [20_400, 20_350]
    assert q.time == datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ)


def test_trade_updates_last_price_volume_ohlc_and_value(norm):
    norm.feed(trade(o=20_300, h=20_500, l=20_250), at(1))
    norm.feed(trade(t="10:00:05", p=20_500, q=200, v=1500, si="S"), at(5))
    snap = norm.snapshot("SSI")
    assert snap.last_price == 20_500 and snap.last_trade.side is Side.SELL
    assert snap.total_volume == 1500
    assert (snap.open_price, snap.high_price, snap.low_price) == (20_300, 20_500, 20_250)
    assert snap.total_value == 20_450 * 300 + 20_500 * 200


def test_numbers_as_strings_are_accepted(norm):
    norm.feed(trade(p="20450", q="300.0", v="1300"), at(1))
    assert norm.snapshot("SSI").last_trade.volume == 300


def test_room_and_index_and_flag(norm):
    norm.feed({"topic": "room.SSI", "data": {"t": "10:00:00", "s": "SSI", "tr": 1000, "cr": 400,
                                             "bq": 500, "bv": 10_000_000, "sq": 100,
                                             "sv": 2_000_000}}, at())
    assert norm.snapshot("SSI").foreign.net_value == 8_000_000
    norm.feed({"topic": "trade.index.VN30", "data": {"s": "VN30", "t": "10:00:00", "v": "1772.5",
                                                     "c": 3.2, "cr": 0.18, "adv": 20, "dec": 8,
                                                     "nc": 2}}, at())
    assert norm.indices()[0].value == 1772.5 and norm.indices()[0].advances == 20
    events = norm.feed({"topic": "market.FLAG", "data": {"b": "HOSE", "t": "09:15:00", "f": "LO"}},
                       at())
    assert events == [SessionStatus(Exchange.HOSE, datetime(2026, 11, 9, 9, 15, tzinfo=VN_TZ),
                                    Session.CONTINUOUS, "LO", "ssi")]
    assert norm.session(Exchange.HOSE).session is Session.CONTINUOUS


def test_unknown_session_flag_is_kept_raw(norm):
    norm.feed({"topic": "market.FLAG", "data": {"b": "HNX", "t": "09:00:00", "f": "XYZ"}}, at())
    status = norm.session(Exchange.HNX)
    assert status.session is Session.UNKNOWN and status.raw_flag == "XYZ"
    assert norm.report.notes["co_phien_la"] == 1


# ---------- Dữ liệu xấu: bỏ và đếm, không làm vỡ ----------

@pytest.mark.parametrize("frame, reason", [
    (trade(p="ATO"), "gia_khong_phai_so"),
    (trade(p=None), "sai_kieu"),
    (trade(q="abc"), "sai_kieu"),
    (trade(q=150.5), "khoi_luong_le"),
    (trade(p=True), "sai_kieu"),
    (trade(p=float("nan")), "sai_kieu"),
    (trade(p=25_000), "ngoai_bien_do"),
    (trade(t="2026-11-08T10:00:00"), "khac_ngay"),
    ({"topic": "trade.", "data": {"t": "10:00:00", "p": 20_450, "q": 100}}, "thieu_ma"),
    ({"topic": "trade.SSI", "data": "khong phai dict"}, "thieu_data"),
    (market(symbol="VN30F", board="DER"), "san_khong_ho_tro"),
    (market(ref=None), "thieu_tran_san"),
    (quote(bids=((20_350, 500), (20_400, 1000))), "so_lenh_sai_thu_tu"),
    (quote(bids="loi"), "sai_kieu"),
    ({"topic": "put.SSI", "data": {}}, "loai_khong_dung"),
    ({"topic": "trade.SSI@1m", "data": {}}, "loai_khong_dung"),
    ({"no": "topic"}, "khong_topic"),
    ("khong phai dict", "khong_topic"),
])
def test_bad_frames_are_dropped_and_counted(norm, frame, reason):
    before = norm.snapshot("SSI")
    assert norm.feed(frame, at(1)) == []
    assert norm.report.dropped[reason] == 1
    assert norm.snapshot("SSI") == before


def test_missing_symbol_key_uses_topic(norm):
    norm.feed({"topic": "trade.SSI", "data": {"t": "10:00:00", "p": 20_450, "q": 100}}, at())
    assert norm.snapshot("SSI").last_trade.price == 20_450


def test_duplicates_are_dropped(norm):
    norm.feed(quote(), at())
    norm.feed(quote(), at(1))  # cùng sổ lệnh gửi lại
    norm.feed(trade(), at(1))
    norm.feed(trade(), at(2))  # cùng lần khớp gửi lại
    assert norm.report.dropped["trung"] == 2
    assert norm.report.accepted["quote"] == 1 and norm.report.accepted["trade"] == 1


def test_late_quote_does_not_overwrite_newer(norm):
    norm.feed(quote(t="10:00:05", bids=((20_400, 900),)), at(5))
    norm.feed(quote(t="10:00:01", bids=((20_300, 100),)), at(6))
    assert norm.snapshot("SSI").quote.bids[0].price == 20_400
    assert norm.report.dropped["den_muon"] == 1


def test_late_trade_is_returned_but_not_last_price(norm):
    norm.feed(trade(t="10:00:05", p=20_500, v=1500), at(5))
    events = norm.feed(trade(t="10:00:02", p=20_450, v=1200), at(6))
    assert len(events) == 1 and isinstance(events[0], Trade)  # vẫn là giao dịch thật
    assert norm.snapshot("SSI").last_price == 20_500
    assert norm.snapshot("SSI").total_volume == 1500
    assert norm.report.notes["khop_den_muon"] == 1


def test_quote_levels_outside_band_are_removed(norm):
    norm.feed(quote(asks=((20_450, 800), (22_000, 100))), at())
    assert [lv.price for lv in norm.snapshot("SSI").quote.asks] == [20_450]
    assert norm.report.notes["muc_chao_ngoai_bien_do"] == 1


def test_symbol_without_exchange_is_noted_until_known():
    n = SsiNormalizer(DAY)
    n.feed(quote(symbol="HPG"), at())
    assert n.snapshot("HPG") is None and n.report.notes["chua_biet_san"] == 1
    n.set_exchange("HPG", Exchange.HOSE)
    n.feed(quote(symbol="HPG", t="10:00:02", bids=((27_350, 100),)), at(2))
    assert n.snapshot("HPG").exchange is Exchange.HOSE


def test_suspicious_price_unit_is_noted():
    n = SsiNormalizer(DAY)
    n.feed(market(ref=20.4, ce=21.8, fl=19.0), at())  # nếu luồng gửi nghìn đồng
    assert n.report.dropped["gia_le"] == 1 or n.report.notes["nghi_sai_don_vi_gia"] == 1


def test_price_multiplier_is_the_single_switch(monkeypatch):
    monkeypatch.setattr(normalize, "PRICE_MULTIPLIER", 1000)
    n = SsiNormalizer(DAY)
    n.feed(market(ref=20.4, ce=21.8, fl=19.0), at())
    assert n.snapshot("SSI").info.ref_price == 20_400


# ---------- Giờ ----------

@pytest.mark.parametrize("value, expected", [
    ("10:15:30", datetime(2026, 11, 9, 10, 15, 30, tzinfo=VN_TZ)),
    ("10:15:30.250", datetime(2026, 11, 9, 10, 15, 30, 250_000, tzinfo=VN_TZ)),
    ("2026-11-09T10:15:30", datetime(2026, 11, 9, 10, 15, 30, tzinfo=VN_TZ)),
    ("2026-11-09T03:15:30+00:00", datetime(2026, 11, 9, 10, 15, 30, tzinfo=VN_TZ)),
    ("09/11/2026 10:15:30", datetime(2026, 11, 9, 10, 15, 30, tzinfo=VN_TZ)),
    (1_794_194_130_000, datetime(2026, 11, 9, 10, 15, 30, tzinfo=VN_TZ)),  # epoch mili giây
    (1_794_194_130, datetime(2026, 11, 9, 10, 15, 30, tzinfo=VN_TZ)),  # epoch giây
])
def test_parse_time_formats(value, expected):
    moment, from_frame = parse_time(value, DAY, RECV)
    assert from_frame and moment == expected and moment.utcoffset() == timedelta(hours=7)


def test_unreadable_time_falls_back_to_receive_time(norm):
    norm.feed(quote(t="khong ro"), at(3))
    assert norm.snapshot("SSI").quote.time == at(3)
    assert norm.report.notes["gio_tu_may_nhan"] == 1


def test_feed_never_raises_on_garbage(norm):
    for junk in (None, 1, [], {"topic": None}, {"topic": "quote.", "data": {}},
                 {"topic": "trade.index.", "data": {"v": "x"}}, {"topic": "room.SSI", "data": {"bq": []}}):
        norm.feed(junk, at())


# ---------- Khớp lệnh gần nhất và biểu đồ theo phút (màn hình chi tiết) ----------

def test_recent_trades_newest_first_and_capped(norm, monkeypatch):
    monkeypatch.setattr(normalize, "RECENT_TRADES", 3)
    n = SsiNormalizer(DAY)
    n.feed(market(), at(-3600))
    for i in range(5):
        n.feed(trade(t=f"10:00:0{i}", p=20_400 + 50 * i, v=100 * (i + 1)), at(i))
    assert [t.price for t in n.recent_trades("ssi")] == [20_600, 20_550, 20_500]


def test_price_history_is_minute_close(norm):
    norm.feed(trade(t="10:00:01", p=20_400, v=100), at(1))
    norm.feed(trade(t="10:00:40", p=20_450, v=200), at(40))
    norm.feed(trade(t="10:01:05", p=20_500, v=300), at(65))
    assert norm.price_history("SSI") == [
        (datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ), 20_450),
        (datetime(2026, 11, 9, 10, 1, tzinfo=VN_TZ), 20_500)]


def test_late_or_rejected_trades_not_in_tape(norm):
    norm.feed(trade(t="10:00:05", p=20_500, v=1500), at(5))
    norm.feed(trade(t="10:00:02", p=20_450, v=1200), at(6))  # đến muộn
    norm.feed(trade(t="10:00:07", p=25_000, v=1600), at(7))  # ngoài biên độ
    assert [t.price for t in norm.recent_trades("SSI")] == [20_500]


# ---------- Dạng tin thật phiên 09/11/2026 ----------

def master_row(symbol="SSI", board="HOSE", day="2026/11/09", ref=20400, ce=21800, fl=19000):
    return {"board": board, "symbol": symbol, "tradingDate": day, "ceiling": ce, "floor": fl,
            "refPrice": ref}


def test_masterdata_sets_exchange_and_daily_info():
    n = SsiNormalizer(DAY)
    assert n.load_masterdata([master_row(), master_row("SHS", "HNX", ref=13500, ce=14800,
                                                       fl=12200)]) == 2
    n.feed({"topic": "quote.SHS", "data": {"s": "SHS", "t": "2026/11/09 09:00:00",
            "bids": [["13400", "3400"], ["0", "0"]], "asks": [["0", "0"]]}}, at())
    snap = n.snapshot("SHS")
    assert snap.exchange is Exchange.HNX and snap.info.ref_price == 13_500
    assert snap.quote.best_bid.price == 13_400 and n.snapshot("SSI").info.ceiling == 21_800


def test_masterdata_of_other_day_gives_exchange_but_not_prices():
    n = SsiNormalizer(DAY)
    assert n.load_masterdata([master_row(day="2026/11/06")]) == 0
    assert n.report.dropped["masterdata_khac_ngay"] == 1
    n.feed(trade(t="2026/11/09 09:00:00.474", p="20450", q="200", v="200"), at())
    snap = n.snapshot("SSI")
    assert snap.exchange is Exchange.HOSE and snap.info is None and snap.last_price == 20_450


def test_masterdata_bad_rows_are_counted_not_raised():
    n = SsiNormalizer(DAY)
    rows = [master_row(board="DERIVATIVES"), {"symbol": "", "board": "HOSE"},
            master_row(ref=None), "khong_phai_dict"]
    assert n.load_masterdata(rows) == 0
    assert n.report.dropped["san_khong_ho_tro"] == 1 and n.report.dropped["thieu_tran_san"] == 1


def test_market_frame_keeps_priority_over_masterdata(norm):
    norm.load_masterdata([master_row(ref=1, ce=2, fl=1)])
    assert norm.snapshot("SSI").info.ref_price == 20_400


def test_trade_time_with_milliseconds_is_read_from_frame(norm):
    norm.feed(trade(t="2026/11/09 09:00:00.474"), at())
    assert norm.snapshot("SSI").last_trade.time == datetime(2026, 11, 9, 9, 0, 0, 474000,
                                                            tzinfo=VN_TZ)
    assert norm.report.notes["gio_tu_may_nhan"] == 0


def test_indexsummary_topic_is_an_index(norm):
    frame = {"topic": "indexsummary.VNINDEX", "data": {
        "s": "VNINDEX", "b": "HOSE", "ss": "LO", "t": "2026/11/09 09:20:00", "v": "1725.91",
        "c": "0.55", "cr": "0.03", "adv": "200", "dec": "150", "nc": "50", "ce": "5", "fl": "1",
        "tq": "123456", "tv": "450226693440"}}
    norm.feed(frame, at())
    (index,) = norm.indices()
    assert index.code == "VNINDEX" and index.value == 1725.91 and index.total_value == 450226693440
