"""Điểm vào giao diện Streamlit.

Chạy từ thư mục gốc dự án:  CHAY_APP.cmd
hoặc:  .venv\\Scripts\\python.exe -m streamlit run src/app/main.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src.app import config, guide, recorder_control  # noqa: E402
from src.app.components.layout import sidebar  # noqa: E402
from src.app.components.theme import inject_css  # noqa: E402

st.set_page_config(page_title=config.PRODUCT_NAME, page_icon="📈", layout="wide")
inject_css()

# Ô "Tự động thu theo lịch" ở tab Lưu trữ đang tick mà bộ ghi không chạy (vd. vừa khởi động lại máy):
# bật lại, mỗi phiên trình duyệt kiểm một lần.
if not st.session_state.get("_bo_ghi_da_kiem"):
    st.session_state["_bo_ghi_da_kiem"] = True
    try:
        recorder_control.ensure_auto()
    except OSError:
        pass  # không bật được thì tab Lưu trữ vẫn hiện trạng thái thật (chưa chạy)

PAGES = [
    # Thư mục tên "views" (không phải "pages"): Streamlit tự nhận thư mục "pages" theo kiểu cũ,
    # khi đó mở thẳng một trang sẽ bỏ qua main.py (mất CSS, mất menu tiếng Việt).
    # 4 tab, Giới thiệu mở đầu tiên; bỏ tab Bảng giá (trùng bảng điện).
    st.Page("views/gioi_thieu.py", title="Giới thiệu", icon="📘", default=True),
    # Các tab còn lại dựng từ guide.PAGES (tên, biểu tượng, thứ tự ở guide.ORDER) để thanh điều hướng và trang
    # Giới thiệu luôn cùng thứ tự (sắp lại 19/11/2026).
    *(st.Page(p.path, title=p.nav_title, icon=p.icon) for p in guide.PAGES),
]

sidebar()
st.navigation(PAGES, position="top").run()
