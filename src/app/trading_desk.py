"""Bàn giao dịch GIẢ LẬP trên dữ liệu trực tiếp.

Nối dữ liệu thị trường đã chuẩn hóa với tài khoản giả lập (`SimAccount`) và
bộ khớp liên tục. Lệnh KHÔNG gửi ra sàn: bộ khớp so lệnh với sổ lệnh thật đang công bố
để quyết định khớp, giá khớp, khối lượng khớp (docs/quy_tac_giao_dich.md).

Module này không gọi SSI. Nó nhận một `MarketView` (dịch vụ xem trực tiếp cung cấp):
    snapshot(mã) -> SymbolSnapshot | None, session(sàn) -> Session | None, is_live() -> bool

Quy ước tích hợp (ghi lại để bảo vệ và báo cáo):
- Sổ lệnh "còn hiệu lực tới bây giờ": luồng SSI chỉ gửi khi sổ lệnh ĐỔI, nên khi kết nối còn sống
  (is_live) sổ lệnh mới nhất được coi là đúng tại thời điểm xử lý (đóng dấu lại giờ). Mất kết nối
  thì không đóng dấu lại → bộ khớp từ chối vì dữ liệu cũ (QUOTE_TIME), không khớp bằng giá cũ.
- Lệnh thị trường (MTL/MOK/MAK) đặt và khớp trong một bước (`SimAccount.submit`). LO cũng qua
  `submit` khi có sổ lệnh để khớp ngay phần đối ứng sẵn có; phần dư nằm chờ.
- LO nằm chờ được đem khớp lại mỗi khi sổ lệnh của mã đó đổi (`on_quotes`).
- Trạng thái phiên: dùng cờ phiên của nguồn nếu đã nhận; chưa nhận thì None để tài khoản dùng
  lịch dự phòng (quyết định 22:19).
- Phiên định kỳ ATO/ATC/PLO: lệnh nhập trong phiên định kỳ chỉ nằm chờ (`place`, không khớp
  liên tục). Kết quả đợt (giá P, khối lượng V thật của sàn) được nhận ra từ luồng lần khớp
  (`auction_feed.AuctionFeed`) rồi đưa vào `SimAccount.settle_auction`. Từ 09:15 tới khi có kết quả
  ATO của mã (tối đa 60 giây), LO của mã đó KHÔNG được khớp liên tục, để lệnh đặt trong đợt mở cửa
  được xét theo giá mở cửa trước. Quá 60 giây chưa có kết quả thì coi như mã không khớp ở đợt đó.
- Giờ nghỉ trưa 11:30–13:00 (quy ước của app): nhận LO bằng `place`
  (không khớp), hủy/sửa được; từ 13:00 LO vào khớp liên tục ở lần sổ lệnh đổi đầu tiên. Đồng hồ
  báo nghỉ trưa thì coi là BREAK dù cờ nguồn còn "LO"/chưa rõ (cờ có thể chưa đổi lúc 11:30);
  riêng HALT/CLOSED của nguồn vẫn thắng.
- Tài khoản lưu bằng `AccountStore` sau mỗi thay đổi, chế độ LIVE (tách với phát lại).
"""
from __future__ import annotations

import copy
import json
import logging
import os
from dataclasses import replace
from datetime import datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol

from src.app.auction_feed import AuctionFeed
from src.app.evidence import EvidenceLog, build_rows
from src.data.market_store import DailyPrices, eod_band, eod_close, latest_eod
from src.data.raw_store import VN_TZ, now_vn
from src.data.schema import Exchange, Session, SymbolSnapshot, Trade
from src.finance import rules
from src.finance.account import AccountMode, SimAccount
from src.finance.calendar import TradingCalendar
from src.finance.margin import MarginLevel
from src.finance import margin_catalog
from src.finance.matching import AuctionResult
from src.finance.order_guide import AUCTION_NOTE, BREAK_NOTE, GUIDES, rejection_guide
from src.finance.orders import OrderError, OrderRequest
from src.finance.persistence import AccountStore, PersistenceError
from src.finance.pnl import calculate_pnl
from src.finance.rules import OrderSide, OrderType

logger = logging.getLogger("trading_desk")

ACCOUNT_ID = "live"
ACCOUNTS_DIR = Path(__file__).resolve().parents[2] / "data" / "accounts"  # Live/ tách replay/
MARKET_DIR = Path(__file__).resolve().parents[2] / "data" / "thi_truong"  # Giá ngày, cuối phiên
DEFAULT_CAPITAL = 100_000_000
MIN_CAPITAL, MAX_CAPITAL = 1_000_000, 100_000_000_000
CLOSE_PRICE_AFTER = time(15, 0)  # phát lại: từ giờ này giá đóng cửa của phiên đang phát mới được dùng
MAX_QUOTE_AGE = timedelta(seconds=5)  # chính sách kỹ thuật, công bố trên giao diện
ORDER_LIMIT = 80        # số lệnh gần nhất gửi lên giao diện
EXECUTION_LIMIT = 60
NAV_SAMPLE_SECONDS = 60  # mỗi phút ghi một điểm tài sản ròng (chỉ trong bộ nhớ, cho biểu đồ)
DESK_REQUESTS = {"order", "cancel", "amend", "max_qty", "reset", "deposit", "desk_state",
                 "margin_on", "margin_off"}
MARGIN_CHECK_SECONDS = 5        # kiểm tra tỷ lệ ký quỹ / tới hạn xử lý mỗi 5 giây
LIQUIDATION_RETRY_SECONDS = 30  # bán giải chấp chưa đủ thì đợi 30 giây mới đặt đợt tiếp
ALERT_LIMIT = 50
MARGIN_LEVEL_VI = {"SAFE": "An toàn", "WARNING": "Cảnh báo", "CALL": "Call margin",
                   "LIQUIDATION_DUE": "Tới hạn xử lý (bán giải chấp)"}
MIN_DEPOSIT = 1_000_000  # mỗi lần bổ sung vốn: 1 triệu – 100 tỷ, tổng vốn đã nạp tối đa 1.000 tỷ
MAX_CONTRIBUTED = 1_000_000_000_000


def settlement_stage(calendar, trade_day, today, lag: int = 2) -> int:
    """T+n hiện tại của một giao dịch: số ngày làm việc thanh toán đã qua kể từ ngày T (tối đa lag).

    Đếm theo lịch thanh toán VSDC (src/finance/calendar.py), nên bỏ qua cuối tuần và ngày nghỉ như 24/11.
    Ngoài khoảng lịch đã xác minh thì trả -1 (giao diện ghi "chưa rõ").
    """
    from src.finance.calendar import CalendarError, DayKind  # noqa: PLC0415
    try:
        for n in range(lag + 1):
            if calendar.add_business_days(trade_day, n + 1, DayKind.SETTLEMENT) > today:
                return n
        return lag
    except CalendarError:
        return -1


class MarketView(Protocol):
    def snapshot(self, symbol: str) -> SymbolSnapshot | None: ...
    def session(self, exchange: Exchange) -> Session | None: ...
    def is_live(self) -> bool: ...


def _num(value: Any) -> float | None:
    if value is None:
        return None
    return float(value) if isinstance(value, (Fraction, Decimal)) else value


def _issues(exc: OrderError) -> str:
    return " ".join(rejection_guide(issue) for issue in exc.issues) or str(exc)


