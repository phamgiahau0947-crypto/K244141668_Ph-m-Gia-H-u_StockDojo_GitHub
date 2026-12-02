from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.data.schema import DailyInfo, Exchange, PriceLevel, Quote, Session, VN_TZ
from src.finance.account import AccountMode, FeeSchedule, SimAccount
from src.finance.orders import OrderError, OrderRequest, OrderStatus
from src.finance.rules import OrderSide, OrderType


def at(day=9, hour=10, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=VN_TZ)


def info(day=9):
    return DailyInfo("SSI", Exchange.HOSE, date(2026, 11, day), 20000, 21400, 18600)


def quote(moment=None, asks=((20000, 500),), bids=((19900, 500),)):
    return Quote("SSI", moment or at(), tuple(PriceLevel(*v) for v in bids),
                 tuple(PriceLevel(*v) for v in asks), "synthetic")


def account(capital=10_000_000, **kwargs):
    return SimAccount("test", capital, max_quote_age=timedelta(seconds=10), **kwargs)


def place(a, qty=100, price=20000, side=OrderSide.BUY, moment=None, kind=OrderType.LO):
    moment = moment or at()
    return a.place(OrderRequest("SSI", Exchange.HOSE, side, kind, qty, price),
        moment=moment, daily_info=info(moment.day), market_session=Session.CONTINUOUS)


def process(a, moment=None, **kwargs):
    moment = moment or at()
    return a.process(quote(moment, **kwargs), daily_info=info(moment.day),
                     moment=moment, market_session=Session.CONTINUOUS)


def test_buy_reserves_and_debits_only_on_fill_then_t2_at_13():
    a = account()
    o = place(a, qty=200)
    assert a.snapshot().cash == 10_000_000
    assert a.reserved_cash == 4_006_000
    process(a)
    assert a.snapshot().cash == 5_994_000
    assert a.reserved_cash == 0
    assert a.total_shares("SSI") == 200 and a.available_shares("SSI") == 0
    a.advance(at(11, 12, 59))
    assert a.available_shares("SSI") == 0
    a.advance(at(11, 13))
    assert a.available_shares("SSI") == 200
    before = a.snapshot()
    a.advance(at(11, 13))
    assert a.snapshot() == before


def test_sell_not_before_settlement_and_sale_proceeds_not_advanced():
    a = account()
    place(a, qty=200)
    process(a)
    with pytest.raises(OrderError, match="cổ phiếu"):
        place(a, side=OrderSide.SELL)
    a.advance(at(11, 13))
    place(a, qty=200, price=19900, side=OrderSide.SELL, moment=at(11, 13))
    process(a, at(11, 13))
    assert a.total_shares("SSI") == 0
    assert a.available_cash == 5_994_000
    # 3.980.000 - 5.970 phí - 3.980 thuế = 3.970.050
    a.advance(at(13, 13))
    assert a.available_cash == 9_964_050


def test_failed_amend_and_place_are_atomic_and_cancel_releases():
    a = account(2_003_000)
    o = place(a)
    before = a.snapshot(), a.orders, a.history
    for action in (lambda: place(a), lambda: a.amend(o.id, quantity=200, moment=at(),
        daily_info=info(), market_session=Session.CONTINUOUS)):
        with pytest.raises(OrderError, match="tiền"):
            action()
        assert (a.snapshot(), a.orders, a.history) == before
    a.cancel(o.id, moment=at(), daily_info=info(), market_session=Session.CONTINUOUS)
    assert a.available_cash == 2_003_000


def test_partial_fill_releases_price_improvement_and_cancel_only_residual():
    a = account()
    o = place(a, qty=300, price=20100)
    process(a, asks=((20000, 100),))
    assert a.snapshot().cash == 7_997_000
    assert a.reserved_cash == 4_026_030
    a.cancel(o.id, moment=at(), daily_info=info(), market_session=Session.CONTINUOUS)
    assert a.reserved_cash == 0 and a.total_shares("SSI") == 100


def test_double_sell_cannot_use_same_shares_and_expiry_releases():
    a = account()
    place(a)
    process(a)
    a.advance(at(11, 13))
    place(a, side=OrderSide.SELL, moment=at(11, 13))
    with pytest.raises(OrderError):
        place(a, side=OrderSide.SELL, moment=at(11, 13))
    a.advance(at(11, 15))
    assert a.available_shares("SSI") == 100


