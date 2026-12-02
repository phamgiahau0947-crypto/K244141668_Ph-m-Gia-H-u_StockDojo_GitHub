"""Bật dịch vụ PHÒNG PHÁT LẠI: phát lại các phiên HOSE đã ghi lên bảng điện.

    .venv\\Scripts\\python scripts\\phat_lai.py            Chạy, có cửa sổ log
    .venv\\Scripts\\pythonw scripts\\phat_lai.py           Chạy ẩn (nút trên tab Phát lại gọi cách này)
    .venv\\Scripts\\python scripts\\phat_lai.py --stop     Dừng dịch vụ đang chạy

Không cần khóa SSI: chỉ đọc dữ liệu đã ghi ở data/raw/ (và mẫu data_sample/raw/ nếu data/raw đã xóa
phiên đó). Tài khoản phát lại lưu riêng ở data/accounts/replay/, vị trí phòng ở data/accounts/replay/phong.json.
Tự dừng khi 10 phút không ai mở bảng điện phát lại (tự tạm dừng sau 1 phút). Chi tiết: src/ssi_api/replay_hub.py.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data.raw_store import now_vn  # noqa: E402
from src.ssi_api import auto, live_hub, replay_hub  # noqa: E402

LOCK = ROOT / "data" / "replay_hub.lock"
ROOTS = [(ROOT / "data" / "raw", "data"), (ROOT / "data_sample" / "raw", "data_sample")]
STATE = ROOT / "data" / "accounts" / "replay" / "phong.json"


def attach_desks(hub, room) -> None:
    """Gắn các tài khoản phát lại (nhiều tài khoản như bảng điện trực tiếp) vào phòng. Ghép ở đây để ssi_api không import app.

    Mã chưa có giá khớp trên bảng điện phát lại (giữa hai phiên, vừa quay về mốc) định giá bằng giá đóng cửa
    đã lưu của phiên đã đóng cửa trước giờ phát lại (TradingDesk.close_cutoff): giá đóng cửa của chính ngày
    đang phát chỉ được dùng từ 15:00, trước đó là thông tin tương lai."""
    from src.app.accounts import DeskGroup  # noqa: PLC0415
    from src.app.trading_desk import ACCOUNTS_DIR, MARKET_DIR  # noqa: PLC0415
    from src.finance.account import AccountMode  # noqa: PLC0415
    def open_group():
        return DeskGroup(hub, ACCOUNTS_DIR, now_fn=room.now, market_dir=MARKET_DIR, mode=AccountMode.REPLAY,
                         replay_info=room.replay_info)

    holder = {"group": open_group()}
    clocks = [d.account.snapshot().updated_at for d in holder["group"].desks.values()]
    room.ensure_after(max((c for c in clocks if c is not None), default=None))
    hub.attach(holder["group"])

    def reload() -> None:
        """Về phiên trước: file tài khoản vừa được trả về mốc đầu phiên, mở lại từ file."""
        holder["group"] = open_group()
        hub.attach(holder["group"])

    room.flush_accounts = lambda: holder["group"].save_all()
    room.reload_accounts = reload


def main() -> None:
    parser = argparse.ArgumentParser(description="Dịch vụ phòng phát lại")
    parser.add_argument("--port", type=int, default=replay_hub.REPLAY_PORT)
    parser.add_argument("--stop", action="store_true", help="dừng dịch vụ đang chạy")
    args = parser.parse_args()
    if args.stop:
        print("Đã gửi lệnh dừng." if live_hub.request_stop(args.port) else "Không có dịch vụ nào đang chạy.")
        return

    folder = ROOT / "data" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(folder / f"phat_lai_{now_vn():%Y%m%d}.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    log = logging.getLogger("phat_lai")
    try:
        with auto.single_instance(LOCK):
            asyncio.run(replay_hub.serve(ROOTS, STATE, port=args.port, attach=attach_desks))
    except auto.AlreadyRunning:
        log.info("Phòng phát lại đã chạy sẵn")
    except Exception:  # chạy ẩn: ghi đủ nguyên nhân vào log
        log.exception("Phòng phát lại lỗi")
        sys.exit(1)


if __name__ == "__main__":
    main()
