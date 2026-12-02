"""Chuẩn hóa khung tin WebSocket SSI (dữ liệu thô của bộ ghi) sang định dạng chuẩn hóa (src/data/schema.py).

Luồng: khung tin gốc {"topic": "...", "data": {...}} → feed() → các đối tượng chuẩn hóa
(Quote, Trade, DailyInfo, ForeignFlow, IndexSnapshot, SessionStatus) + ảnh chụp mới nhất
của từng mã (SymbolSnapshot). Mọi tin bị bỏ đều được ĐẾM theo lý do trong QualityReport để
đưa vào báo cáo chất lượng dữ liệu (đề yêu cầu xử lý thiếu, trùng, sai kiểu, đến muộn, bất thường).

Khóa tin lấy theo ssi-sdk 3.3.2 (ssi_sdk/models/streaming.py và services/streaming.py):
    quote.<mã>         t, s, bids [[giá, KL]...], asks [[giá, KL]...]
    trade.<mã>         t, s, p, q, si, v (KL lũy kế), o, h, l, a
    trade.index.<mã>   s, t, v, c, cr, adv, dec, nc, ce, fl, tq, tv, ...
    room.<mã>          t, s, tr, cr, bq, bv, sq, sv
    market.<mã>        s, b, t, ce, fl, ref (giá tham chiếu/trần/sàn trong ngày)
    market.flag        b, t, f (cờ phiên)

Dữ liệu thật 09/11/2026 (khác tài liệu):
- Chỉ số đến dưới topic `indexsummary.<mã>` (s, b, ss, t, v, c, cr, adv, dec, nc, ce, fl, tmv,
  tmq, tvp, tqp, tq, tv), xử lý như trade.index.
- Không có tin `market.<mã>` trong lúc ghi → sàn và trần/sàn/tham chiếu nạp từ REST
  `masterdata` qua load_masterdata() (xem src/ssi_api/refdata.py).
- Giá là chuỗi số theo đồng ("66500"), KL theo cổ phiếu, sổ lệnh 10 mức, ô trống là "0".

=====================================================================================
GIẢ ĐỊNH CHƯA KIỂM CHỨNG — chỉnh ở khối ngay dưới sau khi xem dữ liệu thật phiên 09/11/2026.
Không rải giả định ra chỗ khác trong file.
=====================================================================================
"""
from __future__ import annotations

import math
import re
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Union

from src.data.schema import (VN_TZ, DailyInfo, Exchange, ForeignFlow, IndexSnapshot, PriceLevel,
                             Quote, SchemaError, Session, SessionStatus, Side, SymbolSnapshot,
                             Trade)

# ---------------------- KHỐI GIẢ ĐỊNH (chờ dữ liệu thật 09/11) ----------------------
# Giá trên luồng WebSocket nhân với số này ra ĐỒNG. REST đã thấy giá theo đồng (20400), tài
# liệu SSI mâu thuẫn về luồng trực tiếp. Nếu thật là nghìn đồng thì đổi thành 1000.
PRICE_MULTIPLIER = 1
# Giá tham chiếu dưới ngưỡng này (đồng) gần như chắc là sai đơn vị → đếm "nghi_sai_don_vi_gia".
SUSPECT_PRICE_BELOW = 500
# Khối lượng trên luồng nhân với số này ra CỔ PHIẾU (bảng giá cũ của HOSE từng dùng đơn vị 10).
VOLUME_MULTIPLIER = 1
# Mã sàn SSI → sàn chuẩn hóa. Mã lạ (ví dụ DER của phái sinh) bị bỏ, có đếm.
BOARDS = {"HOSE": Exchange.HOSE, "HSX": Exchange.HOSE, "HNX": Exchange.HNX,
          "UPCOM": Exchange.UPCOM, "UPC": Exchange.UPCOM}
