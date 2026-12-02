"""Hiệu quả đầu tư (thay tab Phân tích cũ, 19/11/2026).

Lợi nhuận theo kỳ, theo tháng, điểm rủi ro theo tháng; Hiệu quả / Lợi nhuận / So sánh với VN-Index; danh mục
theo mã hoặc ngành; thống kê giao dịch (gồm thói quen có nguồn học thuật); lãi/lỗ tổng hợp theo mã (gồm chi
phí). Số liệu tính ở src/app/analysis.py (src/analytics/). Trang chỉ đọc tài khoản (trực tiếp hoặc phát lại;
phát lại tính tới giờ đang phát, không dùng giá sau thời điểm đó). Lần đầu
mở có thể hỏi SSI REST giá đóng cửa theo ngày và ngành của các mã đã giao dịch (chỉ phần còn thiếu, lưu lại).
"""
from __future__ import annotations

import html
from datetime import date, datetime

import altair as alt
import pandas as pd
import streamlit as st

from src.analytics import investment
from src.analytics.performance import daily_returns
from src.app import guide
from src.app.analysis import analyze, start_day
from src.app.components import account_feed
from src.app.components.account_bar import account_bar, source_picker
from src.app.components.charts import donut, legend_table
from src.app.components.layout import footer, page_header
from src.app.components.theme import C, card_html, cards, note, panel_title, price_colors
from src.app.trading_desk import MARKET_DIR
from src.data.market_store import DailyPrices
from src.data.schema import VN_TZ
from src.finance.orders import OrderSide

VERDICT_VI = {
    "chot_lai_som": "Có dấu hiệu chốt lãi sớm, gồng lỗ",
    "giu_lai_ca_lo": "Ngược lại: cắt lỗ nhanh hơn chốt lãi",
    "khong_khac_biet": "Không khác biệt có ý nghĩa",
    "chua_du": "Chưa đủ dữ liệu",
}
RANGES = {"1T": 1, "3T": 3, "6T": 6, "1N": 12}
# Trục ngày: mỗi nhãn một ngày (không lặp nhãn 12 giờ một lần), nhãn chồng nhau thì tự bỏ bớt.
DAY_AXIS = alt.Axis(format="%d/%m", tickCount={"interval": "day", "step": 1}, labelOverlap="greedy", labelAngle=0)
NOT_ENOUGH = "chưa đủ dữ liệu"


def vnd(x) -> str:
    return "—" if x is None else f"{float(x):,.0f}".replace(",", ".")


def signed(x) -> str:
    return "—" if x is None else ("+" if x > 0 else "") + vnd(x)


def pct(x, sign: bool = False, digits: int = 2) -> str:
    if x is None:
        return "—"
    return f"{x * 100:{'+' if sign else ''}.{digits}f}%".replace(".", ",")


def tone_of(x) -> str:
    colors = price_colors()
    if x is None or x == 0:
        return C["muted"]
    return colors["up"] if x > 0 else colors["down"]


def colored(text: str, x) -> str:
    return f"<b style='color:{tone_of(x)}'>{html.escape(text)}</b>"


def info(label: str, text: str) -> None:
    """Nút ⓘ: bấm ra giải thích cách tính."""
    with st.popover(f"ⓘ {label}"):
        st.markdown(text)


def pick_range(key: str, first: date, last: date) -> tuple[date, date]:
    """Nút 1T/3T/6T/1N/Tất cả + ô từ ngày – đến ngày (như app chứng khoán)."""
    left, right = st.columns([3, 2])
    with left:
        choice = st.segmented_control("Khoảng thời gian", ["1T", "3T", "6T", "1N", "Tất cả"], default="Tất cả",
                                      key=f"{key}_seg", label_visibility="collapsed")
    begin = first if choice in (None, "Tất cả") else max(first, investment.months_before(last, RANGES[choice]))
    with right:
        picked = st.date_input("Từ ngày – đến ngày", value=(begin, last), min_value=first, max_value=last,
                               key=f"{key}_dates_{choice}", format="DD/MM/YYYY", label_visibility="collapsed")
    if isinstance(picked, (tuple, list)) and len(picked) == 2:
        return picked[0], picked[1]
    return begin, last


# ---------- Đầu trang ----------
page_header("Hiệu quả đầu tư", "Lãi/lỗ theo kỳ và theo tháng, so với VN-Index, danh mục, thống kê giao dịch",
            context="Giả lập", help_key="hieu_qua", kind="accounts")
# Xem được cả tài khoản phát lại.
source_picker()
replay = account_feed.source() == account_feed.REPLAY
view = account_feed.fetch()
if view.error:
    st.error(view.error)
    st.stop()
account_bar(view.state, "hieu_qua")
state = view.state or {}
if state.get("setup_needed") or not state.get("account_id"):
    note("Tài khoản ảo này chưa có vốn. Nhập vốn ở tab <b>Tài sản</b>, đặt vài lệnh ở tab <b>Bảng điện</b>, "
         "rồi quay lại đây.")
    footer()
    st.stop()

