"""Sổ lệnh giả lập dùng bộ quy định thật (rules.py)."""
from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta

import pytest

from src.data.schema import DailyInfo, Exchange, Session, VN_TZ
from src.finance import rules
from src.finance.orders import Fill, OrderBook, OrderError, OrderRequest, OrderStatus
from src.finance.rules import OrderSide, OrderType, ValidationResult


def at(hour=10, minute=0, day=9):
    return datetime(2026, 11, day, hour, minute, tzinfo=VN_TZ)


def info(exchange=Exchange.HOSE, day=9):
    return DailyInfo("AAA", exchange, date(2026, 11, day), 20000, 21400, 18600)


@pytest.fixture
def draft_rules(monkeypatch):
    # Giữ tên fixture cũ để tránh đổi mọi ca; không còn stub bộ quy định.
    return rules.validate_order


def place(book, quantity=300, price=20000, side=OrderSide.BUY,
          kind=OrderType.LO, exchange=Exchange.HOSE, moment=None):
    return book.place(OrderRequest("AAA", exchange, side, kind, quantity, price),
                      moment=moment or at(), daily_info=info(exchange))


def test_real_rules_reject_invalid_order_and_record_reason():
    book = OrderBook()
    with pytest.raises(OrderError) as error:
        place(book, quantity=1)
    assert error.value.issues[0].code == "ODD_LOT"
    assert not book.history
    assert book.rejections[0].issues == error.value.issues


def test_immutable_snapshots_unique_ids_and_price_time(draft_rules):
    book = OrderBook()
    a, b = place(book), place(book)
    c = place(book, price=20100)
    assert [o.id for o in book.pending(symbol="AAA", exchange=Exchange.HOSE, side=OrderSide.BUY)] == [c.id, a.id, b.id]
    assert len({a.id, b.id, c.id}) == 3
    with pytest.raises(FrozenInstanceError):
        a.quantity = 100
    assert len(book.history) == 3


def test_sell_price_priority(draft_rules):
    book = OrderBook()
    a = place(book, side=OrderSide.SELL)
    b = place(book, side=OrderSide.SELL, price=19900)
    assert book.pending(symbol="AAA", exchange=Exchange.HOSE, side=OrderSide.SELL) == (b, a)


def test_reduce_keeps_priority_increase_and_price_change_reset(draft_rules):
    book = OrderBook()
    a, b = place(book), place(book)
    reduced = book.amend(a.id, quantity=200, moment=at(), daily_info=info())
    assert reduced.priority == a.priority
    increased = book.amend(a.id, quantity=400, moment=at(), daily_info=info())
    assert increased.priority > b.priority
    changed = book.amend(a.id, price=20100, moment=at(), daily_info=info())
    assert changed.priority > increased.priority
    assert a.quantity == 300 and a.price == 20000


@pytest.mark.parametrize("kwargs", [{}, {"quantity":200, "price":20100},
    {"quantity":True}, {"quantity":150}, {"price":20001}, {"quantity":300}])
def test_failed_amend_is_atomic(draft_rules, kwargs):
    book = OrderBook()
    order = place(book)
    with pytest.raises(OrderError):
        book.amend(order.id, moment=at(), daily_info=info(), **kwargs)
    assert book.get(order.id) == order
    assert book.history == (order,)


@pytest.mark.parametrize("exchange,hour,minute", [
    (Exchange.HOSE,9,1), (Exchange.HOSE,14,30),
    (Exchange.HNX,14,30), (Exchange.HNX,14,50), (Exchange.UPCOM,15,0)])
def test_edit_cancel_only_continuous(draft_rules, exchange, hour, minute):
    book = OrderBook()
    order = place(book, exchange=exchange, moment=at(9,0) if hour==9 else at())
    for operation in ("cancel", "amend"):
        kwargs = {"quantity":200} if operation == "amend" else {}
        with pytest.raises(OrderError):
            getattr(book,operation)(order.id, moment=at(hour,minute), daily_info=info(exchange), **kwargs)
    assert book.get(order.id) == order


