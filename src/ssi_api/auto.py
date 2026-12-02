"""Bộ ghi tự động: tự chạy theo giờ phiên.

Bật/tắt ở tab Lưu trữ (src/app/recorder_control.py), không dùng Task Scheduler:
- "Tự động thu theo lịch": tiến trình nền chạy run_daily, ngày nào cũng gọi run, tới khi bỏ tick.
- "Thu hôm nay": tiến trình nền chạy run một lần cho hôm nay rồi thoát.
Trong một ngày, run tự xem giờ:

    08:50–11:35  ghi (8:50 để lấy giá tham chiếu/trần/sàn trước ATO 9:00)
    11:35–12:55  ngắt kết nối, chờ (nghỉ trưa)
    12:55–15:05  ghi (gồm ATC, PLO của HNX và giá đóng cửa)
    sau 15:05    nén dữ liệu trong ngày rồi thoát
    thứ Bảy, CN  chỉ nén bù ngày cũ rồi thoát

Ngày lễ không cần lịch trước: nếu đã kết nối và đăng ký được mà 30 phút (tính từ 9:00 hoặc
từ lúc bật máy, lấy mốc muộn hơn) không có tin khớp lệnh/bảng giá/chỉ số nào, coi hôm đó
không có phiên, ghi dấu "no_session" và không ghi nữa trong ngày.

Thời gian chờ luôn so với đồng hồ thật theo từng đoạn ngắn, nên máy ngủ rồi thức dậy
vẫn bắt đúng giờ.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import shutil
import time as systime
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

from src.data.raw_store import SUMMARY_FILE, compress_day, has_uncompressed, now_vn
from src.ssi_api.recorder import Status, Target

logger = logging.getLogger("auto_recorder")

WINDOWS = ((time(8, 50), time(11, 35)), (time(12, 55), time(15, 5)))
NO_SESSION_FROM = time(9, 0)
NO_SESSION_AFTER = timedelta(minutes=30)
WAIT_STEP_SECONDS = 30
STOP_CHECK_SECONDS = 2  # lúc chờ, cứ chừng này giây xem người dùng đã bấm Dừng chưa
NO_SESSION_FILE = "no_session.json"


# ---------- Lịch ghi ----------

def _at(day: date, clock: time, like: datetime) -> datetime:
    return datetime.combine(day, clock, tzinfo=like.tzinfo)


def current_window(moment: datetime) -> tuple[datetime, datetime] | None:
    """Khung ghi đang mở lúc này (gồm đầu, không gồm cuối), hoặc None."""
    if moment.weekday() >= 5:
        return None
    for start, end in WINDOWS:
        if start <= moment.time() < end:
            return _at(moment.date(), start, moment), _at(moment.date(), end, moment)
    return None


def next_window_start(moment: datetime) -> datetime | None:
    """Giờ bắt đầu khung ghi kế tiếp TRONG CÙNG NGÀY, hoặc None nếu hôm nay hết khung."""
    if moment.weekday() >= 5:
        return None
    for start, _ in WINDOWS:
        if moment.time() < start:
            return _at(moment.date(), start, moment)
    return None


def day_finished(moment: datetime) -> bool:
    """Hôm nay không còn gì để ghi: cuối tuần hoặc đã qua khung cuối."""
    return moment.weekday() >= 5 or moment.time() >= WINDOWS[-1][1]


def next_day_start(moment: datetime) -> datetime:
    """Đầu khung ghi đầu tiên của ngày thứ Hai–Sáu kế tiếp (sau hôm nay)."""
    day = moment.date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return _at(day, WINDOWS[0][0], moment)


def no_session_deadline(started: datetime) -> datetime:
    """Mốc kết luận "không có phiên" nếu tới lúc đó vẫn chưa có tin thị trường."""
    return max(started, _at(started.date(), NO_SESSION_FROM, started)) + NO_SESSION_AFTER


# ---------- Nén dữ liệu các ngày đã xong ----------

def _day_folders(root: Path) -> Iterator[tuple[date, Path]]:
    if not root.exists():
        return
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        try:
            day = date.fromisoformat(folder.name)
        except ValueError:
            continue
        yield day, folder


def compress_finished_days(root: Path, now: datetime) -> dict[str, dict]:
    """Nén mọi ngày trước hôm nay, và cả hôm nay nếu đã hết khung ghi.

    Chỉ gọi khi đang giữ khóa một tiến trình, để không nén file đang được ghi.
    """
    done: dict[str, dict] = {}
    for day, folder in _day_folders(root):
        if day > now.date() or (day == now.date() and not day_finished(now)):
            continue
        if not has_uncompressed(folder):
            continue
        summary = compress_day(folder)
        done[day.isoformat()] = summary
        raw = sum(s["raw_bytes"] for s in summary.values())
        packed = sum(s["compressed_bytes"] for s in summary.values())
        logger.info("Đã nén %s: %s byte -> %s byte", day, raw, packed)
    return done


# ---------- Chỉ giữ N phiên gần nhất ----------

# Số phiên dữ liệu thô giữ lại. Người dùng chọn số này ở tab Lưu trữ (1–15 phiên, lưu trong
# data/cai_dat_luu_tru.json); KEEP_SESSIONS chỉ là mặc định khi chưa có file cài đặt hoặc file hỏng.
# Lịch sử: 18/11 chốt 5; 22/11 tạm tắt xóa (None) để thu thêm phiên 23–27/11.
MIN_KEEP_SESSIONS = 1
MAX_KEEP_SESSIONS = 15
KEEP_SESSIONS: int | None = MAX_KEEP_SESSIONS
SETTINGS_FILE = "cai_dat_luu_tru.json"
SESSION_KINDS = ("quote", "trade")


def valid_keep_sessions(value: object) -> int | None:
    """Số phiên hợp lệ (số nguyên MIN–MAX) hoặc None nếu không hợp lệ."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if MIN_KEEP_SESSIONS <= value <= MAX_KEEP_SESSIONS else None