try:
    account = account_feed.load_account(state["account_id"])
except Exception as exc:  # pylint: disable=broad-exception-caught
    st.error(f"Không đọc được tài khoản ({exc}).")
    st.stop()

if not account.executions:
    note("Chưa có lệnh nào khớp nên chưa có gì để tính. Đặt và khớp vài lệnh ở tab <b>Bảng điện</b>; "
         "trang dùng lịch sử khớp lệnh của tài khoản qua nhiều phiên.")
    with st.expander("Phương pháp và giới hạn"):
        st.markdown(guide.ANALYSIS_METHOD)
    footer()
    st.stop()

with st.spinner("Đang lấy giá đóng cửa theo ngày và ngành còn thiếu (SSI)…"):
    account_feed.refresh_history({e.symbol for e in account.executions}, start_day(account))
    industries = account_feed.refresh_industries(sorted({e.symbol for e in account.executions}))
# Phát lại: tính tới giờ phát lại (đồng hồ tài khoản), không tới hôm nay.
now = datetime.fromisoformat(state["as_of"]) if replay and state.get("as_of") else datetime.now(VN_TZ)
result = analyze(account, state, DailyPrices(MARKET_DIR), MARKET_DIR, now, replay=replay)
perf = result.performance
points = result.points
index = result.index_closes
colors = price_colors()
st.caption(f"Tài khoản **{state.get('account_name') or state['account_id']}** · từ "
           f"{result.start:%d/%m/%Y} tới {result.as_of:%d/%m/%Y} · {perf.days} ngày định giá · "
           f"{len(account.executions)} lần khớp, {len(result.symbols)} mã"
           + (" · giá hôm nay theo bảng điện đang chạy" if view.live and not replay else ""))
if replay:
    st.info(f"Tài khoản **phát lại**: số liệu tính tới giờ đang phát lại "
            f"{datetime.fromisoformat(state['as_of']):%H:%M %d/%m/%Y} và chỉ dùng giá đã có tới lúc đó (chưa tới 15:00 "
            "thì chưa dùng giá đóng cửa của ngày đang phát).", icon="⏪")
for gap in result.gaps:
    st.info(gap, icon="ℹ️")

# ---------- 1. Lợi nhuận theo kỳ ----------
panel_title("Lợi nhuận theo kỳ", "lợi nhuận theo thời gian (TWR) và lãi/lỗ bằng tiền; dưới là VN-Index cùng kỳ")
items = []
for w in result.windows:
    if w.twr is None:
        items.append(card_html(w.label, "<small>—</small>", NOT_ENOUGH, C["muted"]))
        continue
    bench = f"VN-Index {pct(w.benchmark, True)}" if w.benchmark is not None else "VN-Index —"
    items.append(card_html(w.label, colored(pct(w.twr, True), w.twr),
                           f"{signed(w.profit)} đ · {bench}", tone_of(w.twr)))
cards(items)
info("Cách tính lợi nhuận theo kỳ",
     "- **%** là lợi nhuận theo thời gian (TWR, chuẩn GIPS của CFA Institute): nhân dồn lợi nhuận từng ngày, coi "
     "tiền bổ sung vào đầu ngày, nên tiền nạp thêm **không** bị tính là lãi.\n"
     "- **Số tiền** là lãi/lỗ thật bằng đồng trong kỳ = tài sản ròng cuối kỳ − đầu kỳ − tiền nạp trong kỳ.\n"
     "- Hai số có thể **ngược dấu**: lãi lúc vốn còn nhỏ rồi lỗ sau khi nạp thêm nhiều tiền thì % có thể dương "
     "mà tiền lỗ. % dùng để so với VN-Index; số tiền cho biết túi tiền thay đổi thế nào.\n"
     f"- Kỳ dài hơn thời gian bạn đã có tài khoản (từ {result.start:%d/%m/%Y}) ghi \"{NOT_ENOUGH}\".")