@pytest.mark.parametrize("exchange", list(Exchange))
def test_lunch_break_lo_place_amend_cancel(exchange):
    # Quy ước của app (10/11/2026): 11:30–13:00 nhận LO nằm chờ, hủy/sửa được; không nhận MTL.
    book = OrderBook()
    morning = place(book, exchange=exchange)               # LO buổi sáng còn chờ sang trưa
    lunch = place(book, exchange=exchange, moment=at(12, 0))
    assert lunch.status == OrderStatus.OPEN
    amended = book.amend(lunch.id, price=20100, moment=at(12, 5), daily_info=info(exchange))
    assert amended.price == 20100 and amended.priority > lunch.priority
    assert book.cancel(morning.id, moment=at(12, 10), daily_info=info(exchange)).status == OrderStatus.CANCELLED
    if exchange != Exchange.UPCOM:
        with pytest.raises(OrderError) as error:
            place(book, exchange=exchange, kind=OrderType.MTL, price=None, moment=at(12, 15))
        assert error.value.issues[0].code == "WRONG_SESSION"


def test_halt_and_wrong_day_reject_edits(draft_rules):
    book = OrderBook()
    order = place(book)
    with pytest.raises(OrderError):
        book.cancel(order.id, moment=at(), daily_info=info(), market_session=Session.HALT)
    with pytest.raises(OrderError):
        book.amend(order.id, quantity=200, moment=at(day=10), daily_info=info(day=10))


def test_partial_fill_amend_total_and_cancel_remainder(draft_rules):
    book = OrderBook()
    order = place(book)
    partial = book._execute(order.id, (Fill(19900,100,at()),), moment=at())
    assert partial.status == OrderStatus.PARTIAL
    assert partial.remaining_quantity == 200
    assert partial.average_price == 19900
    for quantity in (0,100):
        with pytest.raises(OrderError):
            book.amend(order.id, quantity=quantity, moment=at(), daily_info=info())
    reduced = book.amend(order.id, quantity=200, moment=at(), daily_info=info())
    assert reduced.filled_quantity == 100 and reduced.remaining_quantity == 100
    cancelled = book.cancel(order.id, moment=at(), daily_info=info())
    assert cancelled.filled_quantity == cancelled.cancelled_quantity == 100
    assert cancelled.remaining_quantity == 0 and not cancelled.active
    with pytest.raises(OrderError):
        book.cancel(order.id, moment=at(), daily_info=info())


@pytest.mark.parametrize("price,quantity", [(20100,100),(19900,400),(19900,1),(True,100)])
def test_invalid_execution_never_changes_book(draft_rules, price, quantity):
    book = OrderBook()
    order = place(book)
    with pytest.raises(OrderError):
        book._execute(order.id, (Fill(price,quantity,at()),), moment=at())
    assert book.get(order.id) == order


def test_full_fill_is_terminal(draft_rules):
    book = OrderBook()
    order = place(book)
    filled = book._execute(order.id,(Fill(19900,100,at()),Fill(20000,200,at())),moment=at())
    assert filled.status == OrderStatus.FILLED and filled.remaining_quantity == 0
    assert filled.average_price * 3 == 59900
    with pytest.raises(OrderError):
        book._execute(order.id, (Fill(20000,100,at()),), moment=at())


# ATO/ATC và LO HOSE/HNX còn chờ kết quả đợt định kỳ thêm AUCTION_RESULT_GRACE (2 phút)
# vì tin kết quả của nguồn tới chậm vài giây; UPCoM không có đợt định kỳ nên giữ 15:00.
@pytest.mark.parametrize("exchange,kind,start,end", [
    (Exchange.HOSE,OrderType.ATO,(9,0),(9,17)),
    (Exchange.HOSE,OrderType.ATC,(14,30),(14,47)),
    (Exchange.HOSE,OrderType.LO,(10,0),(14,47)),
    (Exchange.HNX,OrderType.LO,(10,0),(14,47)),
    (Exchange.UPCOM,OrderType.LO,(10,0),(15,0))])
def test_expiry_boundaries(draft_rules, exchange,kind,start,end):
    book=OrderBook()
    order=place(book,exchange=exchange,kind=kind,price=20000 if kind==OrderType.LO else None,moment=at(*start))
    assert not book.expire(at(*end)-timedelta(minutes=1)) and book.get(order.id).active
    expired=book.expire(at(*end))
    assert expired[0].id==order.id and expired[0].status==OrderStatus.EXPIRED
    assert not book.expire(at(*end))


def test_lunch_preserves_lo_clock_cannot_reverse(draft_rules):
    book=OrderBook()
    order=place(book)
    assert not book.expire(at(12))
    assert book.get(order.id).active
    with pytest.raises(OrderError):
        book.cancel(order.id,moment=at(10),daily_info=info())
    assert book.expire(at(day=10))[0].id==order.id
