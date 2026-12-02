"""Tab Phát lại: phòng phát lại các phiên HOSE đã ghi, đặt lệnh giả lập như bảng điện trực tiếp.

Trang này KHÔNG đọc dữ liệu thị trường. Nó bật/tắt dịch vụ phòng phát lại (src/ssi_api/replay_hub.py, tiến
trình riêng, scripts/phat_lai.py) và nhúng cùng khuôn bảng điện (components/live_board.html) ở chế độ
phát lại: có thanh "Đang phát lại dữ liệu phiên dd/mm", đồng hồ, Phát/Tạm dừng, tốc độ, sang phiên sau.
Danh sách phiên chỉ đọc tên thư mục, summary và danh mục (src/data/replay.py), không đọc tin.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import streamlit as st

from src.app.components import account_feed
from src.app.components.layout import footer, page_header
from src.app.components.theme import note
from src.app.components.live_board import board_html
from src.data.replay import list_sessions
from src.ssi_api import live_hub
from src.ssi_api.replay_hub import REPLAY_PORT

ROOT = Path(__file__).resolve().parents[3]
ROOTS = [(ROOT / "data" / "raw", "data"), (ROOT / "data_sample" / "raw", "data_sample")]


def _theme_type() -> str | None:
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
    subprocess.Popen([exe, str(ROOT / "scripts" / "phat_lai.py"), "--port", str(REPLAY_PORT)],
                     cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


page_header("Phát lại", "Lỡ phiên? Phát lại các phiên HOSE đã ghi và đặt lệnh giả lập như đang trực tiếp",
            context="HOSE · dữ liệu đã ghi", help_key="phat_lai", kind="replay")
account_feed.prefer(account_feed.REPLAY)  # Sang tab Tài khoản/Tài sản/Margin thì mặc định tài khoản phát lại

sessions = list_sessions(*ROOTS)
usable = [s for s in sessions if s.usable]
if not usable:
    note("Chưa có phiên nào phát lại được. Bộ ghi tự động lưu phiên HOSE mỗi ngày giao dịch; phiên dùng được "
         "sau khi ghi và nén xong (sau 15:05).")
running = live_hub.is_running(REPLAY_PORT)

left, mid, right = st.columns([1.3, 1.6, 2.4])
if running:
    if left.button("Đóng phòng phát lại", icon="⏹", width="stretch"):
        live_hub.request_stop(REPLAY_PORT)
        time.sleep(1.0)
        st.rerun()
else:
    if left.button("Mở phòng phát lại", icon="▶", type="primary", width="stretch", disabled=not usable):
        _start()
        with st.spinner("Đang mở phòng phát lại…"):
            for _ in range(30):
                time.sleep(0.5)
                if live_hub.is_running(REPLAY_PORT):
                    break
        st.rerun()
mid.caption("Phòng mở ở trạng thái tạm dừng · tự tạm dừng khi 1 phút không ai xem, tự đóng sau 10 phút.")
with right.popover(f"Phiên đã ghi: {len(usable)} dùng được", width="stretch"):
    for s in sessions:
        where = " (mẫu `data_sample`)" if s.source == "data_sample" else ""
        if s.usable:
            st.markdown(f"✅ **{s.day:%d/%m/%Y}**{where}")
        else:
            st.markdown(f"⛔ {s.day:%d/%m/%Y}{where}: {s.reason}")
    st.caption("Phòng chạy lần lượt các phiên dùng được; phiên lỗi hoặc ngày đã xóa dữ liệu thô được bỏ "
               "qua nhưng lịch vẫn trôi: T+2 vẫn về, lãi vay vẫn tính.")

# Cùng khuôn bảng điện với tab Bảng điện, nối cổng của phòng phát lại.
st.iframe(board_html(_theme_type(), REPLAY_PORT, mode="replay"), height=1120)
footer()
