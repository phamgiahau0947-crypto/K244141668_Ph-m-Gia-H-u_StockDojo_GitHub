"""Khớp liên tục với sổ lệnh công khai; khớp phiên định kỳ theo giá khớp thật của sàn.

Theo docs/quy_tac_giao_dich.md. Mọi lệnh liên tục đều kiểm tra lại quy định (rules.py) trước khi xử lý.
Không tự tạo thanh khoản ngoài mức công khai.
Khớp định kỳ (ATO/ATC/PLO) nằm ở cuối file: match_auction / close_auction.
Một ContinuousMatcher đi cùng một OrderBook; gọi process ngay sau place,
và mỗi khi có Quote mới. Phải expire lệnh cũ trước khi sang phiên/ngày khác.

Giới hạn mô phỏng: không biết hàng đợi thật. Tại mức giá còn hiện diện,
chỉ bổ sung thanh khoản khi khối lượng công bố tăng; snapshot lặp không
cho ăn lại phần đã dùng. Khi mức biến mất rồi xuất hiện lại, coi là chào
mới. Đây là giả định bảo thủ, không phải tái dựng sổ lệnh đầy đủ của Sở.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

from src.data.schema import DailyInfo, Exchange, Quote, Session
from src.finance import rules
from src.finance.orders import Fill, Order, OrderBook, OrderRequest, fail
from src.finance.rules import OrderSide, OrderType


@dataclass(frozen=True)
class MatchResult:
    order: Order
    new_fills: tuple[Fill, ...]
    benchmark_price: int | None

    def __deepcopy__(self, memo):
        return self  # bất biến (xem orders.Order.__deepcopy__)

    @property
    def average_price(self) -> Fraction | None:
        """Giá bình quân lũy kế của lệnh, chính xác bằng phân số đồng."""
        return self.order.average_price

    @property
    def slippage(self) -> Fraction | None:
        """(Giá bình quân - giá đối ứng tốt nhất lúc đặt) / giá lúc đặt.

        Đây là tỷ lệ, không phải %. Với lệnh bán, số âm là bất lợi.
        Thiếu ảnh chụp lúc đặt thì None, không thay bằng giá lúc khớp.
        """
        if self.average_price is None or self.benchmark_price is None:
            return None
        return (self.average_price - self.benchmark_price) / self.benchmark_price


@dataclass
class _Liquidity:
    quote: Quote
    bids: dict[int, int]
    asks: dict[int, int]


class ContinuousMatcher:
    def __init__(self, book: OrderBook, *, max_quote_age: timedelta):
        if not isinstance(max_quote_age, timedelta) or max_quote_age <= timedelta(0):
            raise ValueError("Phải cấu hình tuổi dữ liệu tối đa dương trước khi khớp.")
        self.book = book
        self.max_quote_age = max_quote_age
        self._liquidity: dict[tuple[Exchange, str], _Liquidity] = {}
        self._benchmarks: dict[str, int | None] = {}
        self._resting: dict[str, int] = {}
        self._clock: datetime | None = None

    def _check_quote(self, quote: Quote, info: DailyInfo, now: datetime) -> Quote:
        stamp = rules.local_time(quote.time)
        if quote.symbol != info.symbol or info.trading_date != now.date():
            fail("QUOTE_CONTEXT", "Bảng giá và thông tin ngày phải cùng mã, đúng ngày xử lý.")
        if stamp.date() != now.date() or not timedelta(0) <= now - stamp <= self.max_quote_age:
            fail("QUOTE_TIME", "Bảng giá quá cũ, khác ngày hoặc ở tương lai; chưa thể khớp.")
        normalized = Quote(quote.symbol, stamp, tuple(quote.bids), tuple(quote.asks), quote.source)
        for level in normalized.bids + normalized.asks:
            if (not rules.valid_tick(info.exchange, level.price)
                    or not info.floor <= level.price <= info.ceiling
                    or type(level.volume) is not int or level.volume <= 0 or level.volume % 100):
                fail("QUOTE_LEVEL", "Mức giá công khai phải đúng bước/trần/sàn và khối lượng lô chẵn.")
        if normalized.bids and normalized.asks and normalized.bids[0].price >= normalized.asks[0].price:
            fail("CROSSED_BOOK", "Sổ giá giao nhau không dùng để khớp liên tục.")
        return normalized

    def _refresh(self, key: tuple[Exchange, str], quote: Quote) -> _Liquidity:
        old = self._liquidity.get(key)
        if old is not None and quote.time < old.quote.time:
            fail("QUOTE_OUT_OF_ORDER", "Không dùng bảng giá đến muộn thay cho bản mới hơn.")
        if old is not None and quote.time == old.quote.time and quote != old.quote:
            fail("QUOTE_CONFLICT", "Hai bảng giá cùng timestamp khác nội dung; chờ nguồn phân giải.")
        if old is not None and quote.source != old.quote.source:
            fail("SOURCE_CHANGED", "Đổi nguồn cần đối chiếu thanh khoản; không tự đặt lại khối lượng đã dùng.")
        def side_budget(name: str) -> dict[int, int]:
            levels = getattr(quote, name)
            if old is None or old.quote.time.date() != quote.time.date():
                return {p.price: p.volume for p in levels}
            displayed = {p.price: p.volume for p in getattr(old.quote, name)}
            remaining = getattr(old, name)
            return {p.price: min(p.volume, remaining[p.price] + max(0, p.volume - displayed[p.price]))
                    if p.price in displayed else p.volume for p in levels}
        return _Liquidity(quote, side_budget("bids"), side_budget("asks"))

    def process(self, quote: Quote, *, daily_info: DailyInfo, moment: datetime,
                market_session: Session, normal_security: bool = True) -> tuple[MatchResult, ...]:
        """Xử lý các lệnh cùng mã theo ưu tiên; lỗi đầu vào không làm hao thanh khoản.

        max_quote_age là chính sách kỹ thuật của nơi gọi, cần công bố trên UI.
        Chỉ ghi benchmark khi lần xử lý đầu đúng thời điểm tạo lệnh; benchmark
        đó giữ nguyên qua các lần khớp sau. Không tính lại theo giá mới thuận lợi hơn.
        """
        now = self.book._now(moment)
        if self._clock is not None and now < self._clock:
            fail("TIME_REVERSED", "Đồng hồ bộ khớp không được lùi.")
        if market_session != Session.CONTINUOUS:
            fail("MATCH_WRONG_SESSION", "Bộ khớp liên tục chỉ xử lý phiên liên tục đã xác nhận từ nguồn.")
        quote = self._check_quote(quote, daily_info, now)
        key = (daily_info.exchange, quote.symbol)
        liquidity = self._refresh(key, quote)
        orders = tuple(o for side in OrderSide for o in self.book.pending(
            symbol=quote.symbol, exchange=daily_info.exchange, side=side))
        # Kiểm tra toàn bộ trước khi sửa sổ. rules.py vẫn từ chối khi chưa xác minh.
        for order in orders:
            if order.created_at.date() != now.date():
                fail("ORDER_EXPIRED", "Cần dọn lệnh hết ngày trước khi khớp phiên mới.")
            if order.order_type != OrderType.LO and order.created_at != now:
                fail("MARKET_ORDER_DELAYED", "Lệnh thị trường phải được xử lý ngay khi nhập.")
            self.book._validate(OrderRequest(order.symbol, order.exchange, order.side,
                order.order_type, order.quantity, order.price), now, daily_info,
                market_session, normal_security)

        plans = []
        benchmarks = dict(self._benchmarks)
        for order in orders:
            levels = quote.asks if order.side == OrderSide.BUY else quote.bids
            budget = liquidity.asks if order.side == OrderSide.BUY else liquidity.bids
            if order.id not in benchmarks:
                benchmarks[order.id] = levels[0].price if levels and order.created_at == now else None
            left = order.remaining_quantity
            fills = []
            consumed = []
            resting = order.order_type == OrderType.LO and (
                order.updated_at < now or self._resting.get(order.id) == order.priority)
            for level in levels:
                if order.order_type == OrderType.LO and (
                    (order.side == OrderSide.BUY and level.price > order.price)
                    or (order.side == OrderSide.SELL and level.price < order.price)
                ):
                    break
                qty = min(left, budget[level.price])
                if qty:
                    fills.append(Fill(order.price if resting else level.price, qty, now))
                    consumed.append((level.price, qty))
                    left -= qty
                if not left:
                    break
            cancel = False
            limit = None
            if order.order_type == OrderType.MOK and left:
                fills = []  # không trừ thanh khoản nếu không đủ toàn bộ
                consumed = []
                cancel = True
            elif order.order_type == OrderType.MAK:
                cancel = True
            elif order.order_type == OrderType.MTL and left:
                if not fills:
                    cancel = True
                else:
                    last = fills[-1].price
                    boundary = daily_info.ceiling if order.side == OrderSide.BUY else daily_info.floor
                    limit = boundary if last == boundary else rules.adjacent_price(order.exchange, last, order.side)
                    limit = min(limit, daily_info.ceiling) if order.side == OrderSide.BUY else max(limit, daily_info.floor)
                    if not rules.valid_tick(order.exchange, limit):
                        fail("MTL_LIMIT", "Giá chuyển LO không hợp lệ; cần kiểm tra trần/sàn.")
            for price, quantity in consumed:
                budget[price] -= quantity
            plans.append((order, tuple(fills), cancel, limit))

        results = []
        for order, fills, cancel, limit in plans:
            updated = self.book._execute(order.id, fills, moment=now,
                cancel_remainder=cancel, limit_price=limit) if fills or cancel or limit is not None else order
            results.append(MatchResult(updated, fills, benchmarks[order.id]))
            if updated.active and updated.order_type == OrderType.LO:
                self._resting[updated.id] = updated.priority
        self._liquidity[key] = liquidity
        self._benchmarks = benchmarks
        self._clock = now
        self.book._clock = now
        return tuple(results)


# ============================ Khớp phiên định kỳ ============================
# Quy ước của app: KHÔNG tự chạy thuật
# toán chọn giá định kỳ (docs/quy_tac_giao_dich.md) trên 3–10 mức giá công khai, vì không thấy toàn bộ sổ
# lệnh. Lệnh giả lập trong phiên định kỳ nằm chờ tới khi sàn công bố KẾT QUẢ ĐỢT: giá khớp P và
# khối lượng khớp thật V. Khi đó:
#   - ATO/ATC khớp tại P. LO mua giá >= P, LO bán giá <= P khớp tại P. PLO khớp tại giá đóng cửa.
#   - Tổng khối lượng giả lập khớp của MỖI BÊN không vượt V (làm tròn xuống lô 100).
#   - Nhiều lệnh tranh nhau: ưu tiên giá rồi thời gian (docs/quy_tac_giao_dich.md). ATO/ATC coi như giá tốt
#     nhất nhưng chỉ ngang LO mua trần / LO bán sàn, khi đó xét thời gian nhập.
#   - Phần dư ATO/ATC hết hiệu lực ngay sau đợt; LO còn lại đi tiếp sang phiên sau như quy định;
#     PLO còn lại chờ lần khớp PLO tiếp theo tới hết phiên.
#   - Không có kết quả đợt (close_auction): ATO/ATC hết hiệu lực, LO đi tiếp.
# Giới hạn mô phỏng (ghi ở phần hạn chế): không biết hàng đợi thật nên lệnh sát giá có thể được
# khớp dù ngoài đời chưa chắc khớp; lệnh giả lập không làm đổi giá P. Trượt giá không tính cho
# khớp định kỳ (benchmark None) vì bảng giá trong phiên định kỳ chỉ là giá dự kiến.

AUCTION_TYPES = {
    Session.ATO: frozenset({OrderType.ATO, OrderType.LO}),
    Session.ATC: frozenset({OrderType.ATC, OrderType.LO}),
    Session.PLO: frozenset({OrderType.PLO}),
}
AUCTION_EXCHANGES = {
    Session.ATO: frozenset({Exchange.HOSE}),
    Session.ATC: frozenset({Exchange.HOSE, Exchange.HNX}),
    Session.PLO: frozenset({Exchange.HNX}),
}


@dataclass(frozen=True)
class AuctionResult:
    """Kết quả một đợt định kỳ do SÀN công bố (không phải do bộ giả lập tính).

    time: giờ sàn của đợt khớp. price: giá khớp của đợt (PLO: giá đóng cửa).
    volume: khối lượng khớp thật của đợt (PLO: của lần khớp PLO đó).
    """
    symbol: str
    exchange: Exchange
    session: Session
    time: datetime
    price: int
    volume: int

    def __deepcopy__(self, memo):
        return self  # bất biến (xem orders.Order.__deepcopy__)


def _check_auction(result: AuctionResult, info: DailyInfo, now: datetime) -> datetime:
    session = Session(result.session)
    if session not in AUCTION_TYPES:
        fail("AUCTION_SESSION", "Chỉ khớp định kỳ cho ATO, ATC hoặc PLO.")
    if Exchange(result.exchange) not in AUCTION_EXCHANGES[session]:
        fail("AUCTION_EXCHANGE", f"Sàn {Exchange(result.exchange).value} không có đợt {session.value}.")
    if result.symbol != info.symbol or Exchange(result.exchange) != info.exchange or info.trading_date != now.date():
        fail("AUCTION_CONTEXT", "Kết quả đợt và thông tin ngày phải cùng mã, cùng sàn, đúng ngày xử lý.")
    stamp = rules.local_time(result.time)
    if stamp.date() != now.date() or stamp > now:
        fail("AUCTION_TIME", "Kết quả đợt phải cùng ngày và không ở tương lai.")
    if (type(result.price) is not int or not rules.valid_tick(info.exchange, result.price)
            or not info.floor <= result.price <= info.ceiling):
        fail("AUCTION_PRICE", "Giá khớp của đợt phải đúng bước giá và trong trần/sàn.")
    if type(result.volume) is not int or result.volume <= 0:
        fail("AUCTION_VOLUME", "Khối lượng khớp của đợt phải là số nguyên dương.")
    return stamp


def _auction_queue(book: OrderBook, result: AuctionResult, side: OrderSide, stamp: datetime,
                   info: DailyInfo) -> list[Order]:
    """Lệnh của một bên đủ điều kiện khớp tại giá P, đã xếp theo ưu tiên giá rồi thời gian.

    Chỉ lệnh nhập TRƯỚC giờ của đợt (không cho lệnh đặt sau tham gia đợt đã diễn ra).
    """
    kinds = AUCTION_TYPES[Session(result.session)]
    queue = []
    for order in book._orders.values():
        if (not order.active or order.symbol != result.symbol or order.exchange != info.exchange
                or order.side != side or order.order_type not in kinds
                or order.created_at.date() != stamp.date() or order.created_at > stamp):
            continue
        if order.order_type == OrderType.LO and (
                (side == OrderSide.BUY and order.price < result.price)
                or (side == OrderSide.SELL and order.price > result.price)):
            continue
        queue.append(order)

    def key(order: Order) -> tuple[int, int]:
        # ATO/ATC/PLO không ghi giá: coi như trần (mua) / sàn (bán) để ngang LO trần/sàn.
        price = order.price if order.order_type == OrderType.LO else (
            info.ceiling if side == OrderSide.BUY else info.floor)
        return (-price if side == OrderSide.BUY else price, order.priority)
    return sorted(queue, key=key)


def match_auction(book: OrderBook, result: AuctionResult, *, daily_info: DailyInfo,
                  moment: datetime) -> tuple[MatchResult, ...]:
    """Khớp các lệnh giả lập của một mã theo kết quả đợt định kỳ thật của sàn.

    Kiểm tra toàn bộ trước khi sửa sổ. Giá khớp luôn là P; mỗi bên tối đa V (lô 100).
    Ví dụ tính tay (trần 21.400, sàn 18.600): P = 20.500, V = 1.000. Bên mua có LO 21.000 × 600
    (nhập 09:01), ATO × 600 (09:05), LO 20.400 × 500. LO 20.400 < P nên không khớp. ATO coi như
    giá trần 21.400 > 21.000 nên xếp trước: ATO khớp 600 (hết), LO 21.000 khớp 400 tại 20.500,
    còn 200 nằm chờ sang phiên liên tục. Nếu LO đặt đúng trần 21.400 lúc 09:01 thì ngang giá
    với ATO và được khớp trước vì nhập trước.
    """
    now = book._now(moment)
    stamp = _check_auction(result, daily_info, now)
    session = Session(result.session)
    budget_lots = result.volume // 100
    plans = []
    for side in OrderSide:
        left = budget_lots * 100
        for order in _auction_queue(book, result, side, stamp, daily_info):
            qty = min(order.remaining_quantity, left)
            left -= qty
            plans.append((order, qty))
    # Mọi lệnh ATO/ATC nhập trước đợt đều nằm trong hàng chờ (không lọc theo giá), nên phần dư
    # của chúng (kể cả khi hết khối lượng V, qty = 0) hết hiệu lực ngay tại đây.
    closing = session in (Session.ATO, Session.ATC)
    results = []
    for order, qty in plans:
        fills = (Fill(result.price, qty, now),) if qty else ()
        updated = book._execute(order.id, fills, moment=now) if fills else order
        if closing and updated.active and updated.order_type != OrderType.LO:
            updated = book._close(updated.id, moment=now)
        if fills or updated is not order:
            results.append(MatchResult(updated, fills, None))
    book._clock = now
    return tuple(results)


def close_auction(book: OrderBook, *, symbol: str, exchange: Exchange, session: Session,
                  moment: datetime) -> tuple[Order, ...]:
    """Đợt đã qua mà sàn không công bố khớp cho mã này: ATO/ATC của mã hết hiệu lực ngay.

    LO không bị đụng tới (đi tiếp sang phiên sau theo quy định). PLO không dùng hàm này:
    PLO chờ tới hết phiên rồi hết hiệu lực qua OrderBook.expire.
    """
    session = Session(session)
    if session not in (Session.ATO, Session.ATC):
        fail("AUCTION_SESSION", "Chỉ đóng đợt ATO hoặc ATC.")
    now = book._now(moment)
    kind = OrderType(session.value)
    closed = [book._close(o.id, moment=now) for o in tuple(book._orders.values())
              if o.active and o.symbol == symbol and o.exchange == Exchange(exchange)
              and o.order_type == kind and o.created_at.date() == now.date()]
    book._clock = now
    return tuple(closed)