def test_market_order_reserves_ceiling_and_mak_releases_residual():
    a = account()
    place(a, qty=300, price=None, kind=OrderType.MTL)
    assert a.reserved_cash == 6_429_630
    process(a, asks=((20000, 100),))
    assert a.orders[0].order_type == OrderType.LO
    assert a.reserved_cash == 4_016_015  # MTL -> LO 20.050 × 200 + phí


def test_t2_across_weekend_and_non_settlement_day():
    for day, expected in [(6,10), (20,25), (23,26), (24,26)]:
        a = account()
        place(a, moment=at(day))
        process(a, at(day))
        assert a.executions[0].due_at == at(expected,13)


def test_fee_rounding_is_cumulative_not_per_fill():
    a = account(fees=FeeSchedule(buy_rate=Decimal("0.00000025")))
    place(a, qty=300)
    process(a, asks=((20000,100),))
    process(a, at(9,10,1), asks=((20000,200),))
    # 4.000.000 × 0,00000025 = 1đ, không phải 1đ + 1đ.
    assert sum(e.fee for e in a.executions) == 1


def test_invalid_quote_rolls_back_all_ledger_changes():
    a = account()
    place(a)
    before = a.snapshot(), a.orders
    with pytest.raises(OrderError):
        process(a, bids=((20100,100),))
    assert (a.snapshot(),a.orders) == before
    assert not a.executions


def test_submit_is_atomic_and_market_remainder_releases_cash():
    a = account()
    req = OrderRequest("SSI", Exchange.HOSE, OrderSide.BUY, OrderType.MTL, 100)
    with pytest.raises(OrderError):
        a.submit(req, quote(bids=((20100,100),)), daily_info=info(), moment=at(), market_session=Session.CONTINUOUS)
    assert not a.orders and a.available_cash == 10_000_000
    result = a.submit(req, quote(asks=()), daily_info=info(), moment=at(), market_session=Session.CONTINUOUS)
    assert result.status == OrderStatus.CANCELLED
    assert a.reserved_cash == 0


def test_ato_order_waits_for_auction_and_replay_is_separate():
    a = account()
    o = a.place(OrderRequest("SSI", Exchange.HOSE, OrderSide.BUY, OrderType.ATO, 100),
                moment=at(9,9), daily_info=info(), market_session=Session.ATO)
    assert o.active and a.reserved_cash == 2_143_210  # giữ theo trần 21.400 + phí 0,15%
    replay = account(mode=AccountMode.REPLAY)
    place(replay)
    assert len(a.orders) == 1 and len(replay.orders) == 1 and replay.mode == AccountMode.REPLAY


def test_none_session_uses_calendar_but_unknown_and_closed_do_not():
    a=account()
    req=OrderRequest("SSI",Exchange.HOSE,OrderSide.BUY,OrderType.LO,100,20000)
    a.submit(req,quote(),daily_info=info(),moment=at(),market_session=None)
    assert a.total_shares("SSI")==100
    for session in (Session.UNKNOWN,Session.HALT,Session.CLOSED):
        before=a.snapshot(),a.orders
        with pytest.raises(OrderError,match="Phiên"):
            a.place(req,daily_info=info(),moment=at(),market_session=session)
        assert (a.snapshot(),a.orders)==before


@pytest.mark.parametrize("bad", [True, 1.2, "NaN", "Infinity", -1, 0, "1.2"])
def test_invalid_capital(bad):
    with pytest.raises(ValueError):
        account(bad)


# ----- Bổ sung vốn -----

def test_deposit_adds_cash_now_keeps_orders_and_capital_base():
    a = account()
    o = place(a, qty=200)
    a.deposit(5_000_000, moment=at(9, 10, 1))
    assert a.snapshot().cash == 15_000_000 and a.contributed_capital == 15_000_000
    assert a.initial_cash == 10_000_000 and a.orders[0].id == o.id and a.orders[0].active
    assert a.available_cash == 15_000_000 - 4_006_000
    assert [amount for _, amount in a.deposits] == [Decimal(5_000_000)]


@pytest.mark.parametrize("bad", [0, -1, "1.5", 1.5, True])
def test_invalid_deposit_changes_nothing(bad):
    a = account()
    with pytest.raises(ValueError):
        a.deposit(bad, moment=at())
    assert a.snapshot().cash == 10_000_000 and not a.deposits
