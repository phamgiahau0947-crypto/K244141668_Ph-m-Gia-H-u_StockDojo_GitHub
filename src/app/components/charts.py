"""Biểu đồ dùng chung cho tab Tài sản và Hiệu quả đầu tư: vòng tròn tỷ trọng, ô số ẩn được.

Màu phân loại: 6 màu cố định theo thứ tự (không xoay vòng), đã kiểm tra bằng bộ kiểm tra bảng màu (độ sáng,
độ bão hòa, phân biệt với người mù màu đỏ–lục/lam–vàng, tương phản) trên nền sáng và tối, 19/11/2026.
Mục thứ 7 trở đi gộp thành "Khác" (xám). Không dùng xanh/đỏ để chỉ một mã vì trên app xanh/đỏ là tăng/giảm.
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src.app.components.theme import C

CATEGORICAL = ("#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#9085e9")
OTHER = "Khác"
OTHER_COLOR = C["muted"]
HIDDEN = "******"
# Chữ giữa vòng tròn không có nền riêng nên phải tự chọn theo sáng/tối (khớp .streamlit/config.toml);
# Altair mặc định vẽ đen, gần như chìm trên nền tối. Chưa rõ nền (hiếm) thì dùng màu trung gian.
_TEXT_COLOR = {"dark": "#ECEEF3", "light": "#141824"}


def _text_color() -> str:
    try:
        return _TEXT_COLOR.get(st.context.theme.type, C["muted"])
    except Exception:  # pylint: disable=broad-exception-caught  # bản Streamlit cũ hoặc ngoài trình duyệt
        return C["muted"]


def fold(items: list[tuple[str, float]], keep: int = len(CATEGORICAL)) -> list[tuple[str, float]]:
    """Giữ `keep` mục lớn nhất (theo thứ tự đầu vào nếu đã sắp), phần còn lại gộp thành "Khác"."""
    items = [(n, float(v)) for n, v in items if v and v > 0]
    items.sort(key=lambda x: -x[1])
    if len(items) <= keep:
        return items
    head, tail = items[:keep - 1], items[keep - 1:]
    return head + [(OTHER, sum(v for _, v in tail))]


def colors_for(names: list[str]) -> list[str]:
    out, i = [], 0
    for n in names:
        if n == OTHER:
            out.append(OTHER_COLOR)
        else:
            out.append(CATEGORICAL[i % len(CATEGORICAL)])
            i += 1
    return out


def donut(items: list[tuple[str, float]], center: str, center_sub: str = "", *, hidden: bool = False,
          size: int = 240, value_title: str = "Giá trị (đ)", fmt: str = ",.0f") -> alt.LayerChart | None:
    """Vòng tròn tỷ trọng; giữa vòng ghi `center` (dòng lớn) và `center_sub`. hidden=True: không lộ số tiền
    trong chú thích rê chuột (chỉ còn %)."""
    items = fold(items)
    if not items:
        return None
    total = sum(v for _, v in items)
    names = [n for n, _ in items]
    frame = pd.DataFrame([{"Mục": n, "Giá trị": v, "Tỷ trọng": v / total, "Thứ tự": i}
                          for i, (n, v) in enumerate(items)])
    tooltip = [alt.Tooltip("Mục:N"), alt.Tooltip("Tỷ trọng:Q", format=".1%")]
    if not hidden:
        tooltip.insert(1, alt.Tooltip("Giá trị:Q", format=fmt, title=value_title))
    radius = size // 2 - 6
    arcs = alt.Chart(frame).mark_arc(innerRadius=int(radius * 0.66), outerRadius=radius, padAngle=0.012,
                                     cornerRadius=3, stroke=None).encode(
        theta=alt.Theta("Giá trị:Q", stack=True),
        order=alt.Order("Thứ tự:Q"),
        color=alt.Color("Mục:N", scale=alt.Scale(domain=names, range=colors_for(names)), legend=None),
        tooltip=tooltip)
    text_color = _text_color()
    big = alt.Chart(pd.DataFrame({"t": [center]})).mark_text(
        fontSize=17, fontWeight=700, dy=-8 if center_sub else 0, color=text_color).encode(text="t:N")
    layers = [arcs, big]
    if center_sub:
        layers.append(alt.Chart(pd.DataFrame({"t": [center_sub]})).mark_text(
            fontSize=12, dy=12, opacity=0.8, color=text_color).encode(text="t:N"))
    return alt.layer(*layers).properties(width=size, height=size).configure_view(stroke=None)


def legend_rows(items: list[tuple[str, float]], *, hidden: bool = False,
                money=None) -> tuple[pd.DataFrame, list[str]]:
    """Bảng chú thích đi cùng vòng tròn: màu (chấm), mục, giá trị, tỷ trọng. Cùng thứ tự gộp như donut()."""
    items = fold(items)
    total = sum(v for _, v in items) or 1
    names = [n for n, _ in items]
    return pd.DataFrame([{"": "●", "Mục": n, "Giá trị": HIDDEN if hidden else (money(v) if money else v),
                          "Tỷ trọng": v / total} for n, v in items]), colors_for(names)


def legend_table(st, items: list[tuple[str, float]], *, hidden: bool = False, money=None) -> None:
    frame, colors = legend_rows(items, hidden=hidden, money=money)
    if frame.empty:
        return
    styled = frame.style.apply(lambda _col: [f"color: {c}; font-size: 18px" for c in colors], subset=[""])
    st.dataframe(styled, hide_index=True, width="stretch", column_config={
        "": st.column_config.TextColumn(width=28),
        "Tỷ trọng": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent")})
