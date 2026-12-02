"""Dịch vụ XEM TRỰC TIẾP: kết nối SSI → chuẩn hóa trong bộ nhớ → đẩy phần thay đổi cho bảng điện.

Khác bộ ghi (recorder.py): KHÔNG lưu dữ liệu thị trường xuống ổ đĩa (bộ ghi
là để lưu trữ, xem trực tiếp là việc khác). Danh mục mã và giá tham chiếu/trần/sàn lấy qua REST
`masterdata`, cũng chỉ giữ trong bộ nhớ.

Luồng:
    SSI WebSocket ──khung tin gốc──▶ SsiNormalizer ──mã thay đổi──▶ gói "delta" mỗi 0,25 giây
    ──WebSocket nội bộ 127.0.0.1:<cổng>──▶ bảng điện HTML/JS trong trang Streamlit.

Giao diện không gọi SSI: chỉ nối vào cổng nội bộ này (đúng chiều phụ thuộc của dự án).
Tự thoát khi: hết giờ (DEADLINE_CLOCK), hoặc không có ai xem trong IDLE_SECONDS, hoặc nhận lệnh
"stop" từ máy này. Như vậy không giữ phiên kết nối SSI khi không cần.

Gói gửi đi (JSON):
    {"type": "full",  "cols": [...], "rows": [[...], ...], "indices": [...], "sessions": {...},
     "trades": [...], "status": {...}}
    {"type": "delta", "rows": [...chỉ mã đổi...], "indices": [...], "sessions": {...},
     "trades": [...lần khớp mới...], "status": {...}}
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections import deque
from pathlib import Path
from datetime import date, datetime, time, timedelta
from typing import Any

from src.data.raw_store import now_vn
from src.data.schema import (DailyInfo, Exchange, ForeignFlow, IndexSnapshot, Quote,
                             SessionStatus, SymbolSnapshot, Trade)
from src.ssi_api.normalize import SsiNormalizer

logger = logging.getLogger("live_hub")

DEFAULT_PORT = 8765
PUSH_SECONDS = 0.25
STATUS_SECONDS = 2.0
IDLE_SECONDS = 10 * 60  # không ai xem quá lâu thì tự thoát, nhả phiên SSI
RETRY_SECONDS = 15
AUTH_RETRY_MAX_SECONDS = 10 * 60  # bị từ chối xác thực liên tiếp: giãn dần tới 10 phút
DEADLINE_CLOCK = time(15, 5)
TAPE_SIZE = 150  # số lần khớp gần nhất gửi kèm gói "full"
REFDATA_RETRY_SECONDS = 60

# ----- Cài đặt bỏ bớt dữ liệu (mặc định không hiện chứng quyền) -----
# Sàn và khối ngoại: không đăng ký với SSI (không kéo về). Loại chứng khoán: SSI gửi chung kênh
# với cổ phiếu cùng sàn nên không tách được từ phía SSI; dịch vụ bỏ ngay khi nhận.
EXCHANGES = ("HOSE", "HNX", "UPCOM")
SECURITY_KINDS = {"co_phieu": "Cổ phiếu", "chung_quyen": "Chứng quyền", "etf": "ETF / quỹ",
                  "khac": "Khác (trái phiếu…)"}
DEFAULT_CONFIG = {"exchanges": list(EXCHANGES), "kinds": ["co_phieu", "etf", "khac"],
                  "foreign": True}
_CW = re.compile(r"C[A-Z0-9]{3}\d{4}")


def security_kind(symbol: str) -> str:
    """Phân loại theo mã (danh mục REST không có loại chứng khoán):
    chứng quyền dạng C + 3 ký tự mã cơ sở + 4 số (CVIC2614); ETF/quỹ bắt đầu FU hoặc E1VF
    (FUEVFVND, E1VFVN30); cổ phiếu đúng 3 ký tự; còn lại (trái phiếu, mã dài) là "khac"."""
    if _CW.fullmatch(symbol):
        return "chung_quyen"
    if symbol.startswith(("FU", "E1VF")):
        return "etf"
    if len(symbol) == 3:
        return "co_phieu"
    return "khac"


def clean_config(raw: Any) -> dict:
    """Cài đặt hợp lệ từ dữ liệu bất kỳ (file hỏng, trình duyệt gửi sai) — sai thì dùng mặc định."""
    raw = raw if isinstance(raw, dict) else {}
    exchanges = [e for e in EXCHANGES if e in (raw.get("exchanges") or [])]
    kinds = [k for k in SECURITY_KINDS if k in (raw.get("kinds") or [])]
    return {"exchanges": exchanges if "exchanges" in raw else list(DEFAULT_CONFIG["exchanges"]),
            "kinds": kinds if "kinds" in raw else list(DEFAULT_CONFIG["kinds"]),
            "foreign": bool(raw.get("foreign", DEFAULT_CONFIG["foreign"]))}


def load_config(path: Path | None) -> dict:
    try:
        return clean_config(json.loads(Path(path).read_text(encoding="utf-8"))) if path else clean_config(None)
    except (OSError, ValueError):
        return clean_config(None)


def save_config(path: Path | None, config: dict) -> None:
    if path is None:
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        temp = Path(path).with_suffix(".tmp")
        temp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        logger.warning("Không lưu được cài đặt bảng điện")


# Cột của một dòng bảng điện. Giá theo đồng, KL theo cổ phiếu; trống là null.
COLS = ["s", "ex", "ref", "ce", "fl",
        "b3", "bv3", "b2", "bv2", "b1", "bv1",
        "p", "q",
        "a1", "av1", "a2", "av2", "a3", "av3",
        "o", "h", "l", "vol", "val", "fb", "fs"]


def board_row(snap: SymbolSnapshot, avg_price: float | None = None) -> list:
    """avg_price: giá khớp bình quân trong ngày (khóa `a` của tin trade). Có thì giá trị khớp
    = bình quân × tổng KL, đúng cả khi dịch vụ bật giữa phiên; không có thì dùng tổng cộng dồn."""
    info, quote, last, foreign = snap.info, snap.quote, snap.last_trade, snap.foreign
    value = snap.total_value
    if avg_price and snap.total_volume:
        value = round(avg_price * snap.total_volume)

    def level(levels, i):
        return (levels[i].price, levels[i].volume) if levels and len(levels) > i else (None, None)

    bids = quote.bids if quote else ()
    asks = quote.asks if quote else ()
    b = [level(bids, i) for i in range(3)]
    a = [level(asks, i) for i in range(3)]
    return [snap.symbol, snap.exchange.value,
            info.ref_price if info else None, info.ceiling if info else None,
            info.floor if info else None,
            b[2][0], b[2][1], b[1][0], b[1][1], b[0][0], b[0][1],
            last.price if last else None, last.volume if last else None,
            a[0][0], a[0][1], a[1][0], a[1][1], a[2][0], a[2][1],
            snap.open_price, snap.high_price, snap.low_price, snap.total_volume, value,
            foreign.buy_volume if foreign else None, foreign.sell_volume if foreign else None]


def trade_item(trade: Trade) -> list:
    return [trade.time.strftime("%H:%M:%S"), trade.symbol, trade.price, trade.volume,
            {"BUY": "B", "SELL": "S"}.get(trade.side.name, "")]


def index_item(index: IndexSnapshot) -> list:
    return [index.code, index.value, index.change, index.change_percent, index.advances,
            index.declines, index.no_change, index.ceilings, index.floors, index.total_value]


class LiveHub:
    """Giữ trạng thái bảng điện trong bộ nhớ và biết mã nào vừa đổi. Không có I/O: dễ kiểm thử."""

    def __init__(self, trading_date: date, config: dict | None = None, eod: dict | None = None,
                 now_fn=now_vn) -> None:
        self.normalizer = SsiNormalizer(trading_date)
        self.config = clean_config(config)
        # Ảnh chụp cuối phiên gần nhất (src.data.market_store). Ngoài giờ, mã chưa có lần khớp
        # nào từ lúc bật dịch vụ thì bảng hiện dòng cuối phiên này, kèm nhãn ngày.
        self.eod = eod if eod and eod.get("cols") == COLS else None
        self.now_fn = now_fn
        self.skipped = 0  # tin bỏ theo cài đặt (loại chứng khoán / khối ngoại / sàn)
        # Phần gắn thêm (bàn giao dịch giả lập). Ghép ở scripts/xem_truc_tiep.py để lớp ssi_api
        # không phụ thuộc finance/app. Cần: watched(), on_quotes(set), handle(dict), state(),
        # meta(), take_changed(), và thuộc tính requests (các loại yêu cầu nó nhận).
        self.plugin: Any = None
        self._meta_types: Any = None  # loại lệnh theo phiên đã gửi lần trước
        self._watched_cache: set[str] = set()
        self._dirty: set[str] = set()
        self._eod_dirty: set[str] = set()  # Dòng ảnh chụp cuối phiên vừa được bù qua REST
        self._index_dirty: set[str] = set()
        self._session_dirty = False
        self._new_trades: list[list] = []
        self._tape: deque[list] = deque(maxlen=TAPE_SIZE)
        self._avg: dict[str, float] = {}
        self.status: dict[str, Any] = {"state": "starting", "started_at": now_vn().isoformat(),
                                       "last_message_at": None, "messages": 0, "reconnects": 0,
                                       "last_error": None, "refdata": 0, "clients": 0}

    def attach(self, plugin: Any) -> None:
        self.plugin = plugin
        self.refresh_watched()

    # ----- nhận dữ liệu -----
    def load_masterdata(self, rows: list[dict]) -> int:
        before = {s.symbol: s for s in self.normalizer.snapshots()}
        loaded = self.normalizer.load_masterdata(rows)
        for snap in self.normalizer.snapshots():
            if before.get(snap.symbol) is not snap:
                self._dirty.add(snap.symbol)
        self.status["refdata"] = len(self.normalizer.snapshots())
        return loaded

    # ----- cài đặt -----
    def _wanted_symbol(self, symbol: str) -> bool:
        if security_kind(symbol) not in self.config["kinds"]:
            return False
        snap = self.normalizer.snapshot(symbol)
        return snap is None or snap.exchange.value in self.config["exchanges"]

    def _wanted_frame(self, frame: Any) -> bool:
        """Bỏ trước khi chuẩn hóa: đỡ tốn máy cho dữ liệu không xem."""
        topic = frame.get("topic") if isinstance(frame, dict) else None
        if not isinstance(topic, str):
            return True  # để bộ chuẩn hóa đếm tin hỏng
        kind, _, rest = topic.partition(".")
        kind = kind.lower()
        if kind not in ("quote", "trade", "room") or rest.lower().startswith("index."):
            return True
        if kind == "room" and not self.config["foreign"]:
            return False
        symbol = rest.split("@")[0].upper()
        if kind in ("quote", "trade") and self.plugin is not None and symbol in self._watched:
            # Mã đang có lệnh giả lập chờ: luôn cần sổ lệnh (khớp liên tục) và lần khớp (kết quả
            # đợt định kỳ) dù bảng đang ẩn mã đó.
            return True
        return self._wanted_symbol(symbol)

    # ----- MarketView cho bàn giao dịch (chỉ đọc) -----
    def snapshot(self, symbol: str) -> SymbolSnapshot | None:
        return self.normalizer.snapshot(symbol)

    def session(self, exchange: Exchange):
        status = self.normalizer.session(exchange)
        return status.session if status is not None else None

    def is_live(self, max_silence: float = 15.0) -> bool:
        """Kết nối SSI còn sống: trạng thái nối được và có tin trong max_silence giây."""
        if self.status.get("state") not in ("connected", "reconnected"):
            return False
        last = self.status.get("last_message_at")
        if not last:
            return False
        # now_fn: giờ thật khi chạy trực tiếp, giờ của phiên khi phát lại.
        return (self.now_fn() - datetime.fromisoformat(last)).total_seconds() <= max_silence

    def reset_day(self, trading_date: date) -> None:
        """Sang ngày giao dịch mới (phát lại nối nhiều phiên): bộ chuẩn hóa mới, xóa băng khớp lệnh và
        giá bình quân của ngày cũ. Bảng điện cần nhận lại gói "full" (take_full_needed)."""
        self.normalizer = SsiNormalizer(trading_date)
        self._dirty, self._index_dirty, self._session_dirty = set(), set(), False
        self._new_trades = []
        self._tape.clear()
        self._avg.clear()
        self.status["last_message_at"] = None
        self.status["refdata"] = 0
        self._full_needed = True

    def feed_catch_up(self, frames: list) -> None:
        """Đưa một loạt tin "bắt kịp" (phát lại: bản mới nhất của các mã đã hoãn khi nhảy tới mốc / nạp
        lại giữa phiên). Băng khớp lệnh được ghép lại theo giờ khớp (các tin này tới sau tin của mã có lệnh
        dù xảy ra xen kẽ) và trình duyệt nhận lại cả bảng."""
        keep = list(self._tape)
        self._tape = deque(maxlen=TAPE_SIZE * 4)
        for received, frame in frames:
            self.feed(frame, received)
        merged = sorted(keep + list(self._tape), key=lambda item: item[0])   # sort ổn định theo giờ khớp
        self._tape = deque(merged[-TAPE_SIZE:], maxlen=TAPE_SIZE)
        self._new_trades = []
        self._full_needed = True

    def take_full_needed(self) -> bool:
        needed, self._full_needed = getattr(self, "_full_needed", False), False
        return needed

    def _plugin_call(self, name: str, *args: Any) -> Any:
        try:
            return getattr(self.plugin, name)(*args)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Lỗi phần gắn thêm khi gọi %s", name)
            return None

    @property
    def _watched(self) -> set[str]:
        return self._watched_cache

    def refresh_watched(self) -> None:
        self._watched_cache = (self._plugin_call("watched") or set()) if self.plugin else set()

    def watched_symbols(self) -> set[str]:
        """Mã đang có lệnh giả lập chờ (bản sao)."""
        return set(self._watched_cache)

    def tick_plugin(self) -> None:
        """Cho bàn giao dịch chốt kết quả đợt định kỳ, đóng đợt quá hạn, kiểm margin."""
        if self.plugin is not None and hasattr(self.plugin, "tick"):
            self._plugin_call("tick")
            self.refresh_watched()

    def set_config(self, raw: Any) -> bool:
        """Đổi cài đặt. Trả True nếu cần đăng ký lại kênh với SSI (đổi sàn hoặc khối ngoại)."""
        new = clean_config(raw)
        resubscribe = (new["exchanges"] != self.config["exchanges"]
                       or new["foreign"] != self.config["foreign"])
        self.config = new
        self._tape = deque((t for t in self._tape if self._wanted_symbol(t[1])), maxlen=TAPE_SIZE)
        self._new_trades = [t for t in self._new_trades if self._wanted_symbol(t[1])]
        return resubscribe

    def feed(self, frame: Any, received: datetime) -> None:
        if not self._wanted_frame(frame):
            self.skipped += 1
            return
        events = self.normalizer.feed(frame, received)
        if not events:
            return
        self.status["messages"] += 1
        self.status["skipped"] = self.skipped
        self.status["last_message_at"] = received.isoformat()
        if self.plugin is not None:
            if hasattr(self.plugin, "on_trades"):
                # Chỉ lần khớp mới nhất của mã (bỏ lần khớp đến muộn), như băng khớp lệnh.
                fresh = [e for e in events if isinstance(e, Trade)
                         and (snap := self.normalizer.snapshot(e.symbol)) is not None
                         and snap.last_trade is e]
                if fresh:
                    self._plugin_call("on_trades", fresh)
            quoted = {e.symbol for e in events if isinstance(e, Quote)} & self._watched
            if quoted:
                self._plugin_call("on_quotes", quoted)
                self.refresh_watched()
        for event in events:
            if isinstance(event, Trade):
                snap = self.normalizer.snapshot(event.symbol)
                if (snap is not None and snap.last_trade is event  # bỏ lần khớp đến muộn
                        and self._wanted_symbol(event.symbol)):
                    item = trade_item(event)
                    self._new_trades.append(item)
                    self._tape.append(item)
                    self._remember_avg(event.symbol, frame)
                self._dirty.add(event.symbol)
            elif isinstance(event, (Quote, DailyInfo, ForeignFlow)):
                self._dirty.add(event.symbol)
            elif isinstance(event, IndexSnapshot):
                self._index_dirty.add(event.code)
            elif isinstance(event, SessionStatus):
                self._session_dirty = True

    def _remember_avg(self, symbol: str, frame: Any) -> None:
        data = frame.get("data") if isinstance(frame, dict) else None
        try:
            avg = float(data.get("a")) if isinstance(data, dict) else 0.0
        except (TypeError, ValueError):
            return
        if avg > 0:
            self._avg[symbol] = avg

    def use_eod(self) -> bool:
        """Đang ngoài giờ giao dịch (ngoài 09:00–15:00 thứ Hai–Sáu) và có ảnh chụp cuối phiên."""
        if self.eod is None:
            return False
        now = self.now_fn()
        return not (now.weekday() < 5 and time(9, 0) <= now.time() < time(15, 0))

    def _row(self, snap: SymbolSnapshot) -> list:
        if snap.last_trade is None and self.use_eod():
            row = self.eod["rows"].get(snap.symbol)
            if row is not None:
                return list(row)
        return board_row(snap, self._avg.get(snap.symbol))

    def _index_items(self, only: set[str] | None = None) -> list[list]:
        items = [index_item(i) for i in self.normalizer.indices() if only is None or i.code in only]
        if only is None and self.use_eod():
            live = {i[0] for i in items}
            items += [i for i in self.eod.get("indices", []) if i and i[0] not in live]
        return items

    def mark_eod_dirty(self, symbol: str) -> None:
        """Dòng cuối phiên của mã vừa được bù (src/ssi_api/eod_fill.py) → gửi lại cho bảng điện."""
        self._eod_dirty.add(symbol)

    def _eod_changed_rows(self) -> list[list]:
        """Dòng cuối phiên vừa bù mà bảng đang hiện (ngoài giờ, mã chưa có lần khớp trực tiếp)."""
        if not self._eod_dirty or not self.use_eod():
            return []
        rows, ex_col = [], COLS.index("ex")
        for symbol in sorted(self._eod_dirty - self._dirty):
            row = self.eod["rows"].get(symbol)
            snap = self.normalizer.snapshot(symbol)
            if row is None or (snap is not None and snap.last_trade is not None):
                continue
            if snap is not None:
                if self._wanted_symbol(symbol):
                    rows.append(list(row))
            elif security_kind(symbol) in self.config["kinds"] and row[ex_col] in self.config["exchanges"]:
                rows.append(list(row))
        return rows

    def eod_rows(self) -> tuple[dict[str, list], dict[str, str], list[list]]:
        """Dòng bảng điện của các mã đã khớp trong ngày, để lưu ảnh chụp cuối phiên."""
        snaps = [s for s in self.normalizer.snapshots() if s.last_trade is not None]
        rows = {s.symbol: board_row(s, self._avg.get(s.symbol)) for s in snaps}
        updated = {s.symbol: s.updated_at.isoformat() if s.updated_at else "" for s in snaps}
        return rows, updated, [index_item(i) for i in self.normalizer.indices()]

    # ----- gói gửi đi -----
    def _sessions(self) -> dict[str, str]:
        result = {}
        for exchange in Exchange:
            status = self.normalizer.session(exchange)
            if status is not None:
                result[exchange.value] = status.raw_flag or status.session.value
        return result

    def full(self) -> dict:
        if self.plugin is not None:
            meta = self._plugin_call("meta")
            self._meta_types = meta.get("types") if meta else None
        rows = [self._row(s) for s in self.normalizer.snapshots() if self._wanted_symbol(s.symbol)]
        if self.use_eod():
            # Sau nửa đêm danh mục SSI còn là ngày cũ nên bộ chuẩn hóa chưa có mã nào: vẫn hiện dòng
            # cuối phiên (theo cài đặt sàn/loại chứng khoán đang chọn).
            have = {r[0] for r in rows}
            ex_col = COLS.index("ex")
            rows += [list(r) for s, r in self.eod["rows"].items()
                     if s not in have and security_kind(s) in self.config["kinds"]
                     and r[ex_col] in self.config["exchanges"]]
        return {"type": "full", "cols": COLS,
                "rows": rows,
                "indices": self._index_items(),
                "sessions": self._sessions(), "trades": list(self._tape),
                "status": dict(self.status), "config": dict(self.config),
                "kinds": SECURITY_KINDS,
                "eod": ({"date": self.eod.get("trading_date")} if self.use_eod() else None),
                **({"desk": self._plugin_call("state"), "desk_meta": self._plugin_call("meta")}
                   if self.plugin is not None else {})}

    def delta(self, include_status: bool = False) -> dict | None:
        """Phần thay đổi kể từ lần gọi trước; None nếu không có gì để gửi."""
        meta = None
        if self.plugin is not None:
            self.tick_plugin()
            if self._session_dirty or include_status:
                # Loại lệnh theo phiên: phiên đổi (ví dụ 09:15 ATO → liên tục) thì gửi lại.
                current = self._plugin_call("meta")
                if current is not None and current.get("types") != self._meta_types:
                    self._meta_types = current.get("types")
                    meta = current
        desk_changed = bool(self.plugin is not None and self._plugin_call("take_changed"))
        if not (self._dirty or self._index_dirty or self._session_dirty or self._new_trades
                or include_status or desk_changed or meta or self._eod_dirty):
            return None
        rows = self._eod_changed_rows()
        self._eod_dirty = set()
        for symbol in sorted(self._dirty):
            snap = self.normalizer.snapshot(symbol)
            if snap is not None and self._wanted_symbol(symbol):
                rows.append(self._row(snap))
        indices = self._index_items(self._index_dirty)
        message = {"type": "delta", "rows": rows, "indices": indices, "trades": self._new_trades,
                   "status": dict(self.status)}
        if self._session_dirty:
            message["sessions"] = self._sessions()
        if desk_changed or (include_status and self.plugin is not None):
            message["desk"] = self._plugin_call("state")  # lãi/lỗ theo giá mới mỗi ~2 giây
        if meta is not None:
            message["desk_meta"] = meta
        self._dirty, self._index_dirty, self._session_dirty = set(), set(), False
        self._new_trades = []
        return message


# ---------------------- Phần chạy thật (mạng) ----------------------

EOD_DUMP_SECONDS = 5 * 60
# Yêu cầu chỉ đọc của bàn giao dịch: vẫn trả lời khi phòng phát lại đang bận.
READ_ONLY_REQUESTS = {"desk_state", "accounts", "max_qty"}


class _Server:
    def __init__(self, hub: LiveHub, port: int, settings_path: Path | None = None,
                 market_dir: Path | None = None, credentials: tuple[str, str] | None = None) -> None:
        self.hub, self.port, self.settings_path = hub, port, settings_path
        self.market_dir, self.credentials = market_dir, credentials
        self.clients: set[Any] = set()
        # Phần điều khiển thêm (phòng phát lại): có `requests` và handle(dict) -> dict.
        self.controls: Any = None
        self.stop = asyncio.Event()
        self.resubscribe = asyncio.Event()  # đổi sàn / khối ngoại → đăng ký lại kênh SSI
        self.last_client_seen = now_vn()
        self._last_eod_dump: datetime | None = None
        self.filler: Any = None  # Đang bù giá cuối ngày qua REST (src/ssi_api/eod_fill.py)

    async def fill_loop(self, raw_root: Path | None = None) -> None:
        """Mở ngoài giờ mà ảnh chụp đang hiện là của phiên ghi thiếu → bù giá cuối ngày qua REST,
        chạy ngầm, cập nhật dần lên bảng. Không thiếu / đã bù xong / đang giờ bận thì không làm gì."""
        from src.ssi_api import eod_fill  # noqa: PLC0415
        hub = self.hub
        hub.status["eod_fill"] = eod_fill.status_of(hub.eod)
        if hub.eod is None or self.market_dir is None or self.credentials is None \
                or not eod_fill.needs_fill(hub.eod, now_vn()):
            return
        day = eod_fill.eod_day(hub.eod)

        def on_status(status: dict) -> None:
            hub.status["eod_fill"] = status

        self.filler = eod_fill.EodFiller(hub.eod, self.market_dir, eod_fill.day_refs(raw_root, day),
                                         on_row=hub.mark_eod_dirty, on_status=on_status)
        on_status(self.filler.status())
        logger.info("Ảnh chụp %s thiếu (lưu lần cuối %s): bù qua REST %d mã", day,
                    hub.eod.get("saved_at"), len(self.filler.queue))
        try:
            async with eod_fill.ssi_fetcher(*self.credentials, day) as fetch:
                await self.filler.run(fetch, self.stop)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.warning("Không bù được giá cuối ngày: %s", type(exc).__name__)
            self.filler.state = "tam_dung"
            self.filler.save()
            on_status(self.filler.status())

    def dump_eod(self, force: bool = False) -> None:
        """Lưu ảnh chụp các mã đã khớp trong ngày (5 phút/lần trong phiên và khi dừng), gộp với
        bản của bộ ghi. Chỉ lưu dữ liệu đã thấy ở bảng (theo cài đặt sàn/loại đang chọn)."""
        if self.market_dir is None:
            return
        now = now_vn()
        if not force and self._last_eod_dump is not None and \
                (now - self._last_eod_dump).total_seconds() < EOD_DUMP_SECONDS:
            return
        rows, updated, indices = self.hub.eod_rows()
        if not rows:
            return
        from src.data.market_store import save_eod  # noqa: PLC0415
        try:
            save_eod(self.market_dir, self.hub.normalizer.trading_date, COLS, rows, updated, indices,
                     "bang_dien", now.isoformat())
            self._last_eod_dump = now
        except OSError as exc:
            logger.warning("Không lưu được ảnh chụp cuối phiên: %s", exc)

    def daily_bars(self, symbol: str) -> list[list]:
        """Nến ngày của một mã cho khung chi tiết (SSI REST, có lưu đệm ở data/thi_truong)."""
        if self.market_dir is None or self.credentials is None:
            return []
        from src.data.market_store import DailyPrices  # noqa: PLC0415
        from src.ssi_api.daily import ensure_history  # noqa: PLC0415
        bars = ensure_history(DailyPrices(self.market_dir), symbol, *self.credentials)
        return [[b.day.isoformat(), b.open, b.high, b.low, b.close, b.volume] for b in bars]

    def apply_config(self, raw: Any) -> None:
        from websockets.asyncio.server import broadcast  # noqa: PLC0415
        if self.hub.set_config(raw):
            self.resubscribe.set()
        save_config(self.settings_path, self.hub.config)
        logger.info("Cài đặt bảng điện: %s", self.hub.config)
        # Mọi người đang xem nhận lại bảng đầy đủ theo cài đặt mới.
        broadcast(self.clients, json.dumps(self.hub.full(), separators=(",", ":")))

    async def handler(self, websocket: Any) -> None:
        # Đường "/desk": chỉ hỏi–đáp bàn giao dịch (trang Tài sản), không nhận luồng bảng giá.
        path = getattr(getattr(websocket, "request", None), "path", "/") or "/"
        quiet = path.split("?")[0].rstrip("/") == "/desk"
        if not quiet:
            self.clients.add(websocket)
        self.hub.status["clients"] = len(self.clients)
        try:
            if not quiet:
                await websocket.send(json.dumps(self.hub.full(), separators=(",", ":")))
            async for raw in websocket:
                try:
                    request = json.loads(raw)
                except ValueError:
                    continue
                kind = request.get("type") if isinstance(request, dict) else None
                if kind == "full":
                    await websocket.send(json.dumps(self.hub.full(), separators=(",", ":")))
                elif kind == "status":
                    # Trạng thái kết nối SSI cho dòng tiêu đề các trang (chỉ đọc).
                    await websocket.send(json.dumps(
                        {"type": "hub_status", "req_id": request.get("req_id"),
                         "status": dict(self.hub.status)}, separators=(",", ":"), default=str))
                elif kind == "stop":
                    logger.info("Nhận lệnh dừng từ giao diện")
                    self.stop.set()
                elif kind == "daily_bars":
                    symbol = str(request.get("symbol") or "").strip().upper()[:20]
                    if self.filler is not None and symbol:
                        self.filler.prioritize(symbol)  # Bấm mã thì bù mã đó trước
                    try:
                        bars = await asyncio.to_thread(self.daily_bars, symbol) if symbol else []
                    except Exception:  # pylint: disable=broad-exception-caught
                        logger.exception("Lỗi khi lấy nến ngày %s", symbol)
                        bars = []
                    await websocket.send(json.dumps(
                        {"type": "daily_bars", "req_id": request.get("req_id"), "symbol": symbol,
                         "bars": bars}, separators=(",", ":")))
                elif kind == "config":
                    self.apply_config(request.get("config"))
                elif self.controls is not None and kind in getattr(self.controls, "requests", ()):
                    try:
                        reply = self.controls.handle(request)
                    except Exception:  # pylint: disable=broad-exception-caught
                        logger.exception("Lỗi điều khiển %s", kind)
                        reply = {"ok": False, "message": "Lỗi nội bộ, xem log."}
                    await websocket.send(json.dumps(
                        {"type": "desk_reply", "req_id": request.get("req_id"), **reply},
                        separators=(",", ":"), default=str))
                elif self.hub.plugin is not None and kind in getattr(self.hub.plugin, "requests", ()):
                    # Phòng phát lại đang bận (chạy nhanh phần còn lại của phiên): chỉ cho xem.
                    busy = getattr(self.controls, "busy_message", None) if self.controls is not None else None
                    if busy and kind not in READ_ONLY_REQUESTS:
                        reply = {"ok": False, "message": busy}
                    else:
                        reply = self.hub._plugin_call("handle", request) or {  # pylint: disable=protected-access
                            "ok": False, "message": "Lỗi nội bộ khi xử lý lệnh, xem log."}
                    self.hub.refresh_watched()
                    await websocket.send(json.dumps(
                        {"type": "desk_reply", "req_id": request.get("req_id"), **reply},
                        separators=(",", ":"), default=str))
        except Exception:  # pylint: disable=broad-exception-caught
            pass  # trình duyệt đóng tab giữa chừng
        finally:
            self.clients.discard(websocket)
            self.hub.status["clients"] = len(self.clients)
            self.last_client_seen = now_vn()

    async def push_loop(self) -> None:
        from websockets.asyncio.server import broadcast  # noqa: PLC0415
        last_status = 0.0
        loop = asyncio.get_running_loop()
        while not self.stop.is_set():
            await asyncio.sleep(PUSH_SECONDS)
            if self.hub.take_full_needed():
                # Sang ngày mới (phát lại): gửi lại cả bảng; phần thay đổi cũ không còn nghĩa.
                self.hub.delta()
                if self.clients:
                    broadcast(self.clients, json.dumps(self.hub.full(), separators=(",", ":")))
                last_status = loop.time()
                continue
            include_status = loop.time() - last_status >= STATUS_SECONDS
            message = self.hub.delta(include_status=include_status)
            if include_status:
                last_status = loop.time()
            if message is not None and self.clients:
                broadcast(self.clients, json.dumps(message, separators=(",", ":")))
            if self.clients:
                self.last_client_seen = now_vn()

    async def closes_loop(self) -> None:
        """Lấy giá đóng cửa (SSI REST) cho mã đang giữ ở mọi tài khoản ảo + VN-Index, lúc bật rồi
        10 phút/lần; mã đã có giá ngày gần nhất thì không gọi lại (src/ssi_api/daily.py)."""
        if self.market_dir is None or self.credentials is None:
            return
        from src.data.market_store import DailyPrices  # noqa: PLC0415
        from src.ssi_api.daily import ensure_closes  # noqa: PLC0415
        store = DailyPrices(self.market_dir)
        while not self.stop.is_set():
            held = set()
            if self.hub.plugin is not None and hasattr(self.hub.plugin, "held_symbols"):
                held = self.hub._plugin_call("held_symbols") or set()  # pylint: disable=protected-access
            try:
                await asyncio.to_thread(ensure_closes, store, held | {"VNINDEX"}, *self.credentials)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Lỗi khi lấy giá đóng cửa")
            try:
                await asyncio.wait_for(self.stop.wait(), 10 * 60)
            except asyncio.TimeoutError:
                pass

    async def watchdog(self, deadline: datetime) -> None:
        while not self.stop.is_set():
            await asyncio.sleep(5)
            now = now_vn()
            if now.weekday() < 5 and time(9, 0) <= now.time() <= DEADLINE_CLOCK:
                self.dump_eod()
            if now >= deadline:
                logger.info("Hết giờ xem trực tiếp hôm nay, dừng")
                self.stop.set()
            elif not self.clients and (now - self.last_client_seen).total_seconds() > IDLE_SECONDS:
                logger.info("Không có ai xem trong %s phút, dừng", IDLE_SECONDS // 60)
                self.stop.set()


async def _refdata_loop(hub: LiveHub, api_key: str, api_secret: str, stop: asyncio.Event) -> None:
    from src.ssi_api import refdata  # noqa: PLC0415
    wanted = hub.normalizer.trading_date.strftime("%Y/%m/%d")
    while not stop.is_set():
        try:
            rows = await asyncio.to_thread(refdata.fetch_masterdata, api_key, api_secret)
            hub.load_masterdata(rows)
            if any(row.get("tradingDate") == wanted for row in rows):
                logger.info("Đã nạp danh mục %d mã", len(rows))
                return
            logger.warning("Danh mục chưa phải của hôm nay, thử lại sau")
        except refdata.RefDataError as exc:
            logger.warning("Không lấy được danh mục: %s", exc)
        try:
            await asyncio.wait_for(stop.wait(), REFDATA_RETRY_SECONDS)
        except asyncio.TimeoutError:
            pass


def data_topics(config: dict) -> list[tuple[str, list[str]]]:
    """Kênh dữ liệu cần đăng ký theo cài đặt: [(loại kênh, [sàn...])]. Không có sàn nào → rỗng."""
    boards = [e for e in EXCHANGES if e in config["exchanges"]]
    if not boards:
        return []
    kinds = ["trade", "quote"] + (["room"] if config["foreign"] else [])
    return [(kind, boards) for kind in kinds]


async def _send_topics(stream: Any, config: dict, subscribe: bool) -> None:
    """Đăng ký/hủy từng loại kênh theo sàn (`trade.HOSE@*`...). SDK chỉ có hàm gộp cả
    trade+quote+room nên dùng hàm dựng yêu cầu nội bộ của SDK (khóa ssi-sdk 3.3.2)."""
    from ssi_sdk.enums import StreamingChannel, StreamingMethod  # noqa: PLC0415
    from ssi_sdk.services import streaming as sdk  # noqa: PLC0415
    method = StreamingMethod.SUBSCRIBE if subscribe else StreamingMethod.UNSUBSCRIBE
    for kind, boards in data_topics(config):
        request = sdk._build_subscribe_request(  # pylint: disable=protected-access
            method, StreamingChannel.DATA, kind, boards, sdk.STREAM_INTERVAL_ALL)
        await stream._ws.send(request.to_dict())  # pylint: disable=protected-access


def retry_delay(auth_failures: int) -> int:
    """Giây chờ trước lần thử lại. Lỗi mạng: RETRY_SECONDS. Bị SSI từ chối xác thực (401/403) liên
    tiếp: gấp đôi mỗi lần, tối đa AUTH_RETRY_MAX_SECONDS, để không đăng nhập dồn dập rồi bị chặn lâu hơn."""
    if auth_failures <= 0:
        return RETRY_SECONDS
    return min(RETRY_SECONDS * 2 ** (auth_failures - 1), AUTH_RETRY_MAX_SECONDS)


async def _ssi_loop(hub: LiveHub, api_key: str, api_secret: str, stop: asyncio.Event,
                    resubscribe: asyncio.Event | None = None) -> None:
    from ssi_sdk import AsyncAuth, AsyncStream, Config  # noqa: PLC0415
    from src.ssi_api.recorder import INDICES  # noqa: PLC0415
    from src.ssi_api.refdata import USER_AGENT, fast_cycle, tag_stream  # noqa: PLC0415
    config = Config(api_key=api_key, api_secret=api_secret, log_level="WARNING",
                    user_agent=USER_AGENT)
    resubscribe = resubscribe or asyncio.Event()
    auth_failures = 0
    while not stop.is_set():
        failed = asyncio.Event()
        auth_rejected = False
        try:
            hub.status["state"] = "connecting"
            async with AsyncAuth(config) as auth:
                await auth.authenticate()
                async with AsyncStream(auth) as client:
                    stream = client.streaming

                    def on_connection(event: Any) -> None:
                        hub.status["state"] = event.state
                        hub.status["reconnects"] = max(hub.status["reconnects"],
                                                       event.reconnect_count)
                        if event.error:
                            hub.status["last_error"] = type(event.error).__name__
                        logger.info("Kết nối SSI: %s", event.state)
                        if event.state == "failed":
                            failed.set()

                    stream.on_connection = on_connection
                    # Cổng nội bộ SDK để nhận khung tin gốc (như bộ ghi; ssi-sdk khóa 3.3.2).
                    stream._ws.on("DATA", lambda frame: hub.feed(frame, now_vn()))  # pylint: disable=protected-access
                    tag_stream(stream)
                    fast_cycle(stream)  # đổi token không hở 10 giây
                    await stream.connect()
                    await stream.subscribe_market_flag()
                    await stream.subscribe_index_summary(INDICES)
                    active = dict(hub.config)
                    await _send_topics(stream, active, subscribe=True)
                    hub.status["state"] = "connected"
                    auth_failures = 0
                    while not stop.is_set() and not failed.is_set():
                        if resubscribe.is_set():
                            resubscribe.clear()
                            await _send_topics(stream, active, subscribe=False)
                            active = dict(hub.config)
                            await _send_topics(stream, active, subscribe=True)
                            logger.info("Đã đăng ký lại kênh: %s", data_topics(active))
                        await asyncio.sleep(0.5)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            hub.status["state"] = "error"
            hub.status["last_error"] = type(exc).__name__
            logger.error("Phiên SSI lỗi: %s", type(exc).__name__)
            auth_rejected = type(exc).__name__ == "AuthenticationError"
        if stop.is_set():
            break
        auth_failures = auth_failures + 1 if auth_rejected else 0
        delay = retry_delay(auth_failures)
        logger.info("Thử kết nối SSI lại sau %s giây", delay)
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass
    hub.status["state"] = "stopped"


async def serve(api_key: str, api_secret: str, port: int = DEFAULT_PORT,
                deadline: datetime | None = None, settings_path: Path | None = None,
                attach: Any = None, market_dir: Path | None = None,
                raw_root: Path | None = None) -> None:
    """Chạy dịch vụ tới khi tự dừng (hết giờ, không ai xem, lệnh stop).

    settings_path: file JSON nhớ cài đặt bảng điện (sàn, loại chứng khoán, khối ngoại) giữa
    các lần bật. Chỉ là lựa chọn hiển thị, không chứa dữ liệu thị trường.
    market_dir: thư mục data/thi_truong: đọc ảnh chụp cuối phiên để hiện ngoài giờ, lưu ảnh
    chụp trong phiên, lưu đệm nến ngày.
    raw_root: thư mục data/raw: danh mục mã của ngày ghi thiếu, để bù cả mã chưa có trong ảnh chụp.
    """
    from websockets.asyncio.server import serve as ws_serve  # noqa: PLC0415
    now = now_vn()
    deadline = deadline or datetime.combine(now.date(), DEADLINE_CLOCK, tzinfo=now.tzinfo)
    if deadline <= now:
        deadline = now + timedelta(minutes=30)  # mở ngoài giờ: cho xem bảng tĩnh một lúc
    eod = None
    if market_dir is not None:
        from src.data.market_store import latest_eod  # noqa: PLC0415
        eod = latest_eod(market_dir, now.date())
        if eod:
            logger.info("Ảnh chụp cuối phiên gần nhất: %s (%d mã)", eod.get("trading_date"), len(eod["rows"]))
    hub = LiveHub(now.date(), load_config(settings_path), eod=eod)
    if attach is not None:
        attach(hub)  # ví dụ bàn giao dịch giả lập; lỗi ở đây để lộ ra ngay khi khởi động
    server = _Server(hub, port, settings_path, market_dir, (api_key, api_secret))
    async with ws_serve(server.handler, "127.0.0.1", port, max_size=2**20):
        logger.info("Bảng điện trực tiếp: ws://127.0.0.1:%s", port)
        tasks = [asyncio.create_task(coro) for coro in (
            server.push_loop(), server.watchdog(deadline), server.closes_loop(),
            server.fill_loop(raw_root),
            _refdata_loop(hub, api_key, api_secret, server.stop),
            _ssi_loop(hub, api_key, api_secret, server.stop, server.resubscribe))]
        await server.stop.wait()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        server.dump_eod(force=True)  # chốt ảnh chụp lúc dừng (thường là 15:05)
    logger.info("Đã dừng dịch vụ xem trực tiếp")


def is_running(port: int = DEFAULT_PORT, timeout: float = 0.3) -> bool:
    """Có dịch vụ nào đang nghe ở cổng nội bộ không (giao diện dùng để hiện nút bật/tắt)."""
    import socket  # noqa: PLC0415
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def request_stop(port: int = DEFAULT_PORT) -> bool:
    """Gửi lệnh dừng tới dịch vụ đang chạy."""
    try:
        from websockets.sync.client import connect  # noqa: PLC0415
        with connect(f"ws://127.0.0.1:{port}", open_timeout=2, max_size=2**25) as ws:
            ws.send(json.dumps({"type": "stop"}))
        return True
    except Exception:  # pylint: disable=broad-exception-caught
        return False
