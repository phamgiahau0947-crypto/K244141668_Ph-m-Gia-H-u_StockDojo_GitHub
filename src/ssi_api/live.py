"""Nguồn SSI có giá: đọc dữ liệu thô bộ ghi đang ghi (data/raw/<hôm nay>/), chuẩn hóa, đưa ra
qua giao diện nguồn chung (src/data/source.py). Không kết nối mạng: bộ ghi (tiến trình riêng) mới là bên nối SSI, nên
giao diện không gọi thẳng API.

Đọc nối tiếp: mỗi lần gọi chỉ đọc phần mới thêm vào file (nhớ vị trí byte), bỏ dòng cuối chưa
ghi xong. Trạng thái giữ ở mức tiến trình nên Streamlit chạy lại trang không phải đọc lại từ đầu.
"""
from __future__ import annotations

import heapq
import json
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from src.data.raw_store import iter_lines, now_vn
from src.data.schema import Exchange, IndexSnapshot, SessionStatus, SymbolSnapshot, Trade
from src.data.source import RECORDER_STATUS_PATH, RecorderSource, register_source
from src.ssi_api import refdata
from src.ssi_api.normalize import SsiNormalizer

RAW_ROOT = RECORDER_STATUS_PATH.parent
# Thứ tự đọc: giá trần/sàn trước để kiểm tra biên độ cho bảng giá và lần khớp.
KINDS = ("market", "room", "index", "quote", "trade")
# Đọc file theo khối để file cả ngày (~1 GB quote, đo 09/11/2026) không phải nạp hết vào bộ nhớ.
CHUNK_BYTES = 32 * 1024 * 1024
_TOPIC = re.compile(rb'"topic":\s*"([^"]+)"')


def latest_per_topic(lines: list[bytes]) -> tuple[list[bytes], int]:
    """Giữ dòng cuối của mỗi topic (giữ thứ tự). Trả (dòng giữ, số dòng bỏ).

    Dùng cho sổ lệnh: bảng giá chỉ cần sổ mới nhất của mỗi mã, các bản cũ hơn trong cùng một
    khối không đổi kết quả. Dòng không tìm thấy topic được giữ nguyên để tầng chuẩn hóa đếm.
    """
    last: dict[object, int] = {}
    for index, line in enumerate(lines):
        match = _TOPIC.search(line)
        last[match.group(1) if match else index] = index
    keep = sorted(last.values())
    return [lines[i] for i in keep], len(lines) - len(keep)


def _parse(line: str) -> tuple[dict, datetime] | None:
    try:
        row = json.loads(line)
        return row["frame"], datetime.fromisoformat(row["recv"])
    except (ValueError, KeyError, TypeError):
        return None  # dòng hỏng (tắt máy giữa chừng): tầng chuẩn hóa đếm ở report


def _rows(folder: Path, kind: str) -> Iterator[tuple[str, int, dict, datetime]]:
    rank = KINDS.index(kind)
    for line in iter_lines(folder, kind):
        parsed = _parse(line)
        if parsed is not None:
            yield parsed[1].isoformat(), rank, parsed[0], parsed[1]


def iter_folder_events(folder: Path, normalizer: SsiNormalizer) -> Iterator[object]:
    """Như normalize_folder nhưng trả lần lượt (không giữ cả ngày trong bộ nhớ, ~1 triệu tin).

    Đầu tiên là giá tham chiếu/trần/sàn đúng ngày lấy từ danh mục REST `masterdata.json`
    (luồng WebSocket không gửi `market.<mã>`, xem từ điển dữ liệu), rồi tới các tin đã chuẩn hóa
    theo đúng thứ tự giờ nhận (trộn các loại tin).
    """
    normalizer.load_masterdata(refdata.load(Path(folder)))
    for snap in normalizer.snapshots():
        if snap.info is not None:
            yield snap.info
    merged = heapq.merge(*(_rows(Path(folder), kind) for kind in KINDS), key=lambda r: r[:2])
    for _, _, frame, received in merged:
        yield from normalizer.feed(frame, received)


