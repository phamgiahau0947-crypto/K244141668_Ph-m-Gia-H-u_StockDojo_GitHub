"""Nguồn dữ liệu chung: một giao diện cho nguồn trực tiếp (SSI), phát lại và dữ liệu mẫu.

Mọi lớp sau (finance, analytics, app) chỉ dùng MarketSource ở đây, nên đổi nguồn không phải
sửa bộ máy giả lập. Mỗi nguồn cho biết:
- status(now):      đang nhận dữ liệu / dữ liệu đứng / mất kết nối / ngoài giờ / chưa có / mẫu,
                    kèm thời điểm cập nhật gần nhất (đề yêu cầu hiện trên giao diện).
- snapshots():      ảnh chụp mới nhất của từng mã (định dạng chuẩn hóa).
- indices():        chỉ số thị trường.
- session(sàn):     trạng thái phiên do NGUỒN báo (hôm nay có phiên hay
                    không do nguồn quyết định). None nghĩa là nguồn chưa báo; nơi dùng tự quyết
                    cách xử lý, không được hiểu None là "đang mở cửa".

Trạng thái hiện có:
- DemoSource:      dữ liệu mẫu sinh ngẫu nhiên, luôn gắn nhãn mẫu.
- RecorderSource:  đọc trạng thái THẬT của bộ ghi SSI (data/raw/status.json), chưa có giá.
                   Bản có giá là src/ssi_api/live.py (SsiRecorderSource), tự đăng ký đè khóa
                   "ssi" qua register_source khi được import.
- Nguồn phát lại:  cùng giao diện này (is_replay=True).
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import datetime, time
from enum import Enum
from pathlib import Path
from typing import Protocol

from src.data.demo import demo_history, demo_indices, demo_snapshots
from src.data.schema import (VN_TZ, Exchange, IndexSnapshot, SessionStatus, Side, SymbolSnapshot,
                             Trade)

ROOT = Path(__file__).resolve().parents[2]
RECORDER_STATUS_PATH = ROOT / "data" / "raw" / "status.json"

# Không có tin mới quá ngần này giây trong giờ giao dịch thì coi là dữ liệu đứng.
STALE_AFTER_SECONDS = 120
# Bộ ghi cập nhật status.json mỗi giây; file cũ hơn ngần này thì coi là bộ ghi đã chết.
RECORDER_HEARTBEAT_SECONDS = 30

# TẠM: khung giờ có khớp lệnh ở ít nhất một sàn, chỉ để diễn giải trạng thái kết nối.
# Lớp data không gọi finance (chiều phụ thuộc), nên không dùng rules.py ở đây.
_MARKET_HOURS = ((time(9, 0), time(11, 30)), (time(13, 0), time(15, 0)))


def market_open(moment: datetime) -> bool:
    """Có sàn nào đang khớp lệnh theo giờ thông thường không (chưa tính ngày nghỉ)."""
    local = moment.astimezone(VN_TZ)
    if local.weekday() >= 5:
        return False
    return any(start <= local.time() <= end for start, end in _MARKET_HOURS)


class SourceState(str, Enum):
    LIVE = "live"  # đang nhận dữ liệu mới
    STALE = "stale"  # trong giờ giao dịch nhưng dữ liệu đứng
    OFFLINE = "offline"  # mất kết nối, bộ ghi lỗi hoặc đã dừng trong giờ giao dịch
    CLOSED = "closed"  # ngoài giờ giao dịch / không có phiên, dữ liệu cũ là bình thường
    NO_DATA = "no_data"  # chưa từng có dữ liệu
    DEMO = "demo"  # dữ liệu mẫu, không phải thị trường thật


@dataclass(frozen=True)
class SourceStatus:
    state: SourceState
    message: str
    last_update: datetime | None = None
    detail: str = ""

    @property
    def usable(self) -> bool:
        """Dữ liệu đủ mới để giả lập khớp lệnh (mẫu cũng dùng được vì có nhãn rõ)."""
        return self.state in (SourceState.LIVE, SourceState.DEMO)


class MarketSource(Protocol):
    key: str
    name: str
    is_demo: bool
    is_replay: bool

    def status(self, now: datetime) -> SourceStatus: ...

    def snapshots(self) -> list[SymbolSnapshot]: ...

    def indices(self) -> list[IndexSnapshot]: ...

    def session(self, exchange: Exchange) -> SessionStatus | None: ...

    def recent_trades(self, symbol: str) -> list[Trade]: ...

    def price_history(self, symbol: str) -> list[tuple[datetime, int]]: ...


def find_snapshot(source: MarketSource, symbol: str) -> SymbolSnapshot | None:
    """Ảnh chụp của một mã, None nếu nguồn không có mã đó."""
    symbol = symbol.strip().upper()
    return next((s for s in source.snapshots() if s.symbol == symbol), None)


# ---------- Diễn giải trạng thái bộ ghi ----------

def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def assess_recorder_status(
    raw: dict | None, file_modified: datetime | None, now: datetime
) -> SourceStatus:
    """Đổi nội dung status.json của bộ ghi thành trạng thái cho người dùng.

    Thứ tự xét: có file chưa → tin mới gần đây → ngày nghỉ / đang chờ → bộ ghi còn sống
    không → trong giờ hay ngoài giờ.
    """
    if raw is None:
        return SourceStatus(SourceState.NO_DATA, "Chưa có dữ liệu: bộ ghi chưa chạy lần nào.")

    last_message = _parse_time(raw.get("last_message_at"))
    recorder_state = str(raw.get("state") or "")
    error = raw.get("last_error")
    detail = f"Trạng thái bộ ghi: {recorder_state or 'không rõ'}; nối lại {raw.get('reconnects', 0)} lần"
    if error:
        detail += f"; lỗi gần nhất: {error}"
    note = raw.get("note")
    if note:
        detail += f"; {note}"
    in_hours = market_open(now)

    if last_message and (now - last_message).total_seconds() <= STALE_AFTER_SECONDS:
        return SourceStatus(SourceState.LIVE, "Đang nhận dữ liệu", last_message, detail)

    # Bộ ghi tự động tự nhận ra ngày nghỉ: đã đăng ký kênh mà không có tin thị trường.
    modified_today = (file_modified is not None
                      and file_modified.astimezone(VN_TZ).date() == now.astimezone(VN_TZ).date())
    if recorder_state == "no_session" and modified_today:
        return SourceStatus(SourceState.CLOSED, "Hôm nay sàn không có phiên giao dịch",
                            last_message, detail)

    heartbeat_dead = (
        file_modified is not None
        and (now - file_modified).total_seconds() > RECORDER_HEARTBEAT_SECONDS
    )
    if recorder_state == "waiting" and not heartbeat_dead:
        return SourceStatus(SourceState.CLOSED, note or "Bộ ghi đang chờ tới giờ ghi",
                            last_message, detail)
    if recorder_state == "stopped" or heartbeat_dead or recorder_state in ("error", "failed"):
        if not in_hours:
            return SourceStatus(SourceState.CLOSED, "Ngoài giờ giao dịch, bộ ghi đang nghỉ",
                                last_message, detail)
        reason = "Bộ ghi đã dừng" if recorder_state == "stopped" else "Mất kết nối với bộ ghi"
        return SourceStatus(SourceState.OFFLINE, f"{reason} trong giờ giao dịch",
                            last_message, detail)

    if not in_hours:
        return SourceStatus(SourceState.CLOSED, "Ngoài giờ giao dịch", last_message, detail)
    if last_message is None:
        return SourceStatus(SourceState.STALE, "Đã kết nối nhưng chưa nhận được tin thị trường",
                            None, detail)
    minutes = int((now - last_message).total_seconds() // 60)
    return SourceStatus(SourceState.STALE, f"Không có tin mới {minutes} phút", last_message, detail)


# ---------- Các nguồn ----------

class DemoSource:
    key = "demo"
    name = "Dữ liệu mẫu"
    is_demo = True
    is_replay = False

    def __init__(self, seed: int = 9) -> None:
        self._seed = seed

    def status(self, now: datetime) -> SourceStatus:
        return SourceStatus(
            SourceState.DEMO,
            "Đang dùng dữ liệu mẫu do chương trình sinh ra, không phải giá thị trường thật",
            now,
        )

    def snapshots(self) -> list[SymbolSnapshot]:
        return demo_snapshots(self._seed)

    def indices(self) -> list[IndexSnapshot]:
        return demo_indices(self._seed)

    def session(self, exchange: Exchange) -> SessionStatus | None:
        return None  # dữ liệu mẫu không có trạng thái phiên thật

    def price_history(self, symbol: str) -> list[tuple[datetime, int]]:
        snap = find_snapshot(self, symbol)
        return demo_history(snap, seed=self._seed) if snap else []

    def recent_trades(self, symbol: str) -> list[Trade]:
        snap = find_snapshot(self, symbol)
        if snap is None:
            return []
        rng = random.Random(f"{self._seed}-tape-{snap.symbol}")
        history = self.price_history(symbol)[-20:]
        return [Trade(snap.symbol, moment, price, rng.randrange(1, 50) * 100,
                      side=rng.choice((Side.BUY, Side.SELL)), source="demo")
                for moment, price in reversed(history)]


class RecorderSource:
    key = "ssi"
    name = "SSI (bộ ghi)"
    is_demo = False
    is_replay = False

    def __init__(self, status_path: Path = RECORDER_STATUS_PATH) -> None:
        self._path = Path(status_path)

    def _read(self) -> tuple[dict | None, datetime | None]:
        try:
            text = self._path.read_text(encoding="utf-8")
            modified = datetime.fromtimestamp(self._path.stat().st_mtime, VN_TZ)
        except FileNotFoundError:
            return None, None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            # File đang ghi dở hoặc hỏng: coi như chưa đọc được, không làm app lỗi.
            return {"state": "unreadable"}, modified
        return (data if isinstance(data, dict) else {"state": "unreadable"}), modified

    def status(self, now: datetime) -> SourceStatus:
        raw, modified = self._read()
        return assess_recorder_status(raw, modified, now)

    # Chờ bộ chuẩn hóa tin SSI và kho đã chuẩn hóa.
    def snapshots(self) -> list[SymbolSnapshot]:
        return []

    def indices(self) -> list[IndexSnapshot]:
        return []

    def session(self, exchange: Exchange) -> SessionStatus | None:
        return None

    def recent_trades(self, symbol: str) -> list[Trade]:
        return []

    def price_history(self, symbol: str) -> list[tuple[datetime, int]]:
        return []


SOURCES: dict[str, type] = {"demo": DemoSource, "ssi": RecorderSource}


def register_source(key: str, factory: type) -> None:
    """Bộ kết nối của từng nguồn (ví dụ src/ssi_api) tự đăng ký bản đầy đủ của mình ở đây,
    để lớp data không phải import ngược lên lớp kết nối."""
    SOURCES[key] = factory


def get_source(key: str) -> MarketSource:
    """Tạo nguồn theo khóa; khóa lạ thì dùng dữ liệu mẫu (có nhãn rõ) thay vì làm app lỗi."""
    return SOURCES.get(key, DemoSource)()
