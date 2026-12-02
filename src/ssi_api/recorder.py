"""Bộ ghi dữ liệu thị trường từ WebSocket SSI.

An toàn: chỉ lấy token KHÔNG OTP và chỉ đăng ký kênh dữ liệu thị trường (channel DATA).
Không import module Trading, không đăng ký kênh lệnh hay tài sản.

Token SSI chỉ sống khoảng 15 phút. SDK tự đổi token bằng cách kết nối lại rồi đăng ký lại,
nên mỗi lần đổi có thể hở một khoảng ngắn. Mọi lần đổi trạng thái kết nối đều được ghi vào
status.json và log để sau này đánh giá dữ liệu có bị hở không.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time as systime
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from typing import Any

from ssi_sdk import AsyncAuth, AsyncStream, Config
from ssi_sdk.enums import Board

from src.data.raw_store import ROLL_SECONDS, RawStore, RollingCompressor, now_vn
from src.ssi_api.refdata import USER_AGENT, fast_cycle, tag_stream

logger = logging.getLogger("recorder")

INDICES = ["VNINDEX", "VN30", "HNXINDEX", "HNX30", "UPCOMINDEX"]
BOARDS = [Board.HOSE, Board.HNX, Board.UPCOM]
# Chỉ số thuộc sàn nào: ghi một sàn thì chỉ đăng ký chỉ số của sàn đó.
INDEX_BOARD = {"VNINDEX": Board.HOSE, "VN30": Board.HOSE, "HNXINDEX": Board.HNX,
               "HNX30": Board.HNX, "UPCOMINDEX": Board.UPCOM}
TICK_SECONDS = 1.0
RETRY_SECONDS = 30
SILENCE_WARNING_SECONDS = 120
# Khung giờ để cảnh báo im lặng. Sẽ thay bằng bộ quy định phiên của từng sàn.
SESSIONS = ((time(9, 0), time(11, 30)), (time(13, 0), time(14, 45)))


@dataclass
class Target:
    """Phạm vi ghi. symbols có mã thì chỉ ghi các mã đó; rỗng thì ghi toàn bộ các sàn trong boards.

    Bộ ghi tự động chỉ ghi HOSE để dữ liệu nhẹ hơn; mặc định ở đây
    giữ cả 3 sàn để lệnh chạy tay cũ không đổi nghĩa.
    """

    symbols: list[str] = field(default_factory=list)
    boards: list[Board] = field(default_factory=lambda: list(BOARDS))
    # Nhận thêm tin để chụp cuối phiên nhưng chỉ lưu thô phần observer.keep() cho phép
    # (src/ssi_api/eod.py). None = lưu mọi tin như trước.
    observer: Any = None

    def indices(self) -> list[str]:
        return [code for code in INDICES if INDEX_BOARD[code] in self.boards]


@dataclass
class Status:
    """Trạng thái bộ ghi; giao diện sẽ đọc file này để hiện thời điểm cập nhật và kết nối."""

    started_at: str = ""
    state: str = "starting"
    last_message_at: str | None = None
    reconnects: int = 0
    session_restarts: int = 0
    last_error: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    note: str | None = None  # ghi chú cho người xem, ví dụ "Chờ tới 12:55 mới ghi"

    def write(self, path: Path) -> bool:
        """Ghi qua file tạm để nơi đọc không bao giờ thấy file dở dang.

        Trên Windows, os.replace báo PermissionError nếu đúng lúc đó tiến trình khác (giao diện)
        đang mở status.json để đọc. 09/11/2026 lỗi này làm ngắt cả phiên ghi, mất ~40 giây dữ
        liệu. File trạng thái chỉ để hiển thị nên thử lại vài lần rồi bỏ qua, không ném lỗi.
        """
        temp = path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(self.__dict__, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        except OSError:
            return False
        for attempt in range(5):
            try:
                os.replace(temp, path)
                return True
            except PermissionError:
                systime.sleep(0.02 * (attempt + 1))
            except OSError:
                break
        return False  # lần ghi sau (1 giây nữa) sẽ thử lại


# Loại tin chứng tỏ sàn đang có phiên. Không tính "market" (cờ trạng thái có thể vẫn gửi ngày nghỉ)
# và "ack" (chỉ là xác nhận đăng ký).
MARKET_KINDS = ("trade", "quote", "index")


class NoSession(Exception):
    """Đã đăng ký kênh thành công nhưng quá lâu không có tin thị trường: coi là ngày nghỉ."""


def looks_like_no_session(counts: dict[str, int], moment: datetime,
                          no_session_after: datetime | None) -> bool:
    """Chỉ kết luận khi đã kết nối được (có ack) — mất mạng thì không coi là ngày nghỉ."""
    if no_session_after is None or moment < no_session_after:
        return False
    if not counts.get("ack"):
        return False
    return not any(counts.get(kind) for kind in MARKET_KINDS)


def in_session(moment: datetime) -> bool:
    if moment.weekday() >= 5:
        return False
    return any(start <= moment.time() <= end for start, end in SESSIONS)


def is_silent(moment: datetime, last_message: datetime | None, started: datetime) -> bool:
    """Trong giờ giao dịch mà không có thông điệp quá lâu thì coi là đáng ngờ."""
    if not in_session(moment):
        return False
    return (moment - (last_message or started)).total_seconds() > SILENCE_WARNING_SECONDS


async def _subscribe(stream: Any, target: Target) -> None:
    await stream.subscribe_market_flag()
    indices = target.indices()
    if indices:
        await stream.subscribe_index_summary(indices)
    if target.symbols:
        await stream.subscribe_symbol(target.symbols)
    else:
        await stream.subscribe_board(target.boards)


def _stop(should_stop: Callable[[], bool] | None) -> bool:
    return should_stop is not None and should_stop()


async def _session(
    config: Config,
    store: RawStore,
    status: Status,
    status_path: Path,
    target: Target,
    deadline: datetime,
    no_session_after: datetime | None = None,
    roller: RollingCompressor | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> None:
    """Một phiên kết nối, chạy tới hạn dừng, khi SDK báo không tự nối lại được,
    hoặc khi người dùng bấm Dừng ở tab Lưu trữ (should_stop trả True, xét mỗi giây)."""
    failed = asyncio.Event()
    started = now_vn()
    last_message: list[datetime | None] = [None]
    warned = [False]

    def on_frame(frame: dict[str, Any]) -> None:
        received = now_vn()
        observer = target.observer
        if observer is not None:
            observer.observe(frame, received)
            if not observer.keep(frame):  # tin sàn không lưu thô (HNX, UPCoM): chỉ dùng chụp cuối phiên
                status.counts["khong_luu"] = status.counts.get("khong_luu", 0) + 1
                last_message[0] = received
                status.last_message_at = received.isoformat()
                return
        kind = store.append(frame, received)
        status.counts[kind] = status.counts.get(kind, 0) + 1
        if kind != "ack":
            last_message[0] = received
            status.last_message_at = received.isoformat()

    def on_connection(event: Any) -> None:
        status.state = event.state
        status.reconnects = max(status.reconnects, event.reconnect_count)
        # Chỉ ghi tên lỗi: nội dung lỗi mạng có thể chứa địa chỉ kết nối.
        status.last_error = type(event.error).__name__ if event.error else status.last_error
        logger.info("Kết nối: %s (đã nối lại %s lần)", event.state, event.reconnect_count)
        if event.state == "failed":
            failed.set()

    async with AsyncAuth(config) as auth:
        await auth.authenticate()
        async with AsyncStream(auth) as client:
            stream = client.streaming
            stream.on_connection = on_connection
            # Dùng cổng nội bộ của SDK để nhận khung tin GỐC: on_data đổi sang đối tượng
            # của SDK nên có thể mất trường lạ. Vì vậy requirements.txt khóa ssi-sdk==3.3.2.
            stream._ws.on("DATA", on_frame)  # pylint: disable=protected-access
            tag_stream(stream)
            fast_cycle(stream)  # đổi token ~14 phút/lần không hở 10 giây dữ liệu
            await stream.connect()
            await _subscribe(stream, target)
            logger.info("Đã đăng ký: %s", await stream.list_subscription())
            while now_vn() < deadline and not failed.is_set() and not _stop(should_stop):
                await asyncio.sleep(TICK_SECONDS)
                store.flush()
                status.write(status_path)
                moment = now_vn()
                if roller is not None:
                    roller.tick(moment)  # Xoay file 30 phút/lần, nén ở luồng riêng
                if target.observer is not None:
                    try:
                        target.observer.tick(moment)
                    except Exception:  # pylint: disable=broad-exception-caught
                        logger.exception("Lỗi khi lưu ảnh chụp cuối phiên")
                silent = is_silent(moment, last_message[0], started)
                if silent and not warned[0]:
                    logger.warning("Đang trong giờ giao dịch nhưng không có dữ liệu mới")
                warned[0] = silent
                if looks_like_no_session(status.counts, moment, no_session_after):
                    raise NoSession


async def record(
    api_key: str, api_secret: str, root: Path, target: Target, deadline: datetime,
    no_session_after: datetime | None = None,
    roll_seconds: float | None = ROLL_SECONDS,
    should_stop: Callable[[], bool] | None = None,
) -> Status:
    """Ghi dữ liệu tới hạn dừng; lỗi nào cũng thử lại, không để chương trình tự chết.

    no_session_after: nếu tới mốc này đã đăng ký được mà chưa có tin thị trường nào thì dừng
    với state="no_session" (ngày lễ). None thì không kiểm tra (chạy tay).
    roll_seconds: chu kỳ nén cuốn chiếu; None thì chỉ nén khi hết ngày như trước.
    should_stop: hàm hỏi "người dùng đã bấm Dừng chưa"; True thì đóng kết nối, ghi nốt phần đệm rồi thoát.
    """
    config = Config(api_key=api_key, api_secret=api_secret, log_level="WARNING",
                    user_agent=USER_AGENT)
    store = RawStore(root, source="ssi")
    roller = RollingCompressor(store, roll_seconds) if roll_seconds else None
    status = Status(started_at=now_vn().isoformat())
    status_path = root / "status.json"
    root.mkdir(parents=True, exist_ok=True)
    try:
        while now_vn() < deadline and not _stop(should_stop):
            try:
                await _session(config, store, status, status_path, target, deadline,
                               no_session_after, roller, should_stop)
            except NoSession:
                status.state = "no_session"
                status.note = "Hôm nay sàn không có phiên giao dịch"
                break
            except Exception as exc:  # pylint: disable=broad-exception-caught
                status.state = "error"
                status.last_error = type(exc).__name__
                logger.error("Phiên kết nối lỗi: %s", type(exc).__name__)
            if now_vn() >= deadline or _stop(should_stop):
                break
            status.session_restarts += 1
            status.write(status_path)
            logger.info("Thử kết nối lại sau %s giây", RETRY_SECONDS)
            for _ in range(RETRY_SECONDS):  # chờ từng giây để bấm Dừng thì thoát ngay
                if _stop(should_stop):
                    break
                await asyncio.sleep(1)
    finally:
        if status.state != "no_session":
            status.state = "stopped"
        if target.observer is not None:
            try:
                target.observer.close()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Lỗi khi lưu ảnh chụp cuối phiên")
        store.close()
        if roller is not None:
            roller.wait()  # nén cuốn chiếu dở thì chờ xong, rồi mới nén phần còn lại / thoát
        status.write(status_path)
    return status
