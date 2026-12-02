"""Ảnh chụp cuối phiên cho bộ ghi tự động.

Bộ ghi đăng ký cả 3 sàn nhưng chỉ LƯU THÔ sàn HOSE (quyết định 16/11). Mọi tin vẫn đi qua bộ chuẩn hóa
trong bộ nhớ ở đây, để định kỳ và lúc hết khung ghi lưu ảnh chụp bảng điện của mọi mã 3 sàn vào
`data/thi_truong/cuoi_phien/<ngày>.json` (src.data.market_store). Ngoài giờ bảng điện hiện ảnh chụp này.

Bộ ghi gọi: observe(khung, giờ nhận) cho mọi tin; keep(khung) để biết có lưu thô không; tick(bây giờ) mỗi
giây; close() khi kết thúc. Lỗi ở đây chỉ ghi log, không làm dừng bộ ghi.

Giá tham chiếu/trần/sàn lấy từ `masterdata.json` của ngày. Dữ liệu thật 17–18/11/2026: lúc 08:50–08:58 SSI
vẫn trả danh mục của ngày hôm trước, nên lần nạp đầu không có mã nào đúng ngày. Khi đó tick() nạp lại mỗi
khi file đổi, và (nếu có `refresh`) tự hỏi lại SSI mỗi REF_RETRY_SECONDS ở luồng riêng.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from src.data.market_store import save_eod
from src.data.raw_store import now_vn
from src.ssi_api import refdata
from src.ssi_api.normalize import SsiNormalizer

logger = logging.getLogger("eod")

DUMP_SECONDS = 5 * 60  # lưu ảnh chụp mỗi 5 phút (mất điện giữa chừng vẫn còn bản gần nhất)
REF_RETRY_SECONDS = 10 * 60  # danh mục chưa đúng ngày: hỏi lại SSI sau mỗi khoảng này
SYMBOL_KINDS = ("quote", "trade", "room")


def _topic(frame: Any) -> tuple[str, str]:
    topic = frame.get("topic") if isinstance(frame, dict) else None
    if not isinstance(topic, str):
        return "", ""
    kind, _, rest = topic.partition(".")
    return kind.lower(), rest


class EodSnapshotter:
    def __init__(self, raw_root: Path, market_dir: Path, store_exchanges: tuple[str, ...] = ("HOSE",),
                 store_indices: tuple[str, ...] = ("VNINDEX", "VN30"),
                 refresh: Callable[[Path, datetime], Any] | None = None) -> None:
        self.raw_root = Path(raw_root)
        self.market_dir = Path(market_dir)
        self.store_exchanges = set(store_exchanges)
        self.store_indices = set(store_indices)
        self.refresh = refresh  # (thư mục ngày, bây giờ) → lấy lại masterdata.json từ SSI
        self.normalizer: SsiNormalizer | None = None
        self._ref_loaded = 0          # số mã có tham chiếu/trần/sàn ĐÚNG NGÀY đã nạp
        self._ref_mtime: float | None = None
        self._last_refresh: datetime | None = None
        self._refreshing = False
        self._last_dump: datetime | None = None
        self._changed = False

    def _day_folder(self) -> Path:
        return self.raw_root / self.normalizer.trading_date.isoformat()

    def _load_ref(self) -> None:
        """Nạp masterdata.json của ngày. Bản khác ngày vẫn cho biết sàn của mã (để lọc lưu thô),
        nhưng không tính là đã có tham chiếu."""
        folder = self._day_folder()
        try:
            self._ref_mtime = refdata.path_for(folder).stat().st_mtime
        except OSError:
            self._ref_mtime = None
        rows = refdata.load(folder)
        loaded = self.normalizer.load_masterdata(rows) if rows else 0
        if loaded:
            self._ref_loaded += loaded
            self._changed = True  # lần lưu kế tiếp có tham chiếu/trần/sàn
            logger.info("Đã nạp tham chiếu/trần/sàn %d mã", loaded)

    def _ensure(self, moment: datetime) -> SsiNormalizer:
        if self.normalizer is None or self.normalizer.trading_date != moment.date():
            if self.normalizer is not None:
                self.dump(moment)  # sang ngày mới: chốt ngày cũ trước
            self.normalizer = SsiNormalizer(moment.date())
            self._ref_loaded, self._last_refresh = 0, None
            self._load_ref()
        return self.normalizer

    def _retry_ref(self, now: datetime) -> None:
        """Chưa có tham chiếu đúng ngày: nạp lại khi file đổi; hỏi lại SSI định kỳ ở luồng riêng
        (không chặn vòng nhận tin). Luồng chỉ ghi file, việc nạp vào bộ chuẩn hóa làm ở đây."""
        try:
            mtime = refdata.path_for(self._day_folder()).stat().st_mtime
        except OSError:
            mtime = None
        if mtime != self._ref_mtime:
            self._load_ref()
        if self._ref_loaded or self.refresh is None or self._refreshing:
            return
        if self._last_refresh is None:
            self._last_refresh = now  # vừa lấy lúc mở khung ghi: chờ một khoảng rồi mới hỏi lại
            return
        if (now - self._last_refresh).total_seconds() < REF_RETRY_SECONDS:
            return
        self._last_refresh, self._refreshing = now, True
        threading.Thread(target=self._run_refresh, args=(self._day_folder(), now), daemon=True).start()

    def _run_refresh(self, folder: Path, now: datetime) -> None:
        try:
            self.refresh(folder, now)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Lỗi khi lấy lại danh mục mã")
        finally:
            self._refreshing = False

    def observe(self, frame: Any, received: datetime) -> None:
        try:
            if self._ensure(received).feed(frame, received):
                self._changed = True
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Lỗi khi chuẩn hóa tin cho ảnh chụp cuối phiên")

    def keep(self, frame: Any) -> bool:
        """Có lưu thô tin này không: chỉ sàn được lưu (HOSE) và chỉ số của sàn đó. Mã chưa biết sàn
        (chưa có danh mục) thì vẫn lưu, để không mất dữ liệu."""
        kind, rest = _topic(frame)
        if kind == "indexsummary":
            return rest.upper() in self.store_indices
        if kind == "trade" and rest.lower().startswith("index."):
            return rest[6:].upper() in self.store_indices
        if kind not in SYMBOL_KINDS:
            return True  # ack, cờ phiên...
        symbol = rest.split("@")[0].upper()
        snap = self.normalizer.snapshot(symbol) if self.normalizer else None
        return snap is None or snap.exchange.value in self.store_exchanges

    def tick(self, now: datetime) -> None:
        if self.normalizer is not None and not self._ref_loaded:
            self._retry_ref(now)
        if self._changed and (self._last_dump is None
                              or (now - self._last_dump).total_seconds() >= DUMP_SECONDS):
            self.dump(now)

    def dump(self, now: datetime | None = None) -> Path | None:
        """Lưu ảnh chụp các mã đã có lần khớp trong ngày (mã chưa khớp không có gì để xem ngoài giờ)."""
        from src.ssi_api.live_hub import COLS, board_row, index_item  # noqa: PLC0415
        now = now or now_vn()
        norm = self.normalizer
        if norm is None or not self._changed:
            return None
        snaps = [s for s in norm.snapshots() if s.last_trade is not None]
        if not snaps:
            return None
        rows = {s.symbol: board_row(s, _avg(s)) for s in snaps}
        updated = {s.symbol: s.updated_at.isoformat() if s.updated_at else "" for s in snaps}
        try:
            path = save_eod(self.market_dir, norm.trading_date, COLS, rows, updated,
                            [index_item(i) for i in norm.indices()], "bo_ghi", now.isoformat())
        except OSError as exc:
            logger.error("Không lưu được ảnh chụp cuối phiên: %s", exc)
            return None
        self._last_dump, self._changed = now, False
        logger.info("Đã lưu ảnh chụp cuối phiên %d mã: %s", len(rows), path.name)
        return path

    def close(self) -> None:
        self.dump()


def _avg(snap) -> float | None:
    """Giá khớp bình quân ngày (khóa `a` của tin trade) nếu bộ chuẩn hóa giữ lại."""
    extras = getattr(snap, "extras", None) or {}
    try:
        return float(extras.get("a")) if extras.get("a") else None
    except (TypeError, ValueError):
        return None
