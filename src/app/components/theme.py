"""Phần trang trí dùng chung, theo Dashboard của Đề án 5 (kiểu "financial terminal").

Màu nền/chữ/phông đặt trong .streamlit/config.toml (bản tối = màu Đề án 5, bản sáng cùng bộ nhấn).
CSS ở đây chỉ dùng lớp phủ trong suốt (rgba) và màu nhấn, nên đúng trên cả hai nền mà không cần
biết đang sáng hay tối. Riêng màu giá trên bảng giá đổi theo nền qua price_colors().
"""
from __future__ import annotations

import html

import streamlit as st

from src.app.components.price_board import colors_for

# Bảng màu nhấn của Đề án 5 (components/theme.py, biến C).
C = {
    "accent": "#7C6CF2", "accent2": "#33C2E8", "series1": "#4C8DF0", "series2": "#E0773A",
    "bid": "#1DB584", "ask": "#E8606A", "good": "#18B25C", "warning": "#F5B021",
    "critical": "#E5484D", "muted": "#7A8396",
}

MONO = "'JetBrains Mono', 'Cascadia Mono', Consolas, monospace"

_CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600&display=swap');
.stApp {{
  background-image: radial-gradient(1200px 600px at 10% -10%, rgba(124,108,242,0.10), transparent 60%),
                    radial-gradient(900px 500px at 100% 0%, rgba(51,194,232,0.07), transparent 60%);
}}
header[data-testid="stHeader"] {{ background: transparent; }}
/* Không làm mờ phần tử khi trang tự làm mới mỗi 5 giây -> không nhấp nháy */
[data-stale="true"], .stale-element, [data-testid="stElementContainer"][data-stale="true"] {{
  opacity: 1 !important; filter: none !important; transition: none !important; }}
.block-container {{ padding-top: 1.4rem; padding-bottom: 1.5rem; max-width: 1680px; }}
div[data-testid="stDataFrame"] {{ border-radius: 12px; overflow: hidden; }}

/* Thanh tiêu đề (gộp tên trang + trạng thái nguồn + đồng hồ) */
.sx-header {{ display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap;
  padding: 14px 18px; border-radius: 16px; border: 1px solid rgba(128,138,160,0.20);
  background: linear-gradient(120deg, rgba(124,108,242,0.16), rgba(51,194,232,0.06) 55%,
              rgba(128,138,160,0.05)); margin-bottom: 12px; }}
.sx-title {{ font-size: 22px; font-weight: 700; letter-spacing: -0.01em; }}
.sx-title span {{ opacity: .62; font-weight: 500; }}
.sx-sub {{ opacity: .62; font-size: 12.5px; margin-top: 2px; }}
.sx-right {{ display:flex; gap:10px; align-items:center; flex-wrap:wrap; }}
.sx-pill {{ display:inline-flex; align-items:center; gap:7px; padding: 5px 11px; border-radius: 999px;
  font-size: 12px; font-weight: 600; border: 1px solid rgba(128,138,160,0.22);
  background: rgba(128,138,160,0.10); }}
.sx-dot {{ width:8px; height:8px; border-radius:50%; display:inline-block; }}
.sx-dot.pulse {{ animation: sx-pulse 1.6s infinite; }}
@keyframes sx-pulse {{ 0% {{ box-shadow: 0 0 0 0 rgba(24,178,92,0.6); }}
  70% {{ box-shadow: 0 0 0 8px rgba(24,178,92,0); }} 100% {{ box-shadow: 0 0 0 0 rgba(24,178,92,0); }} }}
.sx-clock {{ font-family: {MONO}; opacity: .7; font-size: 12.5px; }}

/* Thẻ số liệu: vạch màu bên trái, số chữ đơn cách */
.sx-cards {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px;
  margin-bottom: 10px; }}
.sx-card {{ background: rgba(128,138,160,0.07); border: 1px solid rgba(128,138,160,0.18);
  border-radius: 14px; padding: 12px 14px; position: relative; overflow: hidden; }}
.sx-card::before {{ content:""; position:absolute; inset:0 auto 0 0; width:3px; background: var(--tone);
  opacity:.9; }}
.sx-card .lbl {{ opacity: .6; font-size: 11.5px; text-transform: uppercase; letter-spacing: .06em;
  font-weight: 600; }}
.sx-card .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; font-family: {MONO};
  letter-spacing: -0.02em; white-space: nowrap; }}
