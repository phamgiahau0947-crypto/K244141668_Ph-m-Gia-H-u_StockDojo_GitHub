"""Danh mục chứng khoán ký quỹ VPBankS → chính sách margin mô phỏng (MarginPolicy).

Nguồn: "Danh mục chứng khoán giao dịch ký quỹ áp dụng từ ngày 21/10/2026" (VPBankS, 19 trang,
519 mã HOSE/HNX), tải ngày 09/11/2026 từ trang https://www.vpbanks.com.vn/post/danh-muc-ky-quy
(tệp https://s3.vpbanks.com.vn/vpbanks/Danh%20m%E1%BB%A5c%20ch%E1%BB%A9ng%20kho%C3%A1n%20giao%20d%E1%BB%8Bch%20k%C3%BD%20qu%E1%BB%B9%20%C3%A1p%20d%E1%BB%A5ng%20t%E1%BB%AB%20ng%C3%A0y%2021.10.2026.pdf).
Trích nguyên văn sang `data/danh_muc_ky_quy_vpbanks_2026-10-21.csv` (3 dòng PDF ghi sàn "HSX" đã
quy về HOSE). Danh mục có hai cột: tỷ lệ cho vay tối đa của danh mục TIÊU CHUẨN và MỞ RỘNG.

Giả định mô hình (tài liệu công khai không có, ghi ở phần hạn chế):
- Dùng cột tiêu chuẩn (gói mặc định). Mã không có trong danh mục hoặc tỷ lệ 0% thì không được vay
  (UPCoM không có mã nào trong danh mục).
- Tỷ lệ tính tài sản bảo đảm = tỷ lệ cho vay (ví dụ của VPBankS: HPG 50%/50%).
- Không có giá chặn từng mã → không áp giá chặn.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from src.finance.margin import MarginPolicy, SecurityMargin

CATALOG_FILE = Path(__file__).resolve().parent / "data" / "danh_muc_ky_quy_vpbanks_2026-10-21.csv"
CATALOG_DATE = "21/10/2026"
CATALOG_SOURCE = "https://www.vpbanks.com.vn/post/danh-muc-ky-quy"
POLICY_SOURCE = "https://s3.vpbanks.com.vn/vpbanks/san-pham/emargin/attachment/chinh_sach.pdf"
DISCLAIMER = ("Mô phỏng dựa trên thông tin công bố của VPBankS (chính sách eMargin hiệu lực 13/02/2025, "
              f"danh mục ký quỹ áp dụng từ {CATALOG_DATE}), không phải sản phẩm chính thức.")


@dataclass(frozen=True)
class CatalogRow:
    symbol: str
    company: str
    exchange: str
    standard_pct: int
    expanded_pct: int


@lru_cache(maxsize=1)
def load_catalog(path: Path = CATALOG_FILE) -> tuple[CatalogRow, ...]:
    with Path(path).open(encoding="utf-8", newline="") as fh:
        rows = tuple(CatalogRow(r["symbol"].strip().upper(), r["company"].strip(), r["exchange"].strip(),
                                int(r["loan_ratio_standard_pct"]), int(r["loan_ratio_expanded_pct"]))
                     for r in csv.DictReader(fh))
    if len({r.symbol for r in rows}) != len(rows):
        raise ValueError("Danh mục ký quỹ bị trùng mã.")
    for r in rows:
        if r.exchange not in ("HOSE", "HNX", "UPCOM") or not (0 <= r.standard_pct <= 50 and 0 <= r.expanded_pct <= 50):
            raise ValueError(f"Dòng danh mục không hợp lệ: {r}")
    return rows


def loan_ratios(expanded: bool = False) -> dict[str, int]:
    """Mã được vay → tỷ lệ cho vay tối đa (%), chỉ các mã > 0%."""
    return {r.symbol: (r.expanded_pct if expanded else r.standard_pct) for r in load_catalog()
            if (r.expanded_pct if expanded else r.standard_pct) > 0}


def vpbanks_policy(expanded: bool = False) -> MarginPolicy:
    """Chính sách mô phỏng: ngưỡng/lãi/hạn mức mặc định của MarginPolicy (theo VPBankS) + danh mục."""
    securities = tuple(SecurityMargin(symbol, Decimal(pct) / 100, Decimal(pct) / 100, None)
                       for symbol, pct in sorted(loan_ratios(expanded).items()))
    name = ("Mô phỏng VPBankS – danh mục " + ("mở rộng" if expanded else "tiêu chuẩn")
            + f" áp dụng từ {CATALOG_DATE}")
    return MarginPolicy(securities, name=name)
