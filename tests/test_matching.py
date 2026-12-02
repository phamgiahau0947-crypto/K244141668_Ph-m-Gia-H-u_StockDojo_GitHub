"""Sổ công khai tổng hợp, không phải dữ liệu giao dịch thật.

Tính tay: mua 300 CP ở 20.000 + 200 CP ở 20.100 = 10.020.000;
giá bình quân 20.040, trượt giá 40/20.000 = 0,2%.
"""
from datetime import date, datetime, timedelta
from fractions import Fraction

import pytest

from src.data.schema import DailyInfo, Exchange, PriceLevel, Quote, Session, VN_TZ
from src.finance import rules
from src.finance.matching import ContinuousMatcher
from src.finance.orders import OrderBook, OrderError, OrderRequest, OrderStatus
from src.finance.rules import OrderSide, OrderType, ValidationResult


T = datetime(2026,11,9,10,tzinfo=VN_TZ)


def info(exchange=Exchange.HNX, floor=18000, ceiling=22000):
    return DailyInfo("AAA", exchange, date(2026,11,9), 20000, ceiling, floor)


def quote(asks=((20000,300),(20100,200)), bids=((19900,300),(19800,200)), stamp=T):
    return Quote("AAA",stamp,tuple(PriceLevel(*p) for p in bids),
                 tuple(PriceLevel(*p) for p in asks),"SYNTHETIC")


@pytest.fixture
def draft_rules(monkeypatch):
    # Các kiểm thử nay chạy bộ quy định thật, không loại lỗi bằng stub.
    return rules.validate_order


def setup():
    book=OrderBook()
    return book,ContinuousMatcher(book,max_quote_age=timedelta(seconds=5))


def place(book,kind=OrderType.LO,qty=500,price=20100,side=OrderSide.BUY,stamp=T,exchange=Exchange.HNX):
    return book.place(OrderRequest("AAA",exchange,side,kind,qty,
        price if kind==OrderType.LO else None),moment=stamp,daily_info=info(exchange))


def run(engine,q=None,stamp=T,day_info=None,session=Session.CONTINUOUS):
    return engine.process(q or quote(),daily_info=day_info or info(),moment=stamp,market_session=session)


def test_hand_calculation_and_contra_prices(draft_rules):
    book,engine=setup()
    place(book,price=21000)
    result=run(engine)[0]
    assert [(f.price,f.quantity) for f in result.new_fills]==[(20000,300),(20100,200)]
    assert result.average_price==20040
    assert result.slippage==Fraction(1,500)
    assert result.order.status==OrderStatus.FILLED


def test_sell_slippage_sign_and_limit(draft_rules):
    book,engine=setup()
    place(book,price=19800,side=OrderSide.SELL)
    result=run(engine)[0]
    assert result.average_price==19860
    assert result.slippage==Fraction(-40,19900)


def test_lo_residual_waits_and_does_not_cross_limit(draft_rules):
    book,engine=setup()
    order=place(book,price=20000)
    result=run(engine)[0]
    assert result.order.filled_quantity==300 and result.order.remaining_quantity==200
    assert result.order.status==OrderStatus.PARTIAL
    assert book.get(order.id).price==20000


@pytest.mark.parametrize("qty,status,filled,cancelled",[(500,OrderStatus.FILLED,500,0),(600,OrderStatus.CANCELLED,0,600)])
def test_mok_all_or_none(draft_rules,qty,status,filled,cancelled):
    book,engine=setup()
    place(book,kind=OrderType.MOK,qty=qty)
    result=run(engine)[0]
    assert result.order.status==status
    assert result.order.filled_quantity==filled
    assert result.order.cancelled_quantity==cancelled
    if not filled:
        place(book)
        assert run(engine)[0].order.filled_quantity==500


def test_mak_cancels_only_residual(draft_rules):
    book,engine=setup()
    place(book,kind=OrderType.MAK,qty=600)
    result=run(engine)[0]
    assert result.order.filled_quantity==500
    assert result.order.cancelled_quantity==100
    assert result.order.status==OrderStatus.CANCELLED and result.order.remaining_quantity==0


@pytest.mark.parametrize("side,last,limit",[(OrderSide.BUY,20100,20150),(OrderSide.SELL,20000,19950),
    (OrderSide.BUY,21400,21400),(OrderSide.SELL,18600,18600)])
def test_mtl_remainder_converts_one_tick_and_clamps(draft_rules,side,last,limit):
    book,engine=setup()
    order=place(book,kind=OrderType.MTL,qty=200,side=side,exchange=Exchange.HOSE)
    q=quote(asks=((last,100),) if side==OrderSide.BUY else (),bids=((last,100),) if side==OrderSide.SELL else ())
    result=run(engine,q,day_info=info(Exchange.HOSE,18600,21400))[0]
    assert result.order.order_type==OrderType.LO
    assert result.order.original_type==OrderType.MTL
    assert result.order.price==limit and result.order.remaining_quantity==100
    assert result.order.priority>order.priority


