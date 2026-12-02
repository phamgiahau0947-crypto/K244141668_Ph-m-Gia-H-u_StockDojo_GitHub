"""Phân ngành của mã (ICB) qua SSI REST `securitiesByBoard` — cho tab Hiệu quả đầu tư.

SSI trả `icbCode` / `icbName` (tên ngành tiếng Việt, ví dụ SSI → "Môi giới chứng khoán") trong chi tiết
mã chứng khoán (kiểm tra 08/11/2026: data/probe/ssi_security.json). Chỉ đọc dữ liệu thị trường: một
POST lấy token (không OTP) và GET theo từng mã. Không dùng module Trading.

Chỉ hỏi các mã cần (đã giao dịch), lưu `data/thi_truong/nganh.json` để lần sau không hỏi lại. Mã hỏi rồi
mà SSI không trả ngành thì ghi rỗng, RETRY_SECONDS sau mới thử lại. Lỗi không ném ra ngoài.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from src.data.raw_store import now_vn
from src.ssi_api.refdata import BASE_URL, PAUSE, TIMEOUT, USER_AGENT, RefDataError, _token

logger = logging.getLogger("industry")

FILE_NAME = "nganh.json"
RETRY_SECONDS = 24 * 3600
UNKNOWN = "Chưa rõ ngành"
_lock = threading.Lock()


def path_for(market_dir: Path) -> Path:
    return Path(market_dir) / FILE_NAME


def load(market_dir: Path) -> dict[str, dict]:
    """{mã: {"code", "name", "fetched_at"}}; không có file hoặc hỏng thì rỗng."""
    try:
        payload = json.loads(path_for(market_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = payload.get("rows") if isinstance(payload, dict) else None
    return {k: v for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}


def _save(market_dir: Path, rows: dict[str, dict]) -> None:
    target = path_for(market_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps({"source": "ssi_rest_securitiesByBoard", "rows": rows}, ensure_ascii=False,
                               indent=1), encoding="utf-8")
    os.replace(temp, target)


def names(market_dir: Path, symbols: Iterable[str]) -> dict[str, str]:
    """{mã: tên ngành}; mã chưa biết ngành thì UNKNOWN."""
    rows = load(market_dir)
    return {s: (rows.get(s) or {}).get("name") or UNKNOWN for s in symbols}


def fetch_industries(api_key: str, api_secret: str, symbols: list[str], session: Any = None,
                     sleep: Callable[[float], None] = time.sleep) -> dict[str, tuple[str, str]]:
    """{mã: (icbCode, icbName)} cho các mã SSI trả được. Lỗi mạng/token → RefDataError."""
    session = session or requests.Session()
    out: dict[str, tuple[str, str]] = {}
    try:
        headers = {"Authorization": f"Bearer {_token(api_key, api_secret, session)}", "User-Agent": USER_AGENT}
        for symbol in symbols:
            sleep(PAUSE)
            response = session.get(f"{BASE_URL}/api/v3/data/securitiesByBoard", headers=headers,
                                   params={"symbol": symbol}, timeout=TIMEOUT)
            if not response.ok:
                logger.warning("Không lấy được ngành của %s: HTTP %s", symbol, response.status_code)
                continue
            body = response.json()
            data = body.get("data") if isinstance(body, dict) else body
            for item in data if isinstance(data, list) else []:
                if isinstance(item, dict) and item.get("symbol") == symbol and item.get("icbName"):
                    out[symbol] = (str(item.get("icbCode") or ""), str(item["icbName"]).strip())
    except requests.RequestException as exc:
        raise RefDataError(f"Không kết nối được SSI REST ({type(exc).__name__})") from None
    except ValueError:
        raise RefDataError("Phản hồi REST không phải JSON") from None
    return out


def ensure(market_dir: Path, symbols: Iterable[str], api_key: str, api_secret: str,
           fetch: Callable[..., dict[str, tuple[str, str]]] = fetch_industries) -> int:
    """Hỏi SSI ngành của các mã chưa có (hoặc hỏi rồi không có quá RETRY_SECONDS). Trả số mã mới có ngành."""
    now = now_vn()
    with _lock:
        rows = load(market_dir)
        missing = []
        for s in sorted({s for s in symbols if s}):
            row = rows.get(s)
            if row and row.get("name"):
                continue
            if row:
                try:
                    age = (now - datetime.fromisoformat(row["fetched_at"])).total_seconds()
                except (KeyError, ValueError):
                    age = RETRY_SECONDS + 1
                if age < RETRY_SECONDS:
                    continue
            missing.append(s)
    if not missing:
        return 0
    try:
        found = fetch(api_key, api_secret, missing)
    except RefDataError as exc:
        logger.warning("Không lấy được ngành: %s", exc)
        return 0
    stamp = now.isoformat()
    with _lock:
        rows = load(market_dir)
        for s in missing:
            code, name = found.get(s, ("", ""))
            rows[s] = {"code": code, "name": name, "fetched_at": stamp}
        _save(market_dir, rows)
    logger.info("Ngành: hỏi %d mã, có %d", len(missing), len(found))
    return len(found)