def load_keep_sessions(path: Path) -> int | None:
    """Đọc số phiên giữ lại từ file cài đặt; chưa có file, file hỏng hoặc số ngoài 1–15 thì dùng KEEP_SESSIONS."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return KEEP_SESSIONS
    except (OSError, ValueError):
        logger.warning("File cài đặt lưu trữ %s đọc không được, dùng mặc định %s phiên", path, KEEP_SESSIONS)
        return KEEP_SESSIONS
    keep = valid_keep_sessions(data.get("keep_sessions")) if isinstance(data, dict) else None
    if keep is None:
        logger.warning("Số phiên trong %s không hợp lệ, dùng mặc định %s phiên", path, KEEP_SESSIONS)
        return KEEP_SESSIONS
    return keep


def save_keep_sessions(path: Path, keep: int, moment: datetime) -> None:
    """Ghi số phiên giữ lại (1–15). Ghi ra file tạm rồi thay, để bộ ghi không đọc phải file viết dở."""
    if valid_keep_sessions(keep) is None:
        raise ValueError(f"Số phiên phải là số nguyên từ {MIN_KEEP_SESSIONS} tới {MAX_KEEP_SESSIONS}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"keep_sessions": keep, "updated_at": moment.isoformat()},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def is_session_day(folder: Path) -> bool:
    """Ngày có phiên thật: đã nén xong, summary.json có tin bảng giá/khớp lệnh, không bị đánh dấu nghỉ."""
    if (folder / NO_SESSION_FILE).exists() or has_uncompressed(folder):
        return False
    try:
        summary = json.loads((folder / SUMMARY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(summary, dict) and any(
        isinstance(summary.get(k), dict) and int(summary[k].get("lines") or 0) > 0 for k in SESSION_KINDS)


def prune_plan(root: Path, now: datetime, keep: int | None) -> tuple[list[date], list[tuple[date, Path]]]:
    """Không xóa gì, chỉ tính: (các ngày có phiên đã ghi xong, các thư mục ngày sẽ bị xóa nếu giữ `keep` phiên).
    Tab Lưu trữ dùng để xem trước; prune_old_sessions dùng để xóa thật, nên hai bên luôn khớp."""
    finished = [(day, folder) for day, folder in _day_folders(root)
                if day < now.date() or (day == now.date() and day_finished(now))]
    sessions = [day for day, folder in finished if is_session_day(folder)]
    if not keep or keep < 1 or len(sessions) <= keep:
        return sessions, []
    oldest_kept = sessions[-keep]
    return sessions, [(day, folder) for day, folder in finished if day < oldest_kept]


def prune_old_sessions(root: Path, now: datetime, keep: int | None = KEEP_SESSIONS,
                       derived_dirs: tuple[Path, ...] = ()) -> list[str]:
    """Giữ đúng `keep` phiên đã ghi xong gần nhất trong data/raw: có phiên thứ keep+1 (đã nén xong)
    thì xóa phiên cũ nhất, cùng mọi thư mục ngày cũ hơn nó (ngày thử, ngày nghỉ). Ngày đang ghi dở không
    tính và không bao giờ bị xóa. `derived_dirs`: thư mục có file dẫn xuất theo ngày (data/normalized:
    <ngày>.sqlite…) cũng xóa theo. Không đụng ảnh chụp cuối phiên, giá ngày, tài khoản, bằng chứng khớp.
    keep là None hoặc < 1: giữ hết, không xóa gì.
    """
    sessions, doomed = prune_plan(root, now, keep)
    if not doomed:
        return []
    oldest_kept = sessions[-keep]
    removed: list[str] = []
    for day, folder in doomed:
        shutil.rmtree(folder)
        for extra in derived_dirs:
            for path in Path(extra).glob(f"{day.isoformat()}*"):
                if path.is_file():
                    path.unlink()
        removed.append(day.isoformat())
    if removed:
        logger.info("Giữ %d phiên gần nhất (%s → %s); đã xóa dữ liệu thô: %s",
                    keep, oldest_kept, sessions[-1], ", ".join(removed))
    return removed


# ---------- Đánh dấu ngày không có phiên ----------

def no_session_marked(root: Path, day: date) -> bool:
    return (root / day.isoformat() / NO_SESSION_FILE).exists()


def mark_no_session(root: Path, moment: datetime) -> None:
    folder = root / moment.date().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / NO_SESSION_FILE).write_text(
        json.dumps({"marked_at": moment.isoformat(),
                    "reason": "Đã đăng ký kênh nhưng 30 phút không có tin thị trường"},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ---------- Trạng thái cho giao diện ----------

def write_waiting(status_path: Path, state: str, note: str) -> None:
    """Cập nhật status.json khi đang chờ, giữ lại giờ tin cuối để giao diện còn hiện."""
    try:
        old = json.loads(status_path.read_text(encoding="utf-8"))
        if not isinstance(old, dict):
            old = {}
    except (FileNotFoundError, json.JSONDecodeError):
        old = {}
    status = Status(
        started_at=str(old.get("started_at") or ""),
        state=state,
        last_message_at=old.get("last_message_at"),
        reconnects=int(old.get("reconnects") or 0),
        session_restarts=int(old.get("session_restarts") or 0),
        last_error=old.get("last_error"),
        counts=old.get("counts") if isinstance(old.get("counts"), dict) else {},
        note=note,
    )
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status.write(status_path)


# ---------- Một tiến trình duy nhất, giữ máy không ngủ ----------

class AlreadyRunning(RuntimeError):
    """Đã có một bộ ghi khác đang chạy (mỗi khóa SSI chỉ có 1 phiên kết nối)."""


@contextmanager
def single_instance(lock_path: Path) -> Iterator[None]:
    """Khóa file; tiến trình chết thì hệ điều hành tự nhả khóa."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")  # noqa: SIM115
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise AlreadyRunning("Đã có bộ ghi khác đang chạy") from exc
    try:
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        handle.close()


