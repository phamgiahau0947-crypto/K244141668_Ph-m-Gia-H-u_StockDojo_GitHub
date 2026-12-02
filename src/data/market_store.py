"""Dữ liệu thị trường ngoài giờ: lưu và đọc lại, không gọi mạng.

Hai loại, đều ở `data/thi_truong/`:

1. Giá theo ngày (`gia_ngay.csv`): mỗi dòng một (ngày, mã) với mở/cao/thấp/đóng cửa, KL, GT, nguồn và
   giờ lấy. Lấy qua SSI REST cho các mã đang giữ và chỉ số (src/ssi_api/daily.py). Dùng để tính tài
   sản ngoài giờ, vẽ biểu đồ nến ngày và cho phần phân tích (so với VN-Index).
2. Ảnh chụp cuối phiên (`cuoi_phien/<YYYY-MM-DD>.json`): dòng bảng điện của mọi mã lúc hết phiên
   (cùng dạng cột với bảng điện, src/ssi_api/live_hub.COLS) và chỉ số. Ghi bởi bộ ghi tự động và dịch
   vụ bảng điện; nhiều nơi ghi thì gộp theo mã, giữ bản có giờ cập nhật muộn hơn. Ngoài giờ bảng điện
   hiện ảnh chụp này kèm nhãn "dữ liệu cuối phiên". Phiên ghi thiếu (lưu lần cuối trước 15:00) thì dịch
   vụ bảng điện bù giá cuối ngày qua REST và ghi thêm khóa `bu_rest` (src/ssi_api/eod_fill.py).

Giá theo đồng, KL theo cổ phiếu, ngày theo giờ Việt Nam. Ghi qua file tạm để nơi đọc không thấy file dở.
"""
from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

DAILY_FILE = "gia_ngay.csv"
EOD_DIR = "cuoi_phien"
FILL_KEY = "bu_rest"  # Thông tin bù giá cuối ngày qua REST trong ảnh chụp (src/ssi_api/eod_fill.py)
DAILY_FIELDS = ["date", "symbol", "open", "high", "low", "close", "volume", "value", "source", "fetched_at"]


@dataclass(frozen=True)
class DailyBar:
    day: date
    symbol: str
    open: float | None
    high: float | None
    low: float | None
    close: float
    volume: int | None
    value: float | None
    source: str
    fetched_at: str

    def as_row(self) -> dict:
        return {"date": self.day.isoformat(), "symbol": self.symbol, "open": self.open,
                "high": self.high, "low": self.low, "close": self.close, "volume": self.volume,
                "value": self.value, "source": self.source, "fetched_at": self.fetched_at}


def _num(text: Any, kind=float):
    if text in (None, ""):
        return None
    try:
        value = kind(float(text))
    except (TypeError, ValueError):
        return None
    return value


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


