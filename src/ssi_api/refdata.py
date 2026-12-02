"""Danh mục mã và giá tham chiếu/trần/sàn trong ngày, lấy qua SSI REST `masterdata`.

Lý do (dữ liệu thật 09/11/2026): luồng WebSocket không gửi tin `market.<mã>` nào trong lúc ghi,
chỉ có `market.FLAG`. Không có tin đó thì bộ chuẩn hóa không biết mã thuộc sàn nào và không có
trần/sàn/tham chiếu, nên bảng giá rỗng. `masterdata` trả đủ các trường này cho khoảng 2.000 mã.

Chỉ đọc dữ liệu thị trường: một POST lấy token (không OTP), còn lại là GET `masterdata`.
Không in và không ghi token ra file. Kết quả lưu nguyên văn ở `data/raw/<ngày>/masterdata.json`
để phát lại và chuẩn hóa lại được.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger("refdata")

BASE_URL = "https://api.ssi.com.vn"
FILE_NAME = "masterdata.json"
PAGE_SIZE = 1000
TIMEOUT = 20
PAUSE = 0.5  # header X-RATELIMIT-LIMIT trả 20; giữ khoảng cách cho chắc
MAX_PAGES = 20

# User-Agent ghi đúng tên ứng dụng, dùng cho MỌI lời gọi SSI (REST ở đây và Config của ssi-sdk).
# Từ 10/11/2026 ~14:21, tường lửa Cloudflare của SSI trả 403 "Blocked - SSI" cho User-Agent mặc định
# của requests/httpx và cho User-Agent giả Chrome mặc định của ssi-sdk; User-Agent định danh ứng dụng
# thì được qua (kiểm tra 21:37–21:39). Không giả làm trình duyệt.
USER_AGENT = "StockDojo/1.0 (do-an-hoc-thuat; ssi-sdk/3.3.2)"


def tag_stream(stream: Any) -> None:
    """Gắn USER_AGENT vào header mở WebSocket của ssi-sdk.

    `Config.user_agent` chỉ áp cho REST; lúc mở WebSocket SDK chỉ gửi Content-Type/Accept nên thư viện
    websockets tự gửi "Python/x websockets/y", bị Cloudflare của SSI trả 403 và SDK báo
    AuthenticationError. `_ws._headers` là thuộc tính nội bộ của ssi-sdk 3.3.2 (đã khóa phiên bản).
    """
    headers = getattr(getattr(stream, "_ws", None), "_headers", None)
    if isinstance(headers, dict):
        headers["User-Agent"] = USER_AGENT
    else:
        logger.warning("Không gắn được User-Agent cho WebSocket SSI (ssi-sdk đổi cấu trúc?)")


_CLOSING_IN_BACKGROUND: set = set()  # giữ tham chiếu để tác vụ đóng nền không bị thu gom giữa chừng


async def _close_quietly(connection: Any) -> None:
    try:
        await connection.close()
    except Exception:  # pylint: disable=broad-exception-caught
        logger.debug("Lỗi khi đóng kết nối SSI cũ (bỏ qua)", exc_info=True)


def fast_cycle(stream: Any) -> None:
    """Đổi token không làm mất ~10 giây dữ liệu: đóng kết nối cũ ở nền, mở kết nối mới ngay.

    Đo trên dữ liệu thật 18/11/2026: ssi-sdk đổi token ~14 phút/lần (sớm 60 giây trước hạn). Nó
    `await` đóng kết nối cũ rồi mới mở kết nối mới; khi máy chủ SSI không trả lời bắt tay đóng, thư
    viện websockets chờ hết `close_timeout` = 10 giây → 6/17 lần trong ngày hở đúng 10,0 giây dữ liệu
    (các lần khác hở ~1,6–2,9 giây). Ở đây thay `_close_connection` của RIÊNG đối tượng này: lúc đổi
    token thì chỉ tách kết nối cũ ra và đóng ở tác vụ nền; lúc dừng hẳn (`_closing`) vẫn đóng như cũ.
    `_close_connection`, `_connection`, `_closing` là phần nội bộ của ssi-sdk 3.3.2 (đã khóa phiên bản,
    có kiểm thử `test_fast_cycle_dung_dung_cho_cua_ssi_sdk_3_3_2`).
    """
    ws = getattr(stream, "_ws", None)
    if ws is None or not all(hasattr(ws, name) for name in ("_close_connection", "_connection", "_closing")):
        logger.warning("Không vá được cách đổi token của WebSocket SSI (ssi-sdk đổi cấu trúc?)")
        return

    async def close_connection() -> None:
        connection, ws._connection = ws._connection, None  # pylint: disable=protected-access
        if connection is None:
            return
        if ws._closing:  # pylint: disable=protected-access
            await _close_quietly(connection)  # dừng hẳn: đóng tử tế như SDK
            return
        import asyncio  # noqa: PLC0415
        task = asyncio.get_running_loop().create_task(_close_quietly(connection))
        _CLOSING_IN_BACKGROUND.add(task)
        task.add_done_callback(_CLOSING_IN_BACKGROUND.discard)

    ws._close_connection = close_connection  # pylint: disable=protected-access


class RefDataError(Exception):
    """Không lấy được danh mục (mạng, token, phản hồi lạ). Nội dung không chứa token."""


def _token(api_key: str, api_secret: str, session: Any) -> str:
    response = session.post(f"{BASE_URL}/api/v3/auth/token",
                            json={"apiKey": api_key, "apiSecret": api_secret},
                            headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    body = response.json() if response.ok else {}
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    token = data.get("accessToken") if isinstance(data, dict) else None
    if not token:
        raise RefDataError(f"Không lấy được token REST (HTTP {response.status_code})")
    return token


def fetch_masterdata(api_key: str, api_secret: str, session: Any = None,
                     sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Toàn bộ dòng `masterdata` (mọi trang)."""
    session = session or requests.Session()
    try:
        headers = {"Authorization": f"Bearer {_token(api_key, api_secret, session)}",
                   "User-Agent": USER_AGENT}
        rows: list[dict] = []
        page = 1
        while page <= MAX_PAGES:
            sleep(PAUSE)
            response = session.get(f"{BASE_URL}/api/v3/data/masterdata", headers=headers,
                                   params={"pageIndex": page, "pageSize": PAGE_SIZE},
                                   timeout=TIMEOUT)
            if not response.ok:
                raise RefDataError(f"masterdata trang {page}: HTTP {response.status_code}")
            body = response.json()
            data = body.get("data")
            if not isinstance(data, list):
                raise RefDataError(f"masterdata trang {page}: thiếu danh sách data")
            rows.extend(item for item in data if isinstance(item, dict))
            if page >= int(body.get("pagesCount") or 1) or not data:
                break
            page += 1
    except requests.RequestException as exc:
        raise RefDataError(f"Không kết nối được SSI REST ({type(exc).__name__})") from None
    except ValueError:
        raise RefDataError("Phản hồi REST không phải JSON") from None
    return rows


