"""Giao dịch ký quỹ (margin) MÔ PHỎNG theo chính sách công bố của VPBankS.

Dữ liệu qua components/account_feed.py (dịch vụ xem trực tiếp nếu đang chạy, không thì file tài khoản).
Quy tắc tính ở src/finance/margin.py; danh mục mã ở src/finance/margin_catalog.py. Không gọi SSI.
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src.app.components import account_feed
from src.app.components.account_bar import account_bar, source_picker
from src.app.components.layout import footer, page_header
from src.app.components.theme import C, card_html, cards, note, panel_title
from src.finance import margin_catalog

LEVEL_COLOR = {"SAFE": C["bid"], "WARNING": C["warning"], "CALL": C["series2"], "LIQUIDATION_DUE": C["critical"]}
ALERT_ICON = {"WARNING": "⚠️", "CALL": "🔔", "LIQUIDATION_DUE": "⛔", "SOLD": "💥", "SAFE": "✅",
              "NO_DEBT": "✅", "INFO": "ℹ️"}


def vnd(x) -> str:
    return "—" if x is None else f"{x:,.0f}".replace(",", ".")


page_header("Giao dịch ký quỹ (margin)", "Vay tiền mua cổ phiếu: sức mua, tỷ lệ ký quỹ, call margin và "
            "bán giải chấp — mô phỏng", context="Giả lập", help_key="margin", kind="accounts")
source_picker()
view = account_feed.fetch()
st.warning(margin_catalog.DISCLAIMER, icon="⚠️")

if view.error:
    st.error(view.error)
    st.stop()
state = view.state or {}
account_bar(state, "margin")
if state.get("setup_needed"):
    st.info("Chưa có tài khoản giả lập. Nhập số vốn ở trang **Tài sản & danh mục** trước.")
    footer()
    st.stop()
margin = state.get("margin") or {}


def toggle() -> None:
    if not margin.get("enabled"):
        expanded = st.toggle("Dùng danh mục **mở rộng** (tỷ lệ vay tối đa 50% cho mọi mã trong danh mục)",
                             value=False, help="Mặc định là danh mục tiêu chuẩn. Danh mục mở rộng thường "
                                               "áp cho gói/khách hàng riêng của VPBankS.")
        if st.button("Bật giao dịch ký quỹ", type="primary"):
            reply = account_feed.set_margin(True, expanded)
            (st.success if reply.get("ok") else st.error)(reply.get("message", ""))
            if reply.get("ok"):
                st.rerun()
    else:
        st.caption(f"Đang dùng: **{margin.get('policy')}** · {margin.get('lendable')} mã được vay.")
        if st.button("Tắt giao dịch ký quỹ", help="Chỉ tắt được khi đã trả hết nợ margin."):
            reply = account_feed.set_margin(False)
            (st.success if reply.get("ok") else st.error)(reply.get("message", ""))
            if reply.get("ok"):
                st.rerun()


panel_title("Trạng thái", "bật/tắt vay ký quỹ cho tài khoản giả lập")
toggle()

USE_NOTE = ("Bật margin xong, khi đặt <b>MUA</b> trên bảng điện hãy tích ô <b>Dùng tiền vay</b> ở phiếu "
            "lệnh. Không tích thì lệnh chỉ dùng tiền mặt; chỉ lệnh có tích mới được vay.")
if not margin.get("enabled"):
    note("Khi bật, <b>sức mua</b> gồm tiền của bạn và tiền vay với các mã trong danh mục ký quỹ (tối đa "
         "theo tỷ lệ cho vay của từng mã). Tiền vay chỉ phát sinh khi lệnh mua thật sự khớp vượt tiền mặt, "
         "chịu lãi theo ngày. Tiền vào tài khoản (bán, bổ sung vốn) tự trả nợ: lãi trước, gốc sau. " + USE_NOTE)
else:
    note(USE_NOTE)
    @st.fragment(run_every=3 if view.live else None)
    def overview() -> None:
        v = account_feed.fetch()
        m = (v.state or {}).get("margin") or {}
        if not m.get("enabled"):
            st.info("Giao dịch ký quỹ đang tắt.")
            return
        th = m.get("thresholds", {})
        level = m.get("level", "SAFE")
        ratio = m.get("ratio")
        tone = LEVEL_COLOR.get(level, C["muted"])
        cards([
            # Rtt None mà còn dư nợ: tiền mặt + tiền bán chờ về đã đủ trả (sửa 28/11/2026, trước ghi "Không nợ").
            card_html("Tỷ lệ ký quỹ (Rtt)",
                      f"{ratio:.1f}%" if ratio is not None else ("Đủ trả nợ" if m.get("debt") else "Không nợ"),
                      m.get("level_vi", "—") if ratio is not None or not m.get("debt")
                      else "tiền mặt + tiền bán chờ về ≥ dư nợ", tone),
            card_html("Dư nợ", vnd(m.get("debt")), f"Gốc {vnd(m.get('principal'))} · lãi {vnd(m.get('interest'))}",
                      C["accent"]),
            card_html("Tài sản bảo đảm quy đổi", vnd(m.get("collateral")),
                      f"Dư nợ quy đổi {vnd(m.get('net_debt'))}", C["series1"]),
            card_html("Lãi vay", f"{m.get('rate', 0):.1f}%/năm",
                      f"Đã trả {vnd(m.get('paid_interest'))} · quá hạn {m.get('overdue_rate', 0):.2f}%", C["accent2"]),
            card_html("Khoản vay đến hạn sớm nhất", m.get("next_due") or "—",
                      f"Thời hạn {m.get('term_days')} ngày mỗi lần giải ngân", C["warning"]),
        ])
        if level == "LIQUIDATION_DUE":
            st.error("**Tới hạn xử lý tài sản (bán giải chấp).** " + " ".join(m.get("reasons") or []) +
                     " Bộ giả lập tự đặt lệnh bán trong phiên liên tục.", icon="⛔")
        elif level == "CALL":
            text = (f"**Call margin:** Rtt dưới {th.get('maintenance', 80):.0f}%. Nộp thêm khoảng "
                    f"**{vnd(m.get('required_cash'))} đồng** (ở tab Tài khoản → Bổ sung vốn) hoặc bán bớt cổ phiếu "
                    f"để Rtt về ≥ {th.get('restore', 85):.0f}%")
            if m.get("deadline"):
                text += f", hạn tới hết ngày **{m['deadline']}**"
            if m.get("liquidation_from"):
                text += (f". Rtt đã ≤ {th.get('liquidation', 75):.0f}%: sẽ bị bán từ **{m['liquidation_from']}** "
                         "nếu chưa về mức an toàn")
            st.error(text + ".", icon="🔔")
        elif level == "WARNING":
            st.warning(f"Rtt ≤ {th.get('warning', 85):.0f}%: chưa bị call nhưng đã gần ngưỡng duy trì "
                       f"{th.get('maintenance', 80):.0f}%. Nộp thêm {vnd(m.get('required_cash'))} đồng sẽ về mức đảm bảo.",
                       icon="⚠️")

        # Thước đo Rtt so với các ngưỡng
        panel_title("Rtt so với các ngưỡng", "tài sản bảo đảm quy đổi / dư nợ quy đổi")
        zones = pd.DataFrame([
            {"Từ": 0, "Đến": th.get("liquidation", 75), "Vùng": "Xử lý (≤75%)"},
            {"Từ": th.get("liquidation", 75), "Đến": th.get("maintenance", 80), "Vùng": "Call (<80%)"},
            {"Từ": th.get("maintenance", 80), "Đến": th.get("warning", 85), "Vùng": "Cảnh báo (≤85%)"},
            {"Từ": th.get("warning", 85), "Đến": 200, "Vùng": "An toàn"},
        ])
        scale = alt.Scale(domain=list(zones["Vùng"]), range=[C["critical"], C["series2"], C["warning"], C["bid"]])
        bars = alt.Chart(zones).mark_bar(height=26, opacity=0.35).encode(
            x=alt.X("Từ:Q", scale=alt.Scale(domain=[50, 200]), title="Rtt (%)"), x2="Đến:Q",
            color=alt.Color("Vùng:N", scale=scale, legend=alt.Legend(orient="top", title=None)))
        layers = [bars]
        if ratio is not None:
            point = pd.DataFrame({"Rtt": [min(max(ratio, 50), 200)], "Nhãn": [f"Rtt {ratio:.1f}%"]})
            layers.append(alt.Chart(point).mark_rule(color=C["accent"], strokeWidth=3)
                          .encode(x="Rtt:Q"))
            layers.append(alt.Chart(point).mark_text(dy=-22, fontWeight="bold").encode(x="Rtt:Q", text="Nhãn:N"))
        st.altair_chart(alt.layer(*layers).properties(height=90), width="stretch")
        st.caption("Ban đầu 100% (vay mới phải giữ Rtt ≥ 100%) · cảnh báo 85% · duy trì 80% · xử lý 75% · "
                   "đảm bảo 85% (mức phải về sau khi bị call / bị bán).")

        left, right_col = st.columns(2)
        with left:
            panel_title("Thông báo", "mới nhất trước")
            alerts = (v.state or {}).get("alerts") or []
            if not alerts:
                note("Chưa có thông báo.")
            for a in alerts[:12]:
                st.markdown(f"{ALERT_ICON.get(a.get('level'), '•')} `{a.get('time')}` {a.get('text')}")
        with right_col:
            panel_title("Các khoản vay", "mỗi lần giải ngân có hạn riêng")
            tranches = m.get("tranches") or []
            if not tranches:
                note("Chưa có khoản vay.")
            else:
                st.dataframe(pd.DataFrame([{"Ngày giải ngân": t["start"], "Đến hạn": t["due"], "Gốc còn": t["amount"]}
                                           for t in tranches]), hide_index=True, width="stretch",
                             column_config={"Gốc còn": st.column_config.NumberColumn(format="localized")})
    overview()

panel_title("Danh mục chứng khoán ký quỹ", f"VPBankS áp dụng từ {margin_catalog.CATALOG_DATE}")
rows = margin_catalog.load_catalog()
query = st.text_input("Tìm mã hoặc tên", "", placeholder="VD: HPG, ngân hàng")
only = st.checkbox("Chỉ mã được vay (tỷ lệ tiêu chuẩn > 0%)", value=True)
table = pd.DataFrame([{"Mã": r.symbol, "Tên doanh nghiệp": r.company, "Sàn": r.exchange,
                       "Cho vay tối đa – tiêu chuẩn (%)": r.standard_pct,
                       "Cho vay tối đa – mở rộng (%)": r.expanded_pct} for r in rows])
if only:
    table = table[table["Cho vay tối đa – tiêu chuẩn (%)"] > 0]
if query.strip():
    q = query.strip().lower()
    table = table[table["Mã"].str.lower().str.startswith(q) | table["Tên doanh nghiệp"].str.lower().str.contains(q)]
st.dataframe(table, hide_index=True, width="stretch", height=320)
st.caption(f"{len(table)} mã. Nguồn: {margin_catalog.CATALOG_SOURCE}. Mã không có trong danh mục (gồm mọi mã "
           "UPCoM) hoặc tỷ lệ 0% thì không được vay.")

with st.expander("Phương pháp và giới hạn của mô phỏng margin"):
    st.markdown(f"""