@pytest.mark.parametrize("kind",[OrderType.MTL,OrderType.MOK,OrderType.MAK])
def test_market_without_opposite_cancels(draft_rules,kind):
    book,engine=setup()
    place(book,kind=kind)
    result=run(engine,quote(asks=()))[0]
    assert result.order.status==OrderStatus.CANCELLED and not result.new_fills
    assert result.average_price is result.slippage is None


def test_same_and_newer_identical_quotes_cannot_reuse_volume(draft_rules):
    book,engine=setup()
    a=place(book,qty=400)
    b=place(book,qty=400)
    run(engine)
    assert book.get(a.id).filled_quantity==400
    assert book.get(b.id).filled_quantity==100
    assert not run(engine)[0].new_fills
    later=T+timedelta(seconds=1)
    assert not run(engine,quote(stamp=later),stamp=later)[0].new_fills
    replenished=quote(asks=((20000,400),(20100,200)),stamp=later+timedelta(seconds=1))
    result=run(engine,replenished,stamp=replenished.time)[0]
    assert sum(f.quantity for f in result.new_fills)==100


def test_price_priority_before_time(draft_rules):
    book,engine=setup()
    lower=place(book,price=20000,qty=300)
    higher=place(book,price=20100,qty=500)
    run(engine)
    assert book.get(higher.id).status==OrderStatus.FILLED
    assert book.get(lower.id).filled_quantity==0


@pytest.mark.parametrize("q",[
    quote(stamp=T+timedelta(seconds=1)),
    quote(stamp=T-timedelta(seconds=6)),
    quote(stamp=T-timedelta(days=1)),
    quote(asks=((20001,100),)),
    quote(asks=((23000,100),)),
    quote(asks=((20000,150),)),
    quote(bids=((20000,100),)),
    Quote("OTHER",T,(),(PriceLevel(20000,100),)),
])
def test_bad_quote_is_atomic(draft_rules,q):
    book,engine=setup()
    order=place(book)
    with pytest.raises(OrderError):
        run(engine,q)
    assert book.get(order.id)==order
    assert run(engine)[0].order.status==OrderStatus.FILLED


def test_same_timestamp_conflict_and_delayed_quote_rejected(draft_rules):
    book,engine=setup()
    place(book,qty=1000)
    run(engine)
    with pytest.raises(OrderError):
        run(engine,quote(asks=((20000,500),)))
    later=T+timedelta(seconds=1)
    run(engine,quote(stamp=later),stamp=later)
    with pytest.raises(OrderError):
        run(engine,quote(),stamp=later)


@pytest.mark.parametrize("session",[Session.ATO,Session.ATC,Session.PLO,Session.HALT,Session.UNKNOWN])
def test_no_matching_in_auction_or_unknown_session(draft_rules,session):
    book,engine=setup()
    order=place(book)
    with pytest.raises(OrderError):
        run(engine,session=session)
    assert book.get(order.id)==order


def test_delayed_market_order_not_filled_later(draft_rules):
    book,engine=setup()
    order=place(book,kind=OrderType.MTL)
    later=T+timedelta(seconds=1)
    with pytest.raises(OrderError):
        run(engine,quote(stamp=later),stamp=later)
    assert book.get(order.id)==order


def test_no_fabricated_submission_benchmark(draft_rules):
    book,engine=setup()
    place(book)
    later=T+timedelta(seconds=1)
    result=run(engine,quote(stamp=later),stamp=later)[0]
    assert result.average_price==20100
    assert result.benchmark_price is result.slippage is None


def test_keeps_original_benchmark_over_partial_fills(draft_rules):
    book,engine=setup()
    place(book,qty=600)
    run(engine)
    later=T+timedelta(seconds=1)
    result=run(engine,quote(asks=((20100,300),),stamp=later),stamp=later)[0]
    assert result.average_price==20050
    assert result.benchmark_price==20000 and result.slippage==Fraction(1,400)


def test_real_rules_allow_matching_existing_orders(draft_rules,monkeypatch):
    book,engine=setup()
    order=place(book)
    monkeypatch.setattr(rules,"validate_order",draft_rules)
    assert run(engine)[0].order.filled_quantity == 500


@pytest.mark.parametrize("side,limit,levels", [
    (OrderSide.BUY,20100,{"asks":((20000,300),)}),
    (OrderSide.SELL,19800,{"bids":((19900,300),)}),
])
def test_resting_lo_uses_own_limit_and_consumes_quote_level(side,limit,levels):
    book,engine=setup()
    order=place(book,qty=300,price=limit,side=side)
    run(engine,quote(asks=(),bids=()))
    later=T+timedelta(seconds=1)
    result=run(engine,quote(stamp=later,**levels),stamp=later)[0]
    assert result.average_price == limit
    assert result.order.id == order.id
    # Snapshot lặp không cho lệnh sau tiêu lại mức chào đã dùng.
    place(book,qty=300,price=limit,side=side,stamp=later)
    assert run(engine,quote(stamp=later,**levels),stamp=later)[0].order.filled_quantity == 0


def test_no_default_arbitrary_age():
    with pytest.raises(TypeError):
        ContinuousMatcher(OrderBook())
    with pytest.raises(ValueError):
        ContinuousMatcher(OrderBook(),max_quote_age=timedelta(0))
