"""Tab Lưu trữ: bật/tắt thu dữ liệu phiên trực tiếp (01/12/2026) và chọn số phiên giữ lại (27/11/2026).

Phần thu: ô "Tự động thu theo lịch" và nút "Thu hôm nay / Dừng thu" bật tiến trình bộ ghi nền
(src/app/recorder_control.py → scripts/auto_recorder.py). Trang không tự gọi SSI; bộ ghi mới kết nối.
Phần giữ phiên: chỉ ghi số đã chọn vào data/cai_dat_luu_tru.json và xem trước phiên nào sẽ bị xóa. Việc xóa
do bộ ghi làm ở lần chạy kế tiếp (src/app/storage.py, src/ssi_api/auto.py).
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from src.app import recorder_control, storage
from src.app.components.layout import footer, now_vn, page_header
from src.app.components.theme import C, card_html, cards, note, panel_title
from src.ssi_api import auto

page_header("Lưu trữ", "Bật/tắt thu dữ liệu phiên trực tiếp · chọn số phiên dữ liệu thô giữ lại",
            context="Bộ ghi SSI · data/raw", help_key="luu_tru")

now = now_vn()

# ---------- Thu dữ liệu phiên trực tiếp ----------

END_REASONS = {"done": "hết giờ giao dịch hôm nay", "no_session": "hôm nay sàn không có phiên",
               "stopped": "đã bấm dừng", "error": "gặp lỗi (xem data/logs)"}
WINDOW_TEXT = " và ".join(f"{a:%H:%M}–{b:%H:%M}" for a, b in auto.WINDOWS)


def _when(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return f"{datetime.fromisoformat(value):%H:%M:%S %d/%m/%Y}"
    except ValueError:
        return value


rec = recorder_control.status()
if rec.auto_on and not rec.running and recorder_control.ensure_auto():
    # Vừa bật lại (sau khởi động máy, hoặc vừa dừng lượt "thu hôm nay" để chuyển sang tự động).
    with st.spinner("Đang bật bộ ghi…"):
        recorder_control.wait_running()
    rec = recorder_control.status()
panel_title("Thu dữ liệu phiên trực tiếp", "bộ ghi SSI chạy nền: đóng tab hay tắt app vẫn thu")

if rec.stopping:
    state_text, state_color = "Đang dừng… (đóng kết nối, ghi nốt phần đệm)", C["series1"]
elif rec.running:
    who = "tự động theo lịch" if rec.mode == recorder_control.MODE_AUTO else "thu hôm nay"
    if rec.record_start and not rec.record_end:
        state_text = f"Đang thu ({who}) từ {_when(rec.record_start)}"
    else:
        nxt = auto.next_window_start(now) or auto.next_day_start(now)
        state_text = f"Đang chạy ({who}), chờ khung kế tiếp lúc {nxt:%H:%M %d/%m}"
    state_color = C["accent2"]
else:
    state_text, state_color = "Không chạy", C["series1"]

auto_on = st.checkbox("Tự động thu theo lịch", value=rec.auto_on, key="bo_ghi_auto")
st.caption(
    f"Tick: máy tự thu {WINDOW_TEXT} các ngày thứ Hai–Sáu, kể cả khi đóng tab hay tắt app; muốn ngừng thì "
    "mở app bỏ tick. Tắt hoặc khởi động lại máy thì bộ ghi tắt theo, mở app một lần là tự chạy lại. "
    "Bỏ tick: không có gì chạy ngầm, muốn thu thì bấm Thu hôm nay.")
if rec.auto_changed_at:
    st.caption(f"{'Bật' if rec.auto_on else 'Tắt'} tự động thu lúc {_when(rec.auto_changed_at)}.")
if auto_on != rec.auto_on:
    st.toast(recorder_control.set_auto(auto_on, now))
    if auto_on:
        with st.spinner("Đang bật bộ ghi…"):
            recorder_control.wait_running()
    st.rerun()

left, _ = st.columns([1.2, 4])
if not rec.auto_on:
    if rec.running and rec.mode == recorder_control.MODE_TODAY and not rec.stopping:
        if left.button("Dừng thu", icon="⏹", key="bo_ghi_dung", width="stretch"):
            recorder_control.request_stop()
            st.toast("Đã yêu cầu dừng: phần đã thu được giữ nguyên.")
            st.rerun()
    elif not rec.running:
        finished = auto.day_finished(now)
        if left.button("Thu hôm nay", icon="▶", type="primary", key="bo_ghi_thu", width="stretch",
                       disabled=finished):
            if recorder_control.start(recorder_control.MODE_TODAY):
                with st.spinner("Đang bật bộ ghi…"):
                    recorder_control.wait_running()
            st.rerun()
        if finished:
            st.caption("Hôm nay đã hết giờ giao dịch (sau 15:05 hoặc cuối tuần).")

cards([
    card_html("Trạng thái bộ ghi", "Đang chạy" if rec.running else "Không chạy", state_text, state_color),
    card_html("Lần thu gần nhất", _when(rec.record_start),
              "kết thúc " + (_when(rec.record_end) if rec.record_end or not rec.running else "— (đang thu)"),
              C["accent"]),
    card_html("Bộ ghi dừng lần cuối", _when(rec.ended_at) if not rec.running else "—",
              END_REASONS.get(rec.end_reason or "", "") if not rec.running else "đang chạy", C["accent2"]),
])
note("Thu đến đâu giữ đến đó: bấm Dừng hay bỏ tick giữa phiên thì phần đã thu vẫn được lưu, xem và phát lại "
     "như bình thường. Mỗi lúc chỉ có một bộ ghi chạy. Bộ ghi chỉ nhận dữ liệu thị trường, không đặt lệnh.")

# ---------- Số phiên dữ liệu thô giữ lại ----------
saved = storage.current_keep()
current = storage.overview(now, saved)
sessions = [d for d in current if d.is_session]
total_mb = sum(d.size_bytes for d in current) / 1024 / 1024

cards([
    card_html("Đang giữ tối đa", f"{saved} phiên" if saved else "giữ hết",
              f"chọn được {auto.MIN_KEEP_SESSIONS}–{auto.MAX_KEEP_SESSIONS} phiên", C["accent"]),
    card_html("Phiên đang có", str(len(sessions)), "đã ghi và nén xong", C["accent2"]),
    card_html("Dung lượng", f"{total_mb:,.1f} MB".replace(",", "."), "dữ liệu thô đã nén", C["series1"]),
])

panel_title("Chọn số phiên giữ lại", "tính theo phiên có giao dịch, không tính theo ngày lịch")
default = saved if auto.valid_keep_sessions(saved) else auto.MAX_KEEP_SESSIONS
keep = st.number_input("Giữ tối đa (phiên)", min_value=auto.MIN_KEEP_SESSIONS,
                       max_value=auto.MAX_KEEP_SESSIONS, value=default, step=1, key="luu_tru_keep")
keep = int(keep)
preview = storage.overview(now, keep)
doomed = [d for d in preview if d.doomed]

if doomed:
    names = ", ".join(f"{d.day:%d/%m/%Y}" for d in sorted(doomed, key=lambda d: d.day))
    st.warning(f"Giữ {keep} phiên thì lần chạy kế tiếp của bộ ghi sẽ **xóa dữ liệu thô** của: {names}. "
               "Xóa rồi không lấy lại được; các phiên này cũng không phát lại được nữa.", icon="⚠️")
    agreed = st.checkbox("Tôi hiểu các phiên trên sẽ bị xóa", key="luu_tru_agree")
else:
    st.success(f"Giữ {keep} phiên: hiện chưa phiên nào bị xóa.", icon="✅")
    agreed = True

if st.button("Lưu", type="primary", key="luu_tru_save", disabled=(keep == saved) or not agreed):
    storage.save_keep(keep, now)
    st.toast(f"Đã lưu: giữ tối đa {keep} phiên")
    st.rerun()

note("Bộ ghi đọc số này mỗi ngày trước khi thu và xóa sau khi nén xong phiên mới (sau 15:05). Chỉ xóa <b>dữ liệu thô</b> và file chuẩn hóa cùng ngày; ảnh chụp cuối phiên, giá đóng "
     "cửa theo ngày, tài khoản ảo và bằng chứng khớp luôn được giữ. Ngày nghỉ, ngày ghi thử không tính là "
     "phiên; phiên đang ghi dở không bao giờ bị xóa.")

panel_title("Các ngày đang lưu", "mới nhất trước")
if preview:
    st.dataframe(pd.DataFrame([{
        "Ngày": f"{d.day:%d/%m/%Y}",
        "Loại": "Phiên" if d.is_session else "Không tính (nghỉ / ghi thử)",
        "Dung lượng (MB)": round(d.size_bytes / 1024 / 1024, 1),
        f"Giữ {keep} phiên": "Sẽ xóa" if d.doomed else "Giữ",
    } for d in preview]), hide_index=True, width="stretch")
else:
    st.info("Chưa có ngày nào đã ghi xong trong data/raw.")
footer()