# Cờ phiên SSI (khóa f của market.flag) → Session. Mã chưa có trong bảng thành UNKNOWN và
# giữ nguyên ở raw_flag; đếm "co_phien_la" để bổ sung bảng.
SESSION_FLAGS = {
    "PRE": Session.PRE, "ATO": Session.ATO, "LO": Session.CONTINUOUS, "CONT": Session.CONTINUOUS,
    "BREAK": Session.BREAK, "LB": Session.BREAK, "INTERMISSION": Session.BREAK,
    "ATC": Session.ATC, "PLO": Session.PLO, "PT": Session.PUT_THROUGH, "C": Session.CLOSED,
    "CLOSE": Session.CLOSED, "CLOSED": Session.CLOSED, "HALT": Session.HALT,
}
# Dạng giờ của khóa t. Chỉ có giờ thì ghép với ngày giao dịch. Không đọc được thì dùng giờ máy
# nhận (recv) và đếm "gio_tu_may_nhan".
# Dữ liệu thật 09/11/2026: quote/index/flag dạng "2026/11/09 09:00:00", trade có mili giây
# "2026/11/09 09:00:00.474".
_TIME_FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M:%S.%f", "%H:%M:%S", "%H:%M:%S.%f",
                 "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S",
                 "%d/%m/%Y %H:%M:%S")
# Tin có giờ trong tin lệch giờ máy nhận quá ngần này thì coi là bất thường (đồng hồ nguồn sai
# hoặc đọc sai dạng giờ): vẫn dùng nhưng đếm "lech_gio".
MAX_CLOCK_SKEW = timedelta(minutes=10)
# ------------------------------------------------------------------------------------

RECENT_TRADES = 50  # số lần khớp gần nhất giữ cho mỗi mã (màn hình chi tiết)

Event = Union[Quote, Trade, DailyInfo, ForeignFlow, IndexSnapshot, SessionStatus]