.sx-card .val small {{ font-size: 13px; opacity: .7; font-weight: 500; }}
.sx-card .sub {{ opacity: .8; font-size: 12px; margin-top: 2px; white-space: nowrap; overflow:hidden;
  text-overflow: ellipsis; }}
.sx-card .sub b {{ color: var(--tone); font-weight: 600; }}

/* Thẻ giới thiệu (chữ dài) */
.sx-feature {{ background: rgba(128,138,160,0.07); border: 1px solid rgba(128,138,160,0.18);
  border-radius: 14px; padding: 14px 16px 14px 18px; position: relative; overflow: hidden; height: 100%; }}
.sx-feature::before {{ content:""; position:absolute; inset:0 auto 0 0; width:3px; background: var(--tone); }}
.sx-feature .tag {{ color: var(--tone); font-size: 11px; font-weight: 700; letter-spacing: .08em;
  text-transform: uppercase; }}
.sx-feature h4 {{ margin: 4px 0 4px; font-size: 15px; font-weight: 600; padding: 0; }}
.sx-feature p {{ margin: 0; font-size: 13px; opacity: .75; line-height: 1.5; }}
.sx-grid {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px;
  margin: 4px 0 12px; }}

/* Tiêu đề khối và chú thích */
.sx-ph {{ margin: 2px 0 8px; font-size: 13.5px; font-weight: 600; }}
.sx-ph span {{ opacity: .6; font-weight: 400; font-size: 12px; }}
.sx-note {{ opacity: .7; font-size: 12px; line-height: 1.5; margin: 2px 0 10px; padding: 6px 10px;
  border-left: 2px solid rgba(128,138,160,0.35); background: rgba(128,138,160,0.05);
  border-radius: 0 8px 8px 0; }}
.sx-legend {{ display:flex; flex-wrap:wrap; gap: 4px 14px; font-size: 12px; opacity: .85; margin: 2px 0 8px; }}
.sx-legend span {{ display:inline-flex; align-items:center; gap:6px; }}
.sx-legend i {{ width: 10px; height: 10px; border-radius: 2px; display:inline-block; }}

/* Thanh bên */
.sx-brand {{ font-size: 20px; font-weight: 700; letter-spacing: -0.01em; margin: 0; }}
.sx-brand b {{ color: {C['accent']}; }}
.sx-brand-sub {{ font-size: 12px; opacity: .62; margin: 2px 0 6px; }}
.sx-side-note {{ font-size: 12px; opacity: .65; line-height: 1.5; }}
</style>
"""


_READABILITY_CSS = """
<style>
:root { --sx-scale: SCALE_VALUE; }
html { font-size: calc(16px * var(--sx-scale)); }
.stApp { font-variant-numeric: tabular-nums; }
.block-container { padding-top: 2.5rem; padding-bottom: 2rem; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] { gap: 1rem; }
/* Giữ kiểu terminal của Đề án 5, tăng độ phân cấp để đọc lâu không mỏi mắt. */
.sx-header { padding: 22px 24px; border-radius: 18px; margin-bottom: 4px;
  background: linear-gradient(115deg, rgba(124,108,242,.17), rgba(51,194,232,.055) 72%);
  box-shadow: 0 8px 28px rgba(0,0,0,.025); }
.sx-title { font-size: clamp(25px, 2.1vw, 32px); font-weight: 700;
  line-height: 1.3; letter-spacing: -.035em; }
.sx-title span { font-size: .52em; letter-spacing: .025em; opacity: .72;
  white-space: nowrap; vertical-align: middle; }
.sx-sub { font-size: calc(14px * var(--sx-scale)); line-height: 1.6;
  opacity: .78; max-width: 64ch; margin-top: 6px; }
.sx-right { gap: 8px; }
.sx-pill { font-size: calc(12px * var(--sx-scale)); padding: 6px 11px; }
.sx-clock { font-size: calc(12px * var(--sx-scale)); opacity: .82; width: 100%; text-align: right; }
.sx-cards { gap: 12px; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  margin: 2px 0 10px; }
.sx-card { padding: 17px 18px 16px; border-radius: 15px;
  background: linear-gradient(145deg, rgba(128,138,160,.09), rgba(128,138,160,.035));
  min-width: 0; }