AUCTION_SESSIONS = (Session.ATO, Session.ATC, Session.PLO)
# Cờ nguồn mà đồng hồ nghỉ trưa được phép thay bằng BREAK (cờ có thể chưa đổi lúc 11:30).
_BREAK_OVERRIDABLE = (None, Session.CONTINUOUS, Session.UNKNOWN, Session.BREAK)


def effective_session(exchange: Exchange, moment: datetime, source: Session | None) -> Session | None:
    """Phiên dùng để nhận/khớp lệnh: cờ nguồn, trừ khi đồng hồ đang ở giờ nghỉ trưa.

    Nguồn báo HALT/CLOSED/ATO... thì giữ nguyên (nguồn thắng, quyết định 22:19). Cờ "LO" hoặc chưa
    rõ giữa 11:30 và 13:00 coi là BREAK để lệnh không bị khớp bằng sổ lệnh cũ lúc nghỉ.

    Ngoại lệ duy nhất cho cờ CLOSED: SSI báo HNX là "C" ngay từ 14:45,
    không có cờ "PLO" (đã đối chiếu dữ liệu thật 17/11, 18/11). Nếu tin cờ đó thì không đặt được
    PLO, nên với HNX, cờ CLOSED trong 14:45–15:00 của ngày giao dịch được hiểu là phiên PLO.
    """
    if source == Session.CLOSED and exchange == Exchange.HNX:
        try:
            if rules.session_at(exchange, moment) == Session.PLO:
                return Session.PLO
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        return source
    if source not in _BREAK_OVERRIDABLE:
        return source
    try:
        clock = rules.session_at(exchange, moment)
    except Exception:  # pylint: disable=broad-exception-caught
        return source
    return Session.BREAK if clock == Session.BREAK else source


def order_types_meta(sessions: dict[Exchange, Session | None] | None = None) -> dict:
    """Loại lệnh dùng được theo sàn TRONG PHIÊN HIỆN TẠI + hướng dẫn ngắn.

    Giờ nghỉ trưa chỉ có LO (quy ước của app). Phiên không nhận lệnh (ngoài giờ...) thì hiện loại
    lệnh của phiên liên tục; đặt lệnh khi đó bị từ chối kèm giải thích phiên.
    """
    sessions = sessions or {}
    types, current = {}, {}
    for ex in Exchange:
        session = sessions.get(ex) or Session.CONTINUOUS
        allowed = rules.allowed_order_types(ex, session) or rules.allowed_order_types(ex, Session.CONTINUOUS)
        types[ex.value] = [t.value for t in OrderType if t in allowed]
        current[ex.value] = session.value
    guides = {t.value: {"summary": g.summary, "remainder": g.remainder, "available": g.available}
              for t, g in GUIDES.items()}
    return {"types": types, "sessions": current, "guides": guides, "auction_note": AUCTION_NOTE,
            "break_note": BREAK_NOTE, "max_quote_age": MAX_QUOTE_AGE.total_seconds()}


