from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from src.data.schema import Exchange, VN_TZ
from src.finance.account import Execution
from src.finance.pnl import calculate_pnl
from src.finance.rules import OrderSide


def at(day):
    return datetime(2026,11,day,13,tzinfo=VN_TZ)


def trade(id,day,price,qty=100,side=OrderSide.BUY,fee=3000,tax=0):
    return Execution(id,id,"SSI",Exchange.HOSE,side,price,qty,at(day),Decimal(fee),Decimal(tax),at(day)+timedelta(days=2))


def test_hand_calculation_realized_includes_buy_sell_fees_and_tax():
    buysell = [trade("b",9,20000),trade("s",11,22000,side=OrderSide.SELL,fee=3300,tax=2200)]
    r = calculate_pnl(buysell,{},as_of=at(11))
    assert r.realized == 191500
    assert r.total_profit == 191500 and not r.positions
    assert r.sales[0].holding_days == 2
    assert r.paid_fees == 6300 and r.paid_tax == 2200


def test_average_cost_partial_sale_and_weighted_holding_days():
    rows = [trade("b1",9,20000),trade("b2",11,22000,fee=3300),
            trade("s",13,24000,side=OrderSide.SELL,fee=3600,tax=2400)]
    r = calculate_pnl(rows,{"SSI":23000},as_of=at(14))
    p = r.positions[0]
    assert p.quantity == 100 and p.average_cost == Fraction(4206300,200)
    assert p.cost == 2103150
    assert r.realized == 290850
    assert p.unrealized_gross == 196850
    assert p.estimated_exit_cost == 5750
    assert p.unrealized_net == 191100
    assert p.holding_days == 4 and r.sales[0].holding_days == 3


def test_unsettled_shares_included_missing_marks_not_zero_and_interest_deducted_once():
    rows = [trade("b",9,20000)]
    missing = calculate_pnl(rows,{},as_of=at(9))
    assert missing.positions[0].quantity == 100
    assert missing.missing_prices == ("SSI",)
    assert missing.total_profit is None
    r = calculate_pnl(rows,{"SSI":20000},as_of=at(9),interest=100)
    assert r.total_profit == -8100  # phí mua 3.000 + dự kiến bán 5.000 + lãi 100


def test_cost_resets_after_exit_and_reentry():
    rows = [trade("b",9,20000),trade("s",11,22000,side=OrderSide.SELL),trade("b2",13,24000)]
    r = calculate_pnl(rows,{"SSI":24000},as_of=at(13))
    assert r.positions[0].average_cost == 24030
    assert r.positions[0].holding_days == 0


@pytest.mark.parametrize("rows", [
    [trade("b",9,20000),trade("b",9,20000)],
    [trade("b",10,20000),trade("b2",9,20000)],
    [trade("b",11,20000)],
    [trade("s",9,20000,side=OrderSide.SELL)],
])
def test_invalid_ledger_rejected(rows):
    with pytest.raises(ValueError):
        calculate_pnl(rows,{"SSI":20000},as_of=at(10))
