"""Chi phí ẩn: phí + thuế + lãi vay + trượt giá so với lợi nhuận.

Công thức (chi tiết: docs/phan_tich.md):

- Phí, thuế: cộng từ sổ khớp lệnh (đã trả thật). Lãi vay: tổng lãi margin của tài khoản.
- Trượt giá của một lần khớp, chỉ tính cho phần khớp NGAY lúc đặt lệnh (lệnh ăn vào sổ đối ứng):
    mua: (giá khớp − giá bán tốt nhất lúc đặt) × KL;  bán: (giá mua tốt nhất lúc đặt − giá khớp) × KL.
  Số dương là thiệt. Phần khớp sau (lệnh LO nằm chờ rồi được khớp) không tính: đó là chờ giá, không
  phải ăn qua nhiều mức giá. Lệnh không có giá lúc đặt (phiên định kỳ, đặt lúc nghỉ trưa) không đo được.
- Lợi nhuận trước chi phí = (tài sản ròng − vốn đã nạp) + phí + thuế + lãi vay + trượt giá.
  Tỷ lệ chi phí = tổng chi phí / lợi nhuận trước chi phí (chỉ khi lợi nhuận trước chi phí > 0).
- Chi phí so với giá trị giao dịch = tổng chi phí / tổng giá trị khớp (mua + bán).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from src.finance.account import Execution
from src.finance.orders import Order, OrderSide


@dataclass(frozen=True)
class CostReport:
    fees: Decimal
    tax: Decimal
    interest: Decimal
    slippage: Decimal                 # dương = thiệt
    slippage_measured: int            # số lần khớp đo được trượt giá
    slippage_unmeasured: int          # số lần khớp ngay lúc đặt nhưng không có giá lúc đặt
    total: Decimal
    turnover: Decimal                 # tổng giá trị khớp mua + bán
    profit: Decimal                   # tài sản ròng − vốn đã nạp (sau mọi chi phí)
    profit_before_costs: Decimal
    cost_share: float | None          # tổng chi phí / lợi nhuận trước chi phí (None nếu ≤ 0)
    cost_per_turnover: float | None
    by_type: tuple[tuple[str, Decimal, int], ...]   # (loại lệnh, trượt giá, số lần khớp)

    @property
    def parts(self) -> tuple[tuple[str, Decimal], ...]:
        return (("Phí giao dịch", self.fees), ("Thuế bán", self.tax), ("Lãi vay margin", self.interest),
                ("Trượt giá", self.slippage))


def slippage_of(execution: Execution, benchmark: int | None) -> Decimal | None:
    if benchmark is None:
        return None
    diff = execution.price - benchmark if execution.side == OrderSide.BUY else benchmark - execution.price
    return Decimal(diff * execution.quantity)


def cost_report(executions: Sequence[Execution], orders: Iterable[Order],
                benchmarks: Mapping[str, int | None], *, nav: Decimal | int,
                contributed: Decimal | int, interest: Decimal | int = 0) -> CostReport:
    order_by_id = {o.id: o for o in orders}
    fees = sum((e.fee for e in executions), Decimal(0))
    tax = sum((e.tax for e in executions), Decimal(0))
    turnover = Decimal(sum(e.notional for e in executions))
    slippage = Decimal(0)
    measured = unmeasured = 0
    by_type: dict[str, list] = {}
    for e in executions:
        order = order_by_id.get(e.order_id)
        if order is None or e.time != order.created_at:
            continue  # khớp sau khi nằm chờ: không phải trượt giá
        cost = slippage_of(e, benchmarks.get(e.order_id))
        if cost is None:
            unmeasured += 1
            continue
        measured += 1
        slippage += cost
        kind = getattr(order.original_type, "value", str(order.original_type))
        bucket = by_type.setdefault(kind, [Decimal(0), 0])
        bucket[0] += cost
        bucket[1] += 1
    interest = Decimal(interest)
    total = fees + tax + interest + slippage
    profit = Decimal(nav) - Decimal(contributed)
    before = profit + total
    return CostReport(
        fees=fees, tax=tax, interest=interest, slippage=slippage, slippage_measured=measured,
        slippage_unmeasured=unmeasured, total=total, turnover=turnover, profit=profit,
        profit_before_costs=before, cost_share=float(total / before) if before > 0 else None,
        cost_per_turnover=float(total / turnover) if turnover > 0 else None,
        by_type=tuple((k, v[0], v[1]) for k, v in sorted(by_type.items())))
