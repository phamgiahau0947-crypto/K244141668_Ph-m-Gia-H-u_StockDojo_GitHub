"""Kiểm thử bộ kiểm tra lệnh (rules.py); không chứng nhận quy chế thị trường."""
from datetime import date, datetime, timezone

import pytest

from src.data.schema import DailyInfo, Exchange, Session, VN_TZ
from src.finance.rules import (
    OrderSide, OrderType, adjacent_price, allowed_order_types, session_at,
    tick_size, valid_tick, validate_order,
)


def moment(hour=10, minute=0, day=9):
    return datetime(2026, 11, day, hour, minute, tzinfo=VN_TZ)


@pytest.mark.parametrize("hour,minute,expected", [
    (8, 59, ("PRE", "PRE", "PRE")),
    (9, 0, ("ATO", "LO", "LO")),
    (9, 14, ("ATO", "LO", "LO")),
    (9, 15, ("LO", "LO", "LO")),
    (11, 29, ("LO", "LO", "LO")),
    (11, 30, ("BREAK", "BREAK", "BREAK")),
    (12, 59, ("BREAK", "BREAK", "BREAK")),
    (13, 0, ("LO", "LO", "LO")),
    (14, 29, ("LO", "LO", "LO")),
    (14, 30, ("ATC", "ATC", "LO")),
    (14, 44, ("ATC", "ATC", "LO")),
    (14, 45, ("PT", "PLO", "LO")),
    (15, 0, ("C", "C", "C")),
])
def test_all_session_boundaries(hour, minute, expected):
    assert tuple(session_at(e, moment(hour, minute)).value for e in Exchange) == expected


def test_weekend_and_utc_conversion():
    assert session_at(Exchange.HOSE, moment(day=8)) == Session.CLOSED
    assert session_at(Exchange.HOSE, datetime(2026, 11, 9, 2, 15, tzinfo=timezone.utc)) == Session.CONTINUOUS
    with pytest.raises(ValueError):
        session_at(Exchange.HOSE, datetime(2026, 11, 9, 10))


@pytest.mark.parametrize("exchange,session,expected", [
    ("HOSE", "LO", {"LO", "MTL"}),
    ("HNX", "LO", {"LO", "MTL", "MOK", "MAK"}),
    ("UPCOM", "LO", {"LO"}),
    ("HOSE", "ATO", {"LO", "ATO"}),
    ("HNX", "ATO", set()),
    ("HOSE", "ATC", {"LO", "ATC"}),
    ("HNX", "ATC", {"LO", "ATC"}),
    ("UPCOM", "ATC", set()),
    ("HNX", "PLO", {"PLO"}),
    ("HOSE", "PLO", set()),
    ("UPCOM", "PLO", set()),
])
def test_order_type_matrix(exchange, session, expected):
    assert {x.value for x in allowed_order_types(exchange, session)} == expected


@pytest.mark.parametrize("session", ["PRE", "PT", "C", "HALT", "UNKNOWN"])
def test_inactive_sessions_allow_no_orders(session):
    for e in Exchange:
        assert not allowed_order_types(e, session)


def test_lunch_break_allows_only_lo_on_all_exchanges():
    # Quy ước của app: nghỉ trưa nhận LO nằm chờ, không nhận lệnh thị trường.
    for e in Exchange:
        assert {x.value for x in allowed_order_types(e, "BREAK")} == {"LO"}


@pytest.mark.parametrize("price,expected", [(9990, 10), (10000, 50), (49950, 50), (50000, 100)])
def test_hose_tick_boundaries(price, expected):
    assert tick_size("HOSE", price) == expected
    assert valid_tick("HOSE", price)
    assert not valid_tick("HOSE", price + 1)


@pytest.mark.parametrize("exchange", ["HNX", "UPCOM"])
def test_other_exchange_ticks(exchange):
    assert tick_size(exchange, 9990) == 100
    assert not valid_tick(exchange, 9990)
    assert valid_tick(exchange, 10000)


@pytest.mark.parametrize("value", [True, 100.0, "100", 0, -100])
def test_price_not_positive_integer(value):
    assert not valid_tick("HOSE", value)
    with pytest.raises(ValueError):
        tick_size("HOSE", value)