# ---------- 2. Theo tháng: lợi nhuận và điểm rủi ro ----------
left, right = st.columns(2, gap="large")
with left:
    panel_title("Lợi nhuận theo tháng", "TWR từng tháng")
    if result.months:
        frame = pd.DataFrame([{"Tháng": m.month.strftime("%m/%Y") + (" *" if m.partial else ""),
                               "Lợi nhuận": m.twr * 100, "Lãi/lỗ (đ)": float(m.profit),
                               "VN-Index": None if m.benchmark is None else m.benchmark * 100,
                               "Chiều": "Lãi" if m.twr >= 0 else "Lỗ"} for m in result.months])
        bars = alt.Chart(frame).mark_bar(cornerRadiusEnd=4, size=26).encode(
            x=alt.X("Tháng:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("Lợi nhuận:Q", title="%", axis=alt.Axis(format=".1f")),
            color=alt.Color("Chiều:N", scale=alt.Scale(domain=["Lãi", "Lỗ"], range=[colors["up"], colors["down"]]),
                            legend=None),
            tooltip=[alt.Tooltip("Tháng:N"), alt.Tooltip("Lợi nhuận:Q", format="+.2f", title="Lợi nhuận (%)"),
                     alt.Tooltip("Lãi/lỗ (đ):Q", format="+,.0f"),
                     alt.Tooltip("VN-Index:Q", format="+.2f", title="VN-Index (%)")])
        zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(opacity=0.5).encode(y="y:Q")
        st.altair_chart((bars + zero).properties(height=220), width="stretch")
        st.caption("\\* tháng chưa trọn (tháng bắt đầu tập hoặc tháng hiện tại).")
    else:
        note("Chưa có số liệu theo tháng.")
with right:
    panel_title("Điểm rủi ro danh mục theo tháng", "1 = an toàn nhất, 10 = rủi ro nhất")
    if result.risk_months:
        def level(score: float) -> str:
            return "Thấp" if score <= 3.5 else ("Vừa" if score <= 6.5 else "Cao")
        frame = pd.DataFrame([{"Tháng": m.strftime("%m/%Y"), "Điểm": r.score, "Mức": level(r.score),
                               "Dồn vốn (C)": r.concentration, "Vay (L)": r.leverage, "Phơi nhiễm (K)": r.exposure}
                              for m, r in result.risk_months])
        base = alt.Chart(frame).encode(x=alt.X("Tháng:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)),
                                       y=alt.Y("Điểm:Q", scale=alt.Scale(domain=[0, 10]), title="điểm"))
        bars = base.mark_bar(cornerRadiusEnd=4, size=26).encode(
            color=alt.Color("Mức:N", scale=alt.Scale(domain=["Thấp", "Vừa", "Cao"],
                                                     range=[C["good"], C["warning"], C["critical"]]),
                            legend=alt.Legend(title=None, orient="top")),
            tooltip=[alt.Tooltip("Tháng:N"), alt.Tooltip("Điểm:Q", format=".1f"), alt.Tooltip("Mức:N"),
                     alt.Tooltip("Dồn vốn (C):Q", format=".2f"), alt.Tooltip("Vay (L):Q", format=".2f"),
                     alt.Tooltip("Phơi nhiễm (K):Q", format=".2f")])
        labels = base.mark_text(dy=-8, fontSize=12).encode(text=alt.Text("Điểm:Q", format=".1f"))
        st.altair_chart((bars + labels).properties(height=220), width="stretch")
    else:
        note("Chưa có số liệu.")
    info("Cách tính điểm rủi ro",
         "Điểm = 1 + 9 × (0,4·C + 0,4·L + 0,2·K), mỗi phần từ 0 tới 1:\n\n"
         "- **C – dồn vốn vào ít mã**, theo luật đa dạng hóa **5/10/40** (Chỉ thị UCITS 2009/65/EC, Điều 52): "
         "trung bình của (mã lớn nhất vượt 10% bao nhiêu, quy về 0–1) và (các mã trên 5% cộng lại vượt 40% "
         "bao nhiêu, quy về 0–1). Tỷ trọng tính trên tổng tài sản.\n"
         "- **L – vay margin** = dư nợ / tài sản ròng, tối đa 1 (vay bằng vốn tự có — mức trần khi vay theo tỷ lệ "
         "cho vay cao nhất 50% trong danh mục ký quỹ VPBankS). Đang bị call (Rtt dưới 80%, VPBankS) thì L = 1.\n"
         "- **K – phơi nhiễm** = 1 − tỷ trọng tiền mặt.\n\n"
         "Tháng hiện tại dùng danh mục đang có (giá tab Tài sản, Rtt thật); tháng trước dựng lại từ sổ khớp lệnh "
         "và giá đóng cửa ngày cuối tháng. **Các mốc** 10%/5%/40%, 50%, 80% có nguồn như trên; **trọng số "
         "0,4/0,4/0,2 và thang 1–10 là cách app tự đặt** để gộp thành một con số dễ đọc, không phải chuẩn của "
         "cơ quan nào. Mức: ≤ 3,5 thấp · ≤ 6,5 vừa · trên 6,5 cao.")

# ---------- 3. Hiệu quả / Lợi nhuận / So sánh ----------
panel_title("Hiệu quả đầu tư cổ phiếu", "so với VN-Index")
tab_perf, tab_profit, tab_cmp = st.tabs(["Hiệu quả", "Lợi nhuận", "So sánh"])
first_day, last_day = points[0].day, points[-1].day
returns = daily_returns(points)

with tab_perf:
    a, b = pick_range("hq", first_day, last_day)
    before = [d for d in index if d < a]
    base = index[max(before)] if before else None
    wealth, rows, navs = 1.0, [], []
    for p, r in zip(points, returns):
        if a <= p.day <= b:
            wealth *= 1 + r
            rows.append({"Ngày": p.day, "Đường": "Bạn", "Lợi nhuận": (wealth - 1) * 100})
            upto = [d for d in index if d <= p.day]
            if base and upto:
                rows.append({"Ngày": p.day, "Đường": "VN-Index", "Lợi nhuận": (index[max(upto)] / base - 1) * 100})
            navs.append({"Ngày": p.day, "Tài sản ròng": float(p.nav)})
    if len(navs) >= 2:
        frame, nav_frame = pd.DataFrame(rows), pd.DataFrame(navs)
        frame["Ngày"], nav_frame["Ngày"] = pd.to_datetime(frame["Ngày"]), pd.to_datetime(nav_frame["Ngày"])
        brush = alt.selection_interval(encodings=["x"])
        line = alt.Chart(frame).mark_line(point=alt.OverlayMarkDef(size=40), strokeWidth=2).encode(
            x=alt.X("Ngày:T", title=None, scale=alt.Scale(domain=brush), axis=DAY_AXIS),
            y=alt.Y("Lợi nhuận:Q", title="Lợi nhuận lũy kế (%)", axis=alt.Axis(format=".1f")),
            color=alt.Color("Đường:N", scale=alt.Scale(domain=["Bạn", "VN-Index"], range=[C["series1"], C["muted"]]),
                            legend=alt.Legend(title=None, orient="top")),
            strokeDash=alt.StrokeDash("Đường:N", scale=alt.Scale(domain=["Bạn", "VN-Index"], range=[[1, 0], [5, 4]]),
                                      legend=None),
            tooltip=[alt.Tooltip("Ngày:T", format="%d/%m/%Y"), alt.Tooltip("Đường:N"),
                     alt.Tooltip("Lợi nhuận:Q", format="+.2f", title="Lợi nhuận (%)")])
        zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[3, 3], opacity=0.5).encode(y="y:Q")
        bars = alt.Chart(nav_frame).mark_bar(color=C["muted"], opacity=0.55, cornerRadiusEnd=3).encode(
            x=alt.X("Ngày:T", title=None, axis=DAY_AXIS),
            y=alt.Y("Tài sản ròng:Q", title="Tài sản ròng (đ)", axis=alt.Axis(format="~s")),
            tooltip=[alt.Tooltip("Ngày:T", format="%d/%m/%Y"), alt.Tooltip("Tài sản ròng:Q", format=",.0f")]
        ).add_params(brush).properties(height=90)
        st.altair_chart(alt.vconcat((line + zero).properties(height=260), bars), width="stretch")
        st.caption("Trên: lợi nhuận lũy kế của bạn (TWR) và VN-Index, cùng mốc 0% ở đầu khoảng đã chọn. Dưới: tài "
                   "sản ròng cuối mỗi ngày — **kéo chuột trên cột xám** để phóng to một đoạn của biểu đồ trên, bấm "
                   "đúp để bỏ chọn.")
    else:
        note("Khoảng đã chọn có dưới hai ngày định giá: chọn khoảng dài hơn.")

with tab_profit:
    a, b = pick_range("ln", first_day, last_day)
    running, previous, rows = 0.0, None, []
    for p in points:
        change = float(p.nav - (previous.nav if previous else 0) - p.flow)   # lãi/lỗ trong ngày, trừ tiền nạp
        previous = p
        if a <= p.day <= b:
            running += change
            rows.append({"Ngày": p.day, "Lãi/lỗ lũy kế": running})
    trades = {}
    for e in account.executions:
        d = e.time.astimezone(VN_TZ).date()
        if a <= d <= b:
            key = (d, "Mua" if e.side == OrderSide.BUY else "Bán")
            trades[key] = trades.get(key, 0) + e.notional
    if rows:
        frame = pd.DataFrame(rows)
        frame["Ngày"] = pd.to_datetime(frame["Ngày"])
        last = frame["Lãi/lỗ lũy kế"].iloc[-1]
        tone = colors["up"] if last >= 0 else colors["down"]
        area = alt.Chart(frame).mark_area(line={"color": tone, "strokeWidth": 2}, color=tone, opacity=0.18).encode(
            x=alt.X("Ngày:T", title=None, axis=DAY_AXIS),
            y=alt.Y("Lãi/lỗ lũy kế:Q", title="Lãi/lỗ lũy kế (đ)", axis=alt.Axis(format="~s")),
            tooltip=[alt.Tooltip("Ngày:T", format="%d/%m/%Y"), alt.Tooltip("Lãi/lỗ lũy kế:Q", format="+,.0f")])
        zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[3, 3], opacity=0.5).encode(y="y:Q")
        charts = [(area + zero).properties(height=230)]
        if trades:
            flow = pd.DataFrame([{"Ngày": d, "Lệnh": side, "Giá trị": float(v)} for (d, side), v in trades.items()])
            flow["Ngày"] = pd.to_datetime(flow["Ngày"])
            charts.append(alt.Chart(flow).mark_bar(cornerRadiusEnd=3, size=10).encode(
                x=alt.X("Ngày:T", title=None, axis=DAY_AXIS),
                xOffset=alt.XOffset("Lệnh:N", sort=["Mua", "Bán"]),
                y=alt.Y("Giá trị:Q", title="Giá trị khớp (đ)", axis=alt.Axis(format="~s")),
                color=alt.Color("Lệnh:N", scale=alt.Scale(domain=["Mua", "Bán"], range=[colors["up"], colors["down"]]),
                                legend=alt.Legend(title=None, orient="top")),
                tooltip=[alt.Tooltip("Ngày:T", format="%d/%m/%Y"), alt.Tooltip("Lệnh:N"),
                         alt.Tooltip("Giá trị:Q", format=",.0f")]).properties(height=130))
        st.altair_chart(alt.vconcat(*charts), width="stretch")
        st.caption(f"Lãi/lỗ lũy kế trong khoảng đã chọn: {signed(last)} đ (tài sản ròng thay đổi, đã trừ tiền nạp "
                   "thêm). Dưới: giá trị mua (xanh) và bán (đỏ) đã khớp mỗi ngày, cùng trục thời gian.")
    else:
        note("Khoảng đã chọn chưa có ngày định giá nào.")

