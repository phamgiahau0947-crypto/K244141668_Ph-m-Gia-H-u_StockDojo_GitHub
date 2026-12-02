"""Kiểm thử bảng giá: lọc bảng giá, tô màu, thống kê độ rộng (không cần streamlit)."""
from datetime import date, datetime

from src.app.components.price_board import (board_row, breadth, column_order, filter_snapshots,
                                            parse_query, price_tone)
from src.data.demo import demo_snapshots
from src.data.schema import (VN_TZ, DailyInfo, Exchange, PriceLevel, Quote, SymbolSnapshot,
                             Trade)

T = datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ)
INFO = DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 9), 20_000, 21_400, 18_600)


def snap(last=None, symbol="SSI", exchange=Exchange.HOSE, info=INFO, **kw):
    trade = Trade(symbol, T, last, 100) if last else None
    if info is not None and info.symbol != symbol:
        info = DailyInfo(symbol, exchange, info.trading_date, info.ref_price, info.ceiling, info.floor)
    return SymbolSnapshot(symbol, exchange, info=info, last_trade=trade, **kw)


def test_parse_query_accepts_commas_spaces_lowercase():
    assert parse_query(" ssi, hpg  vcb;fpt ") == ["SSI", "HPG", "VCB", "FPT"]
    assert parse_query("   ") == []


def test_filter_by_exchange_and_prefix():
    snaps = demo_snapshots(9)
    hose = filter_snapshots(snaps, [Exchange.HOSE])
    assert hose and all(s.exchange is Exchange.HOSE for s in hose)
    assert [s.symbol for s in hose] == sorted(s.symbol for s in hose)
    assert [s.symbol for s in filter_snapshots(snaps, list(Exchange), "vc")] == ["VCB"]
    assert {s.symbol for s in filter_snapshots(snaps, list(Exchange), "SSI SHS")} == {"SSI", "SHS"}
    # Mã có nhưng bị loại vì không chọn sàn của nó.
    assert filter_snapshots(snaps, [Exchange.HNX], "SSI") == []
    assert filter_snapshots(snaps, []) == []


def test_price_tone_against_reference_band():
    assert price_tone(21_400, INFO) == "ceiling"
    assert price_tone(18_600, INFO) == "floor"
    assert price_tone(20_000, INFO) == "ref"
    assert price_tone(20_050, INFO) == "up"
    assert price_tone(19_950, INFO) == "down"
    assert price_tone(None, INFO) is None
    assert price_tone(20_000, None) is None


def test_board_row_units_and_colors():
    quote = Quote("SSI", T, bids=(PriceLevel(20_050, 500), PriceLevel(20_000, 300)),
                  asks=(PriceLevel(20_100, 700),))
    row = board_row(snap(20_100, quote=quote, total_volume=12_300))
    v, tones = row.values, row.tones
    assert set(v) == set(column_order())
    assert v["Khớp"] == 20.1 and v["+/-"] == 0.1 and v["%"] == 0.5
    assert v["Mua G1"] == 20.05 and v["Mua KL1"] == 500
    assert v["Mua G3"] is None and v["Mua KL3"] is None  # nguồn chỉ có 2 mức mua
    assert v["Bán G1"] == 20.1 and v["Bán G2"] is None
    assert tones["Khớp"] == tones["Mã"] == "up"
    assert tones["Mua G2"] == "ref" and tones["Mua KL2"] == "ref"
    assert v["Tổng KL"] == 12_300


def test_board_row_without_data_does_not_crash():
    row = board_row(SymbolSnapshot("ABC", Exchange.UPCOM))
    assert row.values["Khớp"] is None and row.values["TC"] is None
    assert "Khớp" not in row.tones


def test_buy_side_shows_level_3_furthest_from_match():
    cols = column_order()
    assert cols.index("Mua G3") < cols.index("Mua G1") < cols.index("Khớp") < cols.index("Bán G1")


def test_breadth_counts():
    snaps = [snap(21_400, "A1"), snap(20_100, "A2"), snap(18_600, "A3"), snap(19_900, "A4"),
             snap(20_000, "A5"), snap(None, "A6", total_value=None),
             snap(20_100, "A7", total_value=5_000_000)]
    b = breadth(snaps)
    assert (b.total, b.up, b.down, b.unchanged) == (7, 3, 2, 1)
    assert (b.ceiling, b.floor, b.no_trade) == (1, 1, 1)
    assert b.total_value == 5_000_000
