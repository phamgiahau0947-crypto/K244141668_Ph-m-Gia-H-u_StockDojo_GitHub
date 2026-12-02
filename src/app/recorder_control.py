"""Bật/tắt bộ ghi SSI từ tab Lưu trữ (thay cho Task Scheduler).

Hai cách thu, đều chạy scripts/auto_recorder.py thành tiến trình nền tách khỏi Streamlit, nên đóng tab
hay tắt app thì bộ ghi vẫn chạy:
- Tự động thu theo lịch (ô tick): `auto_recorder.py --daemon`, ngày nào cũng thu 08:50–11:35 và
  12:55–15:05, tới khi bỏ tick. Tắt máy thì tiến trình mất theo; lần sau mở app, ensure_auto() thấy ô
  vẫn tick sẽ bật lại.
- Thu hôm nay (nút bấm, khi không tick): `auto_recorder.py`, thu các khung còn lại của hôm nay rồi thoát.

Dừng = tạo file data/recorder.stop; bộ ghi thấy thì đóng kết nối, ghi nốt phần đệm, thoát. Dữ liệu đã thu
giữ nguyên. Biết bộ ghi có chạy không bằng khóa data/recorder.lock (bộ ghi giữ khóa suốt lúc chạy; tiến
trình chết thì hệ điều hành tự nhả khóa, nên không bao giờ báo "đang chạy" sai).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.ssi_api import auto

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SETTINGS = DATA / "cai_dat_bo_ghi.json"     # {"auto": bool, "changed_at": iso} — trang ghi
STATE = DATA / "bo_ghi_trang_thai.json"     # chế độ, giờ thu — bộ ghi ghi (scripts/auto_recorder.py)
STOP = DATA / "recorder.stop"
LOCK = DATA / "recorder.lock"
SCRIPT = ROOT / "scripts" / "auto_recorder.py"

MODE_AUTO = "tu_dong"
MODE_TODAY = "hom_nay"


@dataclass(frozen=True)
class RecorderStatus:
    auto_on: bool                 # ô "Tự động thu theo lịch" đang tick
    auto_changed_at: str | None   # lần cuối tick / bỏ tick
    running: bool                 # có tiến trình bộ ghi đang chạy
    stopping: bool                # đã yêu cầu dừng, bộ ghi đang đóng kết nối
    mode: str | None              # tu_dong / hom_nay (của lần chạy gần nhất)
    started_at: str | None        # tiến trình bắt đầu
    record_start: str | None      # lần thu (kết nối SSI) gần nhất bắt đầu
    record_end: str | None        # ... kết thúc (None khi đang thu)
    ended_at: str | None          # tiến trình kết thúc
    end_reason: str | None        # done / no_session / stopped / error


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def auto_enabled() -> bool:
    """Ô tick đang bật? Chưa có file cài đặt thì coi là tắt (không gì tự chạy)."""
    return _read_json(SETTINGS).get("auto") is True


def is_running() -> bool:
    """Thử giữ khóa trong tích tắc: giữ được nghĩa là không có bộ ghi nào chạy.
    Bộ ghi khởi động thử khóa nhiều lần (auto_recorder.acquire_lock) nên lần thử này không làm nó thoát."""
    try:
        with auto.single_instance(LOCK):
            return False
    except auto.AlreadyRunning:
        return True


def status() -> RecorderStatus:
    settings, state = _read_json(SETTINGS), _read_json(STATE)
    running = is_running()
    return RecorderStatus(
        auto_on=settings.get("auto") is True,
        auto_changed_at=settings.get("changed_at"),
        running=running,
        stopping=running and STOP.exists(),
        mode=state.get("mode"),
        started_at=state.get("started_at"),
        record_start=state.get("record_start"),
        record_end=state.get("record_end"),
        ended_at=None if running else state.get("ended_at"),
        end_reason=None if running else state.get("end_reason"),
    )


def _spawn(daemon: bool) -> None:
    """Chạy bộ ghi ẩn, tách khỏi Streamlit (giống cách tab Bảng điện bật dịch vụ xem trực tiếp)."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw if pythonw.exists() else sys.executable)
    flags, extra = 0, {}
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        extra["start_new_session"] = True
    args = [exe, str(SCRIPT)] + (["--daemon"] if daemon else [])
    subprocess.Popen(args, cwd=str(ROOT), creationflags=flags, close_fds=True,  # noqa: S603
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **extra)


def start(mode: str) -> bool:
    """Bật bộ ghi theo chế độ. Đang có bộ ghi chạy thì không bật thêm (mỗi khóa SSI một kết nối)."""
    if is_running():
        return False
    STOP.unlink(missing_ok=True)
    _spawn(daemon=(mode == MODE_AUTO))
    return True


def wait_running(timeout: float = 6.0, step: float = 0.5) -> bool:
    """Chờ tiến trình vừa bật giữ được khóa (để trang hiện đúng "Đang chạy" ngay sau khi bấm)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_running():
            return True
        time.sleep(step)
    return is_running()


def request_stop() -> None:
    """Yêu cầu bộ ghi đang chạy dừng (thoát trong vài giây, giữ dữ liệu đã thu)."""
    if is_running():
        STOP.parent.mkdir(parents=True, exist_ok=True)
        STOP.touch()


def set_auto(on: bool, now: datetime) -> str:
    """Tick / bỏ tick "Tự động thu theo lịch". Trả câu báo cho giao diện."""
    _write_json(SETTINGS, {"auto": on, "changed_at": now.isoformat()})
    if not on:
        if is_running() and _read_json(STATE).get("mode") == MODE_AUTO:
            request_stop()
            return "Đã tắt tự động thu. Bộ ghi đang dừng, phần đã thu được giữ nguyên."
        return "Đã tắt tự động thu."
    if is_running():
        if _read_json(STATE).get("mode") == MODE_AUTO:
            return "Bộ ghi tự động đã đang chạy."
        # Đang "thu hôm nay": cho dừng rồi bật chế độ tự động (dữ liệu nối tiếp vào cùng thư mục ngày).
        request_stop()
        if not wait_stopped():
            return ("Lượt thu hôm nay chưa dừng kịp; mở lại tab Lưu trữ sau ít giây, "
                    "trang sẽ tự bật chế độ tự động.")
    start(MODE_AUTO)
    return "Đã bật tự động thu theo lịch."


def wait_stopped(timeout: float = 30.0, step: float = 0.5) -> bool:
    """Chờ bộ ghi đã được yêu cầu dừng thoát hẳn (đóng kết nối, ghi nốt phần đệm)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_running():
            return True
        time.sleep(step)
    return not is_running()


def ensure_auto() -> bool:
    """Gọi mỗi lần mở app: ô đang tick mà không có bộ ghi nào chạy (vd. vừa khởi động lại máy) thì bật lại.
    Trả True nếu vừa bật."""
    if not auto_enabled() or is_running():
        return False
    return start(MODE_AUTO)
