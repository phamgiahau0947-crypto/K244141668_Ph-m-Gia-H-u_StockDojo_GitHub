"""Số liệu cho tab Lưu trữ: các phiên dữ liệu thô đang có, số phiên giữ lại, phiên nào sẽ bị xóa.

Chỉ đọc thư mục data/raw và ghi file cài đặt data/cai_dat_luu_tru.json. KHÔNG xóa gì: việc xóa do bộ ghi
tự động làm ở lần chạy kế tiếp (src/ssi_api/auto.py, prune_old_sessions), theo đúng phép tính prune_plan
dùng ở đây, nên trang xem trước và bộ ghi luôn khớp nhau.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from src.ssi_api import auto

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"
SETTINGS_PATH = ROOT / "data" / auto.SETTINGS_FILE


@dataclass(frozen=True)
class StoredDay:
    day: date
    size_bytes: int
    is_session: bool     # được tính là một phiên (có tin bảng giá/khớp lệnh, đã nén xong)
    doomed: bool         # sẽ bị xóa ở lần chạy kế tiếp của bộ ghi nếu giữ số phiên đang xét


def _size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def current_keep() -> int | None:
    return auto.load_keep_sessions(SETTINGS_PATH)


def overview(now: datetime, keep: int | None) -> list[StoredDay]:
    """Mọi thư mục ngày đã ghi xong trong data/raw, mới nhất trước, kèm cờ sẽ bị xóa nếu giữ `keep` phiên."""
    sessions, doomed = auto.prune_plan(RAW_DIR, now, keep)
    session_set, doomed_set = set(sessions), {day for day, _ in doomed}
    days = []
    for day, folder in auto._day_folders(RAW_DIR):
        if day == now.date() and not auto.day_finished(now):
            continue  # ngày đang ghi dở: không tính, không bao giờ bị xóa
        days.append(StoredDay(day, _size(folder), day in session_set, day in doomed_set))
    return sorted(days, key=lambda d: d.day, reverse=True)


def save_keep(keep: int, now: datetime) -> None:
    auto.save_keep_sessions(SETTINGS_PATH, keep, now)
