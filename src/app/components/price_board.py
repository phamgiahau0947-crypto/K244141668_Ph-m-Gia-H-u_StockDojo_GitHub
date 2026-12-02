"""Phần tính toán của bảng giá, tách khỏi Streamlit để kiểm thử được.

Quy ước bảng giá Việt Nam: giá hiển thị theo NGHÌN đồng (20.40 = 20.400 đồng), khối lượng
theo cổ phiếu. Màu: tím = trần, xanh lam = sàn, vàng = tham chiếu, xanh lá = tăng, đỏ = giảm.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from src.data.schema import DailyInfo, Exchange, SymbolSnapshot

LEVELS = 3  # số mức giá mua/bán hiện trên bảng (SSI gửi 10 mức, bảng hiện 3 mức tốt nhất)

# Màu theo nền: nền tối dùng màu sáng hơn, nền sáng dùng màu đậm hơn để chữ luôn dễ đọc.
# "default" là bộ trung gian, dùng khi chưa biết giao diện đang sáng hay tối.
# Tăng/giảm theo màu mua/bán của Đề án 5 (#1DB584 / #E8606A); trần tím, sàn cyan, tham chiếu vàng.
PALETTES = {
    "dark": {"ceiling": "#B78CFF", "floor": "#33C2E8", "ref": "#F5B021",
             "up": "#1DB584", "down": "#E8606A"},
    "light": {"ceiling": "#7C3AED", "floor": "#0B87B0", "ref": "#B7791F",
              "up": "#0F8A60", "down": "#D03A47"},
    "default": {"ceiling": "#9B6CF0", "floor": "#1AA6CC", "ref": "#D9960F",
                "up": "#16A273", "down": "#DE4D58"},
}
COLORS = PALETTES["default"]


def colors_for(theme_type: str | None) -> dict[str, str]:
    return PALETTES.get(theme_type or "default", PALETTES["default"])
COLOR_MEANING = {
    "ceiling": "Trần", "floor": "Sàn", "ref": "Tham chiếu", "up": "Tăng", "down": "Giảm",
}


def parse_query(query: str) -> list[str]:
    """Tách ô tìm kiếm thành các mã: chấp nhận dấu phẩy, khoảng trắng, chữ thường."""
    return [part for part in re.split(r"[\s,;]+", query.upper()) if part]


def filter_snapshots(snapshots: Iterable[SymbolSnapshot], exchanges: Iterable[Exchange],
                     query: str = "") -> list[SymbolSnapshot]:
    """Lọc theo sàn và mã. Mã khớp theo phần đầu (gõ "VC" ra VCB). Kết quả xếp theo mã."""
    allowed = set(exchanges)
    codes = parse_query(query)
    result = [s for s in snapshots if s.exchange in allowed
              and (not codes or any(s.symbol.startswith(code) for code in codes))]
    return sorted(result, key=lambda s: s.symbol)


def price_tone(price: int | None, info: DailyInfo | None) -> str | None:
    """Loại màu của một mức giá so với trần/sàn/tham chiếu của ngày."""
    if price is None or info is None:
        return None
    if price >= info.ceiling:
        return "ceiling"
    if price <= info.floor:
        return "floor"
    if price == info.ref_price:
        return "ref"
    return "up" if price > info.ref_price else "down"


def thousand(price: int | None) -> float | None:
    """Đổi đồng sang nghìn đồng để hiển thị (không dùng để tính toán)."""
    return None if price is None else price / 1000


@dataclass(frozen=True)
class BoardRow:
    values: dict[str, object]  # tên cột -> giá trị hiển thị
    tones: dict[str, str]  # tên cột -> loại màu


def _level_columns(side: str) -> list[tuple[str, str]]:
    """Cột (giá, KL) của một bên. Bên mua: mức 3 → 1 (sát giá khớp ở giữa); bên bán: 1 → 3."""
    order = range(LEVELS, 0, -1) if side == "Mua" else range(1, LEVELS + 1)
    return [(f"{side} G{i}", f"{side} KL{i}") for i in order]


# Cột giá (nghìn đồng, 2 số lẻ) và cột khối lượng (số nguyên) để trang định dạng hiển thị.
PRICE_COLUMNS = ["TC", "Trần", "Sàn",
                 *[pair[0] for pair in _level_columns("Mua")],
                 "Khớp", "+/-",
                 *[pair[0] for pair in _level_columns("Bán")],
                 "Mở", "Cao", "Thấp"]
VOLUME_COLUMNS = [*[pair[1] for pair in _level_columns("Mua")], "KL khớp",
                  *[pair[1] for pair in _level_columns("Bán")], "Tổng KL", "NN mua", "NN bán"]


def board_row(snap: SymbolSnapshot) -> BoardRow:
    info = snap.info
    values: dict[str, object] = {
        "Mã": snap.symbol,
        "Sàn GD": snap.exchange.value,
        "TC": thousand(info.ref_price if info else None),
        "Trần": thousand(info.ceiling if info else None),
        "Sàn": thousand(info.floor if info else None),
    }
    tones: dict[str, str] = {"TC": "ref", "Trần": "ceiling", "Sàn": "floor"}

    def put(column: str, price: int | None) -> None:
        values[column] = thousand(price)
        tone = price_tone(price, info)
        if tone:
            tones[column] = tone

    quote = snap.quote
    for side, levels in (("Mua", quote.bids if quote else ()), ("Bán", quote.asks if quote else ())):
        for i, (price_col, volume_col) in enumerate(sorted(_level_columns(side)), start=1):
            level = levels[i - 1] if len(levels) >= i else None
            put(price_col, level.price if level else None)
            values[volume_col] = level.volume if level else None
            if level and price_col in tones:
                tones[volume_col] = tones[price_col]

    trade = snap.last_trade
    put("Khớp", trade.price if trade else None)
    values["KL khớp"] = trade.volume if trade else None
    values["+/-"] = None if snap.change is None else snap.change / 1000
    values["%"] = None if snap.change_percent is None else round(snap.change_percent, 2)
    if "Khớp" in tones:
        for column in ("KL khớp", "+/-", "%", "Mã"):
            tones[column] = tones["Khớp"]
    put("Mở", snap.open_price)
    put("Cao", snap.high_price)
    put("Thấp", snap.low_price)
    values["Tổng KL"] = snap.total_volume
    values["NN mua"] = snap.foreign.buy_volume if snap.foreign else None
    values["NN bán"] = snap.foreign.sell_volume if snap.foreign else None
    return BoardRow(values, tones)


def column_order() -> list[str]:
    buy, sell = _level_columns("Mua"), _level_columns("Bán")
    return ["Mã", "Sàn GD", "TC", "Trần", "Sàn",
            *[c for pair in buy for c in pair],
            "Khớp", "KL khớp", "+/-", "%",
            *[c for pair in sell for c in pair],
            "Mở", "Cao", "Thấp", "Tổng KL", "NN mua", "NN bán"]


@dataclass(frozen=True)
class Breadth:
    """Độ rộng thị trường của nhóm mã đang lọc."""

    total: int
    up: int
    down: int
    unchanged: int
    ceiling: int
    floor: int
    no_trade: int
    total_value: int  # đồng


def breadth(snapshots: Iterable[SymbolSnapshot]) -> Breadth:
    up = down = unchanged = ceiling = floor = no_trade = value = total = 0
    for snap in snapshots:
        total += 1
        value += snap.total_value or 0
        tone = price_tone(snap.last_price, snap.info)
        if tone is None:
            no_trade += 1
        elif tone == "ceiling":
            ceiling += 1
            up += 1
        elif tone == "floor":
            floor += 1
            down += 1
        elif tone == "ref":
            unchanged += 1
        elif tone == "up":
            up += 1
        else:
            down += 1
    return Breadth(total, up, down, unchanged, ceiling, floor, no_trade, value)
