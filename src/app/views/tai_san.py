"""Tài sản & danh mục của tài khoản GIẢ LẬP: chờ về (T+), danh mục, lãi/lỗ, tiền, lịch sử.

Dữ liệu lấy qua components/account_feed.py (dịch vụ xem trực tiếp nếu đang chạy, không thì file
tài khoản đã lưu). Không gọi SSI. Lần đầu (chưa có tài khoản) trang mời nhập số vốn giả lập.
Bổ sung vốn, tạo/đổi tên/xóa tài khoản: tab Tài khoản (views/tai_khoan.py).
"""
from __future__ import annotations

from datetime import datetime

import altair as alt
import pandas as pd
import streamlit as st

from src.app.components import account_feed
from src.app.components.account_bar import account_bar, source_picker
from src.app.components.account_forms import capital_form, vnd
from src.app.components.charts import HIDDEN, donut, legend_table
from src.app.components.layout import footer, page_header
from src.app.components.theme import C, card_html, cards, note, panel_title, price_colors

SIDE_VI = {"BUY": "Mua", "SELL": "Bán"}
STATUS_VI = {"OPEN": "Chờ khớp", "PARTIAL": "Khớp một phần", "FILLED": "Đã khớp",
             "CANCELLED": "Đã hủy", "EXPIRED": "Hết hạn"}


def signed(x) -> str:
    return "—" if x is None else ("+" if x > 0 else "") + vnd(x)


def k(price) -> float:
    """Đồng → nghìn đồng để hiển thị; thiếu thì NaN (bảng để trống, không hiện chữ "None")."""
    return float("nan") if price is None else price / 1000


# ---------- Đầu trang ----------
page_header("Tài sản & danh mục", "Cổ phiếu đã mua về đâu, đang T+ mấy, lãi/lỗ và tiền của tài khoản "
            "giả lập", context="Giả lập", help_key="tai_san", kind="accounts")
source_picker()
view = account_feed.fetch()

if view.error:
    st.error(view.error)
    st.stop()

account_bar(view.state, "tai_san")

if view.state and view.state.get("setup_needed"):
    panel_title("Bắt đầu giả lập", "nhập số vốn bạn muốn có")
    note("Đây là <b>tiền giả lập</b> để tập giao dịch trên dữ liệu thật; không liên quan tài khoản "
         "chứng khoán thật. Sau này nạp thêm hoặc tạo thêm tài khoản ảo khác (tài khoản cũ vẫn giữ) ở "
         "tab <b>Tài khoản</b>.")
    capital_form("setup", "Số vốn (đồng)", "Bắt đầu giả lập")
    footer()
    st.stop()

def mark_note(state: dict) -> str:
    """Giá thị trường đang dùng lấy từ đâu: trực tiếp / đóng cửa ngày ... / tham chiếu."""
    names = []
    # Tài khoản phát lại: giá "trực tiếp" là giá khớp của phiên đang phát lại (sửa chữ 28/11/2026).
    live_name = "giá khớp trong phiên phát lại" if REPLAY else "giá khớp trực tiếp"
    for item in state.get("mark_sources") or []:
        kind, _, day = item.partition(":")
        names.append({"truc_tiep": live_name, "tham_chieu": "giá tham chiếu"}.get(
            kind, f"giá đóng cửa {day}" if kind == "dong_cua" else kind))
    return ", ".join(names)


REPLAY = account_feed.source() == account_feed.REPLAY
st.toggle("👁 Ẩn số tiền", key="ts_hide_money",
          help="Che số tiền ở các ô và phần Tổng quan tài sản (vẫn hiện %), như nút con mắt trên app chứng khoán.")

if not view.live and REPLAY:
    st.info("Phòng phát lại đang đóng: số liệu dừng ở giờ phát lại đã lưu. Mở phòng ở tab **Phát lại** để "
            "giao dịch tiếp.", icon="ℹ️")