**Theo chính sách eMargin VPBankS (hiệu lực 13/02/2025)** — [chính sách]({margin_catalog.POLICY_SOURCE}):
- **Rtt = Tài sản bảo đảm quy đổi / Dư nợ quy đổi × 100%.** Tài sản quy đổi = Σ số lượng × giá tính TSBĐ ×
  tỷ lệ tính TSBĐ. Dư nợ quy đổi = dư nợ (gốc + lãi) − tiền mặt − tiền bán chờ về.
- **Giá tính TSBĐ:** trong phiên = giá tham chiếu; ngoài phiên = giá đóng cửa gần nhất (đều qua giá chặn nếu có).
  Vì vậy giá khớp giảm trong phiên **chưa** làm Rtt giảm; Rtt đổi khi hết phiên và sang ngày mới.
- **Call margin:** Rtt < 80% → có tối đa **3 ngày làm việc** để nộp thêm tiền / bán bớt; hết hạn mà Rtt < 85%
  thì bị bán để Rtt về ≥ 85%.
- **Rtt ≤ 75%:** bị bán từ **ngày làm việc liền sau**, không chờ hết hạn bổ sung.
- **Khoản vay 90 ngày** kể từ ngày giải ngân; quá hạn chịu lãi **150%** và bị bán để thu nợ quá hạn.
- **Lãi 13,5%/năm** (biểu lãi chuẩn), tính theo ngày lịch /365 trên dư nợ thực dùng. Thu nợ tự động khi có tiền.
- **Hạn mức** 50 tỷ đồng/khách hàng.

**Giả định của mô hình** (tài liệu công khai không có): tỷ lệ tính TSBĐ = tỷ lệ cho vay của mã; không áp giá
chặn; bán giải chấp bằng lệnh LO giá sàn trong phiên liên tục, khớp theo sổ lệnh thật đang công bố. Không mô phỏng
gia hạn khoản vay, gói ưu đãi lãi suất (Hyperdrive, Turbo...), thay đổi danh mục giữa chừng, rút tiền.
""")
footer()
