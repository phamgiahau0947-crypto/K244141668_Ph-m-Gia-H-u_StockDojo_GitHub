"""Lấy trạng thái tài khoản giả lập cho trang Tài sản.

- Dịch vụ xem trực tiếp đang chạy: hỏi bàn giao dịch qua `ws://127.0.0.1:<cổng>/desk` (giá trực
  tiếp, lãi/lỗ đang chạy). Tài khoản lúc đó do dịch vụ giữ, trang KHÔNG ghi file để tránh hai nơi
  cùng ghi.
- Dịch vụ không chạy: đọc file tài khoản đã lưu (chỉ đọc), chưa có giá trực tiếp nên chưa tính
  được lãi tạm tính.
Không gọi SSI.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import logging
import os

from src.app.accounts import DeskGroup
from src.app.trading_desk import ACCOUNTS_DIR, MARKET_DIR
from src.data.market_store import DailyPrices
from src.ssi_api import live_hub

logger = logging.getLogger("account_feed")

# Hai loại tài khoản: "live" = giao dịch trên dữ liệu trực tiếp (dịch vụ bảng điện, cổng 8765);
# "replay" = tài khoản của phòng phát lại (dịch vụ phát lại, cổng 8766), lưu riêng data/accounts/replay/.
# Các trang Tài khoản/Tài sản/Margin/Hiệu quả đầu tư chọn loại ở ô đầu trang (account_bar), lưu ở session_state.
# Tab Mô phỏng chỉ dùng tài khoản trực tiếp → gọi only_live() ở đầu trang. Hiệu quả đầu tư
# xem được cả phát lại và trực tiếp.
LIVE, REPLAY = "live", "replay"
SOURCE_KEY = "account_source"
LOCK_KEY = "_account_source_lock"  # trang đang mở ép một loại tài khoản (Mô phỏng: luôn trực tiếp)
# Loại mặc định theo nơi vừa giao dịch. Mở tab Phát lại → các trang tài khoản
# (Tài khoản, Tài sản, Margin) mặc định tài khoản phát lại; mở Bảng điện → về tài khoản trực tiếp. Ô chọn
# vẫn đổi tay được. Khóa thường (không phải khóa của widget) nên còn giữ khi chuyển trang.
PREF_KEY = "_account_source_pref"
REPLAY_PORT = 8766  # = src.ssi_api.replay_hub.REPLAY_PORT (không import để trang không nạp phần phát lại)


def source() -> str:
    try:
        import streamlit as st  # noqa: PLC0415
        lock = st.session_state.get(LOCK_KEY)
        if lock in (LIVE, REPLAY):
            return lock
        value = st.session_state.get(SOURCE_KEY) or st.session_state.get(PREF_KEY, LIVE)
    except Exception:  # pylint: disable=broad-exception-caught  # ngoài Streamlit (kiểm thử, script)
        return LIVE
    return REPLAY if value == REPLAY else LIVE


def prefer(kind: str) -> None:
    """Đặt loại tài khoản mặc định cho các trang tài khoản (gọi ở đầu tab Bảng điện / Phát lại)."""
    import streamlit as st  # noqa: PLC0415
    st.session_state[PREF_KEY] = REPLAY if kind == REPLAY else LIVE
    st.session_state.pop(SOURCE_KEY, None)  # ô chọn lần sau lấy theo mặc định mới


def only_live() -> None:
    """Trang chỉ làm việc với tài khoản trực tiếp (Mô phỏng), bất kể ô chọn ở trang khác đang chọn gì.
    Các trang có ô chọn (account_bar.source_picker) tự gỡ khóa này khi mở."""
    import streamlit as st  # noqa: PLC0415
    st.session_state[LOCK_KEY] = LIVE


def _port(port: int | None) -> int:
    if port is not None:
        return port
    return REPLAY_PORT if source() == REPLAY else live_hub.DEFAULT_PORT


def _mode():
    from src.finance.account import AccountMode  # noqa: PLC0415
    return AccountMode.REPLAY if source() == REPLAY else AccountMode.LIVE


def _group() -> DeskGroup:
    # Phát lại cũng định giá bằng giá đóng cửa đã lưu, nhưng chỉ của phiên đã đóng cửa trước giờ phát lại
    # (TradingDesk.close_cutoff), không dùng giá của ngày sau.
    return DeskGroup(_NoMarket(), ACCOUNTS_DIR, market_dir=MARKET_DIR, mode=_mode())


def refresh_closes(group: DeskGroup) -> int:
    """Bảng điện đang tắt thì tự lấy giá đóng cửa (SSI REST) cho mã đang giữ + VN-Index, lưu
    data/thi_truong/gia_ngay.csv. Mã đã có giá ngày gần nhất thì không gọi lại. Lỗi không chặn trang."""
    from dotenv import load_dotenv  # noqa: PLC0415
    from src.ssi_api.daily import ensure_closes  # noqa: PLC0415
    load_dotenv(ACCOUNTS_DIR.parents[1] / ".env")
    key, secret = os.getenv("SSI_API_KEY", "").strip(), os.getenv("SSI_API_SECRET", "").strip()
    if not key or not secret:
        return 0
    try:
        return ensure_closes(DailyPrices(MARKET_DIR), group.held_symbols() | {"VNINDEX"}, key, secret)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Không lấy được giá đóng cửa")
        return 0


def refresh_history(symbols, start) -> int:
    """Giá đóng cửa từng ngày từ ngày bắt đầu tập cho các mã đã giao dịch + VN-Index (SSI REST,
    chỉ hỏi phần còn thiếu). Lỗi không chặn trang."""
    from dotenv import load_dotenv  # noqa: PLC0415
    from src.ssi_api.daily import ensure_range  # noqa: PLC0415
    load_dotenv(ACCOUNTS_DIR.parents[1] / ".env")
    key, secret = os.getenv("SSI_API_KEY", "").strip(), os.getenv("SSI_API_SECRET", "").strip()
    if not key or not secret:
        return 0
    try:
        return ensure_range(DailyPrices(MARKET_DIR), set(symbols) | {"VNINDEX"}, start, key, secret)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Không lấy được giá ngày cho phân tích")
        return 0


def refresh_industries(symbols) -> dict[str, str]:
    """Ngành (ICB) của các mã qua SSI REST, chỉ hỏi mã chưa có, lưu data/thi_truong/nganh.json.
    Trả {mã: tên ngành}; không lấy được thì "Chưa rõ ngành". Lỗi không chặn trang."""
    from dotenv import load_dotenv  # noqa: PLC0415
    from src.ssi_api import industry  # noqa: PLC0415
    load_dotenv(ACCOUNTS_DIR.parents[1] / ".env")
    key, secret = os.getenv("SSI_API_KEY", "").strip(), os.getenv("SSI_API_SECRET", "").strip()
    if key and secret:
        try:
            industry.ensure(MARKET_DIR, symbols, key, secret)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Không lấy được ngành")
    return industry.names(MARKET_DIR, symbols)


def last_price(symbol: str) -> tuple[int | None, str | None, str]:
    """(giá gần nhất, sàn, ghi chú nguồn) để điền sẵn giá mua ở tab Mô phỏng.

    Lấy ngày muộn hơn giữa ảnh chụp cuối phiên (bộ ghi/bảng điện lưu 5 phút/lần trong phiên) và giá đóng
    cửa REST đã lưu; chưa có thì hỏi SSI REST giá đóng cửa của mã (chỉ đọc). Không có thì (None, None, "")."""
    from datetime import date  # noqa: PLC0415
    from src.data.market_store import eod_close, latest_eod  # noqa: PLC0415
    from src.data.raw_store import now_vn  # noqa: PLC0415
    today = now_vn().date()
    prices = DailyPrices(MARKET_DIR)
    eod = latest_eod(MARKET_DIR, today)
    best: tuple[int, date, str] | None = None
    if eod_close(eod, symbol):
        best = (eod_close(eod, symbol), date.fromisoformat(eod["trading_date"]), "giá khớp cuối")
    bar = prices.latest(symbol, today)
    if bar is None and best is None:
        from dotenv import load_dotenv  # noqa: PLC0415
        from src.ssi_api.daily import ensure_closes  # noqa: PLC0415
        load_dotenv(ACCOUNTS_DIR.parents[1] / ".env")
        key, secret = os.getenv("SSI_API_KEY", "").strip(), os.getenv("SSI_API_SECRET", "").strip()
        if key and secret:
            try:
                ensure_closes(prices, {symbol}, key, secret)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Không lấy được giá của %s", symbol)
            bar = prices.latest(symbol, today)
    if bar is not None and (best is None or bar.day > best[1]):
        best = (round(bar.close), bar.day, "giá đóng cửa")
    exchange = None
    row = ((eod or {}).get("rows") or {}).get(symbol)
    cols = (eod or {}).get("cols") or []
    if row and "ex" in cols:
        exchange = row[cols.index("ex")]
    if best is None:
        return None, exchange, ""
    return best[0], exchange, f"{best[2]} {best[1]:%d/%m/%Y}"


def load_account(account_id: str):
    """Đọc (chỉ đọc) file tài khoản để phân tích: sổ khớp, lệnh, vốn nạp. Dịch vụ bảng điện lưu file sau
    mỗi thao tác nên file luôn mới; trang này không ghi lại."""
    from src.finance.persistence import AccountStore  # noqa: PLC0415
    return AccountStore(ACCOUNTS_DIR).load(account_id, _mode())


class _NoMarket:
    """Không có dữ liệu thị trường (dịch vụ đang tắt)."""

    def snapshot(self, symbol):
        return None

    def session(self, exchange):
        return None

    def is_live(self):
        return False


@dataclass
class AccountView:
    state: dict | None
    live: bool          # True: có giá trực tiếp từ dịch vụ
    error: str | None = None


def _ask(payload: dict, port: int, timeout: float = 5.0) -> dict:
    from websockets.sync.client import connect  # noqa: PLC0415
    with connect(f"ws://127.0.0.1:{port}/desk", open_timeout=timeout, max_size=2**24) as ws:
        ws.send(json.dumps({**payload, "req_id": 1}))
        while True:
            reply = json.loads(ws.recv(timeout=timeout))
            if reply.get("type") == "desk_reply" and reply.get("req_id") == 1:
                return reply


def fetch(port: int | None = None) -> AccountView:
    port = _port(port)
    if live_hub.is_running(port):
        try:
            reply = _ask({"type": "desk_state"}, port)
            if reply.get("ok"):
                return AccountView(reply["state"], live=True)
            return AccountView(None, live=True, error=reply.get("message"))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return AccountView(None, live=True, error=f"Không hỏi được dịch vụ ({type(exc).__name__}).")
    group = _group()
    if group.mode.value == LIVE:
        refresh_closes(group)
    if source() == REPLAY:
        # Phòng phát lại đang tắt: đồng hồ tài khoản đứng ở giờ phát lại cuối cùng, không chạy theo giờ thật
        # (nếu không, T+2 và lãi vay sẽ "trôi" tới hôm nay dù phòng chưa phát tới).
        for desk in group.desks.values():
            desk.now_fn = _frozen(desk)
    return AccountView(group.state(), live=False)


def _frozen(desk):
    """Đồng hồ đứng yên cho tài khoản phát lại khi phòng tắt: giờ muộn hơn giữa giờ của tài khoản và vị trí
    phòng đã lưu (phòng phát qua 15:00 mà tài khoản không có lệnh thì giờ tài khoản vẫn đứng ở lần khớp
    cuối; dùng vị trí phòng để định giá theo giá đóng cửa của phiên vừa phát). Quay về mốc thì phòng lưu lại
    vị trí mới, nên không vượt quá chỗ phòng đã phát. KHÔNG dùng giờ thật: đồng hồ tài khoản không lùi
    được, nếu chạy tới hôm nay thì phòng phát lại không phát được các phiên cũ cho tài khoản đó nữa."""
    from datetime import datetime  # noqa: PLC0415
    from src.data.raw_store import VN_TZ  # noqa: PLC0415
    clock = desk.account.snapshot().updated_at
    try:
        saved = json.loads((ACCOUNTS_DIR / "replay" / "phong.json").read_text(encoding="utf-8"))
        room = datetime.fromisoformat(saved["position"])
    except (OSError, ValueError, KeyError, TypeError):
        room = None
    clock = max((c for c in (clock, room) if c is not None), default=datetime(2000, 1, 1, tzinfo=VN_TZ))
    return lambda: clock


def _send(payload: dict, port: int | None) -> dict:
    """Gửi yêu cầu tài khoản: qua dịch vụ nếu đang chạy (dịch vụ giữ tài khoản), không thì ghi
    file tài khoản trực tiếp."""
    port = _port(port)
    if source() == REPLAY and not live_hub.is_running(port):
        if payload.get("type") in ("deposit", "margin_on", "margin_off"):
            # Các thao tác này đóng dấu giờ lên tài khoản; khi phòng tắt không có giờ phát lại đúng.
            return {"ok": False, "message": "Mở phòng phát lại (tab Phát lại) trước khi thao tác với tài khoản phát lại."}
        group = _group()
        for desk in group.desks.values():
            desk.now_fn = _frozen(desk)
        group.now_fn = group.active.now_fn  # tên/giờ tạo của tài khoản mới theo giờ phát lại
        return group.handle(payload)
    if live_hub.is_running(port):
        try:
            return _ask(payload, port)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return {"ok": False, "message": f"Không gửi được tới dịch vụ ({type(exc).__name__})."}
    return _group().handle(payload)


def set_capital(capital: int, port: int | None = None) -> dict:
    """Đặt vốn ban đầu cho tài khoản đang chọn khi nó CHƯA giao dịch (lần đầu dùng app)."""
    return _send({"type": "reset", "capital": int(capital)}, port)


def new_account(name: str, capital: int, port: int | None = None) -> dict:
    """Tạo thêm một tài khoản ảo song song; tài khoản cũ giữ nguyên. Chọn luôn tài khoản mới."""
    return _send({"type": "account_new", "name": name, "capital": int(capital)}, port)


def select_account(account_id: str, port: int | None = None) -> dict:
    return _send({"type": "account_select", "account_id": account_id}, port)


def rename_account(account_id: str, name: str, port: int | None = None) -> dict:
    return _send({"type": "account_rename", "account_id": account_id, "name": name}, port)


def delete_account(account_id: str, port: int | None = None) -> dict:
    """Xóa tài khoản: chuyển file vào data/accounts/da_xoa/ (khôi phục tay được)."""
    return _send({"type": "account_delete", "account_id": account_id}, port)


def add_capital(amount: int, port: int | None = None) -> dict:
    """Bổ sung vốn vào tài khoản đang dùng: giữ nguyên lệnh, danh mục, lịch sử."""
    return _send({"type": "deposit", "amount": int(amount)}, port)


def set_margin(enabled: bool, expanded: bool = False, port: int | None = None) -> dict:
    """Bật/tắt giao dịch ký quỹ mô phỏng (tắt chỉ được khi đã hết nợ)."""
    return _send({"type": "margin_on", "expanded": expanded} if enabled else {"type": "margin_off"}, port)
