"""Ô chọn tài khoản ảo đang dùng, đặt ở đầu các trang Tài khoản, Tài sản, Margin, Hiệu quả đầu tư, Mô phỏng.
Ô chọn loại Trực tiếp/Phát lại (source_picker) chỉ có ở Tài khoản, Tài sản và Margin.

Tài khoản được chọn là tài khoản bảng điện và các trang đang hiển thị/đặt lệnh. Các tài khoản khác vẫn
chạy (lệnh chờ vẫn khớp), chỉ không hiện ra.

Có ô chọn LOẠI tài khoản — trực tiếp hoặc phát lại. Hai loại lưu riêng và không lẫn.
Gọi `source_picker()` TRƯỚC `account_feed.fetch()` để trang lấy đúng loại ngay ở lần chạy này.
"""
from __future__ import annotations

import streamlit as st

from src.app.components import account_feed

_LABELS = {account_feed.LIVE: "Trực tiếp", account_feed.REPLAY: "Phát lại"}


def source_picker() -> str:
    """Chọn xem tài khoản trực tiếp hay tài khoản phòng phát lại (dùng chung mọi trang trong phiên).

    Giá trị ban đầu theo loại mặc định (account_feed.PREF_KEY: tab vừa giao dịch). Người dùng đổi ở
    đây thì mặc định cũng đổi theo, nên các trang tài khoản khác hiện cùng loại."""
    st.session_state.pop(account_feed.LOCK_KEY, None)  # gỡ khóa "chỉ trực tiếp" của tab Mô phỏng
    if st.session_state.get(account_feed.SOURCE_KEY) not in _LABELS:
        st.session_state[account_feed.SOURCE_KEY] = st.session_state.get(account_feed.PREF_KEY, account_feed.LIVE)
    st.segmented_control(
        "Loại tài khoản", list(_LABELS), format_func=_LABELS.get, key=account_feed.SOURCE_KEY,
        selection_mode="single",
        help="Trực tiếp: giao dịch trên giá SSI đang chạy. Phát lại: tài khoản của phòng phát lại (tab Phát lại), "
             "giao dịch trên các phiên đã ghi. Hai loại tách hẳn nhau. Mặc định theo tab bạn vừa giao dịch.")
    chosen = account_feed.source()  # bấm bỏ chọn (giá trị None) được hiểu là theo mặc định
    st.session_state[account_feed.PREF_KEY] = chosen
    return chosen


def account_bar(state: dict | None, key: str) -> None:
    accounts = (state or {}).get("accounts") or []
    if not accounts:
        return
    ids = [a["id"] for a in accounts]
    names = {a["id"]: a["name"] for a in accounts}
    active = next((a["id"] for a in accounts if a.get("active")), ids[0])
    replay = account_feed.source() == account_feed.REPLAY
    left, right = st.columns([2, 3], vertical_alignment="bottom")
    chosen = left.selectbox("Tài khoản phát lại đang dùng" if replay else "Tài khoản ảo đang dùng", ids,
                            index=ids.index(active), format_func=lambda i: names[i],
                            key=f"{key}_{account_feed.source()}_account_pick",
                            help="Mỗi tài khoản có tiền, cổ phiếu, lệnh riêng. Tài khoản không chọn vẫn chạy: "
                                 "lệnh chờ vẫn khớp với dữ liệu thật.")
    if replay:
        when = (state or {}).get("as_of")
        right.caption(f"{len(accounts)} tài khoản phát lại · tính tới giờ phát lại "
                      f"**{when[11:19]} {when[8:10]}/{when[5:7]}**" if when else
                      f"{len(accounts)} tài khoản phát lại")
    else:
        right.caption(f"{len(accounts)} tài khoản ảo · bổ sung vốn, tạo thêm, đổi tên, xóa ở tab **Tài khoản**.")
    if chosen != active:
        reply = account_feed.select_account(chosen)
        if reply.get("ok"):
            st.rerun()
        st.error(reply.get("message", ""))
