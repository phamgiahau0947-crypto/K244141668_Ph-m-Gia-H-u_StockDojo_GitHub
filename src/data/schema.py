"""Định dạng dữ liệu chuẩn hóa dùng chung cho mọi nguồn (SSI, dữ liệu phát lại).

BẢN NHÁP (2026-11-08). Dựng từ tài liệu SSI và dữ liệu REST đã lấy được.
Sẽ chỉnh lại sau khi xem dữ liệu WebSocket thật phiên 09/11/2026.

Nguyên tắc:
- Lớp sau (finance, analytics, app) chỉ dùng các kiểu ở đây, không biết dữ liệu đến từ đâu.
- Giá luôn là số nguyên, đơn vị **đồng** (VND). Bộ chuẩn hóa của từng nguồn tự đổi đơn vị.
- Khối lượng là số nguyên, đơn vị **cổ phiếu**.
- Mọi thời điểm là datetime có múi giờ, quy về Asia/Ho_Chi_Minh (UTC+7).
- Đối tượng không đổi được (frozen). Dữ liệu sai bất biến cơ bản thì báo lỗi ngay khi tạo,
  vì dữ liệu bẩn phải bị chặn ở bộ chuẩn hóa chứ không được lọt vào bộ máy giả lập.

Từ điển dữ liệu: docs/tu_dien_du_lieu.md.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from types import MappingProxyType
from zoneinfo import ZoneInfo

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class SchemaError(ValueError):
    """Dữ liệu vi phạm bất biến của định dạng chuẩn hóa."""


class Exchange(str, Enum):
    HOSE = "HOSE"
    HNX = "HNX"
    UPCOM = "UPCOM"


class Session(str, Enum):
    """Trạng thái phiên đã chuẩn hóa.

    Gồm các phiên PRE, ATO, LO, BREAK, ATC, PLO, PT, C, HALT và UNKNOWN. Bộ chuẩn hóa của từng nguồn phải đổi mã riêng của nguồn sang các giá trị này.
    """

    PRE = "PRE"  # trước giờ giao dịch
    ATO = "ATO"  # định kỳ mở cửa
    CONTINUOUS = "LO"  # khớp lệnh liên tục
    BREAK = "BREAK"  # nghỉ trưa
    ATC = "ATC"  # định kỳ đóng cửa
    PLO = "PLO"  # khớp lệnh sau giờ (HNX)
    PUT_THROUGH = "PT"  # chỉ còn giao dịch thỏa thuận
    CLOSED = "C"  # đóng cửa
    HALT = "HALT"  # tạm ngừng
    UNKNOWN = "UNKNOWN"  # nguồn gửi mã lạ; giữ mã gốc ở raw_flag


class Side(str, Enum):
    """Bên chủ động của một lần khớp."""

    BUY = "B"
    SELL = "S"
    UNKNOWN = "U"  # nguồn không cho biết, hoặc khớp trong phiên định kỳ


def _check_time(name: str, value: datetime) -> None:
    # utcoffset() mới chắc chắn: có tzinfo nhưng utcoffset() trả None vẫn là giờ "trôi nổi".
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise SchemaError(f"{name} phải là datetime có múi giờ")


def _check_non_negative_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SchemaError(f"{name} phải là số nguyên không âm, nhận được {value!r}")


def _check_optional_price(name: str, value: int | None) -> None:
    if value is not None:
        _check_non_negative_int(name, value)


def to_vn(moment: datetime) -> datetime:
    """Quy một datetime có múi giờ về giờ Việt Nam."""
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise SchemaError("Không quy đổi được datetime thiếu múi giờ")
    return moment.astimezone(VN_TZ)


@dataclass(frozen=True)
class PriceLevel:
    """Một mức giá trong sổ lệnh: giá và tổng khối lượng đang chào ở giá đó."""

    price: int
    volume: int

    def __deepcopy__(self, memo):
        # Bản ghi bất biến: chép sâu (ví dụ tài khoản giả lập chép mỗi thao tác) thì dùng chung.
        return self

    def __post_init__(self) -> None:
        _check_non_negative_int("price", self.price)
        _check_non_negative_int("volume", self.volume)
        if self.price == 0 or self.volume == 0:
            raise SchemaError("Mức giá phải có giá và khối lượng lớn hơn 0")


@dataclass(frozen=True)
class Quote:
    """Sổ lệnh công khai (các mức giá mua/bán tốt nhất) của một mã tại một thời điểm.

    bids: tốt nhất trước (giá giảm dần). asks: tốt nhất trước (giá tăng dần).
    Số mức tùy nguồn (SSI gửi 10 mức, kiểm chứng 09/11). Mức trống không được đưa vào.
    """

    symbol: str
    time: datetime
    bids: tuple[PriceLevel, ...] = ()
    asks: tuple[PriceLevel, ...] = ()
    source: str = ""

    def __deepcopy__(self, memo):
        return self  # bất biến

    def __post_init__(self) -> None:
        if not self.symbol:
            raise SchemaError("Quote thiếu mã")
        _check_time("time", self.time)
        bid_prices = [level.price for level in self.bids]
        ask_prices = [level.price for level in self.asks]
        if bid_prices != sorted(bid_prices, reverse=True) or len(set(bid_prices)) != len(bid_prices):
            raise SchemaError(f"{self.symbol}: giá mua phải giảm dần, không trùng")
        if ask_prices != sorted(ask_prices) or len(set(ask_prices)) != len(ask_prices):
            raise SchemaError(f"{self.symbol}: giá bán phải tăng dần, không trùng")
        # Không kiểm tra giá mua < giá bán: trong phiên định kỳ sổ lệnh được phép giao nhau.

    @property
    def best_bid(self) -> PriceLevel | None:
        return self.bids[0] if self.bids else None

    @property
    def best_ask(self) -> PriceLevel | None:
        return self.asks[0] if self.asks else None


@dataclass(frozen=True)
class Trade:
    """Một lần khớp lệnh thật trên thị trường."""

    symbol: str
    time: datetime
    price: int
    volume: int
    total_volume: int | None = None  # khối lượng khớp lũy kế trong ngày, nếu nguồn có
    side: Side = Side.UNKNOWN
    source: str = ""

    def __post_init__(self) -> None:
        if not self.symbol:
            raise SchemaError("Trade thiếu mã")
        _check_time("time", self.time)
        _check_non_negative_int("price", self.price)
        _check_non_negative_int("volume", self.volume)
        if self.price == 0 or self.volume == 0:
            raise SchemaError(f"{self.symbol}: lần khớp phải có giá và khối lượng lớn hơn 0")
        if self.total_volume is not None:
            _check_non_negative_int("total_volume", self.total_volume)


@dataclass(frozen=True)
class DailyInfo:
    """Thông tin giá trong ngày của một mã: tham chiếu, trần, sàn do sàn công bố."""

    symbol: str
    exchange: Exchange
    trading_date: date
    ref_price: int
    ceiling: int
    floor: int
    source: str = ""

    def __deepcopy__(self, memo):
        return self  # bất biến

    def __post_init__(self) -> None:
        if not self.symbol:
            raise SchemaError("DailyInfo thiếu mã")
        if not isinstance(self.exchange, Exchange):
            raise SchemaError(f"{self.symbol}: sàn không hợp lệ {self.exchange!r}")
        # datetime là lớp con của date nên phải so đúng kiểu, tránh lẫn giờ vào ngày giao dịch.
        if type(self.trading_date) is not date:
            raise SchemaError(f"{self.symbol}: trading_date phải là date, không phải datetime")
        for name in ("ref_price", "ceiling", "floor"):
            _check_non_negative_int(name, getattr(self, name))
        if not 0 < self.floor <= self.ref_price <= self.ceiling:
            raise SchemaError(f"{self.symbol}: cần 0 < sàn <= tham chiếu <= trần")


@dataclass(frozen=True)
class ForeignFlow:
    """Giao dịch của nhà đầu tư nước ngoài, lũy kế trong ngày."""

    symbol: str
    time: datetime
    buy_volume: int
    sell_volume: int
    buy_value: int
    sell_value: int
    total_room: int | None = None
    current_room: int | None = None
    source: str = ""

    def __post_init__(self) -> None:
        if not self.symbol:
            raise SchemaError("ForeignFlow thiếu mã")
        _check_time("time", self.time)
        for name in ("buy_volume", "sell_volume", "buy_value", "sell_value"):
            _check_non_negative_int(name, getattr(self, name))
        for name in ("total_room", "current_room"):
            _check_optional_price(name, getattr(self, name))

    @property
    def net_value(self) -> int:
        """Giá trị mua ròng (dương là mua ròng)."""
        return self.buy_value - self.sell_value


@dataclass(frozen=True)
class IndexSnapshot:
    """Giá trị chỉ số và độ rộng thị trường tại một thời điểm.

    value, change là số thực vì chỉ số có phần thập phân (không phải giá cổ phiếu).
    """

    code: str
    time: datetime
    value: float
    change: float | None = None
    change_percent: float | None = None
    advances: int | None = None
    declines: int | None = None
    no_change: int | None = None
    ceilings: int | None = None
    floors: int | None = None
    total_volume: int | None = None
    total_value: int | None = None
    source: str = ""

    def __post_init__(self) -> None:
        if not self.code:
            raise SchemaError("IndexSnapshot thiếu mã chỉ số")
        _check_time("time", self.time)
        if self.value <= 0:
            raise SchemaError(f"{self.code}: giá trị chỉ số phải dương")
        for name in ("advances", "declines", "no_change", "ceilings", "floors",
                     "total_volume", "total_value"):
            _check_optional_price(name, getattr(self, name))


@dataclass(frozen=True)
class SessionStatus:
    """Trạng thái phiên của một sàn. raw_flag giữ mã gốc của nguồn để truy vết."""

    exchange: Exchange
    time: datetime
    session: Session
    raw_flag: str = ""
    source: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.exchange, Exchange):
            raise SchemaError(f"Sàn không hợp lệ {self.exchange!r}")
        _check_time("time", self.time)
        if not isinstance(self.session, Session):
            raise SchemaError(f"Phiên không hợp lệ {self.session!r}")


@dataclass(frozen=True)
class SymbolSnapshot:
    """Ảnh chụp mới nhất của một mã, ghép từ các loại tin trên. Bộ giả lập và giao diện dùng.

    Phần nào nguồn chưa gửi thì để None; nơi dùng phải tự xử lý trường hợp thiếu.
    """

    symbol: str
    exchange: Exchange
    info: DailyInfo | None = None
    quote: Quote | None = None
    last_trade: Trade | None = None
    foreign: ForeignFlow | None = None
    open_price: int | None = None
    high_price: int | None = None
    low_price: int | None = None
    total_volume: int | None = None
    total_value: int | None = None
    updated_at: datetime | None = None
    # Trường riêng của nguồn chưa có chỗ trong định dạng chung. Chỉ đọc (không sửa được sau khi tạo).
    extras: Mapping[str, object] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "extras", MappingProxyType(dict(self.extras)))
        if not self.symbol:
            raise SchemaError("SymbolSnapshot thiếu mã")
        if not isinstance(self.exchange, Exchange):
            raise SchemaError(f"{self.symbol}: sàn không hợp lệ {self.exchange!r}")
        for part in (self.info, self.quote, self.last_trade, self.foreign):
            if part is not None and part.symbol != self.symbol:
                raise SchemaError(f"{self.symbol}: lẫn dữ liệu của mã {part.symbol}")
        for name in ("open_price", "high_price", "low_price", "total_volume", "total_value"):
            _check_optional_price(name, getattr(self, name))
        if self.updated_at is not None:
            _check_time("updated_at", self.updated_at)

    @property
    def last_price(self) -> int | None:
        return self.last_trade.price if self.last_trade else None

    @property
    def change(self) -> int | None:
        """Thay đổi so với giá tham chiếu, đơn vị đồng."""
        if self.last_trade is None or self.info is None:
            return None
        return self.last_trade.price - self.info.ref_price

    @property
    def change_percent(self) -> float | None:
        if self.change is None or self.info is None:
            return None
        return self.change / self.info.ref_price * 100
