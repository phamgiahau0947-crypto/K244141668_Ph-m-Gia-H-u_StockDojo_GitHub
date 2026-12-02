"""Bật dịch vụ xem trực tiếp bảng điện SSI (không lưu dữ liệu thị trường).

    .venv\\Scripts\\python scripts\\xem_truc_tiep.py            Chạy, có cửa sổ log
    .venv\\Scripts\\pythonw scripts\\xem_truc_tiep.py           Chạy ẩn (nút "Bật" trên giao diện gọi cách này)
    .venv\\Scripts\\python scripts\\xem_truc_tiep.py --stop     Dừng dịch vụ đang chạy

Tự dừng sau 15:05, hoặc khi 10 phút không có ai mở bảng điện. Chi tiết: src/ssi_api/live_hub.py.
Log ngắn (chỉ trạng thái kết nối, không có dữ liệu giá): data/logs/live_hub_<ngày>.log.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from src.data.raw_store import now_vn  # noqa: E402
from src.ssi_api import auto, live_hub  # noqa: E402

LOCK = ROOT / "data" / "live_hub.lock"
def attach_desk(hub) -> None:
    """Gắn các bàn giao dịch giả lập (nhiều tài khoản) vào dịch vụ. Ghép ở đây để ssi_api
    không import app."""
    from src.app.accounts import DeskGroup  # noqa: PLC0415
    from src.app.trading_desk import ACCOUNTS_DIR  # noqa: PLC0415
    hub.attach(DeskGroup(hub, ACCOUNTS_DIR, market_dir=MARKET))
SETTINGS = ROOT / "data" / "live_hub_settings.json"  # cài đặt hiển thị, không phải dữ liệu
MARKET = ROOT / "data" / "thi_truong"  # Ảnh chụp cuối phiên, giá theo ngày


def main() -> None:
    parser = argparse.ArgumentParser(description="Dịch vụ xem trực tiếp bảng điện SSI")
    parser.add_argument("--port", type=int, default=live_hub.DEFAULT_PORT)
    parser.add_argument("--stop", action="store_true", help="dừng dịch vụ đang chạy")
    args = parser.parse_args()
    if args.stop:
        print("Đã gửi lệnh dừng." if live_hub.request_stop(args.port) else "Không có dịch vụ nào đang chạy.")
        return

    folder = ROOT / "data" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(folder / f"live_hub_{now_vn():%Y%m%d}.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore", "websockets"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    log = logging.getLogger("xem_truc_tiep")

    load_dotenv(ROOT / ".env")
    api_key = os.getenv("SSI_API_KEY", "").strip()
    api_secret = os.getenv("SSI_API_SECRET", "").strip()
    if not api_key or not api_secret:
        log.error("Thiếu SSI_API_KEY hoặc SSI_API_SECRET trong file .env")
        sys.exit(1)
    try:
        with auto.single_instance(LOCK):
            asyncio.run(live_hub.serve(api_key, api_secret, port=args.port,
                                       settings_path=SETTINGS, attach=attach_desk,
                                       market_dir=MARKET, raw_root=ROOT / "data" / "raw"))
    except auto.AlreadyRunning:
        log.info("Dịch vụ xem trực tiếp đã chạy sẵn")
    except Exception:  # chạy ẩn: ghi đủ nguyên nhân vào log
        log.exception("Dịch vụ xem trực tiếp lỗi")
        sys.exit(1)


if __name__ == "__main__":
    main()
