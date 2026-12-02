"""Giá theo ngày qua SSI REST: mở/cao/thấp/đóng cửa, KL, GT của từng mã và chỉ số.

Chỉ đọc dữ liệu thị trường (token không OTP, GET `securitiesSummary`). Không dùng module Trading.
Kết quả lưu vào `src.data.market_store.DailyPrices` (data/thi_truong/gia_ngay.csv).

Kiểm tra 17/11/2026 00:05: `securitiesSummary` theo mã trả từng ngày; theo rổ chỉ số (`index=`) chỉ trả
dòng của CHÍNH chỉ số (không trả các mã trong rổ) — dùng cách đó để lấy VN-Index. Vì vậy không lấy được
cả sàn trong một lần gọi: chỉ lấy cho các mã cần (đang giữ, đang xem biểu đồ).

Giới hạn gọi: header SSI báo 20; mỗi lần gọi cách nhau PAUSE giây. Mã đã có giá của ngày cần thì không
gọi lại; mã gọi rồi mà chưa có (ví dụ SSI chưa cập nhật ngay sau 15:00) thì RETRY_SECONDS sau mới thử lại.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from src.data.market_store import DailyBar, DailyPrices, last_finished_day
from src.data.raw_store import now_vn
from src.ssi_api.refdata import USER_AGENT

logger = logging.getLogger("daily")

INDEX_CODES = {"VNINDEX", "VN30", "HNXINDEX", "HNX30", "UPCOMINDEX"}
PAUSE = 0.4
RETRY_SECONDS = 30 * 60
HISTORY_DAYS = 120  # biểu đồ nến ngày: khoảng 4 tháng
_attempts: dict[str, float] = {}
_lock = threading.Lock()


def _price(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def to_bars(rows: Iterable[Any], fetched_at: str) -> list[DailyBar]:
    """SecuritiesSummary của ssi-sdk → DailyBar. Bỏ dòng thiếu ngày hoặc giá đóng cửa."""
    bars = []
    for r in rows:
        text = str(getattr(r, "trading_date", "") or "")
        day = None
        for fmt in ("%Y/%m/%d", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                day = datetime.strptime(text[:10], fmt).date()
                break
            except ValueError:
                continue
        close = _price(getattr(r, "close_price", None))
        if day is None or close is None or not getattr(r, "symbol", ""):
            continue
        volume = getattr(r, "total_match", None)
        bars.append(DailyBar(day, str(r.symbol), _price(getattr(r, "open_price", None)),
                             _price(getattr(r, "high_price", None)), _price(getattr(r, "low_price", None)),
                             close, int(volume) if volume else None,
                             _price(getattr(r, "total_match_value", None)), "ssi_rest_summary", fetched_at))
    return bars


async def _fetch(api_key: str, api_secret: str, symbols: list[str], start: date, end: date) -> list[Any]:
    from ssi_sdk import AsyncAuth, AsyncData, Config  # noqa: PLC0415
    config = Config(api_key=api_key, api_secret=api_secret, log_level="WARNING", user_agent=USER_AGENT)
    rows: list[Any] = []
    a, b = start.strftime("%Y/%m/%d"), end.strftime("%Y/%m/%d")
    async with AsyncAuth(config) as auth:
        await auth.authenticate()
        market = AsyncData(auth).market_data
        for i, symbol in enumerate(symbols):
            if i:
                await asyncio.sleep(PAUSE)
            try:
                if symbol in INDEX_CODES:
                    rows += await market.get_securities_summary_by_index_historical(symbol, a, b)
                else:
                    rows += await market.get_securities_summary_historical(symbol, a, b)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.warning("Không lấy được giá ngày của %s: %s", symbol, type(exc).__name__)
    return rows


def fetch_bars(api_key: str, api_secret: str, symbols: list[str], start: date, end: date) -> list[DailyBar]:
    """Gọi SSI (chặn tới khi xong). Lỗi mạng/token thì ghi log và trả rỗng, không ném."""
    if not symbols:
        return []
    try:
        rows = asyncio.run(_fetch(api_key, api_secret, symbols, start, end))
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning("Không lấy được giá ngày từ SSI: %s", type(exc).__name__)
        return []
    return to_bars(rows, now_vn().isoformat())


def ensure_closes(store: DailyPrices, symbols: Iterable[str], api_key: str, api_secret: str,
                  now: datetime | None = None, fetch=fetch_bars, days_back: int = 10) -> int:
    """Lấy giá đóng cửa ngày giao dịch gần nhất đã xong cho các mã còn thiếu. Trả số dòng mới.

    Mã đã có giá của ngày đó thì bỏ qua; mã vừa thử mà chưa có thì chờ RETRY_SECONDS.
    """
    now = now or now_vn()
    wanted = last_finished_day(now)
    clock = time.monotonic()
    with _lock:
        missing = sorted({s for s in symbols if s and not store.has(s, wanted)
                          and clock - _attempts.get(s, -RETRY_SECONDS - 1) > RETRY_SECONDS})
        for s in missing:
            _attempts[s] = clock
    if not missing:
        return 0
    bars = fetch(api_key, api_secret, missing, wanted - timedelta(days=days_back), wanted)
    added = store.upsert(bars)
    logger.info("Giá đóng cửa %s: hỏi %d mã, thêm %d dòng", wanted, len(missing), added)
    return added


def ensure_range(store: DailyPrices, symbols: Iterable[str], start: date, api_key: str, api_secret: str,
                 now: datetime | None = None, fetch=fetch_bars, days_back: int = 10) -> int:
    """Giá đóng cửa từng ngày từ `start` tới ngày giao dịch gần nhất đã xong cho các
    mã (đã giao dịch, VN-Index). Mã đã có giá ngày cuối và có giá từ trước `start` thì không hỏi; lấy lùi
    thêm `days_back` ngày để có mốc VN-Index lúc bắt đầu. Hỏi rồi chưa có thì RETRY_SECONDS sau mới thử.
    Trả số dòng mới."""
    now = now or now_vn()
    wanted = last_finished_day(now)
    if start > wanted:
        return 0  # mới bắt đầu hôm nay, phiên chưa xong: chưa có giá đóng cửa nào để lấy
    first = start - timedelta(days=days_back)
    clock = time.monotonic()
    with _lock:
        missing = []
        for s in sorted({s for s in symbols if s}):
            bars = store.bars(s)
            covered = store.has(s, wanted) and bars and bars[0].day < start
            key = f"khoang:{s}"
            if not covered and clock - _attempts.get(key, -RETRY_SECONDS - 1) > RETRY_SECONDS:
                _attempts[key] = clock
                missing.append(s)
    if not missing:
        return 0
    added = store.upsert(fetch(api_key, api_secret, missing, first, wanted))
    logger.info("Giá ngày %s → %s: hỏi %d mã, thêm %d dòng", first, wanted, len(missing), added)
    return added


def ensure_history(store: DailyPrices, symbol: str, api_key: str, api_secret: str,
                   now: datetime | None = None, fetch=fetch_bars) -> list[DailyBar]:
    """Giá ngày khoảng HISTORY_DAYS cho biểu đồ nến của một mã; chỉ gọi SSI khi thiếu ngày gần nhất
    hoặc chưa có đủ lịch sử."""
    now = now or now_vn()
    wanted = last_finished_day(now)
    bars = store.bars(symbol)
    start = wanted - timedelta(days=HISTORY_DAYS)
    enough = bars and bars[0].day <= start + timedelta(days=7)
    clock = time.monotonic()
    key = f"lich_su:{symbol}"
    with _lock:
        stale = not (enough and store.has(symbol, wanted))
        allowed = clock - _attempts.get(key, -RETRY_SECONDS - 1) > RETRY_SECONDS
        if stale and allowed:
            _attempts[key] = clock
    if stale and allowed:
        store.upsert(fetch(api_key, api_secret, [symbol], start, wanted))
        bars = store.bars(symbol)
    return [b for b in bars if b.day >= start]