_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake(on: bool) -> None:
    """Không cho Windows tự ngủ khi đang ghi. Gập máy/nhấn nút ngủ thì vẫn ngủ."""
    if os.name != "nt":
        return
    flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except (AttributeError, OSError):
        logger.warning("Không đặt được chế độ giữ máy thức")


# ---------- Vòng chạy chính ----------

RecordFn = Callable[..., Awaitable[Status]]


def run(
    *,
    api_key: str,
    api_secret: str,
    root: Path,
    target: Target,
    record_fn: RecordFn,
    now_fn: Callable[[], datetime] = now_vn,
    sleep_fn: Callable[[float], None] = systime.sleep,
    reference_fn: Callable[[Path, datetime], object] | None = None,
    keep_sessions: int | None = None,
    derived_dirs: tuple[Path, ...] = (),
    should_stop: Callable[[], bool] | None = None,
) -> str:
    """Chạy tới khi hôm nay hết việc. Trả lý do thoát (để log và kiểm thử).

    reference_fn(thư_mục_ngày, bây_giờ) được gọi đầu mỗi khung ghi để lấy danh mục mã và giá
    tham chiếu (src/ssi_api/refdata.py). Lỗi của nó không được làm dừng bộ ghi.
    keep_sessions: chỉ giữ chừng ấy phiên gần nhất (xóa sau khi phiên mới nén xong); None = giữ hết.
    should_stop: người dùng bấm Dừng ở tab Lưu trữ thì trả True; khi đó thoát với lý do "stopped",
    phần đã ghi được giữ nguyên.
    """
    status_path = root / "status.json"
    stopped = should_stop or (lambda: False)
    while True:
        if stopped():
            logger.info("Người dùng yêu cầu dừng")
            return "stopped"
        now = now_fn()
        compress_finished_days(root, now)
        if keep_sessions:
            try:
                prune_old_sessions(root, now, keep_sessions, derived_dirs)
            except OSError:
                logger.exception("Không xóa được dữ liệu phiên cũ")
        if day_finished(now):
            logger.info("Hôm nay không còn khung ghi (%s)", now.strftime("%a %H:%M"))
            return "done"
        if no_session_marked(root, now.date()):
            logger.info("Hôm nay đã xác định không có phiên, không ghi")
            return "no_session"

        window = current_window(now)
        if window is None:
            start = next_window_start(now)
            if start is None:  # không xảy ra vì day_finished đã chặn, để an toàn
                return "done"
            note = f"Chờ tới {start:%H:%M} mới ghi"
            logger.info(note)
            keep_awake(False)
            while now_fn() < start and not stopped():
                write_waiting(status_path, "waiting", note)
                remaining = (start - now_fn()).total_seconds()
                sleep_fn(max(0.0, min(STOP_CHECK_SECONDS if should_stop else WAIT_STEP_SECONDS,
                                      remaining)))
            continue

        _, end = window
        logger.info("Ghi từ %s tới %s", now.strftime("%H:%M"), end.strftime("%H:%M"))
        keep_awake(True)
        if reference_fn is not None:
            try:
                reference_fn(root / now.date().isoformat(), now)
            except Exception:  # danh mục chỉ để hiển thị; thiếu thì vẫn ghi tin gốc
                logger.exception("Lỗi khi lấy danh mục mã")
        extra = {"should_stop": should_stop} if should_stop else {}
        try:
            status = asyncio.run(record_fn(
                api_key, api_secret, root, target, end,
                no_session_after=no_session_deadline(now), **extra,
            ))
        finally:
            keep_awake(False)
        if status.state == "no_session":
            mark_no_session(root, now_fn())
            logger.info("Không thấy tin thị trường sau 30 phút: coi hôm nay không có phiên")
            return "no_session"


def run_daily(
    run_day: Callable[[], str],
    *,
    should_stop: Callable[[], bool],
    now_fn: Callable[[], datetime] = now_vn,
    sleep_fn: Callable[[float], None] = systime.sleep,
    max_days: int | None = None,
) -> str:
    """Chế độ "Tự động thu theo lịch": ngày nào cũng gọi run_day (tức run cho hôm nay), xong thì ngủ tới
    08:50 ngày làm việc kế tiếp, lặp lại tới khi người dùng bỏ tick (should_stop trả True).
    max_days chỉ dùng cho kiểm thử (giới hạn số ngày để vòng lặp dừng)."""
    days = 0
    while not should_stop():
        reason = run_day()
        days += 1
        if reason == "stopped" or should_stop():
            return "stopped"
        if max_days is not None and days >= max_days:
            return reason
        start = next_day_start(now_fn())
        logger.info("Xong hôm nay (%s); chờ tới %s", reason, start.strftime("%d/%m %H:%M"))
        while now_fn() < start and not should_stop():
            remaining = (start - now_fn()).total_seconds()
            sleep_fn(max(0.0, min(STOP_CHECK_SECONDS, remaining)))
    return "stopped"
