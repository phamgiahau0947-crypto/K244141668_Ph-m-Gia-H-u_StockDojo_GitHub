"""Tab Tài khoản: một chỗ cho mọi thao tác QUẢN LÝ tài khoản ảo.

Gồm: chọn loại (Trực tiếp / Phát lại) và tài khoản đang dùng, nhập vốn lần đầu, bổ sung vốn, tạo tài
khoản mới, đổi tên, xóa (vào thùng rác). Trước đây các phần này nằm rải ở cuối tab Tài sản và dải
"Tài khoản" dưới bảng điện. Các ô chọn tài khoản nhanh ở những trang khác vẫn giữ.

Dữ liệu và thao tác qua components/account_feed.py (dịch vụ đang chạy thì gửi qua dịch vụ, không thì
ghi file tài khoản). Không gọi SSI, không đặt lệnh.
"""
from __future__ import annotations

import streamlit as st

from src.app.accounts import MAX_ACCOUNTS, NAME_MAX, deleted_accounts
from src.app.components import account_feed
from src.app.components.account_bar import account_bar, source_picker
from src.app.components.account_forms import capital_form, vnd
from src.app.components.layout import footer, page_header
from src.app.components.theme import C, card_html, cards, note, panel_title
from src.app.trading_desk import ACCOUNTS_DIR

page_header("Tài khoản", "Chọn, tạo thêm, đổi tên, xóa tài khoản ảo và bổ sung vốn",
            context="Giả lập", help_key="tai_khoan", kind="accounts")
source = source_picker()
replay = source == account_feed.REPLAY
view = account_feed.fetch()
if view.error:
    st.error(view.error)
    st.stop()

state = view.state or {}
account_bar(state, "tai_khoan")
accounts = state.get("accounts") or []
active_id = next((a["id"] for a in accounts if a.get("active")), None)
active_name = state.get("account_name") or ""

if replay and not view.live:
    st.info("Phòng phát lại đang tắt: xem, tạo, đổi tên, xóa tài khoản phát lại được; **bổ sung vốn** cần mở "
            "phòng ở tab **Phát lại** (tiền nạp được ghi theo giờ của phiên đang phát).", icon="ℹ️")

# ----- Vốn lần đầu -----
if state.get("setup_needed"):
    panel_title("Bắt đầu giả lập", "nhập số vốn bạn muốn có")
    note("Đây là <b>tiền giả lập</b> để tập giao dịch trên dữ liệu thật; không liên quan tài khoản chứng khoán "
         "thật. Sau này nạp thêm được ở mục <b>Bổ sung vốn</b> ngay trang này.")
    capital_form("tk_setup", "Số vốn (đồng)", "Bắt đầu giả lập")
    footer()
    st.stop()

# ----- Tóm tắt tài khoản đang chọn -----
deposits = state.get("deposits") or []
cards([
    card_html("Tài khoản đang dùng", active_name or "—",
              f"{len(accounts)}/{MAX_ACCOUNTS} tài khoản {'phát lại' if replay else 'ảo'}", C["accent"]),
    card_html("Vốn đã nạp", vnd(state.get("initial")),
              f"ban đầu {vnd(state.get('first_capital'))} · {len(deposits)} lần bổ sung", C["accent2"]),
    card_html("Tài sản ròng", vnd(state.get("nav")), "tiền + cổ phiếu − nợ vay", C["series1"]),
    card_html("Tiền khả dụng", vnd(state.get("available_cash")), "dùng được để mua ngay", C["warning"]),
])

# ----- Bổ sung vốn -----
panel_title("Bổ sung vốn", f"nạp thêm tiền giả lập vào \"{active_name}\", giữ nguyên lệnh và danh mục")
note("Tiền bổ sung vào <b>tiền khả dụng ngay</b>, không chờ T+. Lãi/lỗ tổng tính trên <b>tổng vốn đã "
     "nạp</b> (vốn ban đầu + các lần bổ sung), nên nạp thêm không làm lãi/lỗ thay đổi. Đang vay margin thì "
     "tiền nạp <b>tự trả nợ vay trước</b> (lãi rồi gốc), cổ phiếu vẫn giữ.")
