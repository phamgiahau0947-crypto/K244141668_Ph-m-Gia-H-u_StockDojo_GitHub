"""Ví dụ lịch thật 2026 + kiểm thử biên; hoàn toàn ngoại tuyến."""
from datetime import date, datetime, timezone

import pytest

from src.finance.calendar import (
    CalendarError, CalendarUnverifiedError, DayKind, TradingCalendar, vietnam_date,
)


@pytest.mark.parametrize("trade, expected", [
    (date(2026, 11, 6), date(2026, 11, 10)),  # thứ Sáu -> thứ Ba
    (date(2026, 2, 13), date(2026, 2, 24)),   # Tết âm lịch
    (date(2026, 4, 24), date(2026, 4, 29)),   # nghỉ bù Giỗ Tổ
    (date(2026, 4, 29), date(2026, 5, 5)),    # 30/4 + 1/5 + cuối tuần
    (date(2026, 8, 27), date(2026, 9, 3)),    # ví dụ VSDC công bố
    (date(2026, 8, 28), date(2026, 9, 4)),
    (date(2026, 11, 20), date(2026, 11, 25)), # nghỉ thanh toán 24/11
    (date(2026, 11, 23), date(2026, 11, 26)),
])
def test_t2_examples(trade, expected):
    assert TradingCalendar().settlement_date(trade) == expected


@pytest.mark.parametrize("day", [date(2026, 1, 2), date(2026, 1, 10), date(2026, 8, 22)])
def test_supplemental_new_year_and_makeup_saturdays_are_closed(day):
    cal = TradingCalendar()
    assert not cal.is_business_day(day)
    assert not cal.is_business_day(day, DayKind.SETTLEMENT)


def test_trading_and_settlement_dates_are_not_conflated():
    cal = TradingCalendar()
    assert cal.is_business_day(date(2026, 11, 24))  # dự phòng; trạng thái nguồn quyết định
    assert not cal.is_business_day(date(2026, 11, 24), DayKind.SETTLEMENT)


def test_t0_and_negative_offset():
    cal = TradingCalendar()
    assert cal.settlement_date(date(2026, 11, 9), 0) == date(2026, 11, 9)
    assert cal.add_business_days(date(2026, 11, 9), -1) == date(2026, 11, 6)


@pytest.mark.parametrize("value", [-1, True, 2.0, "2"])
def test_invalid_settlement_lag(value):
    with pytest.raises(CalendarError):
        TradingCalendar().settlement_date(date(2026, 11, 9), value)


def test_closed_start_and_unpublished_year_never_roll_silently():
    cal = TradingCalendar()
    with pytest.raises(CalendarError):
        cal.settlement_date(date(2026, 11, 8))
    with pytest.raises(CalendarUnverifiedError):
        cal.settlement_date(date(2026, 12, 31))
    with pytest.raises(CalendarUnverifiedError):
        cal.is_business_day(date(2027, 1, 4))


def test_date_inputs_and_timezone_boundary():
    with pytest.raises(CalendarError):
        TradingCalendar().is_business_day(datetime(2026, 11, 9))
    with pytest.raises(CalendarError):
        vietnam_date(datetime(2026, 11, 9))
    assert vietnam_date(datetime(2026, 11, 8, 18, tzinfo=timezone.utc)) == date(2026, 11, 9)


def test_calendar_immutable_configuration_and_bad_ranges():
    holidays = {date(2026, 3, 2)}
    cal = TradingCalendar(trading_holidays=holidays)
    holidays.clear()
    assert not cal.is_business_day(date(2026, 3, 2))
    with pytest.raises(CalendarError):
        TradingCalendar(start=date(2027, 1, 1))
    with pytest.raises(CalendarError):
        TradingCalendar(trading_holidays={date(2025, 1, 1)})