class _Skip(Exception):
    """Bỏ một tin; reason là khóa đếm trong QualityReport."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class QualityReport:
    """Đếm tin nhận, tin dùng được và tin bị bỏ theo lý do. Dùng cho báo cáo kiểm chứng."""

    received: Counter = field(default_factory=Counter)  # theo loại tin
    accepted: Counter = field(default_factory=Counter)
    dropped: Counter = field(default_factory=Counter)  # theo lý do
    notes: Counter = field(default_factory=Counter)  # vẫn dùng nhưng có điểm đáng ngờ

    def as_dict(self) -> dict[str, dict[str, int]]:
        return {name: dict(getattr(self, name))
                for name in ("received", "accepted", "dropped", "notes")}


# ---------- Đọc giá trị ----------

def _number(value: Any, reason: str = "sai_kieu") -> float:
    """Số từ int/float/chuỗi số ("20400", "1234.0"). Không nhận bool, NaN, chữ."""
    if isinstance(value, bool):
        raise _Skip(reason)
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            number = float(value.strip().replace(",", ""))
        except ValueError:
            raise _Skip(reason) from None
    else:
        raise _Skip(reason)
    if not math.isfinite(number):
        raise _Skip(reason)
    return number


def _optional_number(value: Any) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _number(value)


def _whole(number: float, reason: str = "khong_nguyen") -> int:
    rounded = round(number)
    if abs(number - rounded) > 1e-6:
        raise _Skip(reason)
    return int(rounded)


def price(value: Any) -> int:
    """Giá của nguồn → số nguyên đồng. Chữ như "ATO" là giá không phải số."""
    if isinstance(value, str) and re.fullmatch(r"\s*[A-Za-z]+\s*", value):
        raise _Skip("gia_khong_phai_so")
    return _whole(_number(value) * PRICE_MULTIPLIER, "gia_le")


def optional_price(value: Any) -> int | None:
    number = _optional_number(value)
    if number is None or number == 0:
        return None  # 0 trên bảng giá nghĩa là "chưa có", không phải giá bằng 0
    return _whole(number * PRICE_MULTIPLIER, "gia_le")


def volume(value: Any) -> int:
    return _whole(_number(value) * VOLUME_MULTIPLIER, "khoi_luong_le")


def optional_volume(value: Any) -> int | None:
    number = _optional_number(value)
    return None if number is None else _whole(number * VOLUME_MULTIPLIER, "khoi_luong_le")


def _fast_ssi_time(text: str) -> datetime | None:
    """Đường tắt cho dạng giờ SSI thật "YYYY/MM/DD HH:MM:SS" và "... .fff" (đo 18/11/2026: strptime
    chiếm ~20% thời gian chuẩn hóa). Không đúng dạng thì trả None để đi đường cũ, nên kết quả giống
    hệt `strptime` với `_TIME_FORMATS`."""
    if len(text) < 19 or text[4] != "/" or text[7] != "/" or text[10] != " " or text[13] != ":" \
            or text[16] != ":":
        return None
    frac = text[20:]
    if len(text) > 19 and (text[19] != "." or not (1 <= len(frac) <= 6) or not frac.isdigit()):
        return None
    head = text[:4] + text[5:7] + text[8:10] + text[11:13] + text[14:16] + text[17:19]
    if not head.isdigit():
        return None
    try:
        return datetime(int(text[:4]), int(text[5:7]), int(text[8:10]), int(text[11:13]),
                        int(text[14:16]), int(text[17:19]), int(frac.ljust(6, "0")) if frac else 0,
                        tzinfo=VN_TZ)
    except ValueError:
        return None


def parse_time(value: Any, trading_date: date, received: datetime) -> tuple[datetime, bool]:
    """Giờ của tin theo UTC+7. Trả (giờ, có_đọc_được_từ_tin_không)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 1e9:
        seconds = value / 1000 if value > 1e11 else value  # epoch mili giây hoặc giây
        return datetime.fromtimestamp(seconds, VN_TZ), True
    if isinstance(value, str) and value.strip():
        text = value.strip()
        fast = _fast_ssi_time(text)
        if fast is not None:
            return fast, True
        try:
            parsed = datetime.fromisoformat(text)
            if parsed.utcoffset() is not None:
                return parsed.astimezone(VN_TZ), True
        except ValueError:
            pass
        for fmt in _TIME_FORMATS:
            try:
                parsed = datetime.strptime(text, fmt)
            except ValueError:
                continue
            if fmt.startswith("%H"):
                parsed = datetime.combine(trading_date, parsed.time())
            return parsed.replace(tzinfo=VN_TZ), True
    return received.astimezone(VN_TZ), False


def _symbol(data: dict, topic_symbol: str) -> str:
    symbol = data.get("s") or topic_symbol
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9]{1,12}", symbol.strip()):
        raise _Skip("thieu_ma")
    return symbol.strip().upper()


def _levels(items: Any) -> tuple[PriceLevel, ...]:
    """[[giá, KL], ...] → các mức hợp lệ. Ô trống (giá hoặc KL bằng 0) bị bỏ, không phải lỗi."""
    if items is None:
        return ()
    if not isinstance(items, (list, tuple)):
        raise _Skip("sai_kieu")
    result = []
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            raise _Skip("sai_kieu")
        if item[0] == "0" and item[1] == "0":
            continue  # ô trống ["0","0"] (đa số trong 10 mức của SSI): bỏ như cũ, không phải đổi số
        level_price, level_volume = optional_price(item[0]), optional_volume(item[1])
        if level_price is None or not level_volume:
            continue
        result.append(PriceLevel(level_price, level_volume))
    return tuple(result)


# ---------- Bộ chuẩn hóa ----------