with tab_cmp:
    mine = [(m.month, m.twr) for m in result.months]
    market = [(m.month, m.benchmark) for m in result.months if m.benchmark is not None]
    me = investment.compare(mine, [y[1] for y in result.years])
    vni = investment.compare(market, [y[2] for y in result.years if y[2] is not None])

    def month_of(x):
        return "—" if x is None else f"{pct(x[1], True)} ({x[0]:%m/%Y})"

    rows = [
        ("% số tháng có lãi", pct(me.win_months, digits=0), pct(vni.win_months, digits=0),
         "Số tháng lợi nhuận dương / số tháng có dữ liệu."),
        ("Tháng lãi cao nhất", month_of(me.best), month_of(vni.best), "Tháng có lợi nhuận (TWR) cao nhất."),
        ("Tháng lãi thấp nhất", month_of(me.worst), month_of(vni.worst), "Tháng có lợi nhuận thấp nhất (lỗ nhiều nhất)."),
        ("Lãi/lỗ trung bình theo tháng", pct(me.average_month, True), pct(vni.average_month, True),
         "Trung bình cộng lợi nhuận các tháng."),
        ("Lãi/lỗ trung bình theo năm", pct(me.average_year, True), pct(vni.average_year, True),
         "Trung bình cộng lợi nhuận các năm dương lịch (năm chưa trọn vẫn tính)."),
        ("Beta", "—" if result.beta is None else f"{result.beta:.2f}".replace(".", ","), "1,00",
         "Độ nhạy của tài khoản với VN-Index: cov(lợi nhuận ngày của bạn, của VN-Index) / var(lợi nhuận ngày "
         "VN-Index) — mô hình CAPM (Sharpe 1964). Beta 1,2: VN-Index tăng/giảm 1% thì tài khoản thường tăng/giảm "
         f"1,2%. Cần ít nhất {investment.MIN_BETA_DAYS} ngày; hiện có {result.beta_days} ngày."),
    ]
    body = "".join(
        f"<tr><td style='padding:7px 6px'>{html.escape(n)} <span title='{html.escape(h)}' "
        f"style='cursor:help;opacity:.6'>ⓘ</span></td><td style='text-align:right;padding:7px 6px'><b>{a1}</b></td>"
        f"<td style='text-align:right;padding:7px 6px'>{b1}</td></tr>" for n, a1, b1, h in rows)
    st.markdown("<table style='width:100%;border-collapse:collapse;font-size:14px'><tr style='opacity:.7'>"
                "<th style='text-align:left;padding:6px'>Chỉ tiêu</th><th style='text-align:right;padding:6px'>Bạn</th>"
                f"<th style='text-align:right;padding:6px'>VN-Index</th></tr>{body}</table>", unsafe_allow_html=True)
    st.caption(f"Rê chuột lên ⓘ để xem cách tính. Có {me.months} tháng, {me.years} năm dữ liệu"
               + (" (gồm tháng/năm chưa trọn)." if me.months else "."))