.sx-card::before { width: 3px; }
.sx-card .lbl { font-size: calc(12px * var(--sx-scale)); opacity: .78;
  line-height: 1.5; letter-spacing: .055em; }
.sx-card .val { font-size: calc(27px * var(--sx-scale)); margin-top: 8px;
  font-weight: 600; line-height: 1.35; letter-spacing: -.035em; }
.sx-card .val small { font-size: calc(14px * var(--sx-scale)); }
.sx-card .sub { font-size: calc(12.5px * var(--sx-scale)); opacity: .85;
  line-height: 1.6; margin-top: 5px; white-space: normal; overflow: visible; text-overflow: clip; }
.sx-grid { grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 14px;
  margin: 4px 0 16px; }
.sx-feature { border-radius: 15px; padding: 20px 22px;
  background: linear-gradient(145deg, rgba(128,138,160,.08), rgba(128,138,160,.025)); }
.sx-feature .tag { font-size: calc(11px * var(--sx-scale)); letter-spacing: .09em;
  color: color-mix(in srgb, var(--tone) 60%, currentColor); }
.sx-card .sub b { color: color-mix(in srgb, var(--tone) 70%, currentColor); }
.sx-feature h4 { font-size: calc(18px * var(--sx-scale)); margin: 8px 0;
  line-height: 1.45; letter-spacing: -.025em; }
.sx-feature p { font-size: calc(14px * var(--sx-scale)); opacity: .85; line-height: 1.75; }
.sx-ph { font-size: calc(16px * var(--sx-scale)); font-weight: 650;
  margin: 14px 0 10px; letter-spacing: -.015em; line-height: 1.5; }
.sx-ph span { font-size: calc(12px * var(--sx-scale)); opacity: .76;
  letter-spacing: 0; }
.sx-note { font-size: calc(12.5px * var(--sx-scale)); opacity: .85;
  line-height: 1.75; padding: 9px 12px; margin: 6px 0 8px; }
.sx-legend { font-size: calc(12px * var(--sx-scale)); gap: 8px 18px;
  padding: 3px 0 8px; }
[data-testid="stVerticalBlockBorderWrapper"] { border-radius: 16px; }
[data-testid="stDataFrame"] { border: 1px solid rgba(128,138,160,.16); border-radius: 12px; }
[data-testid="stAlert"] { border-radius: 12px; }
[data-testid="stCaptionContainer"] p { font-size: .8rem; line-height: 1.65; opacity: .94; }
/* Nhãn và vùng thao tác đủ lớn, chỉ số và giá vẫn dùng chữ đơn cách. */
[data-testid="stWidgetLabel"] p { font-size: .88rem; font-weight: 550; }
[data-baseweb="input"], [data-baseweb="select"] > div { border-radius: 10px; }
[data-testid="stPageLink"] a { border: 1px solid rgba(124,108,242,.28);
  background: rgba(124,108,242,.09); border-radius: 11px;
  padding: 12px 16px; min-height: 46px; font-weight: 600; }
[data-testid="stPageLink"] a:hover { background: rgba(124,108,242,.15); }
[data-testid="stSidebar"] .sx-brand { font-size: 25px; letter-spacing: -.045em; }
[data-testid="stSidebar"] .sx-brand-sub { font-size: 13px; line-height: 1.6; opacity: .8;
  margin: 5px 0 18px; }
