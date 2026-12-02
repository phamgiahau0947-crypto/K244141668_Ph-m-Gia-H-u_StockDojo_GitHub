"""Bằng chứng khớp lệnh giả lập theo từng tài khoản.

Mỗi lần một lệnh giả lập khớp, ghi một dòng JSON vào file riêng của tài khoản:
    data/accounts/live/<mã tài khoản>_khop.jsonl

Dòng ghi đủ để người khác kiểm tra lại lần khớp đó mà không cần chạy app:
- Lần khớp: mã, sàn, bên, giá, khối lượng, phí, thuế, giờ khớp (giờ Việt Nam).
- Lệnh: loại lệnh lúc đặt và hiện tại, giá giới hạn, giờ đặt, có phải lệnh bán giải chấp không.
- Khớp liên tục: sổ lệnh thật đang công bố lúc khớp, kèm **giờ gốc của nguồn** (bàn giao dịch đóng dấu
  lại giờ sổ lệnh khi kết nối còn sống, xem trading_desk._context; ở đây giữ giờ SSI gửi), và khối
  lượng chào còn lại sau lần khớp theo bộ khớp (bộ khớp trừ phần lệnh giả lập đã dùng ở mỗi mức).
- Khớp định kỳ (ATO/ATC/PLO): giá và khối lượng khớp thật của đợt, giờ sàn của đợt.

Kiểm tra lại bằng scripts/doi_chieu_khop.py. File chỉ ghi thêm (append), không sửa dòng cũ; ghi lỗi
thì chỉ log, không làm hỏng việc khớp lệnh.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from src.data.schema import SymbolSnapshot
from src.finance.matching import AuctionResult

logger = logging.getLogger("evidence")

VERSION = 1
SUFFIX = "_khop.jsonl"
CLOCK_SKEW_SECONDS = 2.0  # lệch đồng hồ máy so với sàn cho phép khi kiểm "nhìn trước tương lai" (xem check_row)


def evidence_path(folder: Path, account_id: str) -> Path:
    return folder / f"{account_id}{SUFFIX}"


def _levels(levels) -> list[list[int]]:
    return [[level.price, level.volume] for level in levels]


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def build_rows(account, executions: Iterable, *, kind: str, session: str | None,
               recorded_at: datetime, snap: SymbolSnapshot | None = None,
               auction: AuctionResult | None = None, liquidation: Iterable[str] = ()) -> list[dict]:
    """Dựng các dòng bằng chứng cho những lần khớp vừa sinh ra trong MỘT thao tác của tài khoản.

    kind: "lien_tuc" (khớp liên tục với sổ lệnh thật) hoặc "dinh_ky" (kết quả đợt ATO/ATC/PLO).
    """
    orders = {o.id: o for o in account.orders}
    benchmarks = account.order_benchmarks()
    liquidation = set(liquidation)
    rows = []
    for e in executions:
        order = orders.get(e.order_id)
        row: dict[str, Any] = {
            "v": VERSION, "account_id": account.account_id, "recorded_at": _iso(recorded_at),
            "execution_id": e.id, "order_id": e.order_id, "time": _iso(e.time),
            "symbol": e.symbol, "exchange": e.exchange.value, "side": e.side.value,
            "price": e.price, "quantity": e.quantity, "fee": _money(e.fee), "tax": _money(e.tax),
            "kind": kind, "session": session,
        }
        if order is not None:
            row["order"] = {
                "type": order.original_type.value, "now_type": order.order_type.value,
                "limit": order.price, "quantity": order.quantity,
                "created_at": _iso(order.created_at), "benchmark": benchmarks.get(order.id),
                "liquidation": order.id in liquidation,
            }
        if kind == "lien_tuc" and snap is not None:
            quote = snap.quote
            row["book"] = None if quote is None else {
                "source": quote.source, "source_time": _iso(quote.time),
                "bids": _levels(quote.bids), "asks": _levels(quote.asks),
            }
            left = account.liquidity_left(e.symbol, e.exchange)
            row["left_after"] = None if left is None else {
                side: [[price, volume] for price, volume in sorted(levels.items())]
                for side, levels in left.items()}
            if snap.info is not None:
                row["daily"] = {"ref": snap.info.ref_price, "ceiling": snap.info.ceiling,
                                "floor": snap.info.floor}
        if auction is not None:
            row["auction"] = {"session": auction.session.value, "time": _iso(auction.time),
                              "price": auction.price, "volume": auction.volume}
        rows.append(row)
    return rows


class EvidenceLog:
    """Ghi thêm dòng vào file bằng chứng của một tài khoản. folder None = không ghi (kiểm thử tạm)."""

    def __init__(self, folder: Path | None, account_id: str) -> None:
        self.path = evidence_path(folder, account_id) if folder is not None else None

    def write(self, rows: list[dict]) -> bool:
        if not rows or self.path is None:
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError as exc:
            logger.error("Không ghi được bằng chứng khớp vào %s: %s", self.path, exc)
            return False
        return True


def check_row(row: dict) -> list[str]:
    """Kiểm một dòng bằng chứng theo quy tắc khớp (docs/quy_tac_giao_dich.md).

    Trả danh sách lỗi (rỗng = đúng). Không cần app hay tài khoản, chỉ cần chính dòng này.
    """
    issues: list[str] = []
    price, qty, side = row.get("price"), row.get("quantity"), row.get("side")
    order = row.get("order") or {}
    limit = order.get("limit") if order.get("type") == "LO" or order.get("now_type") == "LO" else None
    daily = row.get("daily")
    if daily and not daily["floor"] <= price <= daily["ceiling"]:
        issues.append(f"giá {price} ngoài trần/sàn {daily['floor']}–{daily['ceiling']}")
    if not isinstance(qty, int) or qty <= 0:
        issues.append("khối lượng không hợp lệ")
        return issues
    if row.get("kind") == "dinh_ky":
        auction = row.get("auction")
        if not auction:
            return issues + ["thiếu kết quả đợt định kỳ"]
        if price != auction["price"]:
            issues.append(f"giá {price} khác giá đợt {auction['price']}")
        if qty > auction["volume"]:
            issues.append(f"KL {qty} vượt KL thật của đợt {auction['volume']}")
        if limit is not None and ((side == "BUY" and limit < auction["price"])
                                  or (side == "SELL" and limit > auction["price"])):
            issues.append(f"LO giá {limit} không chạm giá đợt {auction['price']}")
        return issues
    book = row.get("book")
    if not book:
        return issues + ["thiếu sổ lệnh lúc khớp"]
    if book["source_time"] and row.get("time"):
        # Giờ sổ lệnh là giờ SÀN, giờ khớp là giờ MÁY (đồng hồ app). Đồng hồ máy chậm hơn sàn một chút nên
        # tin vừa nhận có giờ sàn "sau" giờ máy dù không nhìn trước (đo 18/11/2026: 93% tin sổ lệnh, trung vị
        # 0,63 s, lớn nhất 1,24 s). Chỉ báo khi lệch quá CLOCK_SKEW.
        ahead = (datetime.fromisoformat(book["source_time"]) - datetime.fromisoformat(row["time"])).total_seconds()
        if ahead > CLOCK_SKEW_SECONDS:
            issues.append(f"sổ lệnh có giờ sàn sau giờ khớp {ahead:.1f} giây (nhìn trước tương lai)")
    levels = book["asks"] if side == "BUY" else book["bids"]
    if not levels:
        return issues + ["phía đối ứng của sổ lệnh trống"]
    resting = order.get("created_at") is not None and order.get("created_at") != row.get("time")
    if limit is not None and price == limit and resting:
        # LO đã nằm chờ từ trước: khớp tại giá đặt (Mục 3.2) — phía đối ứng phải chạm giá đặt.
        crossing = [v for p, v in levels if (p <= limit if side == "BUY" else p >= limit)]
        if not crossing:
            issues.append(f"không có mức đối ứng chạm giá đặt {limit}")
        elif qty > sum(crossing):
            issues.append(f"KL {qty} vượt tổng KL chào chạm giá {sum(crossing)}")
        return issues
    shown = dict((p, v) for p, v in levels)
    if price not in shown:
        issues.append(f"giá {price} không có trong các mức chào đối ứng")
    elif qty > shown[price]:
        issues.append(f"KL {qty} vượt KL chào {shown[price]} tại giá {price}")
    if limit is not None and ((side == "BUY" and price > limit) or (side == "SELL" and price < limit)):
        issues.append(f"giá {price} tệ hơn giá giới hạn {limit}")
    return issues


def reconcile(rows: list[dict], account=None) -> dict:
    """Đối chiếu cả file: từng dòng theo check_row, tổng KL mỗi đợt ≤ KL thật, và (nếu có tài khoản)
    so với sổ khớp của tài khoản: cùng giá, KL, phí, thuế, giờ."""
    problems: dict[str, list[str]] = {}
    auctions: dict[tuple, list[int]] = {}
    for row in rows:
        issues = check_row(row)
        if row.get("kind") == "dinh_ky" and row.get("auction"):
            a = row["auction"]
            key = (row.get("symbol"), a["session"], a["time"], row["side"])
            bucket = auctions.setdefault(key, [0, a["volume"]])
            bucket[0] += row["quantity"]
        if issues:
            problems[row.get("execution_id", "?")] = issues
    for (symbol, session, _, side), (total, volume) in auctions.items():
        if total > volume:
            problems.setdefault(f"{symbol}-{session}-{side}", []).append(
                f"tổng KL giả lập {total} vượt KL thật của đợt {volume}")
    missing = []
    if account is not None:
        by_id = {e.id: e for e in account.executions}
        for row in rows:
            e = by_id.get(row.get("execution_id"))
            if e is None:
                missing.append(row.get("execution_id"))
                continue
            diff = [name for name, mine, theirs in (
                ("giá", e.price, row["price"]), ("KL", e.quantity, row["quantity"]),
                ("phí", str(e.fee), row["fee"]), ("thuế", str(e.tax), row["tax"]),
                ("giờ", e.time.isoformat(), row["time"])) if mine != theirs]
            if diff:
                problems.setdefault(e.id, []).append("khác sổ khớp tài khoản ở " + ", ".join(diff))
    ok = sum(1 for row in rows if row.get("execution_id") not in problems)
    return {"rows": len(rows), "ok": ok, "problems": problems, "missing_in_account": missing,
            "continuous": sum(1 for r in rows if r.get("kind") == "lien_tuc"),
            "auction": sum(1 for r in rows if r.get("kind") == "dinh_ky")}


def read_rows(path: Path) -> list[dict]:
    """Đọc lại file bằng chứng; bỏ dòng hỏng (ví dụ dòng cuối dở dang khi tắt máy đột ngột)."""
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                logger.warning("Bỏ một dòng bằng chứng hỏng trong %s", path)
    return rows
