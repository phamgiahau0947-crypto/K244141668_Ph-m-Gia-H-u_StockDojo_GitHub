"""Lịch cổ phiếu 2026, tính ngày T+n; không suy đoán lịch năm chưa công bố.

Nguồn và ngày kiểm chứng: docs/quy_tac_giao_dich.md (08/11/2026).
Ngày giao dịch và ngày thanh toán là hai lịch riêng: VSDC đã xác nhận nghỉ
thanh toán 24/11, nhưng chưa tìm được thông báo nghỉ giao dịch của Sở.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class CalendarError(ValueError):
    """Ngày không hợp lệ hoặc nằm ngoài lịch đã xác minh."""


class CalendarUnverifiedError(CalendarError):
    """Chưa đủ căn cứ để coi ngày này là ngày mở hay đóng cửa."""


class DayKind(str, Enum):
    TRADING = "trading"
    SETTLEMENT = "settlement"


_COMMON_HOLIDAYS = frozenset(
    date(2026, month, day)
    for month, day in (
        (1, 1), (1, 2), (2, 16), (2, 17), (2, 18), (2, 19), (2, 20),
        (4, 27), (4, 30), (5, 1), (8, 31), (9, 1), (9, 2),
    )
)


def _date_only(value: date) -> None:
    if type(value) is not date:
        raise CalendarError("Cần ngày kiểu date; datetime phải đổi về ngày Việt Nam trước.")


def vietnam_date(moment: datetime) -> date:
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise CalendarError("Thời điểm phải có múi giờ.")
    return moment.astimezone(VN_TZ).date()


@dataclass(frozen=True)
class TradingCalendar:
    """Lịch có khoảng hiệu lực rõ ràng; có thể cấp lịch đã xác minh khác khi phát lại.

    Không tự mở phiên vào thứ Bảy làm bù. unknown_trading_dates làm phát sinh
    lỗi rõ ràng thay vì đoán là ngày giao dịch. Tập ngày được sao thành frozenset.
    """

    start: date = date(2026, 1, 1)
    end: date = date(2026, 12, 31)
    trading_holidays: frozenset[date] = _COMMON_HOLIDAYS
    settlement_holidays: frozenset[date] = _COMMON_HOLIDAYS | {date(2026, 11, 24)}
    unknown_trading_dates: frozenset[date] = field(default_factory=frozenset)

    def __deepcopy__(self, memo):
        return self  # bất biến (tập ngày là frozenset); xem orders.Order.__deepcopy__

    def __post_init__(self) -> None:
        _date_only(self.start)
        _date_only(self.end)
        if self.start > self.end:
            raise CalendarError("Khoảng hiệu lực lịch bị đảo ngược.")
        for name in ("trading_holidays", "settlement_holidays", "unknown_trading_dates"):
            values = frozenset(getattr(self, name))
            for day in values:
                _date_only(day)
                if not self.start <= day <= self.end:
                    raise CalendarError("Ngày nghỉ nằm ngoài khoảng hiệu lực lịch.")
            object.__setattr__(self, name, values)
        if self.trading_holidays & self.unknown_trading_dates:
            raise CalendarError("Ngày chưa xác minh không được đồng thời coi là ngày nghỉ.")

    def is_business_day(self, day: date, kind: DayKind = DayKind.TRADING) -> bool:
        _date_only(day)
        kind = DayKind(kind)
        if not self.start <= day <= self.end:
            raise CalendarUnverifiedError(f"Chưa có lịch xác minh cho ngày {day.isoformat()}.")
        if day.weekday() >= 5:
            return False
        if kind == DayKind.TRADING and day in self.unknown_trading_dates:
            raise CalendarUnverifiedError(f"Chưa xác minh lịch giao dịch ngày {day.isoformat()}.")
        holidays = self.trading_holidays if kind == DayKind.TRADING else self.settlement_holidays
        return day not in holidays

    def add_business_days(self, day: date, count: int,
                          kind: DayKind = DayKind.TRADING) -> date:
        """Dịch n ngày làm việc, không tính ngày đầu; hỗ trợ n âm và 0.

        Ngày đầu phải là ngày làm việc của lịch được chọn. Không âm thầm cuộn
        ngày nghỉ thành ngày T mới. Vượt khoảng hiệu lực sẽ báo lỗi.
        """
        if type(count) is not int:
            raise CalendarError("Số ngày phải là số nguyên, không nhận bool.")
        if not self.is_business_day(day, kind):
            raise CalendarError("Ngày bắt đầu phải là ngày làm việc.")
        step = timedelta(days=1 if count >= 0 else -1)
        remaining = abs(count)
        while remaining:
            day += step
            if self.is_business_day(day, kind):
                remaining -= 1
        return day

    def settlement_date(self, trade_date: date, lag: int = 2) -> date:
        """T+n: ngày T phải có giao dịch; n đếm theo lịch thanh toán của VSDC.

        Chỉ tính NGÀY. Không tự giả định giờ cổ phiếu/tiền khả dụng ở VPBankS;
        việc ghi nhận tài sản và giờ khả dụng thuộc account.py.
        """
        if type(lag) is not int or lag < 0:
            raise CalendarError("Chu kỳ thanh toán phải là số nguyên không âm.")
        if not self.is_business_day(trade_date):
            raise CalendarError("Ngày T phải là ngày giao dịch.")
        if lag == 0:
            if not self.is_business_day(trade_date, DayKind.SETTLEMENT):
                raise CalendarError("Ngày T không có thanh toán.")
            return trade_date
        day, remaining = trade_date, lag
        while remaining:
            day += timedelta(days=1)
            if self.is_business_day(day, DayKind.SETTLEMENT):
                remaining -= 1
        return day