def test_adjacent_tick_crosses_price_brackets_correctly():
    assert adjacent_price("HOSE", 10000, OrderSide.SELL) == 9990
    assert adjacent_price("HOSE", 50000, OrderSide.SELL) == 49950
    assert adjacent_price("HOSE", 9990, OrderSide.BUY) == 10000
    assert adjacent_price("HOSE", 49950, OrderSide.BUY) == 50000


def check(**changes):
    params = dict(symbol="SSI", exchange=Exchange.HOSE, side=OrderSide.BUY,
                  order_type=OrderType.LO, quantity=100, price=20000,
                  moment=moment(),
                  daily_info=DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 9), 20000, 21400, 18600))
    params.update(changes)
    return validate_order(**params)


def test_valid_hose_order_is_enabled():
    result = check()
    assert result.ok


@pytest.mark.parametrize("change,code", [
    ({"quantity": 1}, "ODD_LOT"),
    ({"quantity": 150}, "ODD_LOT"),
    ({"quantity": 500100}, "QUANTITY_LIMIT"),
    ({"quantity": True}, "INVALID_QUANTITY"),
    ({"quantity": 100.0}, "INVALID_QUANTITY"),
    ({"price": 20001}, "WRONG_TICK"),
    ({"price": 21500}, "OUTSIDE_BAND"),
    ({"price": 18550}, "OUTSIDE_BAND"),
    ({"price": None}, "INVALID_PRICE"),
    ({"order_type": "MTL"}, "UNEXPECTED_PRICE"),
    ({"order_type": "MOK", "price": None}, "WRONG_SESSION"),
    ({"order_type": "MP"}, "INVALID_ENUM"),
    ({"daily_info": None}, "MISSING_DAILY_INFO"),
    ({"moment": moment(day=10)}, "STALE_DAILY_INFO"),
    ({"moment": moment(12), "order_type": "MTL", "price": None}, "WRONG_SESSION"),  # nghỉ trưa: chỉ LO
    ({"symbol": "ssi"}, "INVALID_SYMBOL"),
    ({"side": "UNKNOWN"}, "INVALID_ENUM"),
    ({"normal_security": False}, "UNSUPPORTED_SECURITY"),
    ({"market_session": Session.HALT}, "WRONG_SESSION"),
    ({"market_session": Session.UNKNOWN}, "WRONG_SESSION"),
])
def test_rejection_reasons(change, code):
    assert code in {i.code for i in check(**change).issues}


def test_bounds_inclusive_and_maximum_inclusive():
    for price in (18600, 21400):
        assert check(price=price, quantity=500000).ok


def test_unknown_hnx_maximum_not_treated_as_unlimited():
    info = DailyInfo("SHS", Exchange.HNX, date(2026, 11, 9), 20000, 22000, 18000)
    r = check(symbol="SHS", exchange=Exchange.HNX, daily_info=info)
    assert r.ok
    assert "QUANTITY_LIMIT" in {i.code for i in check(symbol="SHS", exchange=Exchange.HNX, daily_info=info, quantity=500100).issues}


def test_market_session_overrides_calendar_and_closed_source_wins():
    assert not check(market_session=Session.CLOSED).ok
    info = DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 24), 20000, 21400, 18600)
    assert check(moment=moment(day=24), daily_info=info, market_session=Session.CONTINUOUS).ok
    assert not check(moment=moment(day=24), daily_info=info, market_session=Session.CLOSED).ok


def test_plo_requires_close_and_no_lo_after_hours():
    info = DailyInfo("SHS", Exchange.HNX, date(2026, 11, 9), 20000, 22000, 18000)
    params = dict(symbol="SHS", exchange=Exchange.HNX, daily_info=info,
                  moment=moment(14, 50), order_type="PLO", price=None)
    assert "MISSING_CLOSE" in {i.code for i in check(**params).issues}
    assert "MISSING_CLOSE" not in {i.code for i in check(**params, closing_price=20000).issues}
    params.update(order_type="LO", price=20000)
    assert "WRONG_SESSION" in {i.code for i in check(**params).issues}