class DailyPrices:
    """Kho giá theo ngày (CSV nhỏ: vài chục mã × vài chục ngày). Đọc lại khi file đổi."""

    def __init__(self, folder: Path) -> None:
        self.path = Path(folder) / DAILY_FILE
        self._bars: dict[tuple[str, date], DailyBar] = {}
        self._mtime: float | None = None

    def _reload(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._bars, self._mtime = {}, None
            return
        if mtime == self._mtime:
            return
        bars = {}
        try:
            with self.path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    try:
                        day = date.fromisoformat(row["date"])
                    except (KeyError, ValueError):
                        continue
                    close = _num(row.get("close"))
                    if not row.get("symbol") or close is None or close <= 0:
                        continue
                    bar = DailyBar(day, row["symbol"], _num(row.get("open")), _num(row.get("high")),
                                   _num(row.get("low")), close, _num(row.get("volume"), int),
                                   _num(row.get("value")), row.get("source") or "", row.get("fetched_at") or "")
                    bars[(bar.symbol, day)] = bar
        except OSError:
            return
        self._bars, self._mtime = bars, mtime

    def upsert(self, bars: Iterable[DailyBar]) -> int:
        """Thêm/thay theo (mã, ngày). Trả số dòng mới hoặc đổi."""
        self._reload()
        changed = 0
        for bar in bars:
            key = (bar.symbol, bar.day)
            if self._bars.get(key) != bar:
                self._bars[key] = bar
                changed += 1
        if changed:
            out = io.StringIO()
            writer = csv.DictWriter(out, fieldnames=DAILY_FIELDS, lineterminator="\n")
            writer.writeheader()
            for key in sorted(self._bars, key=lambda k: (k[1], k[0])):
                writer.writerow(self._bars[key].as_row())
            _atomic_write(self.path, out.getvalue())
            self._mtime = self.path.stat().st_mtime
        return changed

    def bars(self, symbol: str) -> list[DailyBar]:
        self._reload()
        return sorted((b for (s, _), b in self._bars.items() if s == symbol), key=lambda b: b.day)

    def latest(self, symbol: str, on_or_before: date | None = None) -> DailyBar | None:
        candidates = [b for b in self.bars(symbol) if on_or_before is None or b.day <= on_or_before]
        return candidates[-1] if candidates else None

    def has(self, symbol: str, day: date) -> bool:
        self._reload()
        return (symbol, day) in self._bars


# ----- Ảnh chụp cuối phiên -----

def eod_path(folder: Path, day: date) -> Path:
    return Path(folder) / EOD_DIR / f"{day.isoformat()}.json"


def save_eod(folder: Path, day: date, cols: list[str], rows: dict[str, list],
             updated: dict[str, str], indices: list[list], source: str, saved_at: str) -> Path:
    """Gộp với file cùng ngày (nếu có): mỗi mã giữ dòng có giờ cập nhật muộn hơn."""
    path = eod_path(folder, day)
    old = load_eod(path)
    merged_rows, merged_updated = {}, {}
    if old and old.get("cols") == cols:
        merged_rows, merged_updated = dict(old["rows"]), dict(old.get("updated") or {})
    for symbol, row in rows.items():
        stamp = updated.get(symbol) or ""
        if symbol not in merged_rows or stamp >= (merged_updated.get(symbol) or ""):
            merged_rows[symbol], merged_updated[symbol] = row, stamp
    index_map = {i[0]: i for i in (old or {}).get("indices", []) if i}
    index_map.update({i[0]: i for i in indices if i})
    sources = sorted(set((old or {}).get("sources", [])) | {source})
    payload = {"trading_date": day.isoformat(), "saved_at": saved_at, "sources": sources,
               "cols": cols, "rows": merged_rows, "updated": merged_updated,
               "indices": list(index_map.values())}
    if old and old.get(FILL_KEY):
        payload[FILL_KEY] = old[FILL_KEY]  # Giữ dấu "đã bù REST" khi nơi khác lưu lại cùng ngày
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return path


def write_eod(folder: Path, eod: dict) -> Path:
    """Ghi đè nguyên ảnh chụp (sau khi bù giá cuối ngày qua REST). Không gộp."""
    path = eod_path(folder, date.fromisoformat(eod["trading_date"]))
    _atomic_write(path, json.dumps(eod, ensure_ascii=False, separators=(",", ":")))
    return path


def load_eod(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("rows"), dict):
        return None
    return data


def latest_eod(folder: Path, on_or_before: date) -> dict | None:
    """Ảnh chụp cuối phiên gần nhất có ngày ≤ on_or_before."""
    base = Path(folder) / EOD_DIR
    days = []
    for path in base.glob("*.json") if base.exists() else ():
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day <= on_or_before:
            days.append(day)
    for day in sorted(days, reverse=True):
        data = load_eod(eod_path(folder, day))
        if data:
            return data
    return None


def eod_close(eod: dict | None, symbol: str) -> int | None:
    """Giá khớp cuối (cột "p") của một mã trong ảnh chụp cuối phiên."""
    if not eod:
        return None
    row = eod["rows"].get(symbol)
    try:
        price = row[eod["cols"].index("p")] if row else None
    except ValueError:
        return None
    return int(price) if price else None


def eod_band(eod: dict | None, symbol: str) -> tuple[int, int | None, int | None] | None:
    """(tham chiếu, trần, sàn) của một mã trong ảnh chụp cuối phiên; thiếu tham chiếu thì None."""
    if not eod:
        return None
    row, cols = eod["rows"].get(symbol), eod["cols"]
    if not row:
        return None
    try:
        ref, ce, fl = (row[cols.index(k)] for k in ("ref", "ce", "fl"))
    except (ValueError, IndexError):
        return None
    if not ref:
        return None
    return int(ref), int(ce) if ce else None, int(fl) if fl else None


def last_finished_day(now: datetime, close_hour: int = 15) -> date:
    """Ngày giao dịch gần nhất đã hết phiên (bỏ thứ Bảy, Chủ nhật; ngày lễ do nguồn dữ liệu quyết định)."""
    from datetime import timedelta  # noqa: PLC0415
    day = now.date()
    if now.weekday() < 5 and now.hour >= close_hour:
        return day
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day