# ---------- 4. Danh mục ----------
panel_title("Danh mục", "cổ phiếu đang giữ, giá như tab Tài sản")
positions = [p for p in state.get("positions") or [] if p.get("value")]
if not positions:
    note("Hiện không giữ cổ phiếu nào.")
else:
    by = st.segmented_control("Xem theo", ["Mã", "Ngành"], default="Mã", key="hq_dm_by")
    cost = sum(float(p["avg_cost"] or 0) * p["quantity"] for p in positions)
    pnl = sum(float(p["pnl"] or 0) for p in positions)
    center = pct(pnl / cost, True) if cost else "—"
    if by == "Ngành":
        groups: dict[str, float] = {}
        for p in positions:
            name = industries.get(p["symbol"]) or "Chưa rõ ngành"
            groups[name] = groups.get(name, 0.0) + float(p["value"])
        slices = sorted(groups.items(), key=lambda x: -x[1])
    else:
        slices = [(p["symbol"], float(p["value"])) for p in positions]
    left, right = st.columns([2, 3], gap="large")
    with left:
        chart = donut(slices, center, "lãi/lỗ tạm tính")
        if chart is not None:
            st.altair_chart(chart, width="content")
        legend_table(st, slices, money=vnd)
    with right:
        total = sum(float(p["value"]) for p in positions)
        rows = []
        for p in positions:
            history = [c[p["symbol"]] / 1000 for d, c in sorted(result.closes.items()) if p["symbol"] in c][-20:]
            if p.get("mark"):
                history.append(p["mark"] / 1000)
            rows.append({"Mã": p["symbol"], "Ngành": industries.get(p["symbol"]) or "Chưa rõ ngành",
                         "Giá 20 phiên": history, "Giá TT": (p["mark"] or 0) / 1000,
                         "Lãi/lỗ %": p["pnl_pct"], "Tỷ trọng": float(p["value"]) / total if total else 0})
        frame = pd.DataFrame(rows)

        def tone(value):
            if value is None or pd.isna(value) or value == 0:
                return ""
            return f"color: {colors['up'] if value > 0 else colors['down']}; font-weight: 600"

        # Mã và Giá TT tô màu như bảng điện (trần/sàn/tham chiếu/tăng/giảm, dịch vụ tính sẵn ở "tone").
        mark_styles = [f"color: {colors[p['tone']]}; font-weight: 600" if p.get("tone") in colors else ""
                       for p in positions]
        styled = frame.style.map(tone, subset=["Lãi/lỗ %"]).apply(lambda _col: mark_styles, subset=["Mã", "Giá TT"])
        st.dataframe(styled, hide_index=True, width="stretch", column_config={
            "Giá 20 phiên": st.column_config.LineChartColumn("Giá gần đây", help="Giá đóng cửa tối đa 20 phiên gần "
                                                             "nhất + giá hiện tại (nghìn đồng)"),
            "Giá TT": st.column_config.NumberColumn(format="%.2f"),
            "Lãi/lỗ %": st.column_config.NumberColumn(format="%+.2f%%"),
            "Tỷ trọng": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent",
                                                        help="Trong phần cổ phiếu")})
    st.caption("Ngành theo phân ngành ICB do SSI cung cấp (thông tin chi tiết mã, SSI FastConnect). Giữa vòng "
               "tròn: lãi/lỗ tạm tính của cả danh mục so với giá vốn (đã trừ phí, thuế bán dự kiến).")