class SsiNormalizer:
    """Chuẩn hóa tin của MỘT ngày giao dịch, giữ ảnh chụp mới nhất của từng mã.

    Quy tắc xử lý (để báo cáo):
    - Thiếu mã / sai kiểu / số không nguyên: bỏ, đếm theo lý do.
    - Trùng: tin giống hệt tin trước của cùng mã và loại → bỏ ("trung"). Lần khớp trùng
      (cùng giờ, giá, KL, KL lũy kế) → bỏ.
    - Đến muộn: giờ trong tin sớm hơn tin đã dùng của cùng mã và loại → bảng giá giữ bản mới
      ("den_muon"); lần khớp đến muộn vẫn trả ra (là giao dịch thật) nhưng không thay giá khớp
      gần nhất. KL lũy kế giảm → coi là đến muộn.
    - Khác ngày giao dịch: bỏ ("khac_ngay").
    - Bất thường: giá khớp ngoài trần/sàn của ngày → bỏ ("ngoai_bien_do"); mức chào ngoài
      trần/sàn → bỏ riêng mức đó, đếm. Sổ giá không đúng thứ tự → bỏ ("so_lenh_sai_thu_tu").
    - Tin lạ (topic không dùng tới như put, oddlot, indexsummary): bỏ qua, đếm, vẫn còn ở dữ liệu thô.
    """

    def __init__(self, trading_date: date) -> None:
        if type(trading_date) is not date:
            raise TypeError("trading_date phải là date")
        self.trading_date = trading_date
        self.report = QualityReport()
        self._exchange: dict[str, Exchange] = {}
        self._snap: dict[str, SymbolSnapshot] = {}
        self._last_payload: dict[tuple[str, str], Any] = {}
        self._last_time: dict[tuple[str, str], datetime] = {}
        self._trade_keys: set[tuple] = set()
        self._last_total: dict[str, int] = {}
        self._value: dict[str, int] = {}
        # Cho màn hình chi tiết mã: các lần khớp gần nhất và nến 1 phút (giá đóng cửa từng phút).
        self._recent: dict[str, deque[Trade]] = {}
        self._minutes: dict[str, dict[datetime, list[int]]] = {}
        self._indices: dict[str, IndexSnapshot] = {}
        self._sessions: dict[Exchange, SessionStatus] = {}

    # ----- kết quả -----
    def snapshots(self) -> list[SymbolSnapshot]:
        return sorted(self._snap.values(), key=lambda s: s.symbol)

    def snapshot(self, symbol: str) -> SymbolSnapshot | None:
        return self._snap.get(symbol.upper())

    def recent_trades(self, symbol: str) -> list[Trade]:
        """Các lần khớp gần nhất của mã, mới nhất trước (tối đa RECENT_TRADES)."""
        return list(reversed(self._recent.get(symbol.upper(), ())))

    def price_history(self, symbol: str) -> list[tuple[datetime, int]]:
        """Giá đóng cửa từng phút trong ngày (chỉ những phút có khớp), theo thứ tự giờ."""
        bars = self._minutes.get(symbol.upper(), {})
        return [(minute, bars[minute][3]) for minute in sorted(bars)]

    def indices(self) -> list[IndexSnapshot]:
        return sorted(self._indices.values(), key=lambda i: i.code)

    def session(self, exchange: Exchange) -> SessionStatus | None:
        return self._sessions.get(exchange)

    def set_exchange(self, symbol: str, exchange: Exchange) -> None:
        """Nạp sẵn sàn của mã (ví dụ từ danh mục REST) khi tin market.<mã> chưa tới."""
        self._exchange[symbol.upper()] = Exchange(exchange)

    def load_masterdata(self, rows: Any) -> int:
        """Nạp danh mục REST `masterdata` (board, symbol, tradingDate, refPrice, ceiling, floor).

        Mọi dòng có sàn hợp lệ đều cho biết sàn của mã. Trần/sàn/tham chiếu chỉ lấy từ dòng
        đúng ngày giao dịch (bản của ngày trước có giá cũ). Tin `market.<mã>` đến sau vẫn được
        dùng nếu có. Trả số mã có giá tham chiếu đúng ngày.
        """
        wanted = self.trading_date.strftime("%Y/%m/%d")
        loaded = 0
        for row in rows if isinstance(rows, (list, tuple)) else ():
            self.report.received["masterdata"] += 1
            try:
                if not isinstance(row, dict):
                    raise _Skip("sai_kieu")
                symbol = _symbol({"s": row.get("symbol")}, "")
                exchange = BOARDS.get(str(row.get("board") or "").upper())
                if exchange is None:
                    raise _Skip("san_khong_ho_tro")
                self._exchange[symbol] = exchange
                if row.get("tradingDate") != wanted:
                    raise _Skip("masterdata_khac_ngay")
                ref, ceiling, floor = (optional_price(row.get(k))
                                       for k in ("refPrice", "ceiling", "floor"))
                if None in (ref, ceiling, floor):
                    raise _Skip("thieu_tran_san")
                info = DailyInfo(symbol, exchange, self.trading_date, ref, ceiling, floor,
                                 source="ssi")
            except _Skip as skip:
                self.report.dropped[skip.reason] += 1
                continue
            except SchemaError:
                self.report.dropped["sai_dinh_dang_chuan"] += 1
                continue
            snap = self._snap.get(symbol)
            if snap is not None and snap.info is not None:
                continue  # đã có từ market.<mã>: giữ bản luồng trực tiếp
            self._update(symbol, info=info)  # updated_at để nguyên: chưa có tin thị trường
            self.report.accepted["masterdata"] += 1
            loaded += 1
        return loaded

    # ----- nhận tin -----
    def feed(self, frame: Any, received: datetime) -> list[Event]:
        """Chuẩn hóa một khung tin. Không bao giờ ném lỗi vì dữ liệu xấu: chỉ đếm và bỏ."""
        topic = frame.get("topic") if isinstance(frame, dict) else None
        if not isinstance(topic, str) or not topic:
            kind = "ack" if isinstance(frame, dict) and "method" in frame else "khac"
            self.report.received[kind] += 1
            if kind != "ack":
                self.report.dropped["khong_topic"] += 1
            return []
        kind, _, rest = topic.partition(".")
        kind = kind.lower()
        if kind == "trade" and rest.lower().startswith("index."):
            kind, rest = "index", rest[len("index."):]
        elif kind == "indexsummary":
            kind = "index"
        topic_symbol = rest.split("@")[0].upper()
        self.report.received[kind] += 1
        data = frame.get("data")
        if not isinstance(data, dict):
            self.report.dropped["thieu_data"] += 1
            return []
        handler = {
            "quote": self._quote, "trade": self._trade, "index": self._index,
            "room": self._room, "market": self._market,
        }.get(kind)
        if handler is None or topic.lower().endswith(("@1m", "@5m")):
            self.report.dropped["loai_khong_dung"] += 1
            return []
        try:
            events = handler(data, topic_symbol, received)
        except _Skip as skip:
            self.report.dropped[skip.reason] += 1
            return []
        except SchemaError:
            self.report.dropped["sai_dinh_dang_chuan"] += 1
            return []
        self.report.accepted[kind] += 1 if events else 0
        return events

    # ----- tiện ích chung -----
    def _when(self, data: dict, received: datetime) -> datetime:
        moment, from_frame = parse_time(data.get("t"), self.trading_date, received)
        if not from_frame:
            self.report.notes["gio_tu_may_nhan"] += 1
        elif abs(moment - received.astimezone(VN_TZ)) > MAX_CLOCK_SKEW:
            self.report.notes["lech_gio"] += 1
        if moment.date() != self.trading_date:
            raise _Skip("khac_ngay")
        return moment

    def _fresh(self, kind: str, symbol: str, payload: Any, moment: datetime) -> bool:
        """Ném _Skip("trung") nếu giống hệt tin trước; trả False nếu đến muộn (nơi gọi quyết định)."""
        key = (kind, symbol)
        if self._last_payload.get(key) == payload:
            raise _Skip("trung")
        last = self._last_time.get(key)
        if last is not None and moment < last:
            return False
        self._last_payload[key] = payload
        self._last_time[key] = moment
        return True

    def _update(self, symbol: str, **changes: Any) -> None:
        exchange = self._exchange.get(symbol)
        if exchange is None:
            self.report.notes["chua_biet_san"] += 1
            return
        old = self._snap.get(symbol) or SymbolSnapshot(symbol, exchange)
        self._snap[symbol] = replace(old, **changes)

    # ----- từng loại tin -----
    def _market(self, data: dict, topic_symbol: str, received: datetime) -> list[Event]:
        if topic_symbol == "FLAG":
            return self._flag(data, received)
        symbol = _symbol(data, topic_symbol)
        board = str(data.get("b") or "").upper()
        exchange = BOARDS.get(board) or self._exchange.get(symbol)
        if exchange is None:
            raise _Skip("san_khong_ho_tro")
        moment = self._when(data, received)
        ref, ceiling, floor = (optional_price(data.get(k)) for k in ("ref", "ce", "fl"))
        if None in (ref, ceiling, floor):
            raise _Skip("thieu_tran_san")
        if ref < SUSPECT_PRICE_BELOW:
            self.report.notes["nghi_sai_don_vi_gia"] += 1
        if not self._fresh("market", symbol, (ref, ceiling, floor), moment):
            raise _Skip("den_muon")
        info = DailyInfo(symbol, exchange, self.trading_date, ref, ceiling, floor, source="ssi")
        self._exchange[symbol] = exchange
        self._update(symbol, info=info, updated_at=moment)
        return [info]

    def _flag(self, data: dict, received: datetime) -> list[Event]:
        exchange = BOARDS.get(str(data.get("b") or "").upper())
        if exchange is None:
            raise _Skip("san_khong_ho_tro")
        moment = self._when(data, received)
        raw = str(data.get("f") or "").strip()
        session = SESSION_FLAGS.get(raw.upper(), Session.UNKNOWN)
        if session is Session.UNKNOWN:
            self.report.notes["co_phien_la"] += 1
        if not self._fresh("flag", exchange.value, raw, moment):
            raise _Skip("den_muon")
        status = SessionStatus(exchange, moment, session, raw_flag=raw, source="ssi")
        self._sessions[exchange] = status
        return [status]

    def _quote(self, data: dict, topic_symbol: str, received: datetime) -> list[Event]:
        symbol = _symbol(data, topic_symbol)
        moment = self._when(data, received)
        bids, asks = _levels(data.get("bids")), _levels(data.get("asks"))
        info = self._snap[symbol].info if symbol in self._snap else None
        if info is not None:
            inside = [lv for lv in bids + asks if info.floor <= lv.price <= info.ceiling]
            if len(inside) != len(bids) + len(asks):
                self.report.notes["muc_chao_ngoai_bien_do"] += 1
                bids = tuple(lv for lv in bids if info.floor <= lv.price <= info.ceiling)
                asks = tuple(lv for lv in asks if info.floor <= lv.price <= info.ceiling)
        try:
            quote = Quote(symbol, moment, bids=bids, asks=asks, source="ssi")
        except SchemaError:
            raise _Skip("so_lenh_sai_thu_tu") from None
        if not self._fresh("quote", symbol, (bids, asks), moment):
            raise _Skip("den_muon")  # sổ lệnh cũ không còn giá trị
        self._update(symbol, quote=quote, updated_at=moment)
        return [quote]

    def _trade(self, data: dict, topic_symbol: str, received: datetime) -> list[Event]:
        symbol = _symbol(data, topic_symbol)
        moment = self._when(data, received)
        trade_price = price(data.get("p"))
        trade_volume = volume(data.get("q"))
        total = optional_volume(data.get("v"))
        key = (symbol, moment, trade_price, trade_volume, total)
        if key in self._trade_keys:
            raise _Skip("trung")
        side = {"B": Side.BUY, "S": Side.SELL}.get(str(data.get("si") or "").upper(), Side.UNKNOWN)
        snap = self._snap.get(symbol)
        info = snap.info if snap else None
        if info is not None and not info.floor <= trade_price <= info.ceiling:
            raise _Skip("ngoai_bien_do")
        trade = Trade(symbol, moment, trade_price, trade_volume, total_volume=total, side=side,
                      source="ssi")
        self._trade_keys.add(key)
        late = total is not None and total < self._last_total.get(symbol, 0)
        late = late or not self._fresh("trade", symbol, key, moment)
        if late:
            self.report.notes["khop_den_muon"] += 1
            return [trade]
        if total is not None:
            self._last_total[symbol] = total
        self._value[symbol] = self._value.get(symbol, 0) + trade_price * trade_volume
        self._recent.setdefault(symbol, deque(maxlen=RECENT_TRADES)).append(trade)
        minute = moment.replace(second=0, microsecond=0)
        bar = self._minutes.setdefault(symbol, {}).get(minute)
        if bar is None:  # [mở, cao, thấp, đóng, KL]
            self._minutes[symbol][minute] = [trade_price, trade_price, trade_price, trade_price,
                                             trade_volume]
        else:
            bar[1], bar[2] = max(bar[1], trade_price), min(bar[2], trade_price)
            bar[3] = trade_price
            bar[4] += trade_volume
        changes: dict[str, Any] = {"last_trade": trade, "updated_at": moment,
                                   "total_value": self._value[symbol]}
        if total is not None:
            changes["total_volume"] = total
        for name, field_name in (("o", "open_price"), ("h", "high_price"), ("l", "low_price")):
            value = optional_price(data.get(name))
            if value is not None:
                changes[field_name] = value
        self._update(symbol, **changes)
        return [trade]

    def _room(self, data: dict, topic_symbol: str, received: datetime) -> list[Event]:
        symbol = _symbol(data, topic_symbol)
        moment = self._when(data, received)
        values = {name: optional_volume(data.get(key)) or 0
                  for name, key in (("buy_volume", "bq"), ("sell_volume", "sq"))}
        for name, key in (("buy_value", "bv"), ("sell_value", "sv")):
            raw_value = _optional_number(data.get(key))
            values[name] = 0 if raw_value is None else _whole(raw_value * PRICE_MULTIPLIER, "sai_kieu")
        flow = ForeignFlow(symbol, moment, total_room=optional_volume(data.get("tr")),
                           current_room=optional_volume(data.get("cr")), source="ssi", **values)
        if not self._fresh("room", symbol, tuple(sorted(values.items())), moment):
            raise _Skip("den_muon")
        self._update(symbol, foreign=flow)
        return [flow]

    def _index(self, data: dict, topic_symbol: str, received: datetime) -> list[Event]:
        code = str(data.get("s") or topic_symbol).strip().upper()
        if not code:
            raise _Skip("thieu_ma")
        moment = self._when(data, received)
        value = _optional_number(data.get("v"))
        if value is None or value <= 0:
            raise _Skip("thieu_gia_tri_chi_so")

        def count(key: str) -> int | None:
            number = _optional_number(data.get(key))
            return None if number is None else _whole(number)

        snapshot = IndexSnapshot(
            code=code, time=moment, value=value, change=_optional_number(data.get("c")),
            change_percent=_optional_number(data.get("cr")), advances=count("adv"),
            declines=count("dec"), no_change=count("nc"), ceilings=count("ce"),
            floors=count("fl"), total_volume=count("tq"),
            total_value=None if data.get("tv") is None else _whole(_number(data.get("tv"))),
            source="ssi",
        )
        payload = {k: v for k, v in data.items() if k != "t"}
        if not self._fresh("index", code, payload, moment):
            raise _Skip("den_muon")
        self._indices[code] = snapshot
        return [snapshot]

