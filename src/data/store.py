"""Lưu dữ liệu ĐÃ CHUẨN HÓA (định dạng chuẩn hóa) và đọc lại theo mã / khoảng thời gian.

Lưu SQLite (có sẵn trong Python, một file, truy vấn theo mã và giờ nhanh). Khuyến nghị một file
mỗi ngày: data/normalized/<YYYY-MM-DD>.sqlite. Kho này DỰNG LẠI ĐƯỢC từ dữ liệu thô của bộ ghi
(scripts/normalize_day.py), nên dữ liệu gốc để kiểm chứng vẫn là data/raw.

Chống ghi trùng: mỗi dòng có khóa k là mã băm (BLAKE2b 128 bit) của các trường định danh (ví dụ
lần khớp: mã, giờ, giá, KL, KL lũy kế); ghi lại cùng dữ liệu không tạo dòng mới. Dùng mã băm
thay cho chính các trường để sổ lệnh 10 mức không bị lưu hai lần (một lần trong khóa). Đo
thật: phiên 18/11/2026 khóa cũ 476 MB; phiên 19/11/2026 (lượng tin tương đương) khóa băm 276 MB.
Giờ lưu dạng ISO có +07:00 nên so chuỗi đúng bằng so thời gian.

Khoảng thời gian đọc là [start, end] gồm cả hai đầu: nguồn phát lại đọc tới đúng giờ đồng
hồ phát lại, không lấy dữ liệu sau thời điểm đó.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from src.data.schema import (DailyInfo, Exchange, ForeignFlow, IndexSnapshot, PriceLevel, Quote,
                             Session, SessionStatus, Side, Trade, to_vn)

_TABLES = {
    "quotes": "k TEXT PRIMARY KEY, symbol TEXT, time TEXT, bids TEXT, asks TEXT, source TEXT",
    "trades": ("k TEXT PRIMARY KEY, symbol TEXT, time TEXT, price INTEGER, volume INTEGER, "
               "total_volume INTEGER, side TEXT, source TEXT"),
    "daily_info": ("k TEXT PRIMARY KEY, symbol TEXT, exchange TEXT, trading_date TEXT, "
                   "ref_price INTEGER, ceiling INTEGER, floor INTEGER, source TEXT"),
    "foreign_flow": ("k TEXT PRIMARY KEY, symbol TEXT, time TEXT, buy_volume INTEGER, "
                     "sell_volume INTEGER, buy_value INTEGER, sell_value INTEGER, "
                     "total_room INTEGER, current_room INTEGER, source TEXT"),
    "indices": ("k TEXT PRIMARY KEY, code TEXT, time TEXT, value REAL, change REAL, "
                "change_percent REAL, advances INTEGER, declines INTEGER, no_change INTEGER, "
                "ceilings INTEGER, floors INTEGER, total_volume INTEGER, total_value INTEGER, "
                "source TEXT"),
    "sessions": "k TEXT PRIMARY KEY, exchange TEXT, time TEXT, session TEXT, raw_flag TEXT, source TEXT",
}
_INDEXES = {"quotes": "symbol, time", "trades": "symbol, time", "daily_info": "symbol",
            "foreign_flow": "symbol, time", "indices": "code, time", "sessions": "exchange, time"}


def _iso(moment: datetime) -> str:
    return to_vn(moment).isoformat()


def _key(*parts: Any) -> str:
    text = json.dumps(parts, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.blake2b(text.encode("utf-8"), digest_size=16).hexdigest()


BATCH_ROWS = 50_000  # ghi theo lô: tệp nhật ký WAL không phình theo cả ngày dữ liệu


def _levels_json(levels: tuple[PriceLevel, ...]) -> str:
    return json.dumps([[lv.price, lv.volume] for lv in levels], separators=(",", ":"))


def _levels(text: str) -> tuple[PriceLevel, ...]:
    return tuple(PriceLevel(p, v) for p, v in json.loads(text))


class NormalizedStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.execute("PRAGMA journal_mode=WAL")
        for table, columns in _TABLES.items():
            self._db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
            self._db.execute(
                f"CREATE INDEX IF NOT EXISTS ix_{table} ON {table} ({_INDEXES[table]})")
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> NormalizedStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---------- Ghi ----------
    def _row(self, event: object) -> tuple[str, tuple]:
        if isinstance(event, Quote):
            bids, asks = _levels_json(event.bids), _levels_json(event.asks)
            t = _iso(event.time)
            return "quotes", (_key(event.symbol, t, bids, asks), event.symbol, t, bids, asks,
                              event.source)
        if isinstance(event, Trade):
            t = _iso(event.time)
            return "trades", (_key(event.symbol, t, event.price, event.volume, event.total_volume),
                              event.symbol, t, event.price, event.volume, event.total_volume,
                              event.side.value, event.source)
        if isinstance(event, DailyInfo):
            d = event.trading_date.isoformat()
            return "daily_info", (_key(event.symbol, d), event.symbol, event.exchange.value, d,
                                  event.ref_price, event.ceiling, event.floor, event.source)
        if isinstance(event, ForeignFlow):
            t = _iso(event.time)
            return "foreign_flow", (_key(event.symbol, t), event.symbol, t, event.buy_volume,
                                    event.sell_volume, event.buy_value, event.sell_value,
                                    event.total_room, event.current_room, event.source)
        if isinstance(event, IndexSnapshot):
            t = _iso(event.time)
            return "indices", (_key(event.code, t), event.code, t, event.value, event.change,
                               event.change_percent, event.advances, event.declines,
                               event.no_change, event.ceilings, event.floors,
                               event.total_volume, event.total_value, event.source)
        if isinstance(event, SessionStatus):
            t = _iso(event.time)
            return "sessions", (_key(event.exchange.value, t, event.session.value),
                                event.exchange.value, t, event.session.value, event.raw_flag,
                                event.source)
        raise TypeError(f"Không lưu được kiểu {type(event).__name__}")

    def write(self, events: Iterable[object]) -> int:
        """Ghi các đối tượng chuẩn hóa; trả số dòng MỚI (dòng trùng không tính). Giá trần/sàn của
        cùng mã cùng ngày ghi lại thì giữ bản đầu tiên.

        Nhận cả bộ sinh (generator): ghi theo lô BATCH_ROWS dòng, mỗi lô một giao dịch SQLite,
        nên không phải giữ cả ngày trong bộ nhớ. Lỗi giữa chừng thì các lô trước đã ghi vẫn giữ
        (chạy lại an toàn nhờ chống trùng)."""
        before = self._db.total_changes
        batch: list[tuple[str, tuple]] = []
        for event in events:
            batch.append(self._row(event))
            if len(batch) >= BATCH_ROWS:
                self._flush(batch)
                batch = []
        self._flush(batch)
        return self._db.total_changes - before

    def _flush(self, batch: list[tuple[str, tuple]]) -> None:
        with self._db:
            for table, row in batch:
                marks = ",".join("?" * len(row))
                self._db.execute(f"INSERT OR IGNORE INTO {table} VALUES ({marks})", row)

    # ---------- Đọc ----------
    def _select(self, table: str, key_col: str, key: str, start: datetime | None,
                end: datetime | None) -> list[tuple]:
        sql = f"SELECT * FROM {table} WHERE {key_col} = ?"
        args: list[Any] = [key]
        if start is not None:
            sql += " AND time >= ?"
            args.append(_iso(start))
        if end is not None:
            sql += " AND time <= ?"
            args.append(_iso(end))
        return self._db.execute(sql + " ORDER BY time, rowid", args).fetchall()

    def quotes(self, symbol: str, start: datetime | None = None,
               end: datetime | None = None) -> list[Quote]:
        return [Quote(r[1], datetime.fromisoformat(r[2]), _levels(r[3]), _levels(r[4]), r[5])
                for r in self._select("quotes", "symbol", symbol, start, end)]

    def last_quote(self, symbol: str, at: datetime | None = None) -> Quote | None:
        """Sổ lệnh mới nhất tại thời điểm at (không lấy bản sau at)."""
        sql = "SELECT * FROM quotes WHERE symbol = ?"
        args: list[Any] = [symbol]
        if at is not None:
            sql += " AND time <= ?"
            args.append(_iso(at))
        r = self._db.execute(sql + " ORDER BY time DESC, rowid DESC LIMIT 1", args).fetchone()
        return None if r is None else Quote(r[1], datetime.fromisoformat(r[2]), _levels(r[3]),
                                            _levels(r[4]), r[5])

    def trades(self, symbol: str, start: datetime | None = None,
               end: datetime | None = None) -> list[Trade]:
        return [Trade(r[1], datetime.fromisoformat(r[2]), r[3], r[4], r[5], Side(r[6]), r[7])
                for r in self._select("trades", "symbol", symbol, start, end)]

    def daily_info(self, symbol: str, trading_date: date) -> DailyInfo | None:
        r = self._db.execute("SELECT * FROM daily_info WHERE symbol = ? AND trading_date = ?",
                             (symbol, trading_date.isoformat())).fetchone()
        return None if r is None else DailyInfo(r[1], Exchange(r[2]), date.fromisoformat(r[3]),
                                                r[4], r[5], r[6], r[7])

    def foreign(self, symbol: str, start: datetime | None = None,
                end: datetime | None = None) -> list[ForeignFlow]:
        return [ForeignFlow(r[1], datetime.fromisoformat(r[2]), r[3], r[4], r[5], r[6], r[7],
                            r[8], r[9])
                for r in self._select("foreign_flow", "symbol", symbol, start, end)]

    def indices(self, code: str, start: datetime | None = None,
                end: datetime | None = None) -> list[IndexSnapshot]:
        return [IndexSnapshot(r[1], datetime.fromisoformat(r[2]), *r[3:13], source=r[13])
                for r in self._select("indices", "code", code, start, end)]

    def sessions(self, exchange: Exchange, start: datetime | None = None,
                 end: datetime | None = None) -> list[SessionStatus]:
        return [SessionStatus(Exchange(r[1]), datetime.fromisoformat(r[2]), Session(r[3]),
                              r[4], r[5])
                for r in self._select("sessions", "exchange", Exchange(exchange).value,
                                      start, end)]

    def symbols(self) -> list[str]:
        rows = self._db.execute("SELECT symbol FROM daily_info UNION SELECT symbol FROM quotes "
                                "UNION SELECT symbol FROM trades ORDER BY 1").fetchall()
        return [r[0] for r in rows]

    def counts(self) -> dict[str, int]:
        return {table: self._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in _TABLES}