# ---------- 5. Thống kê giao dịch ----------
panel_title("Thống kê giao dịch", "lệnh bán đã đóng, theo khoảng ngày bán")
a, b = pick_range("tk", first_day, last_day)
closed = [t for t in result.trades if a <= t.sold_on <= b]
stats = investment.trade_stats(closed)
cards([
    card_html("Số giao dịch", str(stats.trades), "lệnh bán đã khớp (gộp các lần khớp)", C["series1"]),
    card_html("Tỷ lệ giao dịch lãi", pct(stats.win_rate, digits=0),
              f"{stats.wins} lãi / {stats.trades - stats.wins} không lãi" if stats.trades else "chưa bán lệnh nào",
              C["accent"]),
    card_html("Thời gian giữ TB", "—" if stats.average_days is None else f"{stats.average_days:.1f} ngày".replace(".", ","),
              "ngày lịch, bình quân theo số cổ phiếu", C["accent2"]),
    card_html("Lãi TB / giao dịch lãi", pct(stats.average_win_pct, True), "so với giá vốn", colors["up"]),
    card_html("Lỗ TB / giao dịch lỗ", pct(stats.average_loss_pct, True), "so với giá vốn", colors["down"]),
    card_html("Tổng lãi/lỗ đã chốt", colored(signed(stats.total_profit), float(stats.total_profit)),
              "đồng, sau phí và thuế bán", tone_of(float(stats.total_profit))),
])
t, d = result.behavior.turnover, result.behavior.disposition
cards([
    card_html("Vòng quay vốn / tháng", "—" if t.monthly is None else pct(t.monthly, digits=1),
              ("mốc 8,8%/tháng (Barber & Odean 2000): " + ("dày" if t.overtrading else "không dày")
               + (" · tạm tính" if t.provisional else "")) if t.monthly is not None else "chưa tính được",
              C["warning"] if t.overtrading else C["good"]),
    card_html("Chốt lãi sớm, gồng lỗ", VERDICT_VI[d.verdict],
              f"tỷ lệ chốt lãi {pct(d.pgr, digits=0)} · cắt lỗ {pct(d.plr, digits=0)} (Odean 1998)",
              C["warning"] if d.verdict == "chot_lai_som" else C["series1"]),
])
info("Hai ô thói quen tính thế nào",
     "- **Vòng quay vốn / tháng** = (giá trị mua + bán) / 2 / tài sản ròng bình quân, quy về 21 phiên. Barber & "
     "Odean (2000, *Journal of Finance*) thấy nhóm nhà đầu tư cá nhân có vòng quay trên **8,8%/tháng** có lợi "
     "nhuận ròng 11,4%/năm, kém thị trường 17,9%/năm, vì phí giao dịch ăn mất. Dưới 21 phiên dữ liệu thì ghi "
     "*tạm tính* (toàn bộ khoảng, không theo bộ lọc ngày).\n"
     "- **Chốt lãi sớm, gồng lỗ** (hiệu ứng disposition, Odean 1998): mỗi ngày có bán, đếm mã bán lãi/lỗ và mã "
     "đang lãi/lỗ mà không bán. Tỷ lệ chốt lãi = bán lãi / (bán lãi + lãi chưa bán); tỷ lệ cắt lỗ tương tự. Chỉ "
     "kết luận khi kiểm định hai tỷ lệ có ý nghĩa ở mức 5% (|z| > 1,96) và đủ số quan sát; chưa đủ thì ghi "
     f"\"chưa đủ dữ liệu\". Hiện: {d.realized_gains} lần chốt lãi, {d.realized_losses} lần cắt lỗ, "
     f"{d.paper_gains} lãi chưa bán, {d.paper_losses} lỗ chưa bán.")

