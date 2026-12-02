"""Kiểm thử bất biến của định dạng dữ liệu chuẩn hóa (src/data/schema.py)."""
from datetime import date, datetime, timezone, tzinfo

import pytest

from src.data.schema import (
    VN_TZ,
    DailyInfo,
    Exchange,
    ForeignFlow,
    IndexSnapshot,
    PriceLevel,
    Quote,
    SchemaError,
    Session,
    SessionStatus,
    SymbolSnapshot,
    Trade,
    to_vn,
)

T = datetime(2026, 11, 9, 9, 30, tzinfo=VN_TZ)


def levels(*pairs):
    return tuple(PriceLevel(p, v) for p, v in pairs)


def test_price_level_rejects_zero_negative_and_float():
    for price, volume in [(0, 100), (100, 0), (-10, 100), (10.5, 100), (True, 100)]:
        with pytest.raises(SchemaError):
            PriceLevel(price, volume)


def test_quote_orders_and_best_levels():
    quote = Quote("SSI", T, bids=levels((20000, 100), (19950, 200)),
                  asks=levels((20050, 300), (20100, 400)))
    assert quote.best_bid == PriceLevel(20000, 100)
    assert quote.best_ask == PriceLevel(20050, 300)


@pytest.mark.parametrize(
    "bids, asks",
    [
        (levels((19950, 100), (20000, 100)), ()),  # giá mua tăng dần: sai
        ((), levels((20100, 100), (20050, 100))),  # giá bán giảm dần: sai
        (levels((20000, 100), (20000, 50)), ()),  # trùng giá
    ],
)
def test_quote_rejects_wrong_order(bids, asks):
    with pytest.raises(SchemaError):
        Quote("SSI", T, bids=bids, asks=asks)


def test_quote_allows_crossed_book_in_call_auction():
    Quote("SSI", T, bids=levels((20100, 100)), asks=levels((20000, 100)))


def test_quote_empty_side_has_no_best():
    quote = Quote("SSI", T)
    assert quote.best_bid is None and quote.best_ask is None


def test_naive_datetime_rejected():
    with pytest.raises(SchemaError):
        Trade("SSI", datetime(2026, 11, 9, 9, 30), 20000, 100)


def test_to_vn_converts_utc():
    utc = datetime(2026, 11, 9, 2, 30, tzinfo=timezone.utc)
    assert to_vn(utc).hour == 9
    with pytest.raises(SchemaError):
        to_vn(datetime(2026, 11, 9, 2, 30))


def test_trade_requires_positive_price_and_volume():
    with pytest.raises(SchemaError):
        Trade("SSI", T, 0, 100)
    with pytest.raises(SchemaError):
        Trade("SSI", T, 20000, 100, total_volume=-1)


def test_daily_info_band_order():
    DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 9), 20000, 21400, 18600)
    with pytest.raises(SchemaError):
        DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 9), 20000, 19000, 18600)
    with pytest.raises(SchemaError):
        DailyInfo("SSI", "HOSE", date(2026, 11, 9), 20000, 21400, 18600)


def test_foreign_flow_net_value():
    flow = ForeignFlow("SSI", T, 1000, 400, 20_000_000, 8_000_000)
    assert flow.net_value == 12_000_000


def test_index_snapshot_requires_positive_value():
    IndexSnapshot("VNINDEX", T, 1650.25, change=-3.5)
    with pytest.raises(SchemaError):
        IndexSnapshot("VNINDEX", T, 0)


def test_session_status_types():
    SessionStatus(Exchange.HNX, T, Session.CONTINUOUS, raw_flag="LO")
    with pytest.raises(SchemaError):
        SessionStatus(Exchange.HNX, T, "LO")


def test_snapshot_change_and_symbol_mismatch():
    info = DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 9), 20000, 21400, 18600)
    trade = Trade("SSI", T, 20400, 100)
    snap = SymbolSnapshot("SSI", Exchange.HOSE, info=info, last_trade=trade)
    assert snap.last_price == 20400
    assert snap.change == 400
    assert snap.change_percent == pytest.approx(2.0)
    with pytest.raises(SchemaError):
        SymbolSnapshot("HPG", Exchange.HOSE, info=info)


def test_snapshot_without_data_returns_none():
    snap = SymbolSnapshot("SSI", Exchange.HOSE)
    assert snap.last_price is None and snap.change is None and snap.change_percent is None


# ---------- Các trường hợp biên ----------

class _FloatingTz(tzinfo):  # có tzinfo nhưng utcoffset() trả None
    def utcoffset(self, dt):
        return None

    def tzname(self, dt):
        return None

    def dst(self, dt):
        return None


def test_time_with_tzinfo_but_no_offset_is_rejected():
    floating = datetime(2026, 11, 9, 9, 30, tzinfo=_FloatingTz())
    with pytest.raises(SchemaError):
        Trade("SSI", floating, 20_400, 100)
    with pytest.raises(SchemaError):
        to_vn(floating)


def test_trading_date_must_be_date_not_datetime():
    with pytest.raises(SchemaError):
        DailyInfo("SSI", Exchange.HOSE, T, 20_400, 21_800, 19_000)
    DailyInfo("SSI", Exchange.HOSE, T.date(), 20_400, 21_800, 19_000)


def test_extras_is_read_only():
    source = {"raw": 1}
    snap = SymbolSnapshot("SSI", Exchange.HOSE, extras=source)
    with pytest.raises(TypeError):
        snap.extras["raw"] = 2
    source["raw"] = 3  # sửa dict gốc không làm đổi snapshot
    assert snap.extras["raw"] == 1
