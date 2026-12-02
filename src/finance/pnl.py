"""Giá vốn bình quân bao gồm phí mua, lãi chốt trừ phí/thuế bán.

Giá vốn bình quân = (giá vốn còn lại + giá trị mua + phí mua) / tổng CP.
Bán phân bổ giá vốn theo số lượng; CP đang chờ T+2 vẫn thuộc danh mục.
Lãi tạm tính ròng trừ phí/thuế ước tính nếu bán hết tại giá đánh dấu.
Ngày giữ là ngày lịch, bình quân gia quyền ngày mua; không phải FIFO.
Fraction giữ chính xác phép chia; chỉ làm tròn khi hiển thị, không ghi vào tiền.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Iterable, Mapping

from src.finance.account import Execution, FeeSchedule, money
from src.finance.rules import OrderSide, local_time


@dataclass(frozen=True)
class RealizedPnL:
    execution_id: str
    symbol: str
    quantity: int
    allocated_cost: Fraction
    net_proceeds: Decimal
    profit: Fraction
    holding_days: Fraction


@dataclass(frozen=True)
class PositionPnL:
    symbol: str
    quantity: int
    cost: Fraction
    average_cost: Fraction
    holding_days: Fraction
    mark_price: int | None
    market_value: int | None
    estimated_exit_cost: Decimal | None
    unrealized_gross: Fraction | None
    unrealized_net: Fraction | None


@dataclass(frozen=True)
class PnLReport:
    positions: tuple[PositionPnL, ...]
    sales: tuple[RealizedPnL, ...]
    realized: Fraction
    unrealized_net: Fraction | None
    total_profit: Fraction | None
    paid_fees: Decimal
    paid_tax: Decimal
    interest: Decimal
    missing_prices: tuple[str, ...]


def calculate_pnl(executions: Iterable[Execution], marks: Mapping[str, int], *,
                  as_of: datetime, fees: FeeSchedule | None = None,
                  interest: Decimal | int | str = 0) -> PnLReport:
    now = local_time(as_of)
    fee_schedule = fees or FeeSchedule()
    interest = money(interest)
    if interest < 0:
        raise ValueError("Chi phí lãi vay không được âm.")
    holdings: dict[str, tuple[int, Fraction, Fraction]] = {}
    seen = set()
    sales = []
    last_time = None
    paid_fees = paid_tax = Decimal(0)
    for e in executions:
        stamp = local_time(e.time)
        if e.id in seen or stamp > now or (last_time is not None and stamp < last_time):
            raise ValueError("Sổ khớp bị trùng, sai thứ tự thời gian hoặc có dữ liệu tương lai.")
        if type(e.price) is not int or e.price <= 0 or type(e.quantity) is not int or e.quantity <= 0:
            raise ValueError("Giá/khối lượng khớp phải là số nguyên dương.")
        if money(e.fee) < 0 or money(e.tax) < 0:
            raise ValueError("Phí/thuế không được âm.")
        seen.add(e.id)
        last_time = stamp
        paid_fees += e.fee
        paid_tax += e.tax
        qty, cost, weighted_day = holdings.get(e.symbol, (0, Fraction(0), Fraction(0)))
        if e.side == OrderSide.BUY:
            holdings[e.symbol] = (qty+e.quantity, cost+e.notional+Fraction(e.fee),
                                  weighted_day+e.quantity*stamp.date().toordinal())
        else:
            if e.quantity > qty:
                raise ValueError("Sổ khớp bán vượt số cổ phiếu đã mua.")
            allocated = cost * e.quantity / qty
            duration = Fraction(stamp.date().toordinal()) - weighted_day/qty
            net = Decimal(e.notional)-e.fee-e.tax
            sales.append(RealizedPnL(e.id,e.symbol,e.quantity,allocated,net,Fraction(net)-allocated,duration))
            holdings[e.symbol] = (qty-e.quantity, cost-allocated,
                                  weighted_day*(qty-e.quantity)/qty)
    positions = []
    missing = []
    for symbol, (qty,cost,weighted_day) in sorted(holdings.items()):
        if not qty:
            continue
        mark = marks.get(symbol)
        if mark is not None and (type(mark) is not int or mark <= 0):
            raise ValueError("Giá đánh dấu phải là số nguyên đồng dương.")
        value = mark*qty if mark is not None else None
        gross = Fraction(value)-cost if value is not None else None
        exit_cost = sum(fee_schedule.charge(value, OrderSide.SELL)) if value is not None else None
        net = gross-Fraction(exit_cost) if gross is not None else None
        if mark is None:
            missing.append(symbol)
        positions.append(PositionPnL(symbol,qty,cost,cost/qty,
            Fraction(now.date().toordinal())-weighted_day/qty,mark,value,exit_cost,gross,net))
    realized = sum((s.profit for s in sales), Fraction(0))
    unrealized = None if missing else sum((p.unrealized_net for p in positions), Fraction(0))
    total = None if unrealized is None else realized+unrealized-Fraction(interest)
    return PnLReport(tuple(positions),tuple(sales),realized,unrealized,total,
                     paid_fees,paid_tax,interest,tuple(missing))