elif not view.live:
    st.info("Bảng điện đang tắt: giá thị trường lấy theo **giá đóng cửa gần nhất đã lưu** (SSI, tự lấy khi "
            "mở trang). Bật ở tab **Bảng điện** để xem giá đang chạy trong phiên.", icon="ℹ️")


HIDE_KEY = "ts_hide_money"


def repay_notice(state: dict) -> str | None:
    """Thông báo "tiền bán về đã tự trả nợ margin" gần nhất, nếu xảy ra trong ngày đang xem (theo giờ
    tài khoản: trực tiếp là hôm nay, phát lại là ngày đang phát). Đầy đủ ở tab Margin → Thông báo."""
    try:
        today = datetime.fromisoformat(state["as_of"]).strftime("%d/%m")
    except (KeyError, TypeError, ValueError):
        return None
    for alert in state.get("alerts") or []:          # mới nhất trước
        text = str(alert.get("text") or "")
        if "tự động trả nợ margin" in text and str(alert.get("time") or "").startswith(today):
            return f"{alert['time']} · {text}"
    return None


def asset_overview(s: dict, hidden: bool) -> None:
    """Tổng quan tài sản: vòng tròn tiền/cổ phiếu (giữa: tổng tài sản, % lãi/lỗ) và vòng tròn cổ
    phiếu theo mã; bảng Tổng tài sản / Nợ / Tài sản ròng. hidden: ẩn số tiền (nút con mắt)."""
    colors = price_colors()
    money = (lambda _x: HIDDEN) if hidden else vnd
    debt = float((s.get("margin") or {}).get("debt") or 0)
    stock = float(s.get("market_value") or 0)
    parts = [("Tiền khả dụng", float(s.get("available_cash") or 0)),
             ("Tiền giữ cho lệnh mua", float(s.get("reserved_cash") or 0)),
             ("Tiền bán chờ về", float(s.get("pending_cash") or 0)),
             ("Cổ phiếu", stock)]
    total = sum(v for _, v in parts)
    pct = s.get("profit_pct") or 0
    panel_title("Tổng quan tài sản", "tiền và cổ phiếu đang có; rê chuột lên vòng tròn để xem tỷ trọng")
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("**Theo loại tài sản**")
        chart = donut(parts, money(total), f"{pct:+.2f}%".replace(".", ","), hidden=hidden)
        if chart is None:
            note("Chưa có tài sản.")
        else:
            st.altair_chart(chart, width="content")
            legend_table(st, parts, hidden=hidden, money=vnd)
        tone = colors["up"] if (s.get("profit") or 0) >= 0 else colors["down"]
        st.markdown(
            "<table style='width:100%;font-size:14px;border-collapse:collapse'>"
            f"<tr><td style='padding:4px 0'>Tổng tài sản</td><td style='text-align:right'><b>{money(total)}</b></td></tr>"
            f"<tr><td style='padding:4px 0'>Nợ (vay margin)</td><td style='text-align:right'>{money(debt)}</td></tr>"
            f"<tr style='border-top:1px solid rgba(128,138,160,.3)'><td style='padding:4px 0'>Tài sản ròng (NAV)</td>"
            f"<td style='text-align:right'><b>{money(s.get('nav'))}</b> "
            f"<span style='color:{tone}'>({pct:+.2f}%)</span></td></tr></table>".replace("+-", "-"),
            unsafe_allow_html=True)
        st.caption("Tổng tài sản = tiền khả dụng + tiền giữ cho lệnh mua + tiền bán chờ về + giá trị cổ phiếu "
                   "(gồm cổ phiếu chờ về). Tài sản ròng = tổng tài sản − nợ. % là lãi/lỗ so với vốn đã nạp.")
    with right:
        st.markdown("**Cổ phiếu theo mã**")
        by_code = [(p["symbol"], float(p["value"] or 0)) for p in s["positions"] if p.get("value")]
        chart = donut(by_code, money(stock), f"{len(by_code)} mã" if by_code else "", hidden=hidden)
        if chart is None:
            note("Chưa có cổ phiếu nào (hoặc chưa có giá). Mua ở tab <b>Bảng điện</b>.")
        else:
            st.altair_chart(chart, width="content")
            legend_table(st, by_code, hidden=hidden, money=vnd)
            st.caption("Tỷ trọng tính trong phần cổ phiếu. Quá 6 mã thì các mã nhỏ gộp vào \"Khác\".")