execs_in = [e for e in account.executions if a <= e.time.astimezone(VN_TZ).date() <= b]
left, right = st.columns([2, 3], gap="large")
with left:
    st.markdown("**Giao dịch theo ngành** · giá trị khớp mua + bán")
    groups = {}
    for e in execs_in:
        name = industries.get(e.symbol) or "Chưa rõ ngành"
        groups[name] = groups.get(name, 0.0) + e.notional
    slices = sorted(groups.items(), key=lambda x: -x[1])
    chart = donut(slices, f"{len(execs_in)}", "lần khớp")
    if chart is None:
        note("Không có lần khớp nào trong khoảng này.")
    else:
        st.altair_chart(chart, width="content")
        legend_table(st, slices, money=vnd)
with right:
    st.markdown("**Cổ phiếu giao dịch nhiều nhất**")
    per: dict[str, dict] = {}
    for e in execs_in:
        row = per.setdefault(e.symbol, {"Mã": e.symbol, "Ngành": industries.get(e.symbol) or "Chưa rõ ngành",
                                        "Số lệnh": set(), "GT mua": 0, "GT bán": 0})
        row["Số lệnh"].add(e.order_id)
        row["GT mua" if e.side == OrderSide.BUY else "GT bán"] += e.notional
    table = sorted(per.values(), key=lambda r: -(r["GT mua"] + r["GT bán"]))
    for row in table:
        row["Số lệnh"] = len(row["Số lệnh"])
        row["Tổng GT"] = row["GT mua"] + row["GT bán"]
    if table:
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch", column_config={
            k: st.column_config.NumberColumn(format="localized") for k in ("GT mua", "GT bán", "Tổng GT")})
    else:
        note("Không có giao dịch.")
st.markdown("**Các lệnh bán đã đóng**")
if closed:
    frame = pd.DataFrame([{
        "Ngày bán": c.sold_on.strftime("%d/%m/%Y"), "Mã": c.symbol, "Số CP": c.quantity,
        "Giá vốn TB": c.average_cost / 1000, "Giá bán TB": c.average_sell / 1000, "Lãi/lỗ (đ)": float(c.profit),
        "Lãi/lỗ %": c.profit_pct * 100, "Ngày giữ": c.holding_days} for c in closed])

    def tone2(value):
        if value is None or pd.isna(value) or value == 0:
            return ""
        return f"color: {colors['up'] if value > 0 else colors['down']}; font-weight: 600"

    st.dataframe(frame.style.map(tone2, subset=["Lãi/lỗ (đ)", "Lãi/lỗ %"]), hide_index=True, width="stretch",
                 column_config={"Số CP": st.column_config.NumberColumn(format="localized"),
                                "Giá vốn TB": st.column_config.NumberColumn(format="%.2f", help="Nghìn đồng, gồm phí mua"),
                                "Giá bán TB": st.column_config.NumberColumn(format="%.2f", help="Nghìn đồng"),
                                "Lãi/lỗ (đ)": st.column_config.NumberColumn(format="localized"),
                                "Lãi/lỗ %": st.column_config.NumberColumn(format="%+.2f%%"),
                                "Ngày giữ": st.column_config.NumberColumn(format="%.1f")})
else:
    note("Chưa có lệnh bán nào đã khớp trong khoảng này.")

