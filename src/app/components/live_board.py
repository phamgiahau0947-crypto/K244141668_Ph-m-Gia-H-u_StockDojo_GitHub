"""Khuôn bảng điện trực tiếp (live_board.html): điền hai bộ màu sáng/tối và cổng dịch vụ.

Bảng nhận CẢ HAI bộ màu; script trong bảng đọc nền thật của trang Streamlit để chọn, nên đổi
sáng/tối ở menu ⋮ thì bảng đổi theo ngay. `theme_type` chỉ là lựa chọn dự phòng khi không đọc
được trang cha.
"""
from __future__ import annotations

from pathlib import Path

from src.app.components.price_board import PALETTES

TEMPLATE = Path(__file__).with_name("live_board.html")
# Màu nền theo .streamlit/config.toml ([theme.dark] / [theme.light]).
SURFACES = {
    "dark": {"BG": "#0A0D14", "PANEL": "#11151F", "LINE": "#1E2432", "TEXT": "#ECEEF3",
             "MUTED": "#8C95A8", "HEAD": "#161B27", "HOVER": "rgba(255,255,255,.04)"},
    "light": {"BG": "#F4F6FA", "PANEL": "#FFFFFF", "LINE": "#E3E7EF", "TEXT": "#141824",
              "MUTED": "#5A6478", "HEAD": "#EEF1F7", "HOVER": "rgba(0,0,0,.035)"},
}


def _theme_values(theme: str) -> dict[str, str]:
    colors = PALETTES[theme]
    values = dict(SURFACES[theme])
    values.update({"CE": colors["ceiling"], "FL": colors["floor"], "REF": colors["ref"],
                   "UP": colors["up"], "DOWN": colors["down"]})
    return values


def board_html(theme_type: str | None, port: int, mode: str = "live") -> str:
    """mode: "live" (dịch vụ xem trực tiếp) hoặc "replay" (phòng phát lại, hiện thanh điều khiển)."""
    page = TEMPLATE.read_text(encoding="utf-8")
    values = {"PORT": str(int(port)), "MODE": "replay" if mode == "replay" else "live",
              "THEME": theme_type if theme_type in SURFACES else "auto",
              # màu dùng cho khung hình đầu tiên, trước khi script đọc được nền trang
              "INIT": theme_type if theme_type in SURFACES else "dark"}
    for prefix, theme in (("D_", "dark"), ("L_", "light")):
        values.update({prefix + key: value for key, value in _theme_values(theme).items()})
    # Thay khóa dài trước để "__D_BG__" không bị khóa ngắn nào chen vào.
    for key in sorted(values, key=len, reverse=True):
        page = page.replace(f"__{key}__", values[key])
    return page
