"""Nhận ra KẾT QUẢ ĐỢT ĐỊNH KỲ (ATO/ATC/PLO) từ luồng lần khớp đã chuẩn hóa (`Trade`).

Dùng cho bộ khớp định kỳ (`src/finance/matching.match_auction`) cần giá khớp P và khối lượng
khớp V thật của sàn. Nguồn không gửi một bản tin "kết quả đợt" riêng; kết quả nằm trong các lần
khớp. Quy luật đã kiểm chứng trên dữ liệu SSI thật 09/11/2026 (đợt ATO HOSE):
- Kết quả đợt là một loạt lần khớp có CÙNG một giờ sàn chung cho cả sàn (09:15:00.031, 250 mã),
  cùng một giá; tổng khối lượng của loạt bằng KL lũy kế đầu ngày.
- Loạt này tới máy chậm 3–5 giây so với giờ sàn.
- Mã không khớp được ở đợt mở cửa có lần khớp đầu trong phiên liên tục, mỗi mã một giờ riêng
  (09:15:00.133, 09:15:00.697...). Vì vậy không coi "lần khớp đầu sau 09:15" là kết quả đợt:
  chỉ nhận giờ sàn có từ MIN_SYMBOLS mã trở lên cùng khớp.
CHƯA KIỂM CHỨNG (chưa có dữ liệu buổi chiều): đợt ATC HOSE/HNX (14:45) và PLO HNX (14:45–15:00)
được giả định theo cùng quy luật. PLO: mọi lần khớp HNX sau đợt ATC tại đúng giá đóng cửa.

Module chỉ tính toán, không gọi mạng, không sửa tài khoản.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from src.data.schema import Exchange, Session, Trade, VN_TZ
from src.finance.matching import AuctionResult

# Mốc giờ sàn kết thúc đợt và sàn có đợt đó (docs/quy_tac_giao_dich.md).
AUCTION_END = {Session.ATO: time(9, 15), Session.ATC: time(14, 45)}
AUCTION_BOARDS = {Session.ATO: {Exchange.HOSE}, Session.ATC: {Exchange.HOSE, Exchange.HNX}}
WINDOW = timedelta(seconds=2)      # giờ sàn của loạt kết quả nằm trong [mốc, mốc + 2 giây)
MIN_SYMBOLS = 3                    # giờ sàn chung của từ 3 mã trở lên mới là kết quả đợt
QUIET = timedelta(seconds=2)       # giờ máy: 2 giây không thêm tin của loạt thì coi loạt đủ
NO_RESULT_AFTER = timedelta(seconds=60)  # giờ máy: quá mốc 60 giây chưa có kết quả → coi như không khớp
PLO_END = time(15)


@dataclass
class _Batch:
    exchange: Exchange
    session: Session
    stamp: datetime
    price: int
    volume: int = 0
    last_seen: datetime | None = None


@dataclass
class _Round:
    """Trạng thái một đợt (sàn, phiên) trong ngày."""
    stamps: dict[datetime, set[str]] = field(default_factory=lambda: defaultdict(set))
    stamp: datetime | None = None                     # giờ sàn của đợt, khi đã nhận ra
    buffer: dict[str, list[Trade]] = field(default_factory=lambda: defaultdict(list))


def _local(moment: datetime) -> datetime:
    return moment.astimezone(VN_TZ)


def _at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, tzinfo=VN_TZ)


class AuctionFeed:
    def __init__(self) -> None:
        self._day: date | None = None
        self._rounds: dict[tuple[Exchange, Session], _Round] = {}
        self._batches: dict[tuple[str, Session], _Batch] = {}
        self._done: dict[tuple[str, Session], int | None] = {}   # mã đã có kết quả đợt (giá hoặc None)
        self._last_price: dict[str, int] = {}               # giá khớp liên tục cuối trước 14:45 (HNX)

    # ----- trạng thái để nơi dùng hỏi -----
    def resolved(self, symbol: str, session: Session) -> bool:
        return (symbol, Session(session)) in self._done

    def auction_price(self, symbol: str, session: Session) -> int | None:
        return self._done.get((symbol, Session(session)))

    def closing_price(self, symbol: str) -> int | None:
        """Giá đóng cửa HNX cho PLO: giá đợt ATC; ATC không khớp thì giá khớp cuối trước đó."""
        price = self._done.get((symbol, Session.ATC))
        return price if price is not None else (
            self._last_price.get(symbol) if (symbol, Session.ATC) in self._done else None)

    def mark_resolved(self, symbol: str, session: Session) -> None:
        """Hết hạn chờ mà không có kết quả: ghi nhận "đợt không khớp" cho mã này."""
        self._done.setdefault((symbol, Session(session)), None)

    # ----- nhận dữ liệu -----
    def _new_day(self, day: date) -> None:
        if self._day != day:
            self._day = day
            self._rounds.clear()
            self._batches.clear()
            self._done.clear()
            self._last_price.clear()

    def feed(self, trade: Trade, exchange: Exchange, received: datetime) -> list[AuctionResult]:
        stamp = _local(trade.time)
        received = _local(received)
        self._new_day(stamp.date())
        exchange = Exchange(exchange)
        out: list[AuctionResult] = []
        for session, end in AUCTION_END.items():
            if exchange not in AUCTION_BOARDS[session]:
                continue
            start = _at(stamp.date(), end)
            if start <= stamp < start + WINDOW and not self.resolved(trade.symbol, session):
                out += self._auction_trade(trade, exchange, session, stamp, received)
                return out
        # Lần khớp ngoài khung kết quả đợt.
        out += self._close_batches_of(trade.symbol)
        if exchange == Exchange.HNX:
            if stamp.time() < AUCTION_END[Session.ATC]:
                self._last_price[trade.symbol] = trade.price
            elif stamp.time() < PLO_END and self.resolved(trade.symbol, Session.ATC):
                close = self.closing_price(trade.symbol)
                if close is not None and trade.price == close:
                    out.append(AuctionResult(trade.symbol, exchange, Session.PLO, stamp,
                                             trade.price, trade.volume))
        return out

    def _auction_trade(self, trade: Trade, exchange: Exchange, session: Session,
                       stamp: datetime, received: datetime) -> list[AuctionResult]:
        rnd = self._rounds.setdefault((exchange, session), _Round())
        if rnd.stamp is None:
            rnd.stamps[stamp].add(trade.symbol)
            rnd.buffer[trade.symbol].append(trade)
            if len(rnd.stamps[stamp]) < MIN_SYMBOLS:
                return []
            rnd.stamp = stamp   # đủ nhiều mã cùng một giờ sàn: đây là giờ của đợt
            out: list[AuctionResult] = []
            for symbol, trades in rnd.buffer.items():
                for item in trades:
                    out += self._add(item, exchange, session, rnd.stamp, received)
            rnd.buffer.clear()
            return out
        return self._add(trade, exchange, session, rnd.stamp, received)

    def _add(self, trade: Trade, exchange: Exchange, session: Session, round_stamp: datetime,
             received: datetime) -> list[AuctionResult]:
        key = (trade.symbol, session)
        if _local(trade.time) != round_stamp:
            # Lần khớp liên tục ngay sau đợt: loạt kết quả của mã (nếu có) đã đủ.
            return self._finish(key)
        batch = self._batches.get(key)
        if batch is None:
            batch = self._batches[key] = _Batch(exchange, session, round_stamp, trade.price)
        if trade.price != batch.price:   # một đợt chỉ có một giá: tin lạ, không cộng
            return []
        batch.volume += trade.volume
        batch.last_seen = received
        return []

    def _finish(self, key: tuple[str, Session]) -> list[AuctionResult]:
        batch = self._batches.pop(key, None)
        if batch is None:
            return []
        self._done[key] = batch.price
        return [AuctionResult(key[0], batch.exchange, batch.session, batch.stamp, batch.price, batch.volume)]

    def _close_batches_of(self, symbol: str) -> list[AuctionResult]:
        out = []
        for session in AUCTION_END:
            out += self._finish((symbol, session))
        return out

    def flush(self, now: datetime) -> list[AuctionResult]:
        """Gọi định kỳ: loạt không thêm tin trong QUIET giây được coi là đủ."""
        now = _local(now)
        out = []
        for key, batch in list(self._batches.items()):
            if batch.last_seen is not None and now - batch.last_seen >= QUIET:
                out += self._finish(key)
        return out

    @staticmethod
    def overdue(session: Session, now: datetime) -> bool:
        """Đã quá hạn chờ kết quả đợt (giờ máy) chưa."""
        now = _local(now)
        return now >= _at(now.date(), AUCTION_END[Session(session)]) + NO_RESULT_AFTER

    @staticmethod
    def awaiting_window(session: Session, now: datetime) -> bool:
        """Đang trong khoảng chờ kết quả: từ mốc kết thúc đợt tới hạn chờ."""
        now = _local(now)
        end = _at(now.date(), AUCTION_END[Session(session)])
        return end <= now < end + NO_RESULT_AFTER