class TradingDesk:
    requests = DESK_REQUESTS  # loại yêu cầu dịch vụ xem trực tiếp chuyển tới bàn này

    def _session_of(self, exchange: Exchange, moment: datetime) -> Session:
        """Phiên đang dùng: cờ của nguồn nếu có, chưa có thì lịch dự phòng."""
        session = effective_session(exchange, moment, self.market.session(exchange))
        if session is not None:
            return Session(session)
        try:
            return rules.session_at(exchange, moment)
        except Exception:  # pylint: disable=broad-exception-caught
            return Session.UNKNOWN

    def meta(self) -> dict:
        moment = self.now_fn()
        meta = order_types_meta({ex: self._session_of(ex, moment) for ex in Exchange})
        meta["margin_ratios"] = margin_catalog.loan_ratios()  # tỷ lệ vay tối đa (%) theo mã, để hiện ở phiếu lệnh
        return meta

    def __init__(self, market: MarketView, store_root: Path | None = None, *,
                 account_id: str = ACCOUNT_ID, initial_cash: int = DEFAULT_CAPITAL,
                 now_fn=now_vn, market_dir: Path | None = None,
                 mode: AccountMode = AccountMode.LIVE, replay_info=None) -> None:
        self.market = market
        # LIVE: tài khoản giao dịch trên dữ liệu trực tiếp; REPLAY: tài khoản của phòng phát lại,
        # lưu ở thư mục riêng data/accounts/replay/ , không lẫn với tài khoản trực tiếp.
        self.mode = AccountMode(mode)
        # Phát lại: hàm trả {"gio_that", "gio_phat_lai", "phien"} ghi kèm mỗi dòng bằng chứng khớp
        # (bằng chứng phát lại ghi hai mốc giờ).
        self.replay_info = replay_info
        # Giá đóng cửa đã lưu (REST theo ngày + ảnh chụp cuối phiên) để định giá ngoài giờ.
        self.prices = DailyPrices(market_dir) if market_dir else None
        self.market_dir = market_dir
        self._eod: tuple[datetime | None, dict | None] = (None, None)
        self.store = AccountStore(store_root) if store_root else None
        self.account_id = account_id
        self.now_fn = now_fn
        self.notice: str | None = None
        self.fresh = False  # chưa có tài khoản lưu: giao diện mời nhập vốn trước khi giao dịch
        self.account = self._load(initial_cash)
        # Bằng chứng khớp: ghi từ lần khớp kế tiếp; lần khớp cũ không ghi bù.
        self.evidence = EvidenceLog(self.store.root / self.mode.value if self.store else None,
                                    self.account_id)
        self._exec_mark = len(self.account.executions)
        self._changed = True
        self._failed_symbols: dict[str, str] = {}
        self._nav_history: list[tuple[str, float]] = []
        self._nav_last: datetime | None = None
        self.auctions = AuctionFeed()
        self._last_tick: datetime | None = None
        # Margin: thông báo theo mức Rtt, bán giải chấp tự động.
        self.alerts: list[dict] = self._load_alerts()
        # Mức Rtt đã báo gần nhất (để bật lại dịch vụ không báo trùng).
        self._margin_level: str | None = next(
            (a.get("level") for a in reversed(self.alerts)
             if a.get("level") in ("SAFE", "NO_DEBT", "WARNING", "CALL", "LIQUIDATION_DUE")), None)
        self._margin_checked: datetime | None = None
        self._margin_status = None
        self._liquidation_orders: set[str] = set()
        self._liquidation_last: datetime | None = None
        self._no_shares_alerted = False

    # ----- tài khoản -----
    def _new(self, capital: int) -> SimAccount:
        return SimAccount(self.account_id, capital, mode=self.mode,
                          max_quote_age=MAX_QUOTE_AGE)

    def _load(self, capital: int) -> SimAccount:
        if self.store is None:
            return self._new(capital)
        try:
            return self.store.load(self.account_id, self.mode)
        except PersistenceError as exc:
            path = self.store.root / self.mode.value / f"{self.account_id}.json"
            self.fresh = not path.exists()
            if path.exists():
                # Không tự xóa tài khoản hỏng: báo cho người dùng, chạy tài khoản tạm.
                self.notice = (f"Không đọc được tài khoản đã lưu ({exc}). Đang dùng tài khoản tạm, "
                               "chưa ghi đè file cũ.")
                logger.error(self.notice)
                self.store = None
            return self._new(capital)

    def _save(self) -> None:
        self._changed = True
        self.fresh = False
        if self.store is None:
            return
        try:
            self.store.save(self.account)
        except PersistenceError as exc:
            self.notice = f"Chưa lưu được tài khoản: {exc}"
            logger.error(self.notice)

    # ----- thông báo margin (lưu file riêng cạnh tài khoản để tắt mở không mất) -----
    def _alerts_path(self) -> Path | None:
        if self.store is None:
            return None
        return self.store.root / self.mode.value / f"{self.account_id}_thong_bao.json"

    def _load_alerts(self) -> list[dict]:
        path = self._alerts_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else []
        except (OSError, ValueError):
            return []
        return [a for a in data if isinstance(a, dict)][-ALERT_LIMIT:] if isinstance(data, list) else []

    def _alert(self, level: str, text: str, moment: datetime) -> None:
        self.alerts.append({"time": moment.strftime("%d/%m %H:%M:%S"), "level": level, "text": text})
        self.alerts = self.alerts[-ALERT_LIMIT:]
        self._changed = True
        logger.info("Thông báo margin [%s]: %s", level, text)
        self._write_alerts()

    def _write_alerts(self) -> None:
        path = self._alerts_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.alerts, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, path)
        except OSError as exc:
            logger.error("Không lưu được thông báo margin: %s", exc)

    def _record_evidence(self, kind: str, session: Session | None, snap: SymbolSnapshot | None = None,
                         auction: AuctionResult | None = None) -> None:
        """Ghi bằng chứng cho các lần khớp mới sinh ra từ thao tác vừa xong.

        Gọi ngay sau mỗi thao tác có thể khớp. Mỗi thao tác chỉ chạm một mã, nên sổ lệnh/kết quả đợt
        truyền vào là đúng ngữ cảnh của các lần khớp mới.
        """
        executions = self.account.executions
        new = executions[self._exec_mark:]
        self._exec_mark = len(executions)
        if not new:
            return
        try:
            rows = build_rows(self.account, new, kind=kind,
                              session=session.value if session is not None else None,
                              recorded_at=self.now_fn(), snap=snap, auction=auction,
                              liquidation=self._liquidation_orders)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Không dựng được bằng chứng khớp")
            return
        if self.replay_info is not None:
            try:
                extra = dict(self.replay_info())
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Không lấy được giờ phát lại cho bằng chứng")
                extra = {}
            for row in rows:
                row["replay"] = extra
        self.evidence.write(rows)

    def _moment(self) -> datetime:
        """Đồng hồ tài khoản không được lùi."""
        now = self.now_fn()
        clock = self.account.snapshot().updated_at
        return max(now, clock) if clock is not None else now

    # ----- dữ liệu thị trường cho một mã -----
    def _context(self, symbol: str, moment: datetime):
        snap = self.market.snapshot(symbol)
        if snap is None or snap.info is None:
            raise OrderError(rules.RuleIssue(
                "MISSING_DAILY_INFO", f"Chưa có giá tham chiếu/trần/sàn của {symbol}."))
        quote = snap.quote
        if quote is not None and self.market.is_live():
            quote = replace(quote, time=moment)  # sổ lệnh mới nhất còn đúng tới bây giờ
        return snap, quote, effective_session(snap.exchange, moment, self.market.session(snap.exchange))

    def watched(self) -> set[str]:
        """Mã đang có lệnh chờ: dịch vụ không được lọc bỏ tin của các mã này."""
        return {o.symbol for o in self.account.orders if o.active}

    def awaiting_auction(self, symbol: str, exchange: Exchange, moment: datetime) -> bool:
        """Mã HOSE đang chờ kết quả đợt ATO (09:15 → có kết quả, tối đa 60 giây).

        Trong lúc này không khớp liên tục lệnh của mã, để LO/ATO nhập trong đợt mở cửa được xét
        theo giá mở cửa trước (docs/quy_tac_giao_dich.md: LO đặt trong ATO vẫn hiệu lực sang phiên liên tục).
        """
        return (Exchange(exchange) == Exchange.HOSE
                and AuctionFeed.awaiting_window(Session.ATO, moment)
                and not self.auctions.resolved(symbol, Session.ATO))

    def on_trades(self, trades: list[Trade]) -> None:
        """Lần khớp thật mới: tìm kết quả đợt định kỳ rồi khớp các lệnh giả lập đang chờ."""
        received = self.now_fn()
        found: list[AuctionResult] = []
        for trade in trades:
            snap = self.market.snapshot(trade.symbol)
            if snap is None:
                continue
            found += self.auctions.feed(trade, snap.exchange, received)
        self._settle(found)

    def tick(self) -> None:
        """Gọi định kỳ (~4 lần/giây): chốt loạt kết quả đã đủ, đóng đợt quá hạn chờ."""
        now = self.now_fn()
        if self._last_tick is not None and (now - self._last_tick).total_seconds() < 1:
            return
        self._last_tick = now
        self._settle(self.auctions.flush(now))
        active = [o for o in self.account.orders if o.active and o.created_at.date() == now.date()]
        changed = False
        for session in (Session.ATO, Session.ATC):
            if not AuctionFeed.overdue(session, now):
                continue
            kind = OrderType(session.value)
            for order in active:
                if not order.active or self.auctions.resolved(order.symbol, session):
                    continue
                if order.order_type != kind and not (session == Session.ATO and order.exchange == Exchange.HOSE):
                    continue
                self.auctions.mark_resolved(order.symbol, session)
                if order.order_type != kind:
                    continue  # LO chờ ATO: chỉ thôi chờ, đi tiếp sang khớp liên tục
                try:
                    closed = self.account.close_auction(symbol=order.symbol, exchange=order.exchange,
                                                        session=session, moment=self._moment())
                except OrderError as exc:
                    logger.warning("Không đóng được đợt %s của %s: %s", session.value, order.symbol, _issues(exc))
                    continue
                if closed:
                    changed = True
                    logger.info("Đợt %s không có kết quả khớp cho %s: %d lệnh hết hiệu lực",
                                session.value, order.symbol, len(closed))
        if changed:
            self._save()
        self.margin_check()
        self._notice_repay()

    def _settle(self, found: list[AuctionResult]) -> None:
        if not found:
            return
        mine = self.watched()
        changed = False
        for result in found:
            if result.symbol not in mine:
                continue
            snap = self.market.snapshot(result.symbol)
            if snap is None or snap.info is None:
                continue
            try:
                outcome = self.account.settle_auction(result, daily_info=snap.info, moment=self._moment())
            except OrderError as exc:
                logger.warning("Không khớp được đợt %s của %s: %s", result.session.value,
                               result.symbol, _issues(exc))
                continue
            self._record_evidence("dinh_ky", result.session, snap, auction=result)
            if outcome:
                changed = True
                logger.info("Đợt %s %s: giá %s, KL thật %s → %d lệnh giả lập cập nhật",
                            result.session.value, result.symbol, result.price, result.volume, len(outcome))
        if changed:
            self._save()

    def on_quotes(self, symbols: set[str]) -> None:
        """Sổ lệnh của các mã này vừa đổi: đem LO nằm chờ đi khớp lại."""
        targets = symbols & self.watched()
        if not targets:
            return
        filled = False
        for symbol in sorted(targets):
            moment = self._moment()
            snap = self.market.snapshot(symbol)
            if snap is not None and self.awaiting_auction(symbol, snap.exchange, moment):
                continue
            try:
                snap, quote, session = self._context(symbol, moment)
                if quote is None:
                    continue
                results = self.account.process(quote, daily_info=snap.info, moment=moment,
                                               market_session=session)
                self._record_evidence("lien_tuc", session, snap)
            except OrderError as exc:
                # Ví dụ: ngoài phiên liên tục, sổ lệnh lạ. Không khớp, ghi một lần cho mỗi lý do.
                reason = _issues(exc)
                if self._failed_symbols.get(symbol) != reason:
                    self._failed_symbols[symbol] = reason
                    logger.info("Chưa khớp lại %s: %s", symbol, reason)
                continue
            self._failed_symbols.pop(symbol, None)
            if any(r.new_fills for r in results):
                filled = True
        if filled:
            self._save()

    # ----- yêu cầu từ giao diện -----
    def handle(self, request: dict) -> dict:
        kind = request.get("type")
        try:
            if kind == "order":
                return self._order(request)
            if kind == "cancel":
                return self._cancel(request)
            if kind == "amend":
                return self._amend(request)
            if kind == "max_qty":
                return self._max_qty(request)
            if kind == "reset":
                return self._reset(request)
            if kind == "deposit":
                return self._deposit(request)
            if kind == "margin_on":
                return self._margin_on(request)
            if kind == "margin_off":
                return self._margin_off()
            if kind == "desk_state":
                return {"ok": True, "state": self.state(), "meta": self.meta()}
        except OrderError as exc:
            return {"ok": False, "message": _issues(exc)}
        except (TypeError, ValueError, KeyError) as exc:
            return {"ok": False, "message": f"Yêu cầu không hợp lệ: {exc}"}
        return {"ok": False, "message": "Yêu cầu lạ."}

    def _order(self, request: dict) -> dict:
        """Đặt lệnh. Lệnh MUA có tích "Dùng tiền vay" khi tài khoản chưa bật margin: tự bật margin rồi đặt
        (tích ở đâu cũng được, không phải sang tab Margin bật trước). Lệnh bị từ
        chối thì tắt lại margin vừa bật (chưa phát sinh nợ), tài khoản như chưa có gì xảy ra."""
        auto_margin = (OrderSide(request["side"]) == OrderSide.BUY and bool(request.get("use_margin"))
                       and self.account.margin is None)
        if not auto_margin:
            return self._place_order(request)
        self._margin_on({})
        try:
            reply = self._place_order(request)
        except Exception:
            self._quiet_margin_off()
            raise
        if reply.get("ok"):
            reply["message"] = ("Đã bật giao dịch ký quỹ (margin) mô phỏng cho tài khoản này. "
                                + reply["message"])
        else:
            self._quiet_margin_off()
        return reply

    def _quiet_margin_off(self) -> None:
        """Tắt margin vừa tự bật khi lệnh không đặt được (chưa vay đồng nào, không thông báo)."""
        if self.account.margin is not None and not self.account.margin_debt:
            self.account.disable_margin(moment=self._moment())
            self._margin_status = None
            self._margin_level = None
            last = self.alerts[-1] if self.alerts else {}
            if last.get("level") == "INFO" and str(last.get("text", "")).startswith("Đã bật giao dịch ký quỹ"):
                self.alerts.pop()  # bỏ đúng thông báo vừa thêm lúc tự bật
                self._write_alerts()
            self._save()

    def _place_order(self, request: dict) -> dict:
        symbol = str(request["symbol"]).strip().upper()
        side = OrderSide(request["side"])
        order_type = OrderType(request["order_type"])
        quantity = int(request["quantity"])
        price = request.get("price")
        price = int(price) if order_type == OrderType.LO and price not in (None, "") else None
        # Chỉ vay margin khi người dùng bật "Dùng tiền vay" trên phiếu lệnh (mặc định tắt, 10/11/2026).
        use_margin = bool(request.get("use_margin")) and self.account.margin is not None
        moment = self._moment()
        snap, quote, session = self._context(symbol, moment)
        if self.mode == AccountMode.REPLAY and snap.exchange != Exchange.HOSE:
            # Bộ ghi chỉ lưu sổ lệnh/khớp lệnh HOSE, nên mã sàn khác không có dữ liệu để khớp.
            return {"ok": False, "message": f"{symbol} thuộc {snap.exchange.value}. Phòng phát lại chỉ có "
                                            "dữ liệu sàn HOSE nên chỉ đặt lệnh mã HOSE."}
        order_request = OrderRequest(symbol, snap.exchange, side, order_type, quantity, price)
        current = Session(session) if session is not None else self._session_of(snap.exchange, moment)
        auction = current in AUCTION_SESSIONS
        lunch = current == Session.BREAK
        debt_before = self.account.margin_debt
        waiting = self.awaiting_auction(symbol, snap.exchange, moment)
        if lunch:
            # Quy ước của app: nhận LO nằm chờ, không khớp; rules.py từ chối loại lệnh khác kèm lý do.
            order = self.account.place(order_request, moment=moment, daily_info=snap.info,
                                       market_session=current, use_margin=use_margin)
        elif auction or waiting:
            # Phiên định kỳ, hoặc vừa hết ATO mà chưa có kết quả: chỉ nhận lệnh, chưa khớp liên tục.
            if waiting and order_type != OrderType.LO:
                return {"ok": False, "message": f"{symbol} đang chờ kết quả đợt mở cửa (ATO) của sàn; "
                                                "đặt lại lệnh thị trường sau vài giây hoặc dùng LO."}
            order = self.account.place(order_request, moment=moment, daily_info=snap.info,
                                       market_session=session, closing_price=self.closing_price(snap),
                                       use_margin=use_margin)
        elif quote is not None:
            order = self.account.submit(order_request, quote, daily_info=snap.info, moment=moment,
                                        market_session=session, use_margin=use_margin)
        elif order_type == OrderType.LO:
            order = self.account.place(order_request, moment=moment, daily_info=snap.info,
                                       market_session=session, use_margin=use_margin)
        else:
            return {"ok": False, "message": "Chưa có sổ lệnh của mã này nên không đặt được lệnh "
                                            "thị trường. Dùng LO hoặc chờ sổ lệnh."}
        self._record_evidence("lien_tuc", current, snap)
        self._save()
        filled = order.filled_quantity
        text = (f"Đã đặt {side_vi(side)} {quantity:,} {symbol} ({order_type.value}). "
                + (f"Khớp ngay {filled:,} CP, giá TB {float(order.average_price) / 1000:,.2f}."
                   if filled else
                   "Đang nghỉ trưa: lệnh nằm chờ, từ 13:00 vào khớp liên tục." if lunch and order.active else
                   f"Lệnh chờ kết quả đợt {current.value} của sàn." if auction and order.active else
                   "Chưa khớp, lệnh đang chờ." if order.active
                   else f"Lệnh kết thúc: {status_vi(order.status.value)}."))
        borrowed = self.account.margin_debt - debt_before
        if borrowed > 0:
            text += f" Đã vay margin {borrowed:,.0f} đồng (lãi {self.account.margin.policy.annual_rate * 100:.1f}%/năm)."
        elif side == OrderSide.BUY and self.account.margin is not None:
            text += " Lệnh dùng tiền vay (margin) khi thiếu tiền." if use_margin else " Lệnh chỉ dùng tiền mặt."
        if self.account.margin is not None:
            self._margin_checked = None  # tính lại Rtt ngay ở lần kiểm tra sau
        return {"ok": True, "message": text, "order_id": order.id}

    def closing_price(self, snap: SymbolSnapshot) -> int | None:
        """Giá đóng cửa cho PLO (HNX). Ưu tiên giá đợt ATC nhận ra từ luồng; nếu dịch vụ vừa bật lại
        giữa phiên PLO thì dùng giá khớp cuối (sau 14:45 đó là giá đóng cửa hoặc giá PLO, bằng nhau)."""
        if snap.exchange != Exchange.HNX:
            return None
        price = self.auctions.closing_price(snap.symbol)
        if price is None and self._session_of(snap.exchange, self.now_fn()) == Session.PLO:
            price = snap.last_price
        return price

    def _find(self, order_id: str):
        for order in self.account.orders:
            if order.id == order_id:
                return order
        raise OrderError(rules.RuleIssue("UNKNOWN_ORDER", "Không tìm thấy lệnh."))

    def _cancel(self, request: dict) -> dict:
        order = self._find(str(request["order_id"]))
        moment = self._moment()
        snap, _, session = self._context(order.symbol, moment)
        self.account.cancel(order.id, moment=moment, daily_info=snap.info, market_session=session)
        self._save()
        return {"ok": True, "message": f"Đã hủy lệnh {order.symbol}."}

    def _amend(self, request: dict) -> dict:
        order = self._find(str(request["order_id"]))
        moment = self._moment()
        snap, quote, session = self._context(order.symbol, moment)
        price = request.get("price")
        quantity = request.get("quantity")
        self.account.amend(order.id, moment=moment, daily_info=snap.info, market_session=session,
                           price=int(price) if price not in (None, "") else None,
                           quantity=int(quantity) if quantity not in (None, "") else None)
        if quote is not None and session != Session.BREAK:  # giá mới có thể chạm sổ đối ứng ngay
            self.account.process(quote, daily_info=snap.info, moment=moment, market_session=session)
            self._record_evidence("lien_tuc", session, snap)
        self._save()
        return {"ok": True, "message": f"Đã sửa lệnh {order.symbol}."}

    def _max_qty(self, request: dict) -> dict:
        symbol = str(request["symbol"]).strip().upper()
        side = OrderSide(request["side"])
        if side == OrderSide.SELL:
            return {"ok": True, "quantity": max(0, self.account.available_shares(symbol))}
        moment = self._moment()
        snap, _, session = self._context(symbol, moment)
        order_type = OrderType(request.get("order_type") or OrderType.LO)
        closing = self.closing_price(snap) if order_type == OrderType.PLO else None
        price = int(request.get("price") or closing or snap.info.ceiling)
        use_margin = bool(request.get("use_margin"))  # theo ô "Dùng tiền vay" của phiếu lệnh
        account = self.account
        if use_margin and account.margin is None:
            # Tích vay khi chưa bật margin → đặt lệnh sẽ tự bật; "Tối đa" tính như đã bật, trên bản sao.
            account = copy.deepcopy(account)
            account.enable_margin(margin_catalog.vpbanks_policy(), moment=moment)
        if order_type in (OrderType.ATO, OrderType.ATC, OrderType.PLO):
            power = account.buying_power(price, daily_info=snap.info, moment=moment,
                                         market_session=session, order_type=order_type,
                                         closing_price=closing, use_margin=use_margin)
        else:  # LO và lệnh thị trường liên tục: tính theo LO tại giá nhập (thị trường: giá trần)
            power = account.buying_power(price, daily_info=snap.info, moment=moment,
                                         market_session=session, use_margin=use_margin)
        return {"ok": True, "quantity": power.quantity}

    # ----- margin -----
    def _margin_state(self) -> dict:
        try:
            return _margin_view(self)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.exception("Không dựng được trạng thái margin")
            return {"enabled": self.account.margin is not None, "error": str(exc),
                    "disclaimer": margin_catalog.DISCLAIMER}

    def _margin_on(self, request: dict) -> dict:
        if self.account.margin is not None:
            return {"ok": True, "message": "Tài khoản đã bật giao dịch ký quỹ."}
        expanded = bool(request.get("expanded"))
        policy = margin_catalog.vpbanks_policy(expanded=expanded)
        self.account.enable_margin(policy, moment=self._moment())
        self._margin_level = None
        self._margin_checked = None
        self._save()
        moment = self._moment()
        self._alert("INFO", f"Đã bật giao dịch ký quỹ mô phỏng ({policy.name}); "
                            f"{len(policy.securities)} mã được vay, lãi {policy.annual_rate * 100:.1f}%/năm.", moment)
        return {"ok": True, "message": "Đã bật giao dịch ký quỹ (margin) mô phỏng. Khi đặt mua, tích ô "
                                       "\"Dùng tiền vay\" ở phiếu lệnh để vay với các mã trong danh mục ký quỹ."}

    def _margin_off(self) -> dict:
        if self.account.margin is None:
            return {"ok": True, "message": "Tài khoản chưa bật giao dịch ký quỹ."}
        self.account.disable_margin(moment=self._moment())
        self._margin_status = None
        self._margin_level = None
        self._save()
        self._alert("INFO", "Đã tắt giao dịch ký quỹ (đã trả hết nợ).", self._moment())
        return {"ok": True, "message": "Đã tắt giao dịch ký quỹ."}

    # ----- giá để định giá danh mục -----
    def _latest_eod(self, today) -> dict | None:
        loaded_at, eod = self._eod
        now = self.now_fn()
        if self.market_dir is None:
            return None
        # Đọc lại sau 60 giây, hoặc khi ảnh đang giữ là của ngày sau `today` (phát lại vừa quay về phiên cũ).
        stale = eod is not None and str(eod.get("trading_date", "")) > today.isoformat()
        if loaded_at is None or stale or (now - loaded_at).total_seconds() > 60:
            eod = latest_eod(self.market_dir, today)
            self._eod = (now, eod)
        return eod

    def close_cutoff(self, moment: datetime):
        """Ngày muộn nhất được dùng giá đóng cửa đã lưu để định giá.

        Trực tiếp: hôm nay. Phát lại: chỉ phiên đã đóng cửa trước giờ phát lại (từ 15:00 thì tính cả phiên
        đang phát, trước đó lấy phiên trước). Giá đóng cửa lưu từ REST/ảnh cuối phiên là giá của cả ngày;
        dùng nó lúc phiên còn chạy là nhìn trước tương lai."""
        moment = moment.astimezone(VN_TZ)
        if self.mode != AccountMode.REPLAY or moment.time() >= CLOSE_PRICE_AFTER:
            return moment.date()
        return moment.date() - timedelta(days=1)

    def _close(self, symbol: str, today) -> tuple[int, Any] | None:
        """Giá đóng cửa gần nhất (ngày ≤ hôm nay): giá REST theo ngày hoặc giá khớp cuối trong ảnh chụp
        cuối phiên, lấy ngày muộn hơn (cùng ngày thì ưu tiên REST)."""
        best = None
        if self.prices is not None:
            bar = self.prices.latest(symbol, today)
            if bar is not None:
                best = (round(bar.close), bar.day)
        eod = self._latest_eod(today)
        price = eod_close(eod, symbol)
        if price:
            from datetime import date as _date  # noqa: PLC0415
            day = _date.fromisoformat(eod["trading_date"])
            if best is None or day > best[1]:
                best = (price, day)
        return best

    def mark_price(self, symbol: str, today) -> tuple[int | None, str | None, Any]:
        """(giá, nguồn, ngày) để định giá: khớp trực tiếp → đóng cửa đã lưu → tham chiếu."""
        snap = self.market.snapshot(symbol)
        if snap is not None and snap.last_price:
            return snap.last_price, "truc_tiep", None
        close = self._close(symbol, today)
        if close is not None:
            return close[0], "dong_cua", close[1]
        if snap is not None and snap.info is not None:
            return snap.info.ref_price, "tham_chieu", None
        return None, None, None

    def price_band(self, symbol: str, source: str | None, day) -> tuple[int, int | None, int | None] | None:
        """(tham chiếu, trần, sàn) ứng với giá TT đang dùng, để tô màu giá như bảng điện.

        Giá trực tiếp / giá tham chiếu: dải của hôm nay. Giá đóng cửa ngày D: dải của ngày D (danh mục
        đang nạp nếu đúng ngày D, rồi ảnh chụp cuối phiên D); thiếu cả hai thì lấy giá đóng cửa phiên trước
        D làm tham chiếu (chỉ đủ để tô tăng/giảm, không biết trần/sàn). Không có gì thì None (để màu thường)."""
        snap = self.market.snapshot(symbol)
        info = snap.info if snap is not None else None
        if source in ("truc_tiep", "tham_chieu"):
            return (info.ref_price, info.ceiling, info.floor) if info is not None else None
        if source != "dong_cua" or day is None:
            return None
        if info is not None and info.trading_date == day:
            return info.ref_price, info.ceiling, info.floor
        eod = self._latest_eod(day)
        if eod and eod.get("trading_date") == day.isoformat():
            band = eod_band(eod, symbol)
            if band is not None:
                return band
        if self.prices is not None:
            previous = self.prices.latest(symbol, day - timedelta(days=1))
            if previous is not None and previous.close:
                return round(previous.close), None, None
        return None

    def _margin_prices(self, symbols) -> tuple[dict[str, int], dict[str, int]]:
        """(marks, refs): marks = giá khớp gần nhất (ngoài giờ: giá đóng cửa đã lưu), refs = tham chiếu."""
        marks, refs = {}, {}
        today = self.close_cutoff(self.now_fn())
        for symbol in symbols:
            snap = self.market.snapshot(symbol)
            if snap is not None and snap.info is not None:
                refs[symbol] = snap.info.ref_price
            price, _, _ = self.mark_price(symbol, today)
            if price:
                marks[symbol] = price
        return marks, refs

    def margin_check(self, force: bool = False):
        """Tính trạng thái ký quỹ, sinh thông báo khi đổi mức, tự bán giải chấp khi tới hạn."""
        account = self.account
        if account.margin is None:
            self._margin_status = None
            return None
        now = self._moment()
        if (not force and self._margin_checked is not None
                and (now - self._margin_checked).total_seconds() < MARGIN_CHECK_SECONDS):
            return self._margin_status
        self._margin_checked = now
        held = ({s for s, q in account.snapshot().positions if q}
                | {p.symbol for p in account.snapshot().pending if p.quantity})
        marks, refs = self._margin_prices(held)
        facility = account.margin
        before = (facility.call_since, facility.liquidation_since)
        try:
            status = account.margin_status(marks, moment=now, refs=refs)
        except OrderError as exc:
            logger.warning("Chưa tính được tỷ lệ ký quỹ: %s", _issues(exc))
            return self._margin_status
        self._margin_status = status
        if (account.margin.call_since, account.margin.liquidation_since) != before:
            self._save()
        self._margin_alerts(status, now)
        if status.level == MarginLevel.LIQUIDATION_DUE:
            self._force_sell(marks, refs, now)
        return status

    def _margin_alerts(self, status, now: datetime) -> None:
        level = status.level.value
        if status.ratio is None and level == "SAFE":
            level = "NO_DEBT"
        if level == self._margin_level:
            return
        previous, self._margin_level = self._margin_level, level
        self._no_shares_alerted = False
        ratio =f"{status.ratio:.1f}%" if status.ratio is not None else "—"
        policy = self.account.margin.policy
        if level == "WARNING":
            text = (f"Cảnh báo: tỷ lệ ký quỹ Rtt {ratio} ≤ {policy.warning:.0f}%. Chưa bị call; nên nộp thêm tiền "
                    "hoặc giảm dư nợ.")
        elif level == "CALL":
            text = (f"CALL MARGIN: Rtt {ratio} dưới tỷ lệ duy trì {policy.maintenance:.0f}%. Cần nộp thêm khoảng "
                    f"{status.required_cash:,.0f} đồng (hoặc bán bớt) để về {policy.restore:.0f}%")
            if status.deadline:
                text += f", hạn bổ sung tới hết ngày {status.deadline:%d/%m/%Y}"
            if status.liquidation_from:
                text += (f". Rtt đã ≤ {policy.liquidation:.0f}%: sẽ bị xử lý tài sản từ "
                         f"{status.liquidation_from:%d/%m/%Y} nếu chưa về {policy.restore:.0f}%")
            text += "."
        elif level == "LIQUIDATION_DUE":
            text = "XỬ LÝ TÀI SẢN: " + " ".join(status.reasons) + " Hệ thống giả lập sẽ đặt lệnh bán trong phiên liên tục."
        elif level == "SAFE" and previous in ("WARNING", "CALL", "LIQUIDATION_DUE"):
            text = f"Tài khoản đã an toàn trở lại: Rtt {ratio}."
        elif level == "NO_DEBT" and previous in ("WARNING", "CALL", "LIQUIDATION_DUE"):
            text = "Đã hết dư nợ margin."
        else:
            return
        self._alert(level, text, now)

    def _notice_repay(self) -> None:
        """Tiền bán về (T+2) tự động trả nợ margin: báo một lần (chính sách eMargin VPBankS mục 17 —
        "Hệ thống thực hiện thu nợ tự động khi tài khoản có tiền"). App gộp một tài khoản (quyết định
        10/11/2026, không tách tiểu khoản thường/ký quỹ như VPBankS), nên MỌI tiền bán đều bị trừ vào
        nợ, không chỉ tiền trong tiểu khoản ký quỹ như ngoài đời; ghi rõ ở đây để không hiểu nhầm là lỗi.
        Bổ sung vốn có thông báo riêng ở `_deposit`.

        Sửa 28/11/2026: lấy các lần trả nợ do tài khoản tự ghi (`take_repay_events`), thay cho so nợ
        trước/sau trong `state()` — vòng kiểm tra margin định kỳ (`tick`) thường cho đồng hồ chạy và trả
        nợ trước nên cách cũ gần như không bao giờ báo."""
        for moment, settled, repaid, left in self.account.take_repay_events():
            text = (f"Tiền bán về {settled:,.0f} đồng đã tự động trả nợ margin {repaid:,.0f} đồng "
                    "(lãi trước, gốc sau, như VPBankS thu nợ khi tài khoản có tiền); " +
                    (f"dư nợ còn {left:,.0f} đồng." if left > 0 else "đã hết nợ vay.") +
                    " App gộp một tài khoản nên tiền bán mã nào cũng bị trừ vào nợ.")
            self._alert("INFO", text, moment)

    def _force_sell(self, marks: dict[str, int], refs: dict[str, int], now: datetime) -> None:
        """Bán giải chấp GIẢ LẬP: LO giá sàn (bán ngay vào bên mua thật) trong phiên liên tục."""
        account = self.account
        if any(o.active for o in account.orders if o.id in self._liquidation_orders):
            return  # đợt trước chưa xong
        if (self._liquidation_last is not None
                and (now - self._liquidation_last).total_seconds() < LIQUIDATION_RETRY_SECONDS):
            return
        try:
            plan = account.liquidation_plan(marks, moment=now, refs=refs, sale_prices=marks)
        except OrderError as exc:
            logger.warning("Chưa lập được kế hoạch bán giải chấp: %s", _issues(exc))
            return
        sold = []
        for item in plan.items:
            try:
                snap, quote, session = self._context(item.symbol, now)
            except OrderError:
                continue
            current = Session(session) if session is not None else self._session_of(snap.exchange, now)
            if current != Session.CONTINUOUS or quote is None or not self.market.is_live():
                continue  # chờ phiên liên tục có sổ lệnh thật
            request = OrderRequest(item.symbol, snap.exchange, OrderSide.SELL, OrderType.LO,
                                   item.quantity, snap.info.floor)
            try:
                order = account.submit(request, quote, daily_info=snap.info, moment=now, market_session=session)
            except OrderError as exc:
                logger.warning("Không đặt được lệnh bán giải chấp %s: %s", item.symbol, _issues(exc))
                continue
            self._liquidation_orders.add(order.id)
            self._record_evidence("lien_tuc", current, snap)
            sold.append(f"{item.quantity:,} {item.symbol} (khớp {order.filled_quantity:,})")
        if sold:
            self._liquidation_last = now
            self._save()
            self._alert("SOLD", "Đã đặt lệnh BÁN GIẢI CHẤP giả lập: " + ", ".join(sold)
                        + ". Tiền bán về sau T+2 nhưng được trừ ngay vào dư nợ quy đổi.", now)
        elif not plan.items and plan.shortfall and not self._no_shares_alerted:
            self._no_shares_alerted = True  # báo một lần cho mỗi lần tới hạn
            self._alert("LIQUIDATION_DUE", "Tới hạn xử lý nhưng chưa có cổ phiếu đã về để bán (chờ T+2). "
                                           "Nộp thêm tiền để tránh bị bán khi cổ phiếu về.", now)

    def _deposit(self, request: dict) -> dict:
        """Bổ sung vốn: nạp thêm tiền giả lập, giữ nguyên lệnh, danh mục, lịch sử (khác "tạo lại")."""
        amount = int(request.get("amount") or 0)
        if not MIN_DEPOSIT <= amount <= MAX_CAPITAL:
            return {"ok": False, "message": "Mỗi lần bổ sung từ 1 triệu tới 100 tỷ đồng."}
        if self.account.contributed_capital + amount > MAX_CONTRIBUTED:
            return {"ok": False, "message": "Tổng vốn đã nạp tối đa 1.000 tỷ đồng (tiền giả lập)."}
        debt_before = self.account.margin_debt
        total = self.account.deposit(amount, moment=self._moment())
        self._save()
        text = (f"Đã bổ sung {amount:,} đồng. Tổng vốn đã nạp {int(total):,} đồng; "
                "lãi/lỗ tính trên tổng vốn này.")
        repaid = debt_before - self.account.margin_debt
        if repaid > 0:
            # Chính sách eMargin VPBankS mục 17: tài khoản có tiền thì tự thu nợ (lãi trước, gốc sau).
            left = self.account.margin_debt
            text += (f" Đang có nợ vay margin nên {repaid:,.0f} đồng trong số tiền nạp đã tự động trả nợ "
                     f"(lãi trước, gốc sau, như VPBankS thu nợ khi tài khoản có tiền); "
                     + (f"dư nợ còn {left:,.0f} đồng." if left > 0 else "đã hết nợ vay.")
                     + " Cổ phiếu đã mua vẫn giữ nguyên.")
        return {"ok": True, "message": text}

    def _reset(self, request: dict) -> dict:
        capital = int(request.get("capital") or DEFAULT_CAPITAL)
        if not MIN_CAPITAL <= capital <= MAX_CAPITAL:
            return {"ok": False, "message": "Vốn từ 1 triệu tới 100 tỷ đồng."}
        self._nav_history.clear()
        self._nav_last = None
        old_revision = getattr(self.account, "_storage_revision", 0)
        self.account = self._new(capital)
        # AccountStore chống ghi đè nhầm bằng số revision; tài khoản mới tiếp nối revision cũ.
        self.account._storage_revision = old_revision  # pylint: disable=protected-access
        self._exec_mark = 0
        self._failed_symbols.clear()
        self._save()
        # Khi chạy qua DeskGroup chỉ tới được đây nếu tài khoản chưa giao dịch: đặt vốn ban đầu.
        return {"ok": True, "message": f"Đã đặt vốn giả lập {capital:,} đồng."}

    # ----- trạng thái gửi lên giao diện -----
    def take_changed(self) -> bool:
        changed, self._changed = self._changed, False
        return changed

    def state(self) -> dict:
        account = self.account
        moment = self._moment()
        before = account.snapshot()
        active_before = {o.id for o in account.orders if o.active}
        # Cho đồng hồ tài khoản chạy tới bây giờ: CP/tiền đến hạn T+2 được ghi có, lệnh hết ngày
        # hết hiệu lực — kể cả khi không có lệnh hay lần khớp nào kích hoạt.
        snap = account.advance(moment)
        if (snap.pending != before.pending or snap.positions != before.positions
                or {o.id for o in account.orders if o.active} != active_before):
            self._save()
        self._notice_repay()
        held = {s for s, q in snap.positions if q} | {p.symbol for p in snap.pending if p.quantity}
        marks, mark_info, bands = {}, {}, {}
        for symbol in held:
            price, source, day = self.mark_price(symbol, self.close_cutoff(moment))
            if price:
                marks[symbol] = price
                mark_info[symbol] = (source, day.strftime("%d/%m") if day else None)
                bands[symbol] = self.price_band(symbol, source, day)
        try:
            report = calculate_pnl(account.executions, marks, as_of=moment, fees=account.fees,
                                   interest=account.interest_cost)
        except ValueError as exc:
            logger.error("Không tính được lãi/lỗ: %s", exc)
            report = None
        positions = []
        market_value = 0
        for p in (report.positions if report else ()):
            pending = sum(s.quantity for s in snap.pending if s.symbol == p.symbol)
            market_value += p.market_value or 0
            positions.append({
                "symbol": p.symbol, "quantity": p.quantity, "pending": pending,
                "available": max(0, account.available_shares(p.symbol)),
                "avg_cost": _num(p.average_cost), "mark": p.mark_price,
                # Màu giá TT như bảng điện (ceiling/floor/ref/up/down; None = màu thường).
                "tone": price_tone(p.mark_price, bands.get(p.symbol)),
                "ref": (bands.get(p.symbol) or (None,))[0],
                "value": p.market_value, "pnl": _num(p.unrealized_net),
                "pnl_pct": (_num(p.unrealized_net / p.cost) * 100) if p.cost and p.unrealized_net is not None else None,
                "days": _num(p.holding_days),
                # Giá TT lấy từ đâu: truc_tiep (bảng điện), dong_cua (ngày ...), tham_chieu.
                "mark_source": mark_info.get(p.symbol, (None, None))[0],
                "mark_date": mark_info.get(p.symbol, (None, None))[1]})
        pending_cash = sum((s.cash for s in snap.pending), Decimal(0))
        nav = snap.cash + pending_cash + market_value - account.margin_debt
        for p in positions:  # tỷ trọng trong tài sản ròng
            p["weight"] = (p["value"] / float(nav) * 100) if p["value"] and nav > 0 else None

        # Khoản đang chờ thanh toán: CP mua chờ về, tiền bán chờ về; đang ở T+ mấy, về lúc nào.
        by_id = {e.id: e for e in account.executions}
        calendar = TradingCalendar()
        today = moment.date()
        settlements = []
        for s in sorted(snap.pending, key=lambda x: x.due_at):
            e = by_id.get(s.execution_id)
            trade_day = e.time.date() if e else None
            stage = settlement_stage(calendar, trade_day, today) if trade_day else -1
            settlements.append({
                "kind": "CP" if s.quantity else "Tiền", "symbol": s.symbol,
                "side": e.side.value if e else None, "quantity": s.quantity, "cash": _num(s.cash),
                "price": e.price if e else None,
                "trade_time": e.time.strftime("%d/%m %H:%M") if e else None,
                "due": s.due_at.strftime("%d/%m/%Y %H:%M"), "due_iso": s.due_at.isoformat(),
                "stage": stage, "hours_left": max(0.0, (s.due_at - moment).total_seconds() / 3600)})

        # Tài sản ròng theo thời gian (mỗi phút một điểm, trong bộ nhớ của dịch vụ).
        if self._nav_last is None or (moment - self._nav_last).total_seconds() >= NAV_SAMPLE_SECONDS:
            self._nav_history.append((moment.isoformat(), float(nav)))
            self._nav_history = self._nav_history[-600:]
            self._nav_last = moment
        orders = sorted(account.orders, key=lambda o: o.created_at, reverse=True)[:ORDER_LIMIT]
        margin = self._margin_state()
        return {
            "margin": margin, "alerts": list(reversed(self.alerts[-20:])),
            "account_id": account.account_id,
            "mode": ("Giả lập trên dữ liệu phát lại" if self.mode == AccountMode.REPLAY
                     else "Giả lập trên dữ liệu trực tiếp"),
            "replay": self.mode == AccountMode.REPLAY,
            # "initial" = tổng vốn đã nạp (vốn ban đầu + bổ sung): mốc tính lãi/lỗ.
            "initial": _num(account.contributed_capital), "first_capital": _num(account.initial_cash),
            "deposits": [{"time": t.strftime("%d/%m %H:%M"), "amount": _num(a)} for t, a in account.deposits],
            "cash": _num(snap.cash),
            "available_cash": _num(snap.available_cash), "reserved_cash": _num(snap.reserved_cash),
            "pending_cash": _num(pending_cash), "market_value": market_value, "nav": _num(nav),
            "profit": _num(nav - account.contributed_capital),
            "profit_pct": _num((nav - account.contributed_capital) / account.contributed_capital * 100),
            "realized": _num(report.realized) if report else None,
            "fees": _num(report.paid_fees) if report else None,
            "tax": _num(report.paid_tax) if report else None,
            "positions": positions,
            "orders": [{
                "id": o.id, "time": o.created_at.strftime("%H:%M:%S"),
                "date": o.created_at.date().isoformat(), "symbol": o.symbol,
                "side": o.side.value, "type": o.original_type.value, "now_type": o.order_type.value,
                "quantity": o.quantity, "price": o.price, "filled": o.filled_quantity,
                "avg": _num(o.average_price), "status": o.status.value, "active": o.active,
                "cancelled": o.cancelled_quantity,
                "use_margin": o.side == OrderSide.BUY and o.id not in account.cash_only_orders} for o in orders],
            "executions": [{
                "time": e.time.strftime("%H:%M:%S"), "symbol": e.symbol, "side": e.side.value,
                "price": e.price, "quantity": e.quantity, "fee": _num(e.fee), "tax": _num(e.tax),
                "due": e.due_at.strftime("%d/%m %H:%M")}
                for e in reversed(account.executions[-EXECUTION_LIMIT:])],
            "fee_rates": {"buy": _num(account.fees.buy_rate), "sell": _num(account.fees.sell_rate),
                          "tax": _num(account.fees.sell_tax)},
            "unrealized": _num(report.unrealized_net) if report else None,
            "missing_prices": list(report.missing_prices) if report else [],
            "mark_sources": sorted({f"{s}:{d}" if d else s for s, d in mark_info.values()}),
            "settlements": settlements,
            "nav_history": list(self._nav_history),
            "setup_needed": self.fresh and not account.orders,
            "as_of": moment.isoformat(),
            "notice": self.notice,
        }