def normalize_folder(folder: Path, trading_date: date,
                     normalizer: SsiNormalizer | None = None) -> tuple[SsiNormalizer, list]:
    """Chuẩn hóa cả một ngày đã ghi, theo đúng thứ tự giờ nhận (trộn các loại tin)."""
    normalizer = normalizer or SsiNormalizer(trading_date)
    return normalizer, list(iter_folder_events(folder, normalizer))


@dataclass
class _Tail:
    """Trạng thái đọc nối tiếp của một ngày."""

    day: date
    normalizer: SsiNormalizer
    offsets: dict[str, int] = field(default_factory=dict)
    broken_lines: int = 0
    superseded_quotes: int = 0  # sổ lệnh cũ bỏ qua vì đã có bản mới hơn trong cùng khối
    reference_mtime: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


class SsiRecorderSource(RecorderSource):
    key = "ssi"
    name = "SSI (bộ ghi)"

    _tails: dict[Path, _Tail] = {}
    _tails_lock = threading.Lock()

    def __init__(self, raw_root: Path = RAW_ROOT, status_path: Path | None = None,
                 now_fn=now_vn) -> None:
        super().__init__(status_path or Path(raw_root) / "status.json")
        self._root = Path(raw_root)
        self._now = now_fn

    def _tail(self) -> _Tail:
        today = self._now().date()
        with self._tails_lock:
            tail = self._tails.get(self._root)
            if tail is None or tail.day != today:
                tail = _Tail(today, SsiNormalizer(today))
                self._tails[self._root] = tail
        return tail

    def _load_reference(self, tail: _Tail, folder: Path) -> None:
        """Nạp (lại) danh mục REST khi file masterdata.json mới xuất hiện hoặc được thay."""
        try:
            mtime = refdata.path_for(folder).stat().st_mtime
        except OSError:
            return
        if mtime != tail.reference_mtime:
            tail.reference_mtime = mtime
            tail.normalizer.load_masterdata(refdata.load(folder))

    def _read_new(self, tail: _Tail) -> None:
        folder = self._root / tail.day.isoformat()
        self._load_reference(tail, folder)
        for kind in KINDS:
            plain = folder / f"{kind}.jsonl"
            if not plain.exists():
                continue
            offset = tail.offsets.get(kind, 0)
            if plain.stat().st_size < offset:
                offset = 0  # bộ ghi vừa xoay file (nén cuốn chiếu): file mới, đọc từ đầu
            with open(plain, "rb") as handle:
                while True:
                    handle.seek(offset)
                    chunk = handle.read(CHUNK_BYTES)
                    end = chunk.rfind(b"\n") + 1  # chỉ lấy tới dòng hoàn chỉnh cuối cùng
                    if end == 0:
                        break
                    offset += end
                    lines = chunk[:end].splitlines()
                    if kind == "quote":
                        lines, skipped = latest_per_topic(lines)
                        tail.superseded_quotes += skipped
                    for raw_line in lines:
                        parsed = _parse(raw_line.decode("utf-8", errors="replace"))
                        if parsed is None:
                            if raw_line.strip():
                                tail.broken_lines += 1
                            continue
                        tail.normalizer.feed(*parsed)
                    if len(chunk) < CHUNK_BYTES:
                        break
            tail.offsets[kind] = offset

    def refresh(self) -> SsiNormalizer:
        tail = self._tail()
        with tail.lock:
            self._read_new(tail)
        return tail.normalizer

    def snapshots(self) -> list[SymbolSnapshot]:
        return self.refresh().snapshots()

    def indices(self) -> list[IndexSnapshot]:
        return self.refresh().indices()

    def session(self, exchange: Exchange) -> SessionStatus | None:
        return self.refresh().session(exchange)

    def recent_trades(self, symbol: str) -> list[Trade]:
        return self.refresh().recent_trades(symbol)

    def price_history(self, symbol: str) -> list[tuple[datetime, int]]:
        return self.refresh().price_history(symbol)

    def quality(self) -> dict:
        tail = self._tail()
        report = tail.normalizer.report.as_dict()
        report["dropped"]["dong_hong"] = tail.broken_lines
        report["notes"]["so_lenh_cu_bo_qua"] = tail.superseded_quotes
        return report


register_source("ssi", SsiRecorderSource)
