from src.finance.order_guide import AUCTION_NOTE, order_guide, rejection_guide
from src.finance.rules import OrderType, RuleIssue


def test_every_order_has_clear_remainder_and_c3_status():
    for kind in OrderType:
        guide = order_guide(kind)
        assert guide.summary and guide.remainder
        assert guide.available  # Đã có bộ khớp định kỳ: mọi loại lệnh dùng được
    assert "giá" in AUCTION_NOTE and "chưa chắc khớp" in AUCTION_NOTE


def test_rejection_preserves_specific_reason_and_unknown_code():
    assert "bội số" in rejection_guide(RuleIssue("NEW_CODE", "Khối lượng là bội số 100."))
    assert "chờ về" in rejection_guide(RuleIssue("INSUFFICIENT_CASH", "Thiếu tiền."))
