"""Nhiều tài khoản ảo song song.

`DeskGroup` giữ một `TradingDesk` cho mỗi tài khoản và có cùng các hàm mà dịch vụ bảng điện gọi
(watched, on_quotes, on_trades, tick, meta, state, take_changed, handle), nên dịch vụ gắn nó thay cho
một bàn giao dịch đơn.

Quy tắc (ghi lại để bảo vệ và báo cáo):
- Mỗi tài khoản có tiền, cổ phiếu, lệnh, lịch sử, bằng chứng khớp riêng và LUÔN CHẠY: lệnh chờ của
  tài khoản không được chọn vẫn khớp, T+2 vẫn về, margin vẫn được kiểm tra.
- Mỗi tài khoản khớp ĐỘC LẬP với sổ lệnh thật của sàn theo quy tắc KRX như một tài khoản đơn. Các tài
  khoản không tranh khối lượng chào của nhau và lệnh ảo không khớp với nhau (giới hạn của mô hình).
- "Tài khoản đang chọn" là tài khoản bảng điện và các trang đang hiển thị/đặt lệnh. Yêu cầu có
  `account_id` thì đi đúng tài khoản đó.
- Xóa tài khoản: chuyển mọi file của tài khoản vào thùng rác `data/accounts/da_xoa/` (khôi phục tay
  được), không xóa hẳn. Phải còn ít nhất một tài khoản.
- Danh sách tài khoản và tên lưu ở `data/accounts/live/danh_sach_tai_khoan.json`. Chưa có file này thì
  tài khoản cũ "live" thành "Tài khoản chính".
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from src.app.evidence import SUFFIX as EVIDENCE_SUFFIX
from src.app.trading_desk import (ACCOUNT_ID, DEFAULT_CAPITAL, DESK_REQUESTS, MAX_CAPITAL,
                                  MIN_CAPITAL, TradingDesk)
from src.data.raw_store import now_vn
from src.finance.account import AccountMode

logger = logging.getLogger("accounts")

REGISTRY_NAME = "danh_sach_tai_khoan.json"
TRASH_NAME = "da_xoa"
MAIN_NAME = "Tài khoản chính"
REPLAY_ACCOUNT_ID = "phat_lai"
REPLAY_MAIN_NAME = "Tài khoản phát lại"
MAX_ACCOUNTS = 10
NAME_MAX = 40
GROUP_REQUESTS = {"accounts", "account_new", "account_select", "account_rename", "account_delete"}


def clean_name(name: Any) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise ValueError("Tên tài khoản không được để trống.")
    if len(text) > NAME_MAX:
        raise ValueError(f"Tên tài khoản tối đa {NAME_MAX} ký tự.")
    return text


class DeskGroup:
    requests = DESK_REQUESTS | GROUP_REQUESTS

    def __init__(self, market, store_root: Path | None = None, *, now_fn=now_vn,
                 market_dir: Path | None = None, mode: AccountMode = AccountMode.LIVE,
                 replay_info=None) -> None:
        self.market = market
        self.root = store_root
        self.now_fn = now_fn
        self.market_dir = market_dir  # Giá đóng cửa đã lưu để định giá ngoài giờ
        # REPLAY: các tài khoản của phòng phát lại, thư mục và danh sách riêng.
        self.mode = AccountMode(mode)
        self.replay_info = replay_info
        self.folder = store_root / self.mode.value if store_root else None
        self.registry = self._load_registry()
        self.desks: dict[str, TradingDesk] = {
            a["id"]: self._open(a["id"]) for a in self.registry["accounts"]}
        self._changed = True

    # ----- danh sách tài khoản -----
    def _registry_path(self) -> Path | None:
        return self.folder / REGISTRY_NAME if self.folder else None

    def _load_registry(self) -> dict:
        path = self._registry_path()
        data = None
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.error("Không đọc được danh sách tài khoản (%s); dùng tài khoản chính", exc)
        accounts = [a for a in (data or {}).get("accounts", [])
                    if isinstance(a, dict) and isinstance(a.get("id"), str) and a.get("name")]
        if not accounts:
            if self.mode == AccountMode.REPLAY:
                accounts = [{"id": REPLAY_ACCOUNT_ID, "name": REPLAY_MAIN_NAME, "created_at": None}]
            else:
                accounts = [{"id": ACCOUNT_ID, "name": MAIN_NAME, "created_at": None}]
        active = (data or {}).get("active")
        if active not in {a["id"] for a in accounts}:
            active = accounts[0]["id"]
        return {"active": active, "accounts": accounts}

    def _save_registry(self) -> None:
        self._changed = True
        path = self._registry_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.registry, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, path)
        except OSError as exc:
            logger.error("Không lưu được danh sách tài khoản: %s", exc)

    def _open(self, account_id: str, capital: int = DEFAULT_CAPITAL) -> TradingDesk:
        return TradingDesk(self.market, self.root, account_id=account_id, initial_cash=capital,
                           now_fn=self.now_fn, market_dir=self.market_dir, mode=self.mode,
                           replay_info=self.replay_info)

    def save_all(self) -> None:
        """Ghi mọi tài khoản xuống file (trước khi chụp mốc đầu phiên phát lại)."""
        for desk in self.desks.values():
            # Tài khoản chưa nhập vốn (fresh) thì không ghi, để giao diện vẫn mời nhập vốn.
            if desk.store is not None and not desk.fresh:
                desk._save()  # pylint: disable=protected-access
        self._save_registry()

    def held_symbols(self) -> set[str]:
        """Mã đang giữ hoặc chờ về ở mọi tài khoản (để lấy giá đóng cửa)."""
        symbols: set[str] = set()
        for desk in self.desks.values():
            snap = desk.account.snapshot()
            symbols |= {s for s, q in snap.positions if q} | {p.symbol for p in snap.pending if p.quantity}
        return symbols

    # ----- Sang phiên sau khi còn lệnh chờ (phòng phát lại) -----
    def pending_orders(self) -> list[dict]:
        """Lệnh còn hiệu lực ở mọi tài khoản (cho hộp nhắc trước khi chạy nhanh hết phiên)."""
        rows = []
        for account_id, desk in self.desks.items():
            name = self._entry(account_id)["name"]
            for order in desk.account.orders:
                if order.active:
                    rows.append({"account_id": account_id, "account": name, "id": order.id,
                                 "symbol": order.symbol, "side": order.side.value,
                                 "type": order.order_type.value, "quantity": order.quantity,
                                 "remaining": order.remaining_quantity, "price": order.price})
        return rows

    def order_outcomes(self, keys: list[tuple[str, str]]) -> list[dict]:
        """Kết quả các lệnh (account_id, order_id) sau khi chạy nhanh: cho đồng hồ tài khoản chạy tới
        bây giờ (lệnh quá giờ hết hiệu lực, lưu file) rồi đọc trạng thái từng lệnh."""
        for desk in self.desks.values():
            desk.state()
        rows = []
        for account_id, order_id in keys:
            desk = self.desks.get(account_id)
            order = next((o for o in desk.account.orders if o.id == order_id), None) if desk else None
            if order is None:
                continue
            avg = order.average_price
            rows.append({"account": self._entry(account_id)["name"], "id": order.id, "symbol": order.symbol,
                         "side": order.side.value, "type": order.order_type.value,
                         "quantity": order.quantity, "price": order.price, "filled": order.filled_quantity,
                         "avg_price": round(float(avg)) if avg is not None else None,
                         "last_fill": order.fills[-1].time.isoformat() if order.fills else None,
                         "status": order.status.value})
        return rows

    def _entry(self, account_id: str) -> dict:
        for entry in self.registry["accounts"]:
            if entry["id"] == account_id:
                return entry
        raise KeyError(account_id)

    @property
    def active_id(self) -> str:
        return self.registry["active"]

    @property
    def active(self) -> TradingDesk:
        return self.desks[self.active_id]

    def accounts(self) -> list[dict]:
        return [{"id": a["id"], "name": a["name"], "created_at": a.get("created_at"),
                 "active": a["id"] == self.active_id} for a in self.registry["accounts"]]

    # ----- dịch vụ bảng điện gọi các hàm dưới đây -----
    def watched(self) -> set[str]:
        return set().union(*(d.watched() for d in self.desks.values()))

    def on_quotes(self, symbols: set[str]) -> None:
        for desk in self.desks.values():
            desk.on_quotes(symbols)

    def on_trades(self, trades) -> None:
        for desk in self.desks.values():
            desk.on_trades(trades)

    def tick(self) -> None:
        for desk in self.desks.values():
            desk.tick()

    def meta(self) -> dict:
        return self.active.meta()

    def take_changed(self) -> bool:
        changed = [d.take_changed() for d in self.desks.values()]  # gọi hết để xóa cờ của từng bàn
        mine, self._changed = self._changed, False
        return mine or any(changed)

    def state(self) -> dict:
        state = self.active.state()
        state["account_name"] = self._entry(self.active_id)["name"]
        state["accounts"] = self.accounts()
        return state

    def handle(self, request: dict) -> dict:
        kind = request.get("type")
        try:
            if kind == "accounts":
                return {"ok": True, "accounts": self.accounts(), "active": self.active_id}
            if kind == "account_new":
                return self._new(request)
            if kind == "account_select":
                return self._select(request)
            if kind == "account_rename":
                return self._rename(request)
            if kind == "account_delete":
                return self._delete(request)
        except (TypeError, ValueError, KeyError) as exc:
            return {"ok": False, "message": str(exc) if isinstance(exc, ValueError)
                    else f"Yêu cầu không hợp lệ: {exc}"}
        account_id = request.get("account_id") or self.active_id
        desk = self.desks.get(account_id)
        if desk is None:
            return {"ok": False, "message": "Tài khoản này không còn (có thể vừa bị xóa)."}
        if kind == "reset" and (desk.account.orders or desk.account.executions or desk.account.deposits):
            # Thay "Tạo lại tài khoản": không xóa tài khoản đã giao dịch nữa.
            return {"ok": False, "message": "Tài khoản này đã có giao dịch nên không đặt lại vốn. "
                                            "Dùng \"Tạo tài khoản mới\" để có thêm tài khoản; tài khoản cũ được giữ."}
        reply = desk.handle(request)
        if kind == "desk_state" and reply.get("ok"):
            reply["state"]["account_name"] = self._entry(account_id)["name"]
            reply["state"]["accounts"] = self.accounts()
        return reply

    # ----- thao tác trên danh sách -----
    def _new_id(self) -> str:
        base = "tk" + self.now_fn().strftime("%Y%m%d%H%M%S")
        candidate, n = base, 1
        taken = set(self.desks)
        while candidate in taken or (self.folder and (self.folder / f"{candidate}.json").exists()):
            n += 1
            candidate = f"{base}_{n}"
        return candidate

    def _check_unique(self, name: str, skip: str | None = None) -> None:
        if any(a["name"].casefold() == name.casefold() and a["id"] != skip
               for a in self.registry["accounts"]):
            raise ValueError(f"Đã có tài khoản tên \"{name}\".")

    def _new(self, request: dict) -> dict:
        if len(self.desks) >= MAX_ACCOUNTS:
            raise ValueError(f"Tối đa {MAX_ACCOUNTS} tài khoản ảo. Xóa bớt tài khoản không dùng.")
        capital = int(request.get("capital") or DEFAULT_CAPITAL)
        if not MIN_CAPITAL <= capital <= MAX_CAPITAL:
            raise ValueError("Vốn từ 1 triệu tới 100 tỷ đồng.")
        name = request.get("name") or f"Tài khoản {len(self.registry['accounts']) + 1}"
        name = clean_name(name)
        self._check_unique(name)
        account_id = self._new_id()
        desk = self._open(account_id, capital)
        desk._save()  # pylint: disable=protected-access  # ghi file ngay, không hỏi vốn lần nữa
        self.desks[account_id] = desk
        self.registry["accounts"].append({"id": account_id, "name": name,
                                          "created_at": self.now_fn().isoformat()})
        if request.get("select", True):
            self.registry["active"] = account_id
        self._save_registry()
        return {"ok": True, "account_id": account_id,
                "message": f"Đã tạo \"{name}\" với vốn {capital:,} đồng. Các tài khoản khác vẫn giữ nguyên."}

    def _select(self, request: dict) -> dict:
        account_id = str(request["account_id"])
        entry = self._entry(account_id)
        self.registry["active"] = account_id
        self._save_registry()
        return {"ok": True, "message": f"Đang dùng \"{entry['name']}\"."}

    def _rename(self, request: dict) -> dict:
        account_id = str(request["account_id"])
        entry = self._entry(account_id)
        name = clean_name(request.get("name"))
        self._check_unique(name, skip=account_id)
        old, entry["name"] = entry["name"], name
        self._save_registry()
        return {"ok": True, "message": f"Đã đổi tên \"{old}\" thành \"{name}\"."}

    def _delete(self, request: dict) -> dict:
        account_id = str(request["account_id"])
        entry = self._entry(account_id)
        if len(self.desks) <= 1:
            raise ValueError("Phải còn ít nhất một tài khoản. Tạo tài khoản mới trước khi xóa tài khoản này.")
        moved = self._to_trash(account_id, entry)
        del self.desks[account_id]
        self.registry["accounts"] = [a for a in self.registry["accounts"] if a["id"] != account_id]
        if self.registry["active"] == account_id:
            self.registry["active"] = self.registry["accounts"][0]["id"]
        self._save_registry()
        where = f" File được chuyển vào {moved}." if moved else ""
        return {"ok": True, "message": f"Đã xóa \"{entry['name']}\".{where}"}

    def _to_trash(self, account_id: str, entry: dict) -> str | None:
        """Chuyển file tài khoản, thông báo margin, bằng chứng khớp vào data/accounts/da_xoa/<id>_<giờ>/."""
        if self.folder is None or self.root is None:
            return None
        files = [self.folder / name for name in (
            f"{account_id}.json", f"{account_id}.lock", f"{account_id}_thong_bao.json",
            f"{account_id}{EVIDENCE_SUFFIX}")]
        files = [f for f in files if f.exists()]
        target = self.root / TRASH_NAME / f"{account_id}_{self.now_fn():%Y%m%d-%H%M%S}"
        target.mkdir(parents=True, exist_ok=True)
        (target / "thong_tin.json").write_text(json.dumps(
            {**entry, "deleted_at": self.now_fn().isoformat()}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        for path in files:
            shutil.move(str(path), str(target / path.name))
        logger.info("Đã chuyển tài khoản %s vào thùng rác %s", account_id, target)
        return str(Path("data") / "accounts" / TRASH_NAME / target.name)


def deleted_accounts(store_root: Path) -> list[dict]:
    """Các tài khoản trong thùng rác (để hiện danh sách; khôi phục làm tay)."""
    trash = store_root / TRASH_NAME
    items = []
    for folder in sorted(trash.iterdir()) if trash.exists() else ():
        try:
            info = json.loads((folder / "thong_tin.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        items.append({"folder": folder.name, "name": info.get("name", folder.name),
                      "deleted_at": info.get("deleted_at")})
    return items