def path_for(folder: Path) -> Path:
    return Path(folder) / FILE_NAME


def save(folder: Path, rows: list[dict], fetched_at: str) -> Path:
    """Ghi qua file tạm để nơi đọc không thấy file dở."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = path_for(folder)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps({"fetched_at": fetched_at, "source": "ssi_rest_masterdata",
                                "rows": rows}, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, target)
    return target


def load(folder: Path) -> list[dict]:
    """Các dòng đã lưu; không có file hoặc file hỏng thì trả rỗng."""
    try:
        payload = json.loads(path_for(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = payload.get("rows") if isinstance(payload, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def ensure_today(api_key: str, api_secret: str, folder: Path, day: date, now_iso: str,
                 fetch: Callable[..., list[dict]] = fetch_masterdata) -> bool:
    """Lấy danh mục nếu hôm nay chưa có bản đúng ngày. Lỗi thì ghi log và trả False, không ném."""
    wanted = day.strftime("%Y/%m/%d")
    existing = load(folder)
    if existing and any(row.get("tradingDate") == wanted for row in existing):
        return True
    try:
        rows = fetch(api_key, api_secret)
    except RefDataError as exc:
        logger.warning("Không lấy được danh mục mã: %s", exc)
        return False
    dates = {row.get("tradingDate") for row in rows}
    if wanted not in dates:
        logger.warning("Danh mục mã chưa phải của ngày %s (thấy %s)", wanted, sorted(map(str, dates))[:3])
    save(folder, rows, now_iso)
    logger.info("Đã lưu danh mục %d mã", len(rows))
    return wanted in dates
