"""Kiểm tra lệnh cổ phiếu lô chẵn theo docs/quy_tac_giao_dich.md.

Số liệu kiểm chứng ngày 08/11/2026.
Giới hạn mô phỏng: HNX/UPCoM tạm giới hạn 500.000 CP/lệnh như HOSE;
không khẳng định đây là giới hạn chính thức của hai sàn. Trần/sàn lấy từ API.
Trạng thái phiên do nguồn cấp được ưu tiên hơn lịch dự phòng.
Chưa hỗ trợ ETF, CW, thỏa thuận hay mã hạn chế giao dịch/PCA.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum

from src.data.schema import DailyInfo, Exchange, Session, VN_TZ
from src.finance.calendar import CalendarError, TradingCalendar

UNVERIFIED_RULES = (
    "Chưa đối chiếu đầy đủ quy chế giao dịch HOSE/HNX hiện hành.",
    "Chưa xác minh khối lượng tối đa một lệnh HNX/UPCoM.",
    "Chưa xác minh đủ phiên/loại lệnh và trường hợp biên độ đặc biệt.",
)


class OrderType(str, Enum):
    LO = "LO"
    ATO = "ATO"
    ATC = "ATC"
    MTL = "MTL"
    MOK = "MOK"
    MAK = "MAK"
    PLO = "PLO"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True)
class RuleIssue:
    code: str
    message: str

    def __deepcopy__(self, memo):
        return self  # bất biến (xem orders.Order.__deepcopy__)


@dataclass(frozen=True)
class ValidationResult:
    issues: tuple[RuleIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.issues


def _positive_int(value: object) -> bool:
    return type(value) is int and value > 0


def local_time(moment: datetime) -> datetime:
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise ValueError("Thời điểm phải là datetime có múi giờ.")
    return moment.astimezone(VN_TZ)


def session_at(exchange: Exchange, moment: datetime,
               calendar: TradingCalendar | None = None) -> Session:
    """Khoảng phiên gồm đầu, không gồm cuối: 09:15 đã sang liên tục.

    Đây là lịch thông thường. Trạng thái HALT/UNKNOWN của nguồn phải được
    kiểm tra thêm; không được dùng lịch đồng hồ để phủ nhận việc sàn ngừng.
    """
    exchange = Exchange(exchange)
    local = local_time(moment)
    if not (calendar or TradingCalendar()).is_business_day(local.date()):
        return Session.CLOSED
    t = local.time()
    if t < time(9):
        return Session.PRE
    if t >= time(15):
        return Session.CLOSED
    if time(11, 30) <= t < time(13):
        return Session.BREAK
    if exchange == Exchange.HOSE and t < time(9, 15):
        return Session.ATO
    if exchange != Exchange.UPCOM and time(14, 30) <= t < time(14, 45):
        return Session.ATC
    if t >= time(14, 45):
        if exchange == Exchange.HOSE:
            return Session.PUT_THROUGH
        if exchange == Exchange.HNX:
            return Session.PLO
    return Session.CONTINUOUS


def allowed_order_types(exchange: Exchange, session: Session) -> frozenset[OrderType]:
    """Ma trận từ mục 1–2 (khớp định kỳ: matching.match_auction).

    BREAK (11:30–13:00) nhận LO là QUY ƯỚC CỦA APP, không phải quy
    định sàn: lệnh nằm chờ, tới 13:00 mới vào khớp liên tục. Không nhận lệnh thị trường lúc nghỉ vì
    lệnh thị trường phải khớp ngay khi nhập mà giờ nghỉ không có khớp lệnh.
    """
    exchange, session = Exchange(exchange), Session(session)
    if session == Session.BREAK:
        return frozenset({OrderType.LO})
    if session == Session.CONTINUOUS:
        return {
            Exchange.HOSE: frozenset({OrderType.LO, OrderType.MTL}),
            Exchange.HNX: frozenset({OrderType.LO, OrderType.MTL, OrderType.MOK, OrderType.MAK}),
            Exchange.UPCOM: frozenset({OrderType.LO}),
        }[exchange]
    if session == Session.ATO and exchange == Exchange.HOSE:
        return frozenset({OrderType.LO, OrderType.ATO})
    if session == Session.ATC and exchange in (Exchange.HOSE, Exchange.HNX):
        return frozenset({OrderType.LO, OrderType.ATC})
    if session == Session.PLO and exchange == Exchange.HNX:
        return frozenset({OrderType.PLO})
    return frozenset()


def tick_size(exchange: Exchange, price: int) -> int:
    """Bước giá cổ phiếu theo vùng giá; giá bằng đồng, không dùng float."""
    exchange = Exchange(exchange)
    if not _positive_int(price):
        raise ValueError("Giá phải là số nguyên dương theo đồng.")
    if exchange != Exchange.HOSE or price >= 50_000:
        return 100
    return 10 if price < 10_000 else 50


def valid_tick(exchange: Exchange, price: int) -> bool:
    return _positive_int(price) and price % tick_size(exchange, price) == 0


def adjacent_price(exchange: Exchange, price: int, side: OrderSide) -> int:
    """Một nấc GIÁ HỢP LỆ: bán 50.000 -> 49.950, bán 10.000 -> 9.990.

    Dùng cho MTL. Không lấy bước giá phía trên trừ đi khi vượt ranh giới.
    Trần/sàn do nơi gọi giới hạn theo DailyInfo.
    """
    exchange, side = Exchange(exchange), OrderSide(side)
    if not valid_tick(exchange, price):
        raise ValueError("Giá gốc không đúng bước giá.")
    if side == OrderSide.BUY:
        return price + tick_size(exchange, price)
    candidate = price - tick_size(exchange, price - 1) if price > 1 else 0
    if candidate <= 0:
        raise ValueError("Không có bước giá dương thấp hơn.")
    return candidate


def validate_order(*, symbol: str, exchange: Exchange, side: OrderSide,
                   order_type: OrderType, quantity: int, price: int | None,
                   moment: datetime, daily_info: DailyInfo | None,
                   calendar: TradingCalendar | None = None,
                   market_session: Session | None = None,
                   normal_security: bool = True,
                   closing_price: int | None = None) -> ValidationResult:
    """Trả lỗi có mã và giải thích tiếng Việt; không đổi trạng thái tài khoản.

    Tiền/cổ phiếu khả dụng do account.py kiểm tra trước khi nhận lệnh. DailyInfo phải
    đúng mã, sàn và NGÀY. Thiếu trần/sàn thì từ chối, không tự đoán cách làm tròn.
    market_session là trạng thái nguồn đã xác nhận tại moment, thắng lịch dự phòng.
    Nơi gọi phải kiểm tra tuổi trạng thái; HALT/UNKNOWN không được giao dịch.
    """
    issues: list[RuleIssue] = []

    def add(code: str, message: str) -> None:
        issues.append(RuleIssue(code, message))

    try:
        exchange, side, order_type = Exchange(exchange), OrderSide(side), OrderType(order_type)
    except (ValueError, TypeError):
        add("INVALID_ENUM", "Sàn, chiều mua/bán hoặc loại lệnh không hợp lệ.")
        return ValidationResult(tuple(issues))
    if not isinstance(symbol, str) or not symbol.strip() or symbol != symbol.strip().upper():
        add("INVALID_SYMBOL", "Mã chứng khoán phải viết hoa và không có khoảng trắng thừa.")
    if normal_security is not True:
        add("UNSUPPORTED_SECURITY", "Bản này chỉ hỗ trợ cổ phiếu giao dịch thông thường, chưa hỗ trợ PCA hay chứng khoán khác.")
    try:
        local = local_time(moment)
        session = Session(market_session) if market_session is not None else session_at(exchange, local, calendar)
    except (ValueError, CalendarError) as exc:
        add("INVALID_CALENDAR", str(exc))
        return ValidationResult(tuple(issues))
    if order_type not in allowed_order_types(exchange, session):
        add("WRONG_SESSION", f"Lệnh {order_type.value} không dùng được trên {exchange.value} trong phiên {session.value}.")
    if not _positive_int(quantity):
        add("INVALID_QUANTITY", "Khối lượng phải là số nguyên dương.")
    elif quantity % 100:
        add("ODD_LOT", "Giả lập chỉ nhận lô chẵn: khối lượng là bội số 100 cổ phiếu.")
    elif quantity > 500_000:
        add("QUANTITY_LIMIT", "Giả lập giới hạn 500.000 cổ phiếu mỗi lệnh; HNX/UPCoM dùng giới hạn thận trọng tạm thời.")
    info_ok = isinstance(daily_info, DailyInfo)
    if not info_ok:
        add("MISSING_DAILY_INFO", "Chưa có giá trần/sàn và tham chiếu của ngày giao dịch.")
    elif (daily_info.symbol != symbol or daily_info.exchange != exchange
          or type(daily_info.trading_date) is not date
          or daily_info.trading_date != local.date()):
        info_ok = False
        add("STALE_DAILY_INFO", "Thông tin trần/sàn không đúng mã, sàn hoặc ngày giao dịch.")
    if order_type == OrderType.LO:
        if not _positive_int(price):
            add("INVALID_PRICE", "Lệnh LO cần giá nguyên dương, đơn vị đồng.")
        else:
            if not valid_tick(exchange, price):
                add("WRONG_TICK", f"Giá phải đúng bước {tick_size(exchange, price):,} đồng ở vùng giá này.")
            if info_ok and not daily_info.floor <= price <= daily_info.ceiling:
                add("OUTSIDE_BAND", "Giá đặt phải nằm trong giá sàn và giá trần của ngày.")
    elif price is not None:
        add("UNEXPECTED_PRICE", f"Lệnh {order_type.value} không nhập giá giới hạn.")
    if order_type == OrderType.PLO and (
        not _positive_int(closing_price)
        or not valid_tick(exchange, closing_price)
        or (info_ok and not daily_info.floor <= closing_price <= daily_info.ceiling)
    ):
        add("MISSING_CLOSE", "Chưa có giá đóng cửa hợp lệ để nhận lệnh PLO.")
    return ValidationResult(tuple(issues))