def _date(day) -> str | None:
    return day.strftime("%d/%m/%Y") if day else None


def _margin_view(desk: "TradingDesk") -> dict:
    account = desk.account
    facility = account.margin
    if facility is None:
        return {"enabled": False, "disclaimer": margin_catalog.DISCLAIMER}
    status = desk.margin_check()
    policy = facility.policy
    view = {
        "enabled": True, "policy": policy.name, "disclaimer": margin_catalog.DISCLAIMER,
        "rate": _num(policy.annual_rate * 100), "overdue_rate": _num(policy.annual_rate * policy.overdue_multiplier * 100),
        "thresholds": {"initial": _num(policy.initial), "warning": _num(policy.warning),
                       "maintenance": _num(policy.maintenance), "liquidation": _num(policy.liquidation),
                       "restore": _num(policy.restore)},
        "grace_days": policy.grace_days, "term_days": policy.term_days, "credit_cap": policy.credit_cap,
        "principal": _num(facility.principal), "interest": _num(facility.interest),
        "paid_interest": _num(facility.paid_interest), "debt": _num(account.margin_debt),
        "tranches": [{"start": _date(s), "due": _date(d), "amount": _num(a)} for s, d, a in facility.tranches],
        "lendable": len(policy.securities),
    }
    if status is not None:
        view.update({
            "ratio": _num(status.ratio), "level": status.level.value,
            "level_vi": MARGIN_LEVEL_VI.get(status.level.value, status.level.value),
            "collateral": _num(status.collateral), "net_debt": _num(status.net_debt),
            "call_since": _date(status.call_since), "deadline": _date(status.deadline),
            "liquidation_from": _date(status.liquidation_from), "reasons": list(status.reasons),
            "next_due": _date(status.next_due), "overdue": _num(status.overdue_principal),
            "required_cash": _num(status.required_cash)})
    return view


def price_tone(price: int | None, band: tuple[int, int | None, int | None] | None) -> str | None:
    """Màu của một giá theo quy ước bảng điện Việt Nam (cùng luật hàm `tone` của live_board.html):
    chạm trần → "ceiling", chạm sàn → "floor", bằng tham chiếu → "ref", cao hơn → "up", thấp hơn → "down"."""
    if not price or band is None or not band[0]:
        return None
    ref, ceiling, floor = band
    if ceiling is not None and price >= ceiling:
        return "ceiling"
    if floor is not None and price <= floor:
        return "floor"
    if price == ref:
        return "ref"
    return "up" if price > ref else "down"


def side_vi(side: OrderSide) -> str:
    return "MUA" if side == OrderSide.BUY else "BÁN"


def status_vi(status: str) -> str:
    return {"OPEN": "chờ khớp", "PARTIAL": "khớp một phần", "FILLED": "đã khớp hết",
            "CANCELLED": "đã hủy", "EXPIRED": "hết hiệu lực"}.get(status, status)