if deposits:
    st.caption("Đã bổ sung: " + " · ".join(f"{d['time']}: +{vnd(d['amount'])} đ" for d in deposits[-5:]))
capital_form("tk_add", "Số tiền bổ sung (đồng)", "Bổ sung vốn", add=True)

# ----- Quản lý tài khoản ảo -----
panel_title("Tài khoản ảo", "tạo thêm, đổi tên, xóa")
note("Mỗi tài khoản ảo có <b>tiền, cổ phiếu, lệnh và lịch sử riêng</b>, và <b>luôn chạy</b>: lệnh chờ của tài "
     "khoản không được chọn vẫn khớp với dữ liệu thật. Mỗi tài khoản khớp độc lập với sổ lệnh thật của sàn; "
     "lệnh của các tài khoản ảo không khớp với nhau."
     + (" Tài khoản phát lại tách hẳn tài khoản trực tiếp." if replay else ""))
if accounts:
    st.caption("Danh sách: " + " · ".join(
        f"**{a['name']}** (đang dùng)" if a.get("active") else a["name"] for a in accounts))
tab_new, tab_rename, tab_delete = st.tabs(["Tạo tài khoản mới", "Đổi tên", "Xóa tài khoản"])
with tab_new:
    if len(accounts) >= MAX_ACCOUNTS:
        note(f"Đã đủ {MAX_ACCOUNTS} tài khoản. Xóa bớt một tài khoản trước khi tạo thêm.")
    else:
        new_name = st.text_input("Tên tài khoản mới", max_chars=NAME_MAX, key=f"tk_new_name_{source}",
                                 placeholder=f"Tài khoản {len(accounts) + 1}")
        capital_form("tk_new_account", "Vốn của tài khoản mới (đồng)", "Tạo tài khoản mới",
                     action=lambda amount: account_feed.new_account(new_name, amount))
        st.caption("Tài khoản mới được chọn ngay sau khi tạo; các tài khoản cũ giữ nguyên.")
with tab_rename:
    if active_id:
        new_label = st.text_input(f"Tên mới cho \"{active_name}\"", value=active_name,
                                  max_chars=NAME_MAX, key=f"tk_rename_{source}_{active_id}")
        if st.button("Đổi tên", key="tk_rename_go"):
            reply = account_feed.rename_account(active_id, new_label)
            (st.success if reply.get("ok") else st.error)(reply.get("message", ""))
            if reply.get("ok"):
                st.rerun()
with tab_delete:
    if len(accounts) <= 1:
        note("Phải còn ít nhất một tài khoản. Tạo tài khoản mới trước nếu muốn xóa tài khoản này.")
    elif active_id:
        note(f"Xóa <b>{active_name}</b> (tài khoản đang chọn): tài khoản biến mất khỏi app, lệnh chờ của nó dừng. "
             "File của tài khoản được <b>chuyển vào thùng rác</b> <code>data/accounts/da_xoa/</code>, chưa xóa "
             "hẳn, nên vẫn khôi phục tay được.")
        if st.checkbox(f"Tôi muốn xóa \"{active_name}\"", key=f"tk_delete_ok_{source}_{active_id}"):
            if st.button("Xóa tài khoản", type="primary", key="tk_delete_go"):
                reply = account_feed.delete_account(active_id)
                (st.success if reply.get("ok") else st.error)(reply.get("message", ""))
                if reply.get("ok"):
                    st.rerun()
    trash = deleted_accounts(ACCOUNTS_DIR)
    if trash:
        st.caption("Trong thùng rác: " + " · ".join(f"{t['name']} ({t['folder']})" for t in trash[-5:]))

st.caption("Bật/tắt giao dịch ký quỹ ở tab **Margin**, hoặc tích **Dùng tiền vay** ngay trên phiếu lệnh "
           "(tài khoản chưa bật thì app tự bật khi đặt lệnh).")
footer()
