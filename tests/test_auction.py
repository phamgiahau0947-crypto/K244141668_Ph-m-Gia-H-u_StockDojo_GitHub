"""Khớp phiên định kỳ ATO/ATC/PLO theo giá khớp thật của sàn (quyết định 09/11 00:05).

Dữ liệu mẫu tự dựng (không phải dữ liệu thị trường thật), có ví dụ tính tay.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.data.schema import DailyInfo, Exchange, PriceLevel, Quote, Session, VN_TZ
from src.finance.account import SimAccount
from src.finance.matching import AuctionResult, close_auction, match_auction
from src.finance.orders import OrderBook, OrderError, OrderRequest, OrderStatus
from src.finance.rules import OrderSide, OrderType

BUY, SELL = OrderSide.BUY, OrderSide.SELL


def at(hour, minute, second=0, ms=0, day=9):
    return datetime(2026, 11, day, hour, minute, second, ms * 1000, tzinfo=VN_TZ)


def info(exchange=Exchange.HOSE, symbol="AAA", day=9):
    # tham chiếu 20.000, trần 21.400, sàn 18.600 (HOSE ±7%); HNX dùng cùng số cho gọn
    return DailyInfo(symbol, exchange, date(2026, 11, day), 20000, 21400, 18600)


def result(price, volume, session=Session.ATO, exchange=Exchange.HOSE, moment=None):
    return AuctionResult("AAA", exchange, session, moment or at(9, 15, 0, 31), price, volume)


def put(book, side, kind, qty, price=None, moment=at(9, 5), session=Session.ATO,
        exchange=Exchange.HOSE, closing=None):
    return book.place(OrderRequest("AAA", exchange, side, kind, qty, price), moment=moment,
                      daily_info=info(exchange), market_session=session, closing_price=closing)


# ----------------------------- bộ khớp (OrderBook) -----------------------------

def test_hand_example_ato_priority_price_then_time():
    """Ví dụ tính tay trong docstring match_auction."""
    book = OrderBook()
    lo_hi = put(book, BUY, OrderType.LO, 600, 21000, at(9, 1))
    ato = put(book, BUY, OrderType.ATO, 600, None, at(9, 5))
    lo_lo = put(book, BUY, OrderType.LO, 500, 20400, at(9, 6))
    results = match_auction(book, result(20500, 1000), daily_info=info(), moment=at(9, 15, 4))
    assert book.get(ato.id).status == OrderStatus.FILLED
    assert book.get(ato.id).fills[0].price == 20500
    assert book.get(lo_hi.id).filled_quantity == 400 and book.get(lo_hi.id).active
    assert book.get(lo_hi.id).fills[0].price == 20500  # giá đợt, không phải giá đặt 21.000
    assert book.get(lo_lo.id).filled_quantity == 0 and book.get(lo_lo.id).active
    assert all(r.slippage is None for r in results)  # không tính trượt giá cho đợt định kỳ


def test_ceiling_lo_entered_first_beats_ato_and_ato_remainder_expires():
    book = OrderBook()
    lo = put(book, BUY, OrderType.LO, 600, 21400, at(9, 1))   # LO mua trần, nhập trước
    ato = put(book, BUY, OrderType.ATO, 600, None, at(9, 5))
    match_auction(book, result(20500, 600), daily_info=info(), moment=at(9, 15, 4))
    assert book.get(lo.id).status == OrderStatus.FILLED
    assert book.get(ato.id).status == OrderStatus.EXPIRED and book.get(ato.id).filled_quantity == 0


def test_volume_cap_per_side_rounds_down_to_lot_and_sell_side():
    book = OrderBook()
    buy = put(book, BUY, OrderType.ATO, 500)
    sell_ok = put(book, SELL, OrderType.LO, 300, 20500)   # bán ≤ P: khớp
    sell_no = put(book, SELL, OrderType.LO, 300, 20600)   # bán > P: không khớp
    match_auction(book, result(20500, 250), daily_info=info(), moment=at(9, 15, 4))
    assert book.get(buy.id).filled_quantity == 200 and book.get(buy.id).status == OrderStatus.EXPIRED
    assert book.get(buy.id).cancelled_quantity == 300
    assert book.get(sell_ok.id).filled_quantity == 200 and book.get(sell_ok.id).active
    assert book.get(sell_no.id).filled_quantity == 0


def test_order_placed_after_auction_time_does_not_join_it():
    book = OrderBook()
    early = put(book, BUY, OrderType.LO, 100, 21000, at(9, 14, 59))
    late = put(book, BUY, OrderType.LO, 100, 21000, at(9, 15, 2), session=Session.CONTINUOUS)
    match_auction(book, result(20500, 1000), daily_info=info(), moment=at(9, 15, 4))
    assert book.get(early.id).filled_quantity == 100
    assert book.get(late.id).filled_quantity == 0 and book.get(late.id).active


def test_atc_includes_lo_left_from_continuous_session():
    book = OrderBook()
    lo = put(book, BUY, OrderType.LO, 200, 20800, at(10, 0), session=Session.CONTINUOUS)
    atc = put(book, SELL, OrderType.ATC, 100, None, at(14, 35), session=Session.ATC)
    match_auction(book, result(20700, 5000, Session.ATC, moment=at(14, 45, 0, 40)),
                  daily_info=info(), moment=at(14, 45, 5))
    assert book.get(lo.id).filled_quantity == 200 and book.get(lo.id).fills[0].price == 20700
    assert book.get(atc.id).status == OrderStatus.FILLED


def test_no_auction_result_expires_ato_only():
    book = OrderBook()
    ato = put(book, BUY, OrderType.ATO, 100)
    lo = put(book, BUY, OrderType.LO, 100, 20000)
    closed = close_auction(book, symbol="AAA", exchange=Exchange.HOSE, session=Session.ATO,
                           moment=at(9, 16))
    assert [o.id for o in closed] == [ato.id] and book.get(ato.id).status == OrderStatus.EXPIRED
    assert book.get(lo.id).active


def test_plo_fills_gradually_at_close_then_expires_after_session():
    book = OrderBook()
    plo = put(book, BUY, OrderType.PLO, 300, None, at(14, 50), Session.PLO, Exchange.HNX, closing=20500)
    match_auction(book, result(20500, 200, Session.PLO, Exchange.HNX, at(14, 55, 0, 10)),
                  daily_info=info(Exchange.HNX), moment=at(14, 55, 3))
    assert book.get(plo.id).filled_quantity == 200 and book.get(plo.id).active  # PLO dư chờ tiếp
    assert not book.expire(at(15, 1))
    assert book.expire(at(15, 2))[0].id == plo.id


@pytest.mark.parametrize("bad,code", [
    (AuctionResult("AAA", Exchange.HNX, Session.ATO, at(9, 15), 20500, 100), "AUCTION_EXCHANGE"),
    (AuctionResult("AAA", Exchange.HOSE, Session.ATO, at(9, 15), 20510, 100), "AUCTION_PRICE"),
    (AuctionResult("AAA", Exchange.HOSE, Session.ATO, at(9, 15), 21500, 100), "AUCTION_PRICE"),
    (AuctionResult("AAA", Exchange.HOSE, Session.ATO, at(9, 20), 20500, 100), "AUCTION_TIME"),
    (AuctionResult("AAA", Exchange.HOSE, Session.ATO, at(9, 15), 20500, 0), "AUCTION_VOLUME"),
    (AuctionResult("AAA", Exchange.HOSE, Session.CONTINUOUS, at(9, 15), 20500, 100), "AUCTION_SESSION"),
])
def test_invalid_result_changes_nothing(bad, code):
    book = OrderBook()
    order = put(book, BUY, OrderType.ATO, 100)
    with pytest.raises(OrderError) as error:
        match_auction(book, bad, daily_info=info(), moment=at(9, 15, 4))
    assert error.value.issues[0].code == code
    assert book.get(order.id).active and not book.get(order.id).fills


def test_ato_and_lo_wait_past_0915_for_late_result():
    """Tin kết quả ATO tới chậm vài giây: lệnh chưa bị dọn ở 09:15, dọn sau 09:17."""
    book = OrderBook()
    ato = put(book, BUY, OrderType.ATO, 100)
    assert not book.expire(at(9, 16)) and book.get(ato.id).active
    assert book.expire(at(9, 17))[0].id == ato.id


# ----------------------------- tài khoản (SimAccount) -----------------------------

def account(capital=10_000_000):
    return SimAccount("test", capital, max_quote_age=timedelta(seconds=10))


def test_account_settles_auction_with_fee_t2_and_releases_reservation():
    a = account()
    o = a.place(OrderRequest("AAA", Exchange.HOSE, BUY, OrderType.ATO, 200), moment=at(9, 5),
                daily_info=info(), market_session=Session.ATO)
    assert a.reserved_cash == 4_286_420  # 200 × trần 21.400 + phí 6.420
    a.settle_auction(result(20500, 1000), daily_info=info(), moment=at(9, 15, 4))
    # 200 × 20.500 = 4.100.000; phí 0,15% = 6.150
    assert a.snapshot().cash == 10_000_000 - 4_100_000 - 6_150
    assert a.reserved_cash == 0 and a.total_shares("AAA") == 200 and a.available_shares("AAA") == 0
    execution = a.executions[0]
    assert (execution.price, execution.quantity, execution.fee) == (20500, 200, Decimal(6150))
    assert execution.due_at == at(13, 0, day=11)  # T+2 lúc 13:00
    assert a.orders[0].id == o.id and a.orders[0].status == OrderStatus.FILLED


def test_account_auction_error_rolls_back():
    a = account()
    a.place(OrderRequest("AAA", Exchange.HOSE, BUY, OrderType.ATO, 200), moment=at(9, 5),
            daily_info=info(), market_session=Session.ATO)
    before = a.snapshot(), a.orders
    with pytest.raises(OrderError):
        a.settle_auction(result(20510, 1000), daily_info=info(), moment=at(9, 15, 4))
    assert (a.snapshot(), a.orders) == before and not a.executions


def test_account_sell_atc_needs_settled_shares_and_pays_tax():
    a = account()
    a.place(OrderRequest("AAA", Exchange.HOSE, BUY, OrderType.LO, 100, 20000), moment=at(10, 0, day=5),
            daily_info=info(day=5), market_session=Session.CONTINUOUS)
    quote = Quote("AAA", at(10, 0, day=5), (PriceLevel(19900, 500),), (PriceLevel(20000, 500),), "mau")
    a.process(quote, daily_info=info(day=5), moment=at(10, 0, day=5), market_session=Session.CONTINUOUS)
    # CP mua thứ Năm 05/11 về 13:00 thứ Hai 09/11 (T+2 bỏ cuối tuần): có 100 CP, bán 200 thì thiếu.
    with pytest.raises(OrderError):
        a.place(OrderRequest("AAA", Exchange.HOSE, SELL, OrderType.ATC, 200), moment=at(14, 31),
                daily_info=info(), market_session=Session.ATC)
    a.place(OrderRequest("AAA", Exchange.HOSE, SELL, OrderType.ATC, 100), moment=at(14, 31),
            daily_info=info(), market_session=Session.ATC)
    a.settle_auction(result(20700, 5000, Session.ATC, moment=at(14, 45, 0, 40)),
                     daily_info=info(), moment=at(14, 45, 5))
    sale = a.executions[-1]
    # 100 × 20.700 = 2.070.000; phí 3.105; thuế 0,1% = 2.070 → tiền chờ về 2.064.825
    assert (sale.fee, sale.tax) == (Decimal(3105), Decimal(2070))
    assert a.snapshot().pending[-1].cash == Decimal(2_064_825)


def test_account_close_auction_releases_cash():
    a = account()
    a.place(OrderRequest("AAA", Exchange.HOSE, BUY, OrderType.ATO, 200), moment=at(9, 5),
            daily_info=info(), market_session=Session.ATO)
    a.close_auction(symbol="AAA", exchange=Exchange.HOSE, session=Session.ATO, moment=at(9, 16))
    assert a.reserved_cash == 0 and a.orders[0].status == OrderStatus.EXPIRED


def test_account_plo_reserves_at_closing_price_and_requires_it():
    a = account()
    req = OrderRequest("AAA", Exchange.HNX, BUY, OrderType.PLO, 100)
    with pytest.raises(OrderError, match="đóng cửa"):
        a.place(req, moment=at(14, 50), daily_info=info(Exchange.HNX), market_session=Session.PLO)
    a.place(req, moment=at(14, 50), daily_info=info(Exchange.HNX), market_session=Session.PLO,
            closing_price=20500)
    assert a.reserved_cash == 2_050_000 + 3_075


def test_buying_power_in_ato_session_for_ato_order():
    a = account()
    power = a.buying_power(21400, daily_info=info(), moment=at(9, 5), market_session=Session.ATO,
                           order_type=OrderType.ATO)
    # 10 triệu / (21.400 × 1,0015) ≈ 466 → 400 CP (lô chẵn)
    assert power.quantity == 400