# ---------- 6. Lãi/lỗ tổng hợp ----------
panel_title("Lãi/lỗ tổng hợp", "từ lúc bắt đầu tới nay")
profit = state.get("profit")
cost_report = result.costs
cards([
    card_html("Tổng lãi/lỗ", colored(signed(profit), profit),
              f"{(state.get('profit_pct') or 0):+.2f}% · tài sản ròng − vốn đã nạp".replace(".", ","),
              tone_of(profit)),
    card_html("Lãi/lỗ tạm tính", colored(signed(state.get("unrealized")), state.get("unrealized")),
              "cổ phiếu đang giữ, nếu bán hết ở giá hiện tại (đã trừ phí, thuế bán)",
              tone_of(state.get("unrealized"))),
    card_html("Lãi/lỗ đã thực hiện", colored(signed(state.get("realized")), state.get("realized")),
              "các lần đã bán, sau phí và thuế", tone_of(state.get("realized"))),
    card_html("Chi phí đã trả", f"{vnd(cost_report.total)}",
              f"phí {vnd(cost_report.fees)} · thuế {vnd(cost_report.tax)} · lãi vay {vnd(cost_report.interest)} · "
              f"trượt giá {signed(cost_report.slippage)}", C["critical"]),
])
returns_strip = [w for w in result.windows if w.label not in ("1 tuần", "Tất cả")]
cards([card_html(f"Tỷ suất {w.label}", colored(pct(w.twr, True), w.twr) if w.twr is not None else "<small>—</small>",
                 NOT_ENOUGH if w.twr is None else f"{signed(w.profit)} đ", tone_of(w.twr)) for w in returns_strip])
info("Chi phí và trượt giá",
     "- **Phí, thuế** đã trả cộng từ các lần khớp; **lãi vay** là tổng lãi margin.\n"
     "- **Trượt giá** chỉ đo phần khớp ngay lúc đặt: mua = (giá khớp − giá bán tốt nhất lúc đặt) × KL, bán ngược "
     "lại; số dương là thiệt. Lệnh LO nằm chờ rồi mới khớp không tính.\n"
     f"- Mỗi 100 đồng mua bán mất {pct(cost_report.cost_per_turnover)} cho chi phí"
     + (f"; chi phí bằng {pct(cost_report.cost_share, digits=0)} lợi nhuận trước chi phí."
        if cost_report.cost_share is not None else "; trước chi phí chưa có lãi nên chi phí làm lỗ thêm.")
     + "\n- Lãi/lỗ đã thực hiện đã trừ phí, thuế; trượt giá đã nằm sẵn trong giá khớp, ghi riêng để bạn thấy.\n"
     "- **Tổng lãi/lỗ** = tài sản ròng − vốn đã nạp, tính cổ phiếu theo giá thị trường **chưa trừ** phí, thuế khi "
     "bán; **lãi/lỗ tạm tính** thì **đã trừ** phí, thuế bán dự kiến. Đối chiếu: tạm tính + đã thực hiện − lãi "
     "vay margin = tổng lãi/lỗ − phí và thuế nếu bán hết hôm nay.")
rows = [{"Mã": r.symbol, "Tổng KL": r.quantity, "Giá vốn TB": (r.average_cost or 0) / 1000 if r.quantity else None,
         "Giá trị TT": r.market_value, "Lãi/lỗ tạm tính": None if r.unrealized is None else float(r.unrealized),
         "Lãi/lỗ đã thực hiện": float(r.realized), "KL mua": r.buy_qty, "GT mua": r.buy_value,
         "KL bán": r.sell_qty, "GT bán": r.sell_value} for r in result.by_symbol]
if rows:
    frame = pd.DataFrame(rows)

    def tone3(value):
        if value is None or pd.isna(value) or value == 0:
            return ""
        return f"color: {colors['up'] if value > 0 else colors['down']}; font-weight: 600"

    money_cols = ("Giá trị TT", "Lãi/lỗ tạm tính", "Lãi/lỗ đã thực hiện", "GT mua", "GT bán", "Tổng KL", "KL mua",
                  "KL bán")
    config = {k: st.column_config.NumberColumn(format="localized") for k in money_cols}
    config["Giá vốn TB"] = st.column_config.NumberColumn(format="%.2f", help="Nghìn đồng, gồm phí mua")
    st.dataframe(frame.style.map(tone3, subset=["Lãi/lỗ tạm tính", "Lãi/lỗ đã thực hiện"]), hide_index=True,
                 width="stretch", column_config=config)
    st.caption("Không có cột cổ tức: app chưa mô phỏng sự kiện quyền (cổ tức tiền, cổ tức cổ phiếu, quyền mua).")

# ---------- Phương pháp ----------
with st.expander("Phương pháp và giới hạn", expanded=False):
    st.markdown(guide.ANALYSIS_METHOD)
note("Mọi số trên trang tính trên tài khoản <b>giả lập</b>. Đây là công cụ học tập, <b>không phải khuyến nghị "
     "đầu tư</b>.")
footer()
