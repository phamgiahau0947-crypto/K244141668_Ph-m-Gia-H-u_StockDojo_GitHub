"""Ô nhập số tiền dùng chung cho tab Tài khoản (bổ sung vốn, tạo tài khoản) và tab Tài sản (vốn lần đầu).

Chỉ có giao diện; thao tác thật đi qua components/account_feed.py (dịch vụ nếu đang chạy, không thì file).
"""
from __future__ import annotations

import streamlit as st

from src.app.components import account_feed
from src.app.trading_desk import DEFAULT_CAPITAL, MAX_CAPITAL, MIN_CAPITAL

PRESETS = {"50 triệu": 50_000_000, "100 triệu": 100_000_000, "500 triệu": 500_000_000,
           "1 tỷ": 1_000_000_000}
ADD_PRESETS = {"10 triệu": 10_000_000, "50 triệu": 50_000_000, "100 triệu": 100_000_000,
               "500 triệu": 500_000_000}


def vnd(x) -> str:
    return "—" if x is None else f"{x:,.0f}".replace(",", ".")


def capital_form(key: str, label: str, button: str, add: bool = False, action=None) -> None:
    """Ô nhập tiền: chọn nhanh hoặc gõ số. add=True: bổ sung vốn; không thì đặt vốn ban đầu.
    action(số tiền) -> reply: thao tác khác (ví dụ tạo tài khoản mới)."""
    presets = ADD_PRESETS if add else PRESETS
    left, right = st.columns([3, 2])
    preset = left.radio("Chọn nhanh", list(presets) + ["Tự nhập"], index=1, horizontal=True,
                        key=f"{key}_preset")
    amount = right.number_input(
        label, min_value=MIN_CAPITAL, max_value=MAX_CAPITAL, step=1_000_000,
        value=presets.get(preset, DEFAULT_CAPITAL), key=f"{key}_amount_{preset}",
        disabled=preset != "Tự nhập", help="Từ 1 triệu tới 100 tỷ đồng mỗi lần. Chỉ là tiền giả lập.")
    st.caption(f"{'Bổ sung' if add else 'Vốn giả lập'}: **{vnd(amount)} đồng**")
    flash = st.session_state.pop(f"{key}_flash", None)
    if flash:
        # Thông báo của lần bấm trước (giữ qua st.rerun; trước 28/11/2026 bị mất ngay, kể cả câu "tiền nạp
        # đã tự trả nợ margin bao nhiêu").
        st.success(flash)
    if st.button(button, type="primary", key=f"{key}_go"):
        do = action or (account_feed.add_capital if add else account_feed.set_capital)
        reply = do(int(amount))
        if reply.get("ok"):
            st.session_state[f"{key}_flash"] = reply.get("message", "")
            st.rerun()
        st.error(reply.get("message", ""))
