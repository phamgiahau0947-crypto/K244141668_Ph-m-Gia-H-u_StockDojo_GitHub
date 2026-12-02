"""Trạng thái kết nối SSI trên dòng tiêu đề mọi trang, và nội dung hướng dẫn sử dụng."""
from datetime import datetime, timedelta
from pathlib import Path

from src.app import guide
from src.app.components.live_status import FRESH_SECONDS, WARN_SECONDS, assess, show_stale_warning
from src.data.schema import VN_TZ

IN_SESSION = datetime(2026, 11, 10, 10, 0, tzinfo=VN_TZ)    # thứ Ba, đang khớp lệnh
AFTER_HOURS = datetime(2026, 11, 10, 21, 0, tzinfo=VN_TZ)


def _status(state, last=None, error=None):
    return {"state": state, "last_message_at": last.isoformat() if last else None, "last_error": error}


def test_chua_bat_dich_vu():
    s = assess(False, None, IN_SESSION)
    assert s.state == "off" and not s.running and s.last_update is None
    assert "Bảng điện" in s.detail


def test_dang_nhan_du_lieu_khi_co_tin_moi():
    s = assess(True, _status("connected", IN_SESSION - timedelta(seconds=3)), IN_SESSION)
    assert s.state == "live"
    assert s.last_update == IN_SESSION - timedelta(seconds=3)


def test_tin_cu_trong_gio_la_du_lieu_dung():
    old = IN_SESSION - timedelta(seconds=FRESH_SECONDS + 1)
    assert assess(True, _status("connected", old), IN_SESSION).state == "stale"


def test_khung_do_chi_hien_khi_gian_doan_qua_1_phut():
    # Rớt ngắn (20 giây): nhãn đổi "Dữ liệu đứng"/"Mất kết nối" nhưng không bật khung đỏ.
    short = IN_SESSION - timedelta(seconds=20)
    for raw in (_status("connected", short), _status("disconnected", short), _status("error", short)):
        s = assess(True, raw, IN_SESSION)
        assert s.state in ("stale", "error") and not show_stale_warning(s, IN_SESSION)
    # Kéo dài quá 1 phút: hiện khung đỏ.
    long = IN_SESSION - timedelta(seconds=WARN_SECONDS + 1)
    assert show_stale_warning(assess(True, _status("disconnected", long), IN_SESSION), IN_SESSION)
    # Lỗi khi chưa từng có tin: hiện ngay. Đang nhận dữ liệu / ngoài giờ: không hiện.
    assert show_stale_warning(assess(True, _status("error"), IN_SESSION), IN_SESSION)
    assert not show_stale_warning(assess(True, _status("connected", IN_SESSION), IN_SESSION), IN_SESSION)
    assert not show_stale_warning(assess(True, _status("connected", None), AFTER_HOURS), AFTER_HOURS)


def test_ngoai_gio_khong_bao_loi():
    assert assess(True, _status("connected", None), AFTER_HOURS).state == "idle"


def test_mat_ket_noi_va_loi():
    assert assess(True, _status("disconnected", AFTER_HOURS - timedelta(minutes=5)), AFTER_HOURS).state == "stale"
    s = assess(True, _status("error", error="AuthenticationError"), IN_SESSION)
    assert s.state == "error" and "AuthenticationError" in s.detail
    assert assess(True, _status("failed"), IN_SESSION).state == "error"


def test_dang_ket_noi_va_trang_thai_thieu():
    assert assess(True, _status("connecting"), IN_SESSION).state == "connecting"
    assert assess(True, None, IN_SESSION).state == "connecting"  # dịch vụ chạy nhưng chưa hỏi được


def test_moi_tab_co_huong_dan_va_trang_ton_tai():
    app_dir = Path(__file__).resolve().parents[1] / "src" / "app"
    # Thứ tự tab (sắp lại 19/11/2026): giao dịch → xem kết quả → quản lý.
    assert [p.key for p in guide.PAGES] == ["bang_dien", "phat_lai", "mo_phong", "tai_san", "hieu_qua",
                                            "margin", "tai_khoan", "luu_tru"]
    assert guide.page("tai_san").nav_title == "Tài sản" and guide.page("margin").nav_title == "Margin"
    for p in guide.PAGES:
        assert (app_dir / p.path).exists(), p.path
        text = guide.help_markdown(p.key)
        assert p.title in text and len(p.steps) >= 3
    assert len(guide.QUICK_START) == 5 and guide.FAQ and guide.METHOD_LIMITS.strip()


def test_huong_dan_khop_quy_dinh_dang_dung():
    """Số liệu trong hướng dẫn phải khớp cấu hình thật (phí, thuế, ngưỡng margin)."""
    text = " ".join([guide.METHOD_LIMITS, *(guide.help_markdown(p.key) for p in guide.PAGES)])
    for value in ("0,15%", "0,1%", "T+2", "13:00", "85%", "80%", "75%", "13,5%"):
        assert value in text, value
