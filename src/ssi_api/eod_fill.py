"""Bù giá cuối ngày qua SSI REST cho bảng điện ngoài giờ khi phiên ghi thiếu.

Vấn đề: ảnh chụp cuối phiên (`data/thi_truong/cuoi_phien/<ngày>.json`) chỉ lấy từ WebSocket trong lúc
bộ ghi/bảng điện chạy. Máy tắt giữa phiên (ví dụ 27/11 tắt 13:30) thì ảnh chụp dừng ở giờ đó, bảng điện
ngoài giờ hiện giá 13:30 thay vì giá đóng cửa.

Cách làm (tách khỏi bộ ghi): khi dịch vụ bảng điện mở ngoài giờ mà ảnh chụp đang hiện "lưu lần cuối
trước 15:00" (phiên ghi thiếu), dịch vụ chạy ngầm hỏi REST `securitiesSummary` từng mã:
- Bỏ chứng quyền. Mã có trong ảnh chụp hỏi trước (KL lớn trước), rồi tới mã chỉ có
  trong danh mục ngày đó (cổ phiếu, ETF; chỉ thêm dòng nếu mã có khớp trong ngày).
- Nghỉ PAUSE giây giữa hai lần hỏi (SDK còn tự giữ dưới giới hạn của SSI và tự chờ khi bị báo 429).
- Bấm mã trên bảng (khung chi tiết) thì mã đó được hỏi ngay sau mã đang hỏi.
- Mỗi mã có số thì sửa dòng trong ảnh chụp: giá khớp cuối = đóng cửa, mở/cao/thấp, tổng KL/GT khớp.
  **Không bù được 3 mức dư mua/bán** (REST không có sổ lệnh sau phiên): các ô này để trống.
- Lưu lại vào ảnh chụp mỗi SAVE_EVERY mã và khi dừng, kèm khóa `bu_rest` (mã đã bù, mã SSI không có
  số, đã xong chưa). Lần mở sau chỉ hỏi phần còn thiếu; xong rồi thì không hỏi lại.
- Chỉ chạy ngoài khung 08:45–15:10 thứ Hai–Sáu, để không đụng bộ ghi và phiên giao dịch.

Phần tính (needs_fill, plan, patch_row, EodFiller) không gọi mạng để kiểm thử được; ssi_fetcher() là
phần gọi SSI thật (chỉ đọc dữ liệu thị trường, không dùng module Trading).
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from src.data.market_store import FILL_KEY, write_eod
from src.data.raw_store import now_vn
from src.ssi_api.live_hub import COLS, EXCHANGES, security_kind

logger = logging.getLogger("eod_fill")

FULL_CLOSE = time(15, 0)          # ảnh chụp lưu lần cuối trước giờ này = phiên ghi thiếu
BUSY_FROM, BUSY_TO = time(8, 45), time(15, 10)  # không bù trong khung này (thứ Hai–Sáu)
PAUSE = 0.4
SAVE_EVERY = 50
MAX_ERRORS = 5                    # lỗi mạng/SSI liên tiếp thì tạm dừng, lần mở sau làm tiếp
SKIP_KINDS = {"chung_quyen"}
EXTRA_KINDS = {"co_phieu", "etf"}
SOURCE = "bu_rest"

_I = {c: i for i, c in enumerate(COLS)}
_LEVELS = ("b3", "bv3", "b2", "bv2", "b1", "bv1", "a1", "av1", "a2", "av2", "a3", "av3")


def eod_day(eod: dict | None) -> date | None:
    try:
        return date.fromisoformat(str(eod.get("trading_date"))) if eod else None
    except ValueError:
        return None


def is_quiet_time(now: datetime) -> bool:
    """Ngoài khung 08:45–15:10 thứ Hai–Sáu: được gọi REST bù dữ liệu."""
    return not (now.weekday() < 5 and BUSY_FROM <= now.time() < BUSY_TO)


def is_short(eod: dict | None) -> bool:
    """Ảnh chụp lưu lần cuối trước 15:00 của chính ngày đó (phiên ghi thiếu)."""
    day = eod_day(eod)
    try:
        saved = datetime.fromisoformat(str(eod.get("saved_at")))
    except (AttributeError, ValueError):
        return False
    return day is not None and (saved.date(), saved.time()) < (day, FULL_CLOSE)


def needs_fill(eod: dict | None, now: datetime) -> bool:
    """Có cần (và được phép lúc này) bù không: phiên ghi thiếu, chưa bù xong, phiên đó đã qua 15:10."""
    day = eod_day(eod)
    if day is None or not is_short(eod) or (eod.get(FILL_KEY) or {}).get("complete"):
        return False
    return (now.date(), now.time()) >= (day, BUSY_TO) and is_quiet_time(now)


def plan(eod: dict, extra: dict[str, dict] | None = None) -> list[str]:
    """Thứ tự mã cần hỏi (chưa bù, chưa biết là SSI không có số)."""
    info = eod.get(FILL_KEY) or {}
    skip = set(info.get("done", [])) | set(info.get("failed", []))
    rows = eod["rows"]
    have = [s for s in rows if security_kind(s) not in SKIP_KINDS and s not in skip]
    have.sort(key=lambda s: (-(rows[s][_I["vol"]] or 0), s))
    more = sorted(s for s in (extra or {})
                  if s not in rows and s not in skip and security_kind(s) in EXTRA_KINDS)
    return have + more


def _int(value: Any) -> int | None:
    try:
        number = round(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def summary_of(r: Any, day: date) -> dict | None:
    """SecuritiesSummary của ssi-sdk → số cần cho một dòng bảng điện; khác ngày hoặc thiếu giá thì None."""
    text = str(getattr(r, "trading_date", "") or "")[:10]
    for fmt in ("%Y/%m/%d", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            got = datetime.strptime(text, fmt).date()
            break
        except ValueError:
            got = None
    close = _int(getattr(r, "close_price", None))
    if got != day or close is None:
        return None
    return {"close": close, "open": _int(getattr(r, "open_price", None)),
            "high": _int(getattr(r, "high_price", None)), "low": _int(getattr(r, "low_price", None)),
            "volume": _int(getattr(r, "total_match", None)),
            "value": _int(getattr(r, "total_match_value", None))}


def patch_row(symbol: str, row: list | None, summary: dict | None, ref: dict | None = None) -> list | None:
    """Dòng bảng điện sau khi bù. Mã chưa có dòng thì dựng từ danh mục ngày đó (sàn, tham chiếu/trần/
    sàn) và chỉ khi trong ngày có khớp. Dư mua/bán để trống (REST không có)."""
    if not summary or not summary.get("close"):
        return None
    if row is None:
        board = str((ref or {}).get("board") or "").upper()
        if board not in EXCHANGES or not summary.get("volume"):
            return None
        row = [None] * len(COLS)
        row[_I["s"]], row[_I["ex"]] = symbol, board
        for col, key in (("ref", "refPrice"), ("ce", "ceiling"), ("fl", "floor")):
            row[_I[col]] = _int(ref.get(key))
    row = list(row)
    for col in _LEVELS:
        row[_I[col]] = None
    row[_I["p"]], row[_I["q"]] = summary["close"], None
    for col, key in (("o", "open"), ("h", "high"), ("l", "low"), ("vol", "volume"), ("val", "value")):
        if summary.get(key) is not None:
            row[_I[col]] = summary[key]
    return row


def status_of(eod: dict | None, state: str | None = None, total: int | None = None) -> dict | None:
    """Trạng thái gửi cho bảng điện (nhãn tiến độ). None: ảnh chụp không thiếu, không cần nhãn."""
    if not eod or not is_short(eod):
        return None
    info = eod.get(FILL_KEY) or {}
    done, failed = len(info.get("done", [])), len(info.get("failed", []))
    if state is None:
        state = "xong" if info.get("complete") else ("tam_dung" if info else "chua_bu")
    saved = str(eod.get("saved_at") or "")
    return {"day": eod.get("trading_date"), "state": state, "done": done, "failed": failed,
            "total": total if total is not None else info.get("total", done + failed),
            "recorded_to": saved[11:16]}


class EodFiller:
    """Bù một ảnh chụp (sửa thẳng dict `eod` mà bảng điện đang dùng)."""

    def __init__(self, eod: dict, market_dir: Path, extra: dict[str, dict] | None = None,
                 on_row: Callable[[str], None] | None = None,
                 on_status: Callable[[dict], None] | None = None,
                 now_fn: Callable[[], datetime] = now_vn) -> None:
        self.eod, self.market_dir = eod, Path(market_dir)
        self.extra = extra or {}
        self.on_row, self.on_status, self.now_fn = on_row, on_status, now_fn
        self.day = eod_day(eod)
        self.info = eod.setdefault(FILL_KEY, {})
        self.info.setdefault("done", [])
        self.info.setdefault("failed", [])
        self.queue: deque[str] = deque(plan(eod, self.extra))
        self.info["total"] = len(self.info["done"]) + len(self.info["failed"]) + len(self.queue)
        self.priority: deque[str] = deque()
        self.state = "dang_bu" if self.queue else "xong"
        self._unsaved = 0

    def prioritize(self, symbol: str) -> None:
        """Bấm mã trên bảng: hỏi mã này trước (nếu còn trong hàng chờ)."""
        if symbol in self.queue and symbol not in self.priority:
            self.priority.append(symbol)

    def next_symbol(self) -> str | None:
        while self.priority:
            symbol = self.priority.popleft()
            if symbol in self.queue:
                self.queue.remove(symbol)
                return symbol
        return self.queue.popleft() if self.queue else None

    def status(self) -> dict:
        return status_of(self.eod, self.state, self.info["total"]) or {}

    def record(self, symbol: str, summary: dict | None) -> bool:
        """Ghi kết quả một mã. True nếu dòng bảng điện đổi."""
        row = patch_row(symbol, self.eod["rows"].get(symbol), summary, self.extra.get(symbol))
        if row is None:
            self.info["failed"].append(symbol)
        else:
            self.eod["rows"][symbol] = row
            self.eod.setdefault("updated", {})[symbol] = f"{self.day.isoformat()}T15:00:00+07:00"
            self.info["done"].append(symbol)
        self._unsaved += 1
        if self._unsaved >= SAVE_EVERY:
            self.save()
        if row is not None and self.on_row is not None:
            self.on_row(symbol)
        if self.on_status is not None:
            self.on_status(self.status())
        return row is not None

    def save(self) -> None:
        if not self._unsaved and not self.info.get("complete"):
            return
        self.info["at"] = self.now_fn().isoformat()
        if SOURCE not in self.eod.setdefault("sources", []) and self.info["done"]:
            self.eod["sources"] = sorted(set(self.eod["sources"]) | {SOURCE})
        try:
            write_eod(self.market_dir, self.eod)
            self._unsaved = 0
        except OSError as exc:
            logger.warning("Không lưu được ảnh chụp đã bù: %s", exc)

    async def run(self, fetch: Callable[[str], Awaitable[dict | None]], stop: asyncio.Event,
                  pause: float = PAUSE) -> str:
        """Hỏi lần lượt tới khi hết mã, có lệnh dừng, vào giờ bận hoặc lỗi liên tiếp. Trả trạng thái."""
        errors = 0
        try:
            while not stop.is_set():
                if not is_quiet_time(self.now_fn()):
                    self.state = "tam_dung"
                    break
                symbol = self.next_symbol()
                if symbol is None:
                    self.state = "xong"
                    self.info["complete"] = True
                    break
                try:
                    summary = await fetch(symbol)
                    errors = 0
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    errors += 1
                    self.queue.appendleft(symbol)  # chưa hỏi được: lần sau hỏi lại
                    logger.warning("Bù %s lỗi (%d lần liên tiếp): %s", symbol, errors, type(exc).__name__)
                    if errors >= MAX_ERRORS:
                        self.state = "tam_dung"
                        break
                else:
                    self.record(symbol, summary)
                try:
                    await asyncio.wait_for(stop.wait(), pause)
                except asyncio.TimeoutError:
                    pass
            else:
                self.state = "tam_dung"
        finally:
            if self.state == "dang_bu":
                self.state = "tam_dung"  # bị hủy giữa chừng
            self.save()
            if self.on_status is not None:
                self.on_status(self.status())
            logger.info("Bù giá cuối ngày %s: %s, đã bù %d, SSI không có %d, còn %d mã", self.day,
                        self.state, len(self.info["done"]), len(self.info["failed"]), len(self.queue))
        return self.state


def day_refs(raw_root: Path | None, day: date) -> dict[str, dict]:
    """Danh mục mã của đúng ngày đó (data/raw/<ngày>/masterdata.json), nếu còn: {mã: dòng}."""
    if raw_root is None:
        return {}
    from src.ssi_api import refdata  # noqa: PLC0415
    wanted = day.strftime("%Y/%m/%d")
    try:
        rows = refdata.load(Path(raw_root) / day.isoformat()) or []
    except Exception:  # pylint: disable=broad-exception-caught
        return {}
    return {r["symbol"]: r for r in rows if isinstance(r, dict) and r.get("symbol")
            and r.get("tradingDate") == wanted}


@asynccontextmanager
async def ssi_fetcher(api_key: str, api_secret: str, day: date):
    """Một phiên đăng nhập SSI cho cả lần bù; trả hàm fetch(mã) → summary_of(...) hoặc None."""
    from ssi_sdk import AsyncAuth, AsyncData, Config  # noqa: PLC0415
    from src.ssi_api.refdata import USER_AGENT  # noqa: PLC0415
    config = Config(api_key=api_key, api_secret=api_secret, log_level="WARNING", user_agent=USER_AGENT)
    text = day.strftime("%Y/%m/%d")
    async with AsyncAuth(config) as auth:
        await auth.authenticate()
        market = AsyncData(auth).market_data

        async def fetch(symbol: str) -> dict | None:
            await auth.ensure_authenticated()  # token sống ~15 phút: tự làm mới nếu sắp hết
            for r in await market.get_securities_summary_historical(symbol, text, text):
                if str(getattr(r, "symbol", "")).upper() == symbol:
                    found = summary_of(r, day)
                    if found:
                        return found
            return None

        yield fetch
