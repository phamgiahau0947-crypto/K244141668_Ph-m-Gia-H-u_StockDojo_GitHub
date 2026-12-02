"""Tab Giới thiệu (mặc định khi mở app): hướng dẫn sử dụng chung.

Nội dung lấy từ src/app/guide.py, cùng nguồn với nút "❓ Cách dùng" trên từng tab.
Đáp ứng yêu cầu giao diện của đề: tên sản phẩm, mục tiêu, người dùng, phương pháp và giới hạn.
"""
from __future__ import annotations

import streamlit as st

from src.app import config, guide
from src.app.components.layout import footer, page_header
from src.app.components.theme import C, features, note, panel_title

page_header(config.PRODUCT_NAME, config.PRODUCT_TAGLINE, context="Giới thiệu & hướng dẫn")

st.markdown(guide.INTRO)
features([
    ("Mục tiêu", "Học mà không mất tiền thật", config.PRODUCT_GOAL, C["accent"]),
    ("Dành cho", "Người mới bắt đầu", config.TARGET_USERS, C["accent2"]),
])
st.page_link("views/bang_dien.py", label="Vào bảng điện để bắt đầu", icon="⚡")

panel_title("Bắt đầu trong 5 bước")
for i, (title, text) in enumerate(guide.QUICK_START, 1):
    st.markdown(f"**{i}. {title}.** {text}")

panel_title("App có gì", "mỗi tab có nút ❓ Cách dùng ở góc trên phải")
tones = [C["bid"], C["accent"], C["warning"], C["accent2"], C["series2"]]
features([("Tab", f"{p.icon} {p.title}", p.summary, tones[i % len(tones)]) for i, p in enumerate(guide.PAGES)])
cols = st.columns(len(guide.PAGES))
for col, p in zip(cols, guide.PAGES):
    col.page_link(p.path, label=f"Mở {p.title}", icon=p.icon)

panel_title("Cách dùng từng trang", "giống nội dung nút ❓ Cách dùng")
for p in guide.PAGES:
    with st.expander(f"{p.icon} {p.title}"):
        st.markdown(guide.help_markdown(p.key).replace("_Hướng dẫn đầy đủ ở tab Giới thiệu._", ""))

panel_title("Câu hỏi hay gặp")
for question, answer in guide.FAQ:
    with st.expander(question):
        st.markdown(answer)

with st.expander("Phương pháp và giới hạn"):
    st.markdown(guide.METHOD_LIMITS)
note("Mọi lệnh trong ứng dụng là <b>giả lập</b>, không gửi tới sàn và không dùng tài khoản chứng khoán thật.")
footer()
