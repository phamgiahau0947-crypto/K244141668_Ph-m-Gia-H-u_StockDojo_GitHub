"""Bảng điện trực tiếp: giá nháy theo thời gian thực, khớp lệnh chạy liên tục.

Trang này KHÔNG gọi SSI. Nó chỉ bật/tắt dịch vụ xem trực tiếp (src/ssi_api/live_hub.py, tiến
trình riêng) và nhúng bảng HTML/JS (components/live_board.html). Bảng nối thẳng cổng nội bộ của
dịch vụ nên cập nhật không phải chờ Streamlit chạy lại trang. Dữ liệu chỉ hiển thị, không lưu.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import streamlit as st

from src.app.components import account_feed
from src.app.components.layout import footer, page_header
from src.app.components.live_board import board_html
from src.ssi_api import live_hub

ROOT = Path(__file__).resolve().parents[3]
PORT = live_hub.DEFAULT_PORT


def _theme_type() -> str | None:
    """Gợi ý ban đầu; bảng tự đọc nền thật của trang và đổi theo (Streamlit có lúc báo sai)."""
    try:
        return st.context.theme.type
    except Exception:  # bản cũ / chạy kiểm thử
        return None


def _start() -> None:
    """Chạy dịch vụ ẩn, tách khỏi Streamlit (tắt trang không làm chết dịch vụ)."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw if pythonw.exists() else sys.executable)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    subprocess.Popen([exe, str(ROOT / "scripts" / "xem_truc_tiep.py"), "--port", str(PORT)],
                     cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _has_key() -> bool:
    """File .env có đủ SSI_API_KEY và SSI_API_SECRET chưa. Đọc thẳng file mỗi lần (không dùng biến môi
    trường đã nạp trước đó), để gắn hay tháo khóa đều thấy ngay. Không in giá trị khóa."""
    from dotenv import dotenv_values  # noqa: PLC0415
    values = dotenv_values(ROOT / ".env")   # chưa có file .env thì rỗng
    return all((values.get(k) or "").strip() for k in ("SSI_API_KEY", "SSI_API_SECRET"))


NO_KEY = ("**Chưa có khóa API SSI FastConnect Data**, nên app không lấy được dữ liệu trực tiếp. Đây không phải "
          "dữ liệu về trễ: bảng điện chưa có nguồn. Cách gắn khóa (chi tiết ở README, mục gắn khóa SSI): lấy khóa "
          "loại FastConnect Data tại developers.ssi.com.vn, mở file `.env` ở thư mục gốc của app (cùng chỗ với "
          "`CHAY_APP.cmd`), điền `SSI_API_KEY=<Consumer ID>` và `SSI_API_SECRET=<Consumer Secret>`, lưu file rồi "
          "bấm lại **Bật kết nối SSI**. Không có khóa vẫn dùng được tab Phát lại (dữ liệu đã ghi).")

page_header("Bảng điện", "Giá 3 sàn theo thời gian thực · bấm giá để đặt lệnh giả lập",
            context="HOSE · HNX · UPCoM", help_key="bang_dien")
account_feed.prefer(account_feed.LIVE)  # Các trang tài khoản mặc định về tài khoản trực tiếp
running = live_hub.is_running(PORT)
has_key = _has_key()

left, mid, _ = st.columns([1.2, 1, 3])
if running:
    if left.button("Ngắt kết nối SSI", icon="⏹", width="stretch"):
        live_hub.request_stop(PORT)
        time.sleep(1.0)
        st.rerun()
    if not has_key:
        st.warning("File `.env` hiện không còn khóa API SSI, nhưng dịch vụ bảng điện đang chạy bằng khóa đã nạp lúc "
                   "bật nên vẫn nhận dữ liệu. Bấm **Ngắt kết nối SSI**: lần bật sau app sẽ báo thiếu khóa.")
else:
    if left.button("Bật kết nối SSI", icon="▶", type="primary", width="stretch"):
        if not has_key:
            st.session_state["_bang_dien_no_key"] = True
        else:
            st.session_state.pop("_bang_dien_no_key", None)
            _start()
            with st.spinner("Đang kết nối SSI…"):
                for _ in range(30):
                    time.sleep(0.5)
                    if live_hub.is_running(PORT):
                        break
            if not live_hub.is_running(PORT):
                st.session_state["_bang_dien_failed"] = True
        st.rerun()
    if not has_key and st.session_state.get("_bang_dien_no_key"):
        st.error(NO_KEY)
    elif st.session_state.pop("_bang_dien_failed", False):
        st.error("Không bật được dịch vụ bảng điện. Xem nguyên nhân trong `data/logs/live_hub_<ngày>.log`.")
mid.caption("Tự ngắt sau 15:05 hoặc khi 10 phút không ai xem.")

# st.iframe thay components.v1.html (Streamlit báo bỏ sau 2026-06-01). Chuỗi HTML do app tự dựng
# (khuôn live_board.html), không chứa dữ liệu người dùng nhập, nên nhúng thẳng được.
st.iframe(board_html(_theme_type(), PORT), height=1080)

# Giải thích cách dùng, màu sắc, cách khớp lệnh: nút "❓ Cách dùng" (guide.py) và tab Giới thiệu
# (mục Phương pháp và giới hạn), không lặp lại ở đây cho đỡ rối.
footer()