.sx-side-note { font-size: 12.5px; line-height: 1.75; opacity: .8; }
[data-testid="stSidebarNav"] { padding-top: 1rem; }
[data-testid="stSidebarNav"] a { border-radius: 10px; min-height: 42px; }
[data-testid="stSidebarNav"] a[aria-current="page"] { background: rgba(124,108,242,.14);
  box-shadow: inset 3px 0 0 #7C6CF2; }
/* Nhóm 5 chỉ số: 3 + 2 cân hàng ở cửa sổ vừa, tránh một thẻ nằm lẻ. */
@media (min-width: 901px) and (max-width: 1450px) {
  .sx-cards:has(> .sx-card:nth-child(5):last-child) { grid-template-columns: repeat(6,minmax(0,1fr)); }
  .sx-cards:has(> .sx-card:nth-child(5):last-child) > .sx-card { grid-column: span 2; }
  .sx-cards:has(> .sx-card:nth-child(5):last-child) > .sx-card:nth-child(n+4) { grid-column: span 3; }
}
@media (max-width: 900px) {
  .sx-header { padding: 18px; gap: 14px; }
  .sx-right { justify-content: flex-start; }
  .sx-clock { text-align: left; }
  .sx-cards { grid-template-columns: repeat(2, minmax(0,1fr)); }
  .sx-cards:has(> .sx-card:nth-child(5):last-child) > .sx-card:last-child { grid-column: 1 / -1; }
  .sx-card .val { font-size: calc(23px * var(--sx-scale)); }
}
@media (max-width: 560px) {
  .block-container { padding: 3rem 1rem 1rem; }
  .sx-title { font-size: 25px; }
  .sx-title span { display: block; margin-top: 5px; }
  .sx-grid { grid-template-columns: minmax(0,1fr); }
  .sx-card { padding: 14px 12px; }
  .sx-card .sub { white-space: normal; }
}
@media (prefers-reduced-motion: reduce) {
  .sx-dot.pulse { animation: none; }
}
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)
    # Chỉ đổi cách trình bày; tùy chọn được giữ riêng trong phiên của người dùng.
    scale = "1.12" if st.session_state.get("ui_text_size") == "Dễ đọc" else "1"
    st.markdown(_READABILITY_CSS.replace("SCALE_VALUE", scale), unsafe_allow_html=True)


def price_colors() -> dict[str, str]:
    """Bộ màu giá hợp với nền hiện tại (Streamlit báo sáng/tối; chưa rõ thì dùng bộ trung gian)."""
    try:
        theme_type = st.context.theme.type
    except Exception:  # bản Streamlit cũ hoặc chạy ngoài trình duyệt
        theme_type = None
    return colors_for(theme_type)


def pill(label: str, color: str, pulse: bool = False) -> str:
    """Nhãn tròn có chấm màu; pulse=True thì chấm tỏa sáng (đang nhận dữ liệu)."""
    cls = "sx-dot pulse" if pulse else "sx-dot"
    return (f"<span class='sx-pill'><span class='{cls}' style='background:{color}'></span>"
            f"{html.escape(label)}</span>")


def header_html(title: str, subtitle: str, right: str = "", context: str = "") -> str:
    ctx = f" <span>· {html.escape(context)}</span>" if context else ""
    return (f"<div class='sx-header'><div><div class='sx-title'>{html.escape(title)}{ctx}</div>"
            f"<div class='sx-sub'>{html.escape(subtitle)}</div></div>"
            f"<div class='sx-right'>{right}</div></div>")


def card_html(label: str, value: str, sub: str = "", tone: str = C["series1"]) -> str:
    """value và sub là HTML đã chuẩn bị (có thể chứa <small>, <b>)."""
    return (f"<div class='sx-card' style='--tone:{tone}'><div class='lbl'>{html.escape(label)}</div>"
            f"<div class='val'>{value}</div><div class='sub'>{sub or '&nbsp;'}</div></div>")


def cards(items: list[str]) -> None:
    st.markdown(f"<div class='sx-cards'>{''.join(items)}</div>", unsafe_allow_html=True)


def features(items: list[tuple[str, str, str, str]]) -> None:
    """Lưới thẻ giới thiệu: (nhãn nhỏ, tiêu đề, mô tả, màu nhấn)."""
    parts = [f"<div class='sx-feature' style='--tone:{tone}'><div class='tag'>{html.escape(tag)}</div>"
             f"<h4>{html.escape(title)}</h4><p>{html.escape(text)}</p></div>"
             for tag, title, text, tone in items]
    st.markdown(f"<div class='sx-grid'>{''.join(parts)}</div>", unsafe_allow_html=True)


def panel_title(title: str, hint: str = "") -> None:
    extra = f" <span>· {html.escape(hint)}</span>" if hint else ""
    st.markdown(f"<div class='sx-ph'>{html.escape(title)}{extra}</div>", unsafe_allow_html=True)


def note(text: str) -> None:
    st.markdown(f"<div class='sx-note'>{text}</div>", unsafe_allow_html=True)


def legend(items: list[tuple[str, str | None]]) -> None:
    """Chú thích màu; màu None thì chỉ hiện chữ."""
    spans = "".join(
        f"<span>{'' if c is None else f'<i style=background:{c}></i>'}{html.escape(t)}</span>"
        for t, c in items)
    st.markdown(f"<div class='sx-legend'>{spans}</div>", unsafe_allow_html=True)
