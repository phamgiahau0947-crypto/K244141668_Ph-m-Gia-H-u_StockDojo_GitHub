"""Các phần giao diện dùng chung: thanh bên, thanh tiêu đề có trạng thái + nút Cách dùng, chân trang.

Cả ứng dụng chỉ có MỘT nguồn dữ liệu thị trường: kết nối SSI của dịch vụ bảng điện
(components/live_status.py). Không còn ô chọn "nguồn dữ liệu" hay dữ liệu mẫu trên giao diện.
"""
from __future__ import annotations

import html
from datetime import datetime

import streamlit as st

from src.app import config, guide
from src.app.components import live_status
from src.app.components.theme import C, header_html, pill
from src.data.schema import VN_TZ

_STATE_COLOR = {"off": C["muted"], "connecting": C["warning"], "live": C["good"],
                "idle": C["accent2"], "stale": C["warning"], "error": C["critical"]}


def now_vn() -> datetime:
    return datetime.now(VN_TZ)


def format_time(moment: datetime | None) -> str:
    if moment is None:
        return "chưa có"
    return moment.astimezone(VN_TZ).strftime("%H:%M:%S · %d/%m/%Y")


def sidebar() -> None:
    with st.sidebar:
        st.markdown(f"<p class='sx-brand'><b>●</b> {html.escape(config.PRODUCT_NAME)}</p>"
                    f"<p class='sx-brand-sub'>{html.escape(config.PRODUCT_TAGLINE)}</p>",
                    unsafe_allow_html=True)
        st.markdown(
            "<p class='sx-side-note'>Dữ liệu: SSI FastConnect (thời gian thực).<br>"
            "Mọi giao dịch trong ứng dụng đều là giả lập.</p>",
            unsafe_allow_html=True)
        with st.expander("Giao diện & cỡ chữ", expanded=True):
            st.radio("Cỡ chữ", options=["Tiêu chuẩn", "Dễ đọc"], horizontal=True,
                     key="ui_text_size", help="Dễ đọc tăng cỡ chữ nội dung và các thẻ số liệu.")
            st.caption("Mở ⋮ ở góc trên phải → Light (Sáng), Dark (Tối) hoặc System "
                       "(Theo hệ thống). Tùy chọn áp dụng riêng trên trình duyệt của bạn.")
        st.divider()
        st.markdown(f"<p class='sx-side-note'>{html.escape(config.DISCLAIMER)}</p>",
                    unsafe_allow_html=True)


def status_pill(status: live_status.LiveStatus) -> str:
    return pill(status.label, _STATE_COLOR.get(status.state, C["muted"]), pulse=status.state == "live")


def _replay_view(kind: str) -> bool:
    """Trang đang xem dữ liệu phát lại: tab Phát lại, hoặc trang tài khoản đang chọn tài khoản phát lại."""
    if kind == "replay":
        return True
    if kind != "accounts":
        return False
    from src.app.components import account_feed  # noqa: PLC0415  (nhập muộn, tránh vòng nhập)
    return account_feed.source() == account_feed.REPLAY


@st.fragment(run_every=5)
def _header_bar(title: str, subtitle: str, context: str, kind: str = "") -> None:
    """Tự làm mới 5 giây: tên trang, trạng thái kết nối SSI, giờ có tin gần nhất."""
    now = now_vn()
    status = live_status.current(now)
    if status.state == "off" and _replay_view(kind):
        # Phát lại không cần SSI (28/11/2026): trước đây vẫn ghi "Chưa bật kết nối SSI", dễ tưởng là lỗi.
        status = live_status.LiveStatus("off", "Phát lại · không cần SSI",
                                        "Đang xem dữ liệu phiên đã ghi; không cần bật kết nối SSI.", None)
    right = (pill("SSI", C["accent2"]) + status_pill(status)
             + f"<span class='sx-clock' title='Tin gần nhất từ SSI'>{format_time(status.last_update)}</span>")
    st.markdown(header_html(title, subtitle, right, context), unsafe_allow_html=True)
    st.caption(status.detail)
    if live_status.show_stale_warning(status, now):
        st.error("Dữ liệu có thể đã cũ. Lệnh giả lập sẽ không khớp bằng giá cũ.", icon="🚫")


def page_header(title: str, subtitle: str, context: str = "", help_key: str | None = None,
                kind: str = "") -> None:
    """Thanh tiêu đề chung của mọi tab. help_key: khóa trong guide.PAGES để hiện nút "❓ Cách dùng".
    kind: "replay" (tab Phát lại) hoặc "accounts" (trang có ô chọn Trực tiếp/Phát lại) để dòng trạng thái
    không báo "Chưa bật kết nối SSI" khi đang xem dữ liệu phát lại.

    Nút Cách dùng (khung nổi) nằm NGOÀI phần tự làm mới, để khung đang mở không bị đóng mỗi 5 giây.
    """
    if help_key is None:
        _header_bar(title, subtitle, context, kind)
        return
    left, right = st.columns([6, 1], vertical_alignment="top")
    with left:
        _header_bar(title, subtitle, context, kind)
    with right:
        with st.popover("❓ Cách dùng", width="stretch"):
            st.markdown(guide.help_markdown(help_key))


def footer() -> None:
    st.divider()
    st.markdown(f"<p class='sx-side-note'>{html.escape(config.DISCLAIMER)}</p>",
                unsafe_allow_html=True)
