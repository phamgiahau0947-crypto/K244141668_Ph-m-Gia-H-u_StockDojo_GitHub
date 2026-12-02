"""Mô phỏng "nếu như".

Nhập: mã, giá mua, số tiền (tiền khả dụng của tài khoản ảo đang chọn, kéo % dùng, cộng thêm tiền giả định),
khối lượng, có vay margin không, giữ bao lâu, bán ở giá tăng/giảm bao nhiêu %. Ra: lãi/lỗ, giá hòa vốn,
lãi vay theo thời gian giữ, giá bị call; biểu đồ rê chuột xem chi tiết và bản đồ nhiệt (% giá × ngày giữ).
Tính ở src/finance/what_if.py. Không đặt lệnh, không ghi tài khoản.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

import altair as alt
import pandas as pd
import streamlit as st

from src.app.components import account_feed
from src.app.components.account_bar import account_bar
from src.app.components.layout import footer, page_header
from src.app.components.theme import C, card_html, cards, note, panel_title, price_colors
from src.data.schema import VN_TZ, Exchange
from src.finance import what_if
from src.finance.account import FeeSchedule
from src.finance.margin_catalog import DISCLAIMER, load_catalog, vpbanks_policy
from src.finance.rules import tick_size

WEEKDAY = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật"]
HEAT_DAYS = (5, 7, 10, 14, 20, 30, 45, 60, 90, 120, 180)
MAX_HOLD = 180


def vnd(x) -> str:
    return "—" if x is None else f"{float(x):,.0f}".replace(",", ".")


def signed(x) -> str:
    return "—" if x is None else ("+" if x > 0 else "") + vnd(x)


def pct(x, digits: int = 2, sign: bool = True) -> str:
    return "—" if x is None else f"{x:{'+' if sign else ''}.{digits}f}%".replace(".", ",")


def day_vi(d) -> str:
    return f"{WEEKDAY[d.weekday()]} {d:%d/%m/%Y}"


@st.cache_data(ttl=300, show_spinner=False)
def _last_price(symbol: str):
    return account_feed.last_price(symbol)


@st.cache_resource(show_spinner=False)
def _policy():
    return vpbanks_policy()


@st.cache_resource(show_spinner=False)
def _catalog_exchange() -> dict[str, str]:
    return {r.symbol: r.exchange for r in load_catalog()}


def tooltip_text(row: dict, margin: bool) -> dict:
    """Các dòng chữ cho khung rê chuột (định dạng số kiểu Việt Nam)."""
    out = {
        "Giá bán": f"{vnd(row['sell_price'])} đ ({pct(row['change'])})",
        "Tiền bán": f"{vnd(row['proceeds'])} đ",
        "Phí mua + bán": f"{vnd(row['buy_fee'] + row['sell_fee'])} đ",
        "Thuế bán": f"{vnd(row['tax'])} đ",
        "Lãi/lỗ ròng": f"{signed(row['profit'])} đ",
        "Trên tiền của bạn": pct(row["return_own"]),
        "Tiền về cuối cùng": f"{vnd(row['cash_after'])} đ",
    }
    if margin:
        out["Lãi vay"] = f"{vnd(row['interest'])} đ"
        out["Trả nợ gốc"] = f"{vnd(row['loan'])} đ"
        out["Tỷ lệ ký quỹ Rtt"] = "—" if row.get("rtt") is None else pct(row["rtt"], 0, sign=False)
    return out


# ================= Đầu trang =================
page_header("Mô phỏng", "Nếu mua cổ phiếu này rồi giá tăng/giảm x% thì lãi/lỗ bao nhiêu?",
            context="Máy tính nếu như", help_key="mo_phong")
# Mô phỏng chỉ dùng tiền của tài khoản trực tiếp; tài khoản phát lại không dùng ở đây.
account_feed.only_live()
view = account_feed.fetch()
state = view.state or {}
account_bar(state, "mo_phong")
colors = price_colors()
now = datetime.now(VN_TZ)

# ================= 1. Cổ phiếu =================
panel_title("1. Bạn muốn mua gì", "giá điền sẵn theo giá gần nhất, sửa được")
c1, c2, c3 = st.columns([1.2, 1, 1.4])
symbol = c1.text_input("Mã cổ phiếu", value="HPG", max_chars=10).strip().upper()
if not symbol.isalnum():
    st.info("Nhập mã cổ phiếu (ví dụ HPG, SSI, VCB) để bắt đầu.")
    footer()
    st.stop()
with st.spinner("Đang lấy giá…"):
    last, found_exchange, price_note = _last_price(symbol)
exchange_guess = found_exchange or _catalog_exchange().get(symbol) or "HOSE"
exchange = Exchange(c2.selectbox("Sàn", ["HOSE", "HNX", "UPCOM"], index=["HOSE", "HNX", "UPCOM"].index(exchange_guess),
                                 key=f"wi_ex_{symbol}", help="Dùng để làm tròn giá theo bước giá của sàn."))
default_price = last or 20_000
typed = c3.number_input("Giá mua (đ/cổ phiếu)", min_value=100, max_value=10_000_000, value=int(default_price),
                        step=tick_size(exchange, int(default_price)), key=f"wi_price_{symbol}")
buy_price = what_if.round_tick(exchange, typed)
st.caption((f"Giá gần nhất của {symbol}: **{vnd(last)} đ** ({price_note})." if last
            else f"Chưa có giá của {symbol} (mã sai hoặc chưa lấy được từ SSI): nhập giá mua tay.")
           + (f" Giá mua làm tròn theo bước giá: **{vnd(buy_price)} đ**." if buy_price != typed else ""))

# ================= 2. Tiền và vay =================
panel_title("2. Số tiền và vay margin", "số tiền = tiền khả dụng của tài khoản ảo đang chọn")
fees_default = FeeSchedule()
with st.expander("Phí giao dịch và thuế (mặc định như giả lập)"):
    f1, f2, f3 = st.columns(3)
    buy_rate = f1.number_input("Phí mua (%)", 0.0, 5.0, float(fees_default.buy_rate * 100), 0.01, format="%.2f")
    sell_rate = f2.number_input("Phí bán (%)", 0.0, 5.0, float(fees_default.sell_rate * 100), 0.01, format="%.2f")
    sell_tax = f3.number_input("Thuế bán (%)", 0.0, 5.0, float(fees_default.sell_tax * 100), 0.01, format="%.2f")
fees = FeeSchedule(Decimal(str(buy_rate)) / 100, Decimal(str(sell_rate)) / 100, Decimal(str(sell_tax)) / 100)

available = float(state.get("available_cash") or 0)
m1, m2 = st.columns(2)
with m1:
    st.markdown(f"**Số tiền:** {vnd(available)} đ")
    st.caption(f"Tiền khả dụng của tài khoản ảo **{state.get('account_name') or '—'}**."
               if state.get("account_name") else "Chưa đọc được tài khoản ảo: dùng ô cộng thêm tiền giả định.")
    share = st.slider("Dùng bao nhiêu % số tiền", 0, 100, 100, 5, disabled=available <= 0)
with m2:
    extra = st.number_input("Cộng thêm tiền giả định (đ)", min_value=0, max_value=100_000_000_000,
                            value=0 if available > 0 else 100_000_000, step=1_000_000,
                            help="Muốn thử với nhiều tiền hơn số đang có thì cộng thêm ở đây.")
money = Decimal(str(round(available * share / 100))) + Decimal(extra)
st.markdown(f"Số tiền dùng trong mô phỏng: **{vnd(money)} đ**")

policy = _policy()
security = policy.security(symbol)
g1, g2 = st.columns([1.3, 1])
with g1:
    use_margin = st.toggle("Vay margin để mua thêm", value=False, disabled=security is None,
                           help="Vay thêm tiền theo chính sách ký quỹ VPBankS mô phỏng.")
    if security is None:
        st.caption(f"{symbol} không được vay ký quỹ (không có trong danh mục VPBankS hoặc là mã UPCoM).")
    else:
        st.caption(f"{symbol} được vay tối đa **{security.loan_ratio:.0%}** giá trị mua. Bật thì app vay vừa đủ "
                   "phần còn thiếu sau khi dùng hết số tiền của bạn.")
with g2:
    rate = st.number_input("Lãi vay (%/năm)", 0.0, 50.0, float(policy.annual_rate * 100), 0.1, format="%.1f",
                           disabled=not use_margin, help="Mặc định 13,5%/năm theo biểu lãi VPBankS.")
loan_ratio = security.loan_ratio if (use_margin and security) else Decimal(0)
most = what_if.max_quantity(money, buy_price, fees, loan_ratio)
q1, q2 = st.columns([1.3, 1])
buy_max = q1.toggle("Mua tối đa theo số tiền", value=True,
                    help="Tắt để tự nhập khối lượng (bội số 100).")
quantity = most if buy_max else q2.number_input("Khối lượng (cổ phiếu)", min_value=100, step=100,
                                                value=max(100, most), key=f"wi_qty_{symbol}")
if buy_max:
    q2.markdown(f"Khối lượng: **{vnd(most)} cổ phiếu**")
if quantity <= 0:
    st.warning("Số tiền chưa đủ mua 1 lô 100 cổ phiếu ở giá này. Tăng số tiền hoặc bật margin.")
    footer()
    st.stop()

# ================= 3. Thời gian giữ và giá bán =================
panel_title("3. Giữ bao lâu, bán ở giá nào", "bán một lần, hết số cổ phiếu")
buy_default = what_if.business_on_or_after(now.date() + timedelta(days=1 if now.time() >= time(14, 45) else 0))
t1, t2 = st.columns([1, 2])
buy_day = t1.date_input("Ngày mua", value=buy_default, format="DD/MM/YYYY")
min_days = what_if.min_hold_days(buy_day)
hold = t2.slider("Giữ bao nhiêu ngày (ngày lịch)", min_days, MAX_HOLD, max(min_days, 10),
                 help=f"Theo T+2, cổ phiếu mua ngày {buy_day:%d/%m} về tài khoản ngày "
                      f"{what_if.earliest_sell_day(buy_day):%d/%m}: sớm nhất bán được từ ngày đó.")
change = st.slider("Giá bán tăng/giảm so với giá mua (%)", -30.0, 30.0, 5.0, 0.5,
                   help="Kéo để xem bán ở mức giá này thì lãi/lỗ bao nhiêu. Giá quy về đúng bước giá của sàn.")
with st.expander("Khoảng vẽ biểu đồ"):
    span = st.slider("Vẽ từ −x% tới +x%", 5, 50, 30, 5)

try:
    plan = what_if.Plan(symbol, exchange, buy_price, int(quantity), money, buy_day, hold, fees,
                        policy if use_margin else None, Decimal(str(rate)) / 100 if use_margin else None)
except ValueError as exc:
    st.error(str(exc))
    footer()
    st.stop()

sell_price = plan.sell_price(change)
picked = plan.outcome(sell_price)
margin_on = plan.loan > 0
timeline = (f"Mua **{day_vi(plan.buy_day)}** → cổ phiếu về **{day_vi(what_if.earliest_sell_day(plan.buy_day))}** "
            f"(T+2, sớm nhất bán được) → bán **{day_vi(plan.sell_day)}** → tiền bán về "
            f"**{day_vi(plan.cash_back_day)}** (T+2).")
if plan.sell_day != plan.buy_day + timedelta(days=hold):
    timeline += " Ngày định bán rơi vào ngày nghỉ nên bán ngày làm việc kế tiếp."
st.markdown(timeline)
if margin_on:
    days_charged = (plan.cash_back_day - plan.buy_day).days
    st.caption(f"Lãi vay tính **{days_charged} ngày** (từ ngày mua tới ngày tiền bán về, lúc đó mới trả được nợ). "
               f"Khoản vay đến hạn **{plan.loan_due:%d/%m/%Y}** (90 ngày); quá hạn thì phần quá hạn chịu lãi "
               "×1,5 và bị bán thu nợ từ ngày làm việc sau.")

# ================= Kết quả =================
panel_title("Kết quả", f"bán {vnd(plan.quantity)} {symbol} ở {vnd(sell_price)} đ ({pct(picked['change'])})")
be = plan.break_even()
call_price, liq_price = plan.threshold_price(policy.maintenance), plan.threshold_price(policy.liquidation)
tone = colors["up"] if picked["profit"] > 0 else colors["down"] if picked["profit"] < 0 else C["muted"]
cards([
    card_html("Lãi / lỗ ròng", f"{signed(picked['profit'])} đ", f"{pct(picked['return_own'])} trên tiền của bạn", tone),
    card_html("Tiền của bạn bỏ vào", f"{vnd(plan.own)} đ",
              f"giá trị mua {vnd(plan.value)} đ + phí {vnd(plan.buy_fee)} đ", C["accent"]),
    card_html("Tiền vay", f"{vnd(plan.loan)} đ" if margin_on else "không vay",
              f"lãi {pct(float(plan.rate) * 100, 1, False)}/năm · {vnd(plan.interest)} đ tới ngày trả" if margin_on
              else "bật margin ở mục 2 để thử vay", C["series2"]),
    card_html("Giá hòa vốn", f"{vnd(be)} đ", f"cần tăng {pct((be / plan.buy_price - 1) * 100)} (đã gồm phí, thuế"
              + (", lãi vay)" if margin_on else ")"), C["warning"]),
    card_html("Giá bị call margin", f"{vnd(call_price)} đ" if call_price else "—",
              (f"giảm {pct((call_price / plan.buy_price - 1) * 100)} · bán giải chấp {vnd(liq_price)} đ"
               if call_price else "chỉ có khi vay margin"), C["critical"]),
])
if margin_on and liq_price and sell_price <= liq_price:
    st.error(f"Giá {vnd(sell_price)} đ thấp hơn ngưỡng bán giải chấp ({vnd(liq_price)} đ, Rtt 75%): ngoài đời công ty "
             "chứng khoán sẽ bán bớt cổ phiếu trước ngày bạn định bán. Kết quả ở đây giả định vẫn giữ được.", icon="🚫")
elif margin_on and call_price and sell_price <= call_price:
    st.warning(f"Giá {vnd(sell_price)} đ dưới ngưỡng call ({vnd(call_price)} đ, Rtt 80%): bạn sẽ phải nộp thêm tiền "
               "hoặc bán bớt trong 3 ngày làm việc.", icon="⚠️")

detail = tooltip_text(picked, margin_on)
st.dataframe(pd.DataFrame({"Khoản": list(detail), "Giá trị": list(detail.values())}), hide_index=True,
             width="stretch", height=38 * (len(detail) + 1))

# ----- Biểu đồ chính: lãi/lỗ theo giá bán -----
panel_title("Lãi/lỗ theo giá bán", "rê chuột lên biểu đồ để xem chi tiết từng mức giá")
steps = [x / 2 for x in range(-2 * span, 2 * span + 1)]
main_name = "Có vay margin" if margin_on else "Lãi/lỗ"
rows = []
for r in what_if.curve(plan, steps):
    rows.append(r | {"Đường": main_name} | tooltip_text(r, margin_on))
compare = plan.without_margin() if margin_on else None
if compare is not None:
    for r in what_if.curve(compare, steps):
        rows.append(r | {"Đường": "Không vay (cùng số tiền)"} | tooltip_text(r, False))
data = pd.DataFrame(rows)
main = data[data["Đường"] == main_name].copy()
if compare is not None:
    main["Nếu không vay"] = [f"{signed(v)} đ" for v in data[data["Đường"] != main_name]["profit"]]

hover = alt.selection_point(name="hover", nearest=True, on="pointerover", fields=["step"], empty=False,
                            clear="pointerout")
x = alt.X("step:Q", title="Giá bán so với giá mua (%)", scale=alt.Scale(domain=[-span, span], nice=False),
          axis=alt.Axis(format="+~f"))
y = alt.Y("profit:Q", title="Lãi/lỗ ròng (đ)", axis=alt.Axis(format="~s"))
gain = alt.Chart(main).transform_calculate(v="max(datum.profit, 0)").mark_area(
    color=colors["up"], opacity=0.18).encode(x=x, y="v:Q")
loss = alt.Chart(main).transform_calculate(v="min(datum.profit, 0)").mark_area(
    color=colors["down"], opacity=0.18).encode(x=x, y="v:Q")
names = [main_name] + (["Không vay (cùng số tiền)"] if compare is not None else [])
line = alt.Chart(data).mark_line(strokeWidth=2.5).encode(
    x=x, y=y, color=alt.Color("Đường:N", scale=alt.Scale(domain=names, range=[C["accent"], C["muted"]]),
                              legend=alt.Legend(title=None, orient="top", labelLimit=0)),
    strokeDash=alt.StrokeDash("Đường:N", scale=alt.Scale(domain=names, range=[[1, 0], [6, 4]]), legend=None))
tips = ["Giá bán", "Lãi/lỗ ròng", "Trên tiền của bạn", "Tiền bán", "Phí mua + bán", "Thuế bán"]
tips += (["Lãi vay", "Trả nợ gốc", "Tỷ lệ ký quỹ Rtt"] if margin_on else []) + ["Tiền về cuối cùng"]
tips += ["Nếu không vay"] if compare is not None else []
hover_rule = alt.Chart(main).mark_rule(color=C["muted"], strokeWidth=1).encode(
    x=x, opacity=alt.condition(hover, alt.value(0.7), alt.value(0)),
    tooltip=[alt.Tooltip(f"{t}:N") for t in tips]).add_params(hover)
hover_dots = alt.Chart(data).mark_point(filled=True, size=80).encode(
    x=x, y=y, color=alt.Color("Đường:N", scale=alt.Scale(domain=names, range=[C["accent"], C["muted"]]),
                              legend=None)).transform_filter(hover)
zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=C["muted"], opacity=0.6).encode(y="y:Q")
marks = [{"x": (be / plan.buy_price - 1) * 100, "Mốc": f"Hòa vốn {vnd(be)} đ", "kind": "Hòa vốn"},
         {"x": change, "Mốc": f"Bạn chọn: bán {vnd(sell_price)} đ", "kind": "Bạn chọn"}]
if call_price:
    marks += [{"x": (call_price / plan.buy_price - 1) * 100, "Mốc": f"Call margin {vnd(call_price)} đ", "kind": "Call"},
              {"x": (liq_price / plan.buy_price - 1) * 100, "Mốc": f"Bán giải chấp {vnd(liq_price)} đ",
               "kind": "Giải chấp"}]
marks = pd.DataFrame([m for m in marks if -span <= m["x"] <= span])
kinds = ["Hòa vốn", "Bạn chọn", "Call", "Giải chấp"]
kind_colors = [C["warning"], C["accent2"], C["critical"], C["critical"]]
mark_rules = alt.Chart(marks).mark_rule(strokeDash=[4, 3], strokeWidth=1.5).encode(
    x="x:Q", color=alt.Color("kind:N", scale=alt.Scale(domain=kinds, range=kind_colors), legend=None),
    tooltip=[alt.Tooltip("Mốc:N")])
# Nhãn dọc chạy XUỐNG từ mép trên vùng vẽ (align="right" khi xoay 270°), không chĩa lên đè chú giải.
mark_text = alt.Chart(marks).mark_text(align="right", dx=-6, dy=-4, angle=270, fontSize=11, baseline="bottom").encode(
    x="x:Q", y=alt.value(6), text="Mốc:N",
    color=alt.Color("kind:N", scale=alt.Scale(domain=kinds, range=kind_colors), legend=None))
# Mỗi lớp giữ thang màu riêng (sửa 28/11/2026): gộp chung thì màu đường "Có vay"/"Không vay" lệch chú giải.
st.altair_chart((gain + loss + zero + line + mark_rules + mark_text + hover_rule + hover_dots)
                .resolve_scale(color="independent").properties(height=380), width="stretch")
st.caption("Vùng xanh: lãi, vùng đỏ: lỗ. Đường nét đứt màu cam là giá hòa vốn, xanh lam là mức bạn đang chọn"
           + (", đỏ là giá bị call / bán giải chấp. Đường xám là nếu chỉ dùng tiền của bạn, không vay."
              if margin_on else ".")
           + " Giá bán được làm tròn theo bước giá của sàn.")

# ----- Lãi vay theo thời gian giữ -----
if margin_on:
    panel_title("Giữ càng lâu, lãi vay càng nhiều", "rê chuột để xem lãi vay và giá hòa vốn theo số ngày giữ")
    days = list(range(min_days, max(120, hold) + 1))
    cost_rows = pd.DataFrame(what_if.interest_by_days(plan, days))
    cost_rows["Giữ"] = cost_rows["days"].map(lambda d: f"{d} ngày")
    cost_rows["Bán ngày"] = cost_rows["sell_day"].map(day_vi)
    cost_rows["Lãi vay"] = cost_rows["interest"].map(lambda v: f"{vnd(v)} đ")
    cost_rows["Giá hòa vốn"] = cost_rows.apply(lambda r: f"{vnd(r['break_even'])} đ ({pct(r['need_pct'])})", axis=1)
    cost_rows["Quá hạn"] = cost_rows["overdue"].map(lambda o: "có, lãi phần quá hạn ×1,5" if o else "không")
    hover2 = alt.selection_point(nearest=True, on="pointerover", fields=["days"], empty=False, clear="pointerout")
    xd = alt.X("days:Q", title="Số ngày giữ (ngày lịch)")
    area = alt.Chart(cost_rows).mark_area(color=C["series2"], opacity=0.2, interpolate="step-after").encode(
        x=xd, y=alt.Y("interest:Q", title="Lãi vay (đ)", axis=alt.Axis(format="~s")))
    curve = alt.Chart(cost_rows).mark_line(color=C["series2"], strokeWidth=2.5, interpolate="step-after").encode(
        x=xd, y="interest:Q")
    rule2 = alt.Chart(cost_rows).mark_rule(color=C["muted"]).encode(
        x=xd, opacity=alt.condition(hover2, alt.value(0.7), alt.value(0)),
        tooltip=["Giữ:N", "Bán ngày:N", "Lãi vay:N", "Giá hòa vốn:N", "Quá hạn:N"]).add_params(hover2)
    dot2 = alt.Chart(cost_rows).mark_point(filled=True, size=70, color=C["series2"]).encode(
        x=xd, y="interest:Q").transform_filter(hover2)
    refs = pd.DataFrame([{"x": hold, "t": f"Bạn chọn {hold} ngày", "c": "chon"},
                         {"x": policy.term_days, "t": "Khoản vay đến hạn (90 ngày)", "c": "han"}])
    ref_rules = alt.Chart(refs).mark_rule(strokeDash=[4, 3]).encode(
        x="x:Q", color=alt.Color("c:N", scale=alt.Scale(domain=["chon", "han"], range=[C["accent2"], C["critical"]]),
                                 legend=None))
    ref_text = alt.Chart(refs).mark_text(align="right", dx=-6, dy=-4, angle=270, fontSize=11, baseline="bottom").encode(
        x="x:Q", y=alt.value(6), text="t:N",
        color=alt.Color("c:N", scale=alt.Scale(domain=["chon", "han"], range=[C["accent2"], C["critical"]]), legend=None))
    st.altair_chart((area + curve + ref_rules + ref_text + rule2 + dot2).resolve_scale(color="independent")
                    .properties(height=260), width="stretch")
    st.caption("Lãi tính theo ngày lịch (cả thứ Bảy, Chủ nhật) tới ngày tiền bán về. Bán vào cuối tuần thì phải "
               "chờ thứ Hai nên đường đi theo bậc. Sau 90 ngày khoản vay quá hạn, lãi phần quá hạn tăng 1,5 lần.")

# ----- Bản đồ nhiệt -----
panel_title("Bản đồ nhiệt: giá bán × thời gian giữ", "mỗi ô là lãi/lỗ ròng; rê chuột vào ô để xem chi tiết")
heat_days = sorted({d for d in HEAT_DAYS if min_days <= d <= MAX_HOLD} | {min_days, hold})
heat_steps = [s for s in range(-span, span + 1) if s % (1 if span <= 10 else 2 if span <= 30 else 5) == 0]
heat_rows = []
for r in what_if.heatmap(plan, heat_steps, heat_days):
    heat_rows.append(r | tooltip_text(r, margin_on) | {"Giữ": f"{r['days']} ngày (bán {r['sell_day']:%d/%m})"})
heat = pd.DataFrame(heat_rows)
limit = max(1.0, float(heat["profit"].abs().max()))
rect = alt.Chart(heat).mark_rect(stroke="white", strokeWidth=0.5).encode(
    x=alt.X("step:O", title="Giá bán so với giá mua (%)", axis=alt.Axis(labelAngle=0, format="+d")),
    y=alt.Y("days:O", title="Số ngày giữ", sort="ascending"),
    color=alt.Color("profit:Q", title="Lãi/lỗ (đ)", scale=alt.Scale(
        domain=[-limit, 0, limit], range=[colors["down"], "#FFFFFF", colors["up"]]),
        legend=alt.Legend(format="~s", orient="right")),
    tooltip=[alt.Tooltip("Giữ:N")] + [alt.Tooltip(f"{t}:N") for t in tips if t != "Nếu không vay"])
chosen = pd.DataFrame([{"step": min(heat_steps, key=lambda s: abs(s - change)), "days": hold}])
frame = alt.Chart(chosen).mark_rect(fill=None, stroke=C["accent2"], strokeWidth=2.5).encode(
    x="step:O", y=alt.Y("days:O", sort="ascending"))
st.altair_chart((rect + frame).properties(height=34 * len(heat_days) + 40), width="stretch")
if margin_on:
    st.caption("Đọc theo cột: cùng một mức giá, giữ càng lâu thì lãi vay càng ăn mòn lợi nhuận. Ô viền xanh lam là "
               "kịch bản bạn đang chọn (gần nhất).")
else:
    st.caption("Không vay thì thời gian giữ không làm đổi lãi/lỗ (không có lãi vay), nên các hàng giống nhau. Bật margin "
               "để thấy giữ lâu tốn thêm bao nhiêu. Ô viền xanh lam là kịch bản bạn đang chọn (gần nhất).")

note("Đây là <b>máy tính giả định</b>: chỉ dùng số bạn nhập, không dự đoán giá, không đặt lệnh, không đổi tài khoản ảo. "
     "Bán một lần hết số cổ phiếu; không tính cổ tức, phí lưu ký." + (f"<br>{DISCLAIMER}" if margin_on else ""))
footer()
