"""Rủi ro của danh mục giả lập.

Công thức và nguồn ngưỡng (chi tiết: docs/phan_tich.md):

- Tỷ trọng mã i: w_i = giá trị mã i / tổng tài sản; tổng tài sản = Σ giá trị cổ phiếu + tiền (gồm tiền
  bán chờ về), không trừ nợ.
- Mức tập trung: tỷ trọng lớn nhất; chỉ số HHI = Σ w_i² trên phần cổ phiếu (w tính trong danh mục cổ
  phiếu); số mã hiệu dụng = 1 / HHI (danh mục chia đều n mã thì bằng n).
- Ngưỡng tập trung theo Chỉ thị UCITS 2009/65/EC Điều 52 (giới hạn đa dạng hóa cho quỹ đại chúng ở
  EU): một tổ chức phát hành tối đa 10% tài sản, và tổng các vị thế trên 5% không quá 40%. Áp cho cá
  nhân là phép so sánh tham khảo, không phải quy định bắt buộc với nhà đầu tư cá nhân.
- Tỷ trọng tiền = tiền / tổng tài sản (chỉ báo cáo, không đặt ngưỡng).
- Đòn bẩy = giá trị cổ phiếu / tài sản ròng (1 = không vay); tỷ lệ nợ = dư nợ / tổng tài sản.
- Khoảng cách tới ngưỡng call: tài sản bảo đảm còn giảm được bao nhiêu % thì Rtt chạm ngưỡng duy trì
  (VPBankS: 80%; xử lý 75%), giả định mọi mã giảm cùng tỷ lệ và dư nợ không đổi:
  giảm tối đa = 1 − ngưỡng / Rtt hiện tại.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

# Chỉ thị UCITS 2009/65/EC, Điều 52 khoản 1–2 (https://legislation.gov.uk/eudr/2009/65/article/52/adopted)
UCITS_SINGLE_LIMIT = 0.10
UCITS_LARGE_POSITION = 0.05
UCITS_AGGREGATE_LIMIT = 0.40
# Chính sách eMargin VPBankS (docs/quy_tac_giao_dich.md): duy trì 80%, xử lý 75%.
MAINTENANCE_RATIO = 80.0
LIQUIDATION_RATIO = 75.0


@dataclass(frozen=True)
class RiskReport:
    total_assets: Decimal
    stock_value: Decimal
    cash: Decimal
    weights: tuple[tuple[str, float], ...]        # (mã, tỷ trọng trên tổng tài sản), lớn trước
    largest: tuple[str, float] | None
    hhi: float | None                              # trên phần cổ phiếu
    effective_holdings: float | None
    cash_weight: float | None
    over_single_limit: tuple[str, ...]             # mã vượt 10%
    large_positions_total: float                   # Σ tỷ trọng các mã > 5%
    over_aggregate_limit: bool                     # Σ đó > 40%
    debt: Decimal
    leverage: float | None                         # giá trị CP / tài sản ròng
    debt_ratio: float | None                       # dư nợ / tổng tài sản
    rtt: float | None                              # tỷ lệ ký quỹ hiện tại (%)
    drop_to_call: float | None                     # TSBĐ còn giảm được bao nhiêu (0..1) thì bị call
    drop_to_liquidation: float | None

    @property
    def warnings(self) -> tuple[str, ...]:
        out = []
        if self.over_single_limit:
            out.append("Mã chiếm hơn 10% tài sản: " + ", ".join(self.over_single_limit)
                       + " (chuẩn đa dạng hóa UCITS: tối đa 10% một mã).")
        if self.over_aggregate_limit:
            out.append(f"Các mã trên 5% cộng lại {self.large_positions_total:.0%} tài sản, quá 40% "
                       "(chuẩn UCITS 5/10/40).")
        if self.drop_to_call is not None and self.drop_to_call <= 0:
            out.append("Rtt đã dưới ngưỡng duy trì 80%: đang bị call margin.")
        return tuple(out)


def distance_to(threshold: float, rtt: float | None) -> float | None:
    """Phần trăm (0..1) tài sản bảo đảm còn giảm được trước khi Rtt chạm `threshold`; 0 nếu đã chạm."""
    if rtt is None or rtt <= 0:
        return None
    return max(0.0, 1 - threshold / rtt)


def risk_report(position_values: Mapping[str, Decimal | int], *, cash: Decimal | int,
                debt: Decimal | int = 0, rtt: float | None = None) -> RiskReport:
    """position_values: giá trị thị trường từng mã (gồm CP chờ về). cash: tiền (gồm tiền bán chờ về),
    có thể âm nếu hiểu theo kế toán giao dịch; phần âm không tính vào tài sản. debt: dư nợ margin."""
    values = {s: Decimal(v) for s, v in position_values.items() if Decimal(v) > 0}
    stock = sum(values.values(), Decimal(0))
    cash = Decimal(cash)
    debt = Decimal(debt)
    total = stock + max(cash, Decimal(0))
    weights = sorted(((s, float(v / total)) for s, v in values.items()), key=lambda x: -x[1]) if total > 0 else []
    if stock > 0:
        shares = [float(v / stock) for v in values.values()]
        hhi = sum(w * w for w in shares)
        effective = 1 / hhi
    else:
        hhi = effective = None
    large_total = sum(w for _, w in weights if w > UCITS_LARGE_POSITION)
    net = total - debt
    return RiskReport(
        total_assets=total, stock_value=stock, cash=cash, weights=tuple(weights),
        largest=weights[0] if weights else None, hhi=hhi, effective_holdings=effective,
        cash_weight=float(max(cash, Decimal(0)) / total) if total > 0 else None,
        over_single_limit=tuple(s for s, w in weights if w > UCITS_SINGLE_LIMIT),
        large_positions_total=large_total, over_aggregate_limit=large_total > UCITS_AGGREGATE_LIMIT,
        debt=debt, leverage=float(stock / net) if net > 0 else None,
        debt_ratio=float(debt / total) if total > 0 else None, rtt=rtt,
        drop_to_call=distance_to(MAINTENANCE_RATIO, rtt) if debt > 0 else None,
        drop_to_liquidation=distance_to(LIQUIDATION_RATIO, rtt) if debt > 0 else None)
