"""Bộ ghi SSI chạy nền, do tab Lưu trữ bật/tắt (src/app/recorder_control.py). Không dùng Task Scheduler.

    pythonw scripts/auto_recorder.py            Thu hôm nay: ghi các khung giờ còn lại của hôm nay rồi thoát
    pythonw scripts/auto_recorder.py --daemon   Tự động thu theo lịch: ngày nào cũng ghi, tới khi bỏ tick
    python  scripts/auto_recorder.py --plan     Chỉ in ra bây giờ sẽ làm gì, không kết nối

Dừng: tab Lưu trữ tạo file data/recorder.stop; bộ ghi thấy file đó thì đóng kết nối, ghi nốt phần đệm
và thoát (dữ liệu đã thu được giữ nguyên). Lịch ghi và cách nhận ra ngày nghỉ: xem src/ssi_api/auto.py.
Log: data/logs/auto_recorder_<ngày>.log. Trạng thái cho giao diện: data/raw/status.json (kết nối) và
data/bo_ghi_trang_thai.json (chế độ, giờ bắt đầu/kết thúc thu).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from ssi_sdk.enums import Board  # noqa: E402

from src.data.raw_store import now_vn  # noqa: E402
from src.ssi_api import auto, refdata  # noqa: E402
from src.ssi_api.eod import EodSnapshotter  # noqa: E402
from src.ssi_api.recorder import BOARDS, INDEX_BOARD, Target, record  # noqa: E402

DATA = ROOT / "data"
RAW = DATA / "raw"
MARKET = DATA / "thi_truong"  # ảnh chụp cuối phiên, giá theo ngày
LOCK = DATA / "recorder.lock"
STOP = DATA / "recorder.stop"          # tab Lưu trữ tạo file này khi bấm Dừng / bỏ tick
STATE = DATA / "bo_ghi_trang_thai.json"  # bộ ghi tự ghi, tab Lưu trữ đọc
SETTINGS = DATA / auto.SETTINGS_FILE   # số phiên giữ lại, chọn ở tab Lưu trữ
LOCK_TRIES = 10                        # tab Lưu trữ thử khóa trong tích tắc để biết bộ ghi có chạy không

log = logging.getLogger("auto_recorder")
_file_handler: logging.Handler | None = None


def setup_logging() -> None:
    """Log ra file theo ngày; chế độ chạy nhiều ngày gọi lại mỗi ngày để sang file mới."""
    global _file_handler  # pylint: disable=global-statement
    folder = DATA / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if _file_handler is None:
        root.setLevel(logging.INFO)
        if sys.stderr is not None:  # pythonw không có cửa sổ, không có stderr
            root.addHandler(logging.StreamHandler())
        for noisy in ("httpx", "httpcore", "websockets"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    else:
        root.removeHandler(_file_handler)
        _file_handler.close()
    _file_handler = logging.FileHandler(folder / f"auto_recorder_{now_vn():%Y%m%d}.log", encoding="utf-8")
    _file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(_file_handler)
    for handler in root.handlers:
        handler.setFormatter(_file_handler.formatter)


def describe_plan() -> str:
    now = now_vn()
    if auto.day_finished(now):
        return f"{now:%a %d/%m %H:%M}: hôm nay hết khung ghi, chỉ nén dữ liệu ngày cũ rồi thoát."
    if auto.no_session_marked(RAW, now.date()):
        return "Hôm nay đã xác định không có phiên, sẽ thoát."
    window = auto.current_window(now)
    if window:
        return f"Đang trong khung ghi, sẽ ghi tới {window[1]:%H:%M}."
    return f"Ngoài khung ghi, sẽ chờ tới {auto.next_window_start(now):%H:%M}."


# ---------- File trạng thái cho tab Lưu trữ ----------

def update_state(**changes: object) -> None:
    """Ghi đè vài trường trong data/bo_ghi_trang_thai.json (ghi file tạm rồi thay để trang không đọc dở)."""
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    state.update(changes)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE)


def tracked_record(*args, **kwargs):
    """Gọi recorder.record, ghi lại giờ bắt đầu/kết thúc mỗi lần thu để tab Lưu trữ hiện."""
    async def runner():
        update_state(record_start=now_vn().isoformat(), record_end=None, state="dang_thu")
        try:
            return await record(*args, **kwargs)
        finally:
            update_state(record_end=now_vn().isoformat(), state="dang_chay")
    return runner()


def make_target(api_key: str, api_secret: str, boards: list[Board], symbols: list[str],
                no_eod: bool) -> Target:
    if no_eod:
        return Target(symbols, boards)
    # Nhận cả 3 sàn để chụp cuối phiên, nhưng chỉ lưu thô các sàn trong --boards.
    stored = tuple(b.value for b in boards)

    def refresh_reference(folder: Path, now) -> None:
        # Đầu khung ghi SSI có thể còn trả danh mục ngày trước: bộ chụp tự hỏi lại (src/ssi_api/eod.py).
        refdata.ensure_today(api_key, api_secret, folder, now.date(), now.isoformat())

    observer = EodSnapshotter(RAW, MARKET, stored,
                              tuple(code for code, board in INDEX_BOARD.items() if board in boards),
                              refresh=refresh_reference)
    return Target(symbols, list(BOARDS), observer=observer)


def acquire_lock():
    """Khóa một tiến trình. Thử vài lần vì tab Lưu trữ có thể đang giữ khóa trong tích tắc để kiểm tra."""
    for attempt in range(LOCK_TRIES):
        lock = auto.single_instance(LOCK)
        try:
            lock.__enter__()  # pylint: disable=unnecessary-dunder-call
            return lock
        except auto.AlreadyRunning:
            if attempt == LOCK_TRIES - 1:
                raise
            time.sleep(0.3)
    raise auto.AlreadyRunning("Đã có bộ ghi khác đang chạy")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bộ ghi SSI theo giờ phiên")
    parser.add_argument("--plan", action="store_true", help="chỉ in kế hoạch, không kết nối")
    parser.add_argument("--daemon", action="store_true",
                        help="tự động thu theo lịch mỗi ngày làm việc, tới khi bị yêu cầu dừng")
    parser.add_argument("--symbols", default="", help="chỉ ghi vài mã, cách nhau dấu phẩy")
    parser.add_argument("--boards", default="HOSE",
                        help="sàn LƯU THÔ, cách nhau dấu phẩy (mặc định HOSE)")
    parser.add_argument("--no-eod", action="store_true",
                        help="không chụp cuối phiên 3 sàn (khi đó chỉ đăng ký các sàn lưu thô)")
    args = parser.parse_args()
    if args.plan:
        print(describe_plan())
        return

    setup_logging()
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("SSI_API_KEY", "").strip()
    api_secret = os.getenv("SSI_API_SECRET", "").strip()
    if not api_key or not api_secret:
        log.error("Thiếu SSI_API_KEY hoặc SSI_API_SECRET trong file .env")
        sys.exit(1)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    try:
        boards = [Board(b.strip().upper()) for b in args.boards.split(",") if b.strip()]
    except ValueError:
        log.error("Sàn không hợp lệ: %s (chỉ nhận HOSE, HNX, UPCOM)", args.boards)
        sys.exit(1)
    mode = "tu_dong" if args.daemon else "hom_nay"

    def should_stop() -> bool:
        return STOP.exists()

    def reference(folder: Path, now) -> None:
        refdata.ensure_today(api_key, api_secret, folder, now.date(), now.isoformat())

    def run_today() -> str:
        setup_logging()  # chạy nhiều ngày: mỗi ngày một file log
        # Số phiên dữ liệu thô giữ lại: chọn ở tab Lưu trữ (1–15, từ 27/11/2026), đọc lại mỗi ngày.
        keep = auto.load_keep_sessions(SETTINGS)
        log.info("Giữ %s phiên dữ liệu thô gần nhất. %s", keep, describe_plan())
        target = make_target(api_key, api_secret, boards, symbols, args.no_eod)
        return auto.run(api_key=api_key, api_secret=api_secret, root=RAW,
                        target=target, record_fn=tracked_record, reference_fn=reference,
                        keep_sessions=keep, derived_dirs=(DATA / "normalized",),
                        should_stop=should_stop)

    try:
        lock = acquire_lock()
    except auto.AlreadyRunning:
        log.info("Đã có bộ ghi khác đang chạy, lần gọi này thoát")
        return
    reason = "error"
    try:
        update_state(mode=mode, pid=os.getpid(), started_at=now_vn().isoformat(), ended_at=None,
                     end_reason=None, state="dang_chay")
        log.info("Khởi động (%s). Lưu thô: %s; chụp cuối phiên: %s",
                 "tự động thu theo lịch" if args.daemon else "thu hôm nay",
                 ",".join(b.value for b in boards), "không" if args.no_eod else "3 sàn")
        if args.daemon:
            reason = auto.run_daily(run_today, should_stop=should_stop)
        else:
            reason = run_today()
        log.info("Kết thúc: %s", reason)
    except Exception:  # ghi đủ nguyên nhân vào log vì chạy ẩn không ai thấy màn hình
        log.exception("Bộ ghi lỗi")
        reason = "error"
        sys.exit(1)
    finally:
        update_state(ended_at=now_vn().isoformat(), end_reason=reason, state="da_dung", pid=None)
        if reason == "stopped":
            STOP.unlink(missing_ok=True)
        lock.__exit__(None, None, None)


if __name__ == "__main__":
    main()
