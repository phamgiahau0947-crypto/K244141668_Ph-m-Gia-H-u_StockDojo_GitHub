"""Trạng thái kết nối SSI của dịch vụ bảng điện, dùng cho dòng tiêu đề MỌI trang.

Cả ứng dụng chỉ còn một nguồn dữ liệu thị trường: dịch vụ xem trực tiếp (src/ssi_api/live_hub.py).
Trang hỏi dịch vụ qua `ws://127.0.0.1:<cổng>/desk` (yêu cầu "status"), không gọi SSI.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from src.data.schema import VN_TZ
from src.data.source import market_open
from src.ssi_api import live_hub

FRESH_SECONDS = 15  # có tin trong 15 giây gần nhất thì coi là "đang nhận dữ liệu"
# Khung đỏ "dữ liệu có thể đã cũ" chỉ hiện khi gián đoạn kéo dài quá mức này:
# rớt-nối lại vài giây (đổi mã truy cập SSI ~14 phút/lần, mạng chập chờn) chỉ đổi nhãn trạng thái.
# Chỉ là cách HIỂN THỊ: bộ khớp vẫn không dùng sổ lệnh cũ quá MAX_QUOTE_AGE (5 giây).
WARN_SECONDS = 60


@dataclass(frozen=True)
class LiveStatus:
    state: str               # off · connecting · live · idle · stale · error
    label: str               # chữ trên nhãn
    detail: str              # một câu giải thích cho người dùng
    last_update: datetime | None

    @property
    def running(self) -> bool:
        return self.state != "off"


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=VN_TZ)


def assess(running: bool, status: dict | None, now: datetime) -> LiveStatus:
    """Đổi trạng thái thô của dịch vụ thành nhãn cho người dùng. Hàm thuần, có kiểm thử."""
    if not running:
        return LiveStatus("off", "Chưa bật kết nối SSI",
                          "Bật ở tab Bảng điện (nút “Bật kết nối SSI”) để có giá thật.", None)
    status = status or {}
    last = _parse(status.get("last_message_at"))
    state = str(status.get("state") or "")
    if state in ("error", "failed"):
        error = status.get("last_error") or "không rõ"
        return LiveStatus("error", "Lỗi kết nối SSI",
                          f"SSI từ chối hoặc mất mạng ({error}); dịch vụ đang tự thử lại.", last)
    if state in ("starting", "connecting", ""):
        return LiveStatus("connecting", "Đang kết nối SSI", "Đang đăng nhập và đăng ký dữ liệu.", last)
    fresh = last is not None and 0 <= (now - last).total_seconds() <= FRESH_SECONDS
    if fresh:
        return LiveStatus("live", "Đang nhận dữ liệu", "Giá cập nhật theo thời gian thực từ SSI.", last)
    if state == "disconnected":
        return LiveStatus("stale", "Mất kết nối", "Đang tự nối lại; lệnh không khớp bằng giá cũ.", last)
    if market_open(now):
        return LiveStatus("stale", "Dữ liệu đứng",
                          "Đã kết nối nhưng chưa có tin mới trong giờ giao dịch.", last)
    return LiveStatus("idle", "Đã kết nối · ngoài giờ",
                      "Ngoài giờ giao dịch nên sàn không gửi giá mới.", last)


def fetch_raw(port: int = live_hub.DEFAULT_PORT, timeout: float = 2.0) -> dict | None:
    """Trạng thái thô từ dịch vụ; None nếu không hỏi được."""
    try:
        from websockets.sync.client import connect  # noqa: PLC0415
        with connect(f"ws://127.0.0.1:{port}/desk", open_timeout=timeout, max_size=2**20) as ws:
            ws.send(json.dumps({"type": "status", "req_id": 1}))
            while True:
                reply = json.loads(ws.recv(timeout=timeout))
                if reply.get("type") == "hub_status":
                    return reply.get("status")
    except Exception:  # pylint: disable=broad-exception-caught
        return None


def show_stale_warning(status: LiveStatus, now: datetime) -> bool:
    """Có hiện khung đỏ cảnh báo dữ liệu cũ không: chỉ khi mất kết nối/dữ liệu đứng/lỗi kéo dài
    quá WARN_SECONDS kể từ tin cuối (chưa từng có tin thì hiện ngay)."""
    if status.state not in ("stale", "error"):
        return False
    if status.last_update is None:
        return True
    return (now - status.last_update).total_seconds() > WARN_SECONDS


def current(now: datetime, port: int = live_hub.DEFAULT_PORT) -> LiveStatus:
    running = live_hub.is_running(port)
    return assess(running, fetch_raw(port) if running else None, now)