def csv_button(frame: pd.DataFrame, file_name: str, key: str) -> None:
    """Nút tải bảng đang hiện về máy dạng CSV. Mã hóa UTF-8 có BOM để Excel mở đúng dấu tiếng Việt.
    Dữ liệu giữ nguyên như trên bảng (giá tính bằng nghìn đồng, ô trống là lệnh không có giá đặt như MTL/ATO).
    on_click="ignore": bấm tải không làm trang chạy lại."""
    st.download_button("Tải CSV", frame.to_csv(index=False).encode("utf-8-sig"), file_name=file_name,
                       mime="text/csv", icon="⬇️", key=key, on_click="ignore",
                       help="Tải bảng này về máy, mở được bằng Excel")


@st.fragment(run_every=3 if view.live else None)
def overview() -> None:
    v = account_feed.fetch()
    s = v.state
    if not s:
        st.warning(v.error or "Chưa đọc được tài khoản.")
        return
    hidden = bool(st.session_state.get(HIDE_KEY))
    money = (lambda _x: HIDDEN) if hidden else vnd
    smoney = (lambda _x: HIDDEN) if hidden else signed
    colors = price_colors()
    profit_tone = colors["up"] if (s["profit"] or 0) >= 0 else colors["down"]
    pending_shares = sum(x["quantity"] for x in s["settlements"] if x["kind"] == "CP")
    margin = s.get("margin") or {}
    debt_card = []
    if margin.get("enabled"):
        # Nợ margin hiện ngay hàng thẻ (28/11/2026): tiền bán về tự trả nợ nên "Tiền khả dụng" có thể vẫn
        # là 0 dù vừa có tiền về; thiếu ô này người xem tưởng tiền biến mất.
        ratio = margin.get("ratio")
        debt_card = [card_html("Nợ margin", money(margin.get("debt") or 0),
                               "không nợ" if not margin.get("debt") else
                               (f"Rtt {ratio:.1f}%".replace(".", ",") if ratio is not None else "đang vay"),
                               C["critical"] if margin.get("debt") else C["muted"])]
    cards([
        card_html("Tài sản ròng", money(s["nav"]),
                  f"Vốn đã nạp {money(s['initial'])}" + (f" ({len(s.get('deposits') or [])} lần bổ sung)"
                                                         if s.get("deposits") else ""), C["accent"]),
        card_html("Lãi / lỗ tổng", smoney(s["profit"]),
                  f"{(s['profit_pct'] or 0):+.2f}% · đã chốt {smoney(s['realized'])}", profit_tone),
        card_html("Tiền khả dụng", money(s["available_cash"]),
                  f"Giữ cho lệnh mua {money(s['reserved_cash'])}", C["series1"]),
        card_html("Giá trị cổ phiếu", "—" if s.get("missing_prices") else money(s["market_value"]),
                  (f"thiếu giá: {', '.join(s['missing_prices'])}" if s.get("missing_prices")
                   else f"Lãi tạm tính {smoney(s['unrealized'])}"), C["accent2"]),
        card_html("Đang chờ về", f"{pending_shares:,} CP".replace(",", "."),
                  f"Tiền bán chờ về {money(s['pending_cash'])}", C["warning"]),
    ] + debt_card)
    if s.get("notice"):
        st.warning(s["notice"])
    repay = repay_notice(s)
    if repay and not hidden:
        st.info(repay, icon="💸")

    asset_overview(s, hidden)

    # ----- Chờ về (T+) -----
    panel_title("Đang chờ về", "cổ phiếu mua và tiền bán về tài khoản lúc 13:00 ngày T+2")
    if not s["settlements"]:
        note("Không có khoản nào đang chờ. Mua cổ phiếu ở tab Bảng điện: cổ phiếu sẽ hiện "
             "ở đây, đếm ngược T+2 → T+1 → T+0 cho tới khi về tài khoản.")
    else:
        rows = []
        for x in s["settlements"]:
            stage = x["stage"]  # số ngày làm việc đã qua kể từ ngày T (0–2), -1 = ngoài lịch đã xác minh
            # Hiện đếm ngược như app chứng khoán: mới mua T+2, ngày về T+0 (về lúc 13:00).
            left = 2 - stage
            waiting = ("chưa rõ" if stage < 0 else "T+0 · về hôm nay" if left == 0
                       else f"T+{left} · còn {left} ngày")
            rows.append({
                "Loại": "Cổ phiếu mua" if x["kind"] == "CP" else "Tiền bán",
                "Mã": x["symbol"],
                "Số lượng / tiền": (f"{x['quantity']:,} CP".replace(",", ".") if x["kind"] == "CP"
                                    else f"{vnd(x['cash'])} đ"),
                "Giá khớp": k(x["price"]),
                "Ngày khớp (T)": x["trade_time"],
                "Chờ về": waiting,
                "Tiến độ": max(stage, 0) / 2,
                "Về lúc": x["due"],
                "Còn": f"{x['hours_left']:.0f} giờ" if x["hours_left"] >= 1 else "sắp về",
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
            "Giá khớp": st.column_config.NumberColumn(format="%.2f"),
            "Tiến độ": st.column_config.ProgressColumn("Tiến độ T+2", min_value=0, max_value=1,
                                                       format=" "),
        })
        note("<b>Chờ về</b> đếm ngược số ngày làm việc còn lại: mua hôm nay là T+2, mỗi ngày làm việc "
             "giảm 1, tới T+0 thì về lúc 13:00 hôm đó. Ngày được đếm theo <b>ngày làm việc thanh toán</b> "
             "(bỏ thứ Bảy, Chủ nhật, ngày nghỉ như "
             "24/11/2026). Cổ phiếu chưa về thì <b>chưa bán được</b>; tiền bán chưa về thì chưa dùng "
             "để mua được (giả lập không ứng trước tiền bán).")

    # ----- Danh mục -----
    panel_title("Danh mục", f"giá thị trường: {mark_note(s) or 'chưa có'}")
    if not s["positions"]:
        note("Chưa có cổ phiếu nào.")
    else:
        rows = [{
            "Mã": p["symbol"], "Tổng KL": p["quantity"], "Bán được": p["available"],
            "Chờ về": p["pending"], "Giá vốn": k(p["avg_cost"]), "Giá TT": k(p["mark"]),
            "Giá trị": p["value"], "Lãi/lỗ": p["pnl"], "%": p["pnl_pct"],
            "Tỷ trọng": (p["weight"] or 0) / 100, "Ngày giữ": p["days"]} for p in s["positions"]]
        frame = pd.DataFrame(rows)
        # Giá TT tô màu như bảng điện (trần/sàn/tham chiếu/tăng/giảm), dịch vụ tính sẵn ở "tone".
        mark_styles = [f"color: {colors[p['tone']]}; font-weight: 600" if p.get("tone") in colors else ""
                       for p in s["positions"]]

        def tone(value):
            if value is None or pd.isna(value) or value == 0:
                return ""
            return f"color: {colors['up'] if value > 0 else colors['down']}; font-weight: 600"

        # Cột Mã cùng màu Giá TT: nhìn lướt biết mã nào tăng/giảm, như bảng điện.
        styled = frame.style.map(tone, subset=["Lãi/lỗ", "%"]).apply(
            lambda _col: mark_styles, subset=["Mã", "Giá TT"])
        st.dataframe(styled, hide_index=True,
                     width="stretch", column_config={
                         "Tổng KL": st.column_config.NumberColumn(format="localized"),
                         "Bán được": st.column_config.NumberColumn(format="localized"),
                         "Chờ về": st.column_config.NumberColumn(format="localized"),
                         "Giá vốn": st.column_config.NumberColumn(format="%.2f",
                                                                  help="Giá vốn bình quân gồm phí mua (nghìn đồng)"),
                         "Giá TT": st.column_config.NumberColumn(format="%.2f"),
                         "Giá trị": st.column_config.NumberColumn(format="localized"),
                         "Lãi/lỗ": st.column_config.NumberColumn(
                             format="localized", help="Lãi tạm tính ròng: đã trừ phí và thuế nếu bán hết ở giá TT"),
                         "%": st.column_config.NumberColumn(format="%+.2f%%"),
                         "Tỷ trọng": st.column_config.ProgressColumn(min_value=0, max_value=1,
                                                                     format="percent"),
                         "Ngày giữ": st.column_config.NumberColumn(format="%.1f"),
                     })

    # ----- Biểu đồ -----
    # Phân bổ tài sản đã chuyển lên "Tổng quan tài sản" (vòng tròn); ở đây còn lãi/lỗ theo mã.
    with st.container():
        panel_title("Lãi / lỗ tạm tính theo mã", "đồng, đã trừ phí và thuế bán dự kiến")
        pnl = pd.DataFrame([{"Mã": p["symbol"], "Lãi/lỗ": float(p["pnl"])}
                            for p in s["positions"] if p["pnl"] is not None])
        if pnl.empty:
            note("Chưa có cổ phiếu hoặc chưa có giá trực tiếp.")
        else:
            pnl["Nhãn"] = pnl["Lãi/lỗ"].map(signed)
            pnl["Chiều"] = pnl["Lãi/lỗ"].map(lambda x: "Lãi" if x >= 0 else "Lỗ")
            base = alt.Chart(pnl).encode(
                y=alt.Y("Mã:N", sort="-x", title=None),
                x=alt.X("Lãi/lỗ:Q", title=None, axis=alt.Axis(format="~s")),
                tooltip=[alt.Tooltip("Mã:N"), alt.Tooltip("Lãi/lỗ:Q", format="+,.0f")])
            bars = base.mark_bar(cornerRadiusEnd=4, height=14).encode(color=alt.Color(
                "Chiều:N", scale=alt.Scale(domain=["Lãi", "Lỗ"], range=[colors["up"], colors["down"]]),
                legend=alt.Legend(title=None, orient="top")))
            labels = base.mark_text(fontSize=11, dx=alt.expr("datum['Lãi/lỗ'] >= 0 ? 4 : -4"),
                                    align=alt.expr("datum['Lãi/lỗ'] >= 0 ? 'left' : 'right'")
                                    ).encode(text="Nhãn:N")
            zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(strokeDash=[3, 3], opacity=0.6).encode(x="x:Q")
            st.altair_chart((bars + labels + zero).properties(height=max(120, 34 * len(pnl))),
                            width="stretch")

    if len(s["nav_history"]) >= 2:
        nav = pd.DataFrame(s["nav_history"], columns=["Giờ", "Tài sản ròng"])
        # Giờ dạng isoformat: có lúc kèm phần lẻ giây, có lúc không (mốc tròn như 15:00:00) → đọc theo ISO8601,
        # không để pandas đoán định dạng từ dòng đầu (lỗi khi phát lại qua nhiều phiên, 19/11/2026).
        nav["Giờ"] = pd.to_datetime(nav["Giờ"], format="ISO8601")
        many_days = nav["Giờ"].dt.date.nunique() > 1   # phát lại nối nhiều phiên
        panel_title("Tài sản ròng qua các phiên" if many_days else "Tài sản ròng trong phiên",
                    "mỗi phút một điểm, từ lúc bật kết nối")
        fmt = "%d/%m %H:%M" if many_days else "%H:%M"
        line = alt.Chart(nav).mark_line(color=C["accent2"], strokeWidth=2).encode(
            x=alt.X("Giờ:T", title=None, axis=alt.Axis(format=fmt)),
            y=alt.Y("Tài sản ròng:Q", title=None, scale=alt.Scale(zero=False), axis=alt.Axis(format="~s")),
            tooltip=[alt.Tooltip("Giờ:T", format=fmt), alt.Tooltip("Tài sản ròng:Q", format=",.0f")])
        ref = alt.Chart(pd.DataFrame({"y": [s["initial"]]})).mark_rule(strokeDash=[4, 4], opacity=0.5).encode(y="y:Q")
        st.altair_chart((line + ref).properties(height=200), width="stretch")

    # ----- Lệnh và lịch sử khớp -----
    tab_orders, tab_exec = st.tabs(["Sổ lệnh", "Lịch sử khớp"])
    stamp = datetime.fromisoformat(s["as_of"]).strftime("%Y-%m-%d_%H%M")
    with tab_orders:
        if not s["orders"]:
            note("Chưa có lệnh.")
        else:
            orders = pd.DataFrame([{
                "Ngày": o["date"], "Giờ": o["time"], "Mã": o["symbol"], "Lệnh": SIDE_VI[o["side"]],
                "Loại": o["type"], "Giá": k(o["price"]), "KL": o["quantity"], "Đã khớp": o["filled"],
                "Giá TB": k(o["avg"]), "Trạng thái": STATUS_VI.get(o["status"], o["status"])}
                for o in s["orders"]])
            st.dataframe(orders, hide_index=True, width="stretch", column_config={
                    "Giá": st.column_config.NumberColumn(format="%.2f"),
                    "Giá TB": st.column_config.NumberColumn(format="%.2f")})
            csv_button(orders, f"so_lenh_{s.get('account_id', 'tai_khoan')}_{stamp}.csv", "tai_csv_so_lenh")
            st.caption("Sửa / hủy lệnh ở dải dưới bảng điện trực tiếp.")
    with tab_exec:
        if not s["executions"]:
            note("Chưa có lần khớp nào.")
        else:
            execs = pd.DataFrame([{
                "Giờ": e["time"], "Mã": e["symbol"], "Lệnh": SIDE_VI[e["side"]], "Giá": k(e["price"]),
                "KL": e["quantity"], "Phí": e["fee"], "Thuế": e["tax"], "Thanh toán": e["due"]}
                for e in s["executions"]])
            st.dataframe(execs, hide_index=True, width="stretch", column_config={
                    "Giá": st.column_config.NumberColumn(format="%.2f"),
                    "Phí": st.column_config.NumberColumn(format="localized"),
                    "Thuế": st.column_config.NumberColumn(format="localized")})
            csv_button(execs, f"lich_su_khop_{s.get('account_id', 'tai_khoan')}_{stamp}.csv", "tai_csv_khop")
            st.caption(f"Phí đã trả {vnd(s['fees'])} đ · thuế đã trả {vnd(s['tax'])} đ · "
                       f"phí {s['fee_rates']['buy'] * 100:.2f}% mỗi lần mua/bán, thuế bán "
                       f"{s['fee_rates']['tax'] * 100:.1f}%.")
    as_of = datetime.fromisoformat(s["as_of"]).strftime("%H:%M:%S")
    st.caption(f"Cập nhật {as_of}" + (" · tự làm mới 3 giây" if v.live else ""))


overview()
st.caption("Bổ sung vốn, tạo thêm / đổi tên / xóa tài khoản: tab **👤 Tài khoản** trên thanh điều hướng.")
footer()
