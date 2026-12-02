"""Dữ liệu MẪU để phát triển giao diện khi chưa có dữ liệu thật.

Giá được sinh ngẫu nhiên có hạt giống cố định (cùng hạt giống thì cùng kết quả), nằm đúng
biên độ và bước giá của từng sàn. KHÔNG phải giá thị trường thật; giao diện luôn gắn nhãn
"dữ liệu mẫu" khi dùng nguồn này (đề Mục 13: phải công bố rõ dữ liệu mô phỏng).

Bước giá và biên độ ở đây là bản tạm theo docs/quy_tac_giao_dich.md, chỉ để sinh mẫu.
Bộ quy định chính thức nằm ở src/finance/rules.py. Lớp data không được gọi finance,
nên phần mẫu này tự giữ bảng bước giá/biên độ tạm.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from src.data.schema import (
    VN_TZ,
    DailyInfo,
    Exchange,
    ForeignFlow,
    IndexSnapshot,
    PriceLevel,
    Quote,
    SymbolSnapshot,
    Trade,
)

_BANDS = {Exchange.HOSE: 0.07, Exchange.HNX: 0.10, Exchange.UPCOM: 0.15}

# (mã, sàn, giá tham chiếu gần đúng). Mã có thật nhưng giá là giá mẫu.
_UNIVERSE = [
    ("SSI", Exchange.HOSE, 20_400),
    ("HPG", Exchange.HOSE, 27_350),
    ("VCB", Exchange.HOSE, 61_800),
    ("FPT", Exchange.HOSE, 118_500),
    ("MWG", Exchange.HOSE, 63_200),
    ("SHS", Exchange.HNX, 13_900),
    ("PVS", Exchange.HNX, 33_600),
    ("IDC", Exchange.HNX, 41_200),
    ("BSR", Exchange.UPCOM, 21_700),
    ("ACV", Exchange.UPCOM, 95_400),
    ("VEA", Exchange.UPCOM, 39_800),
]

_INDICES = [("VNINDEX", 1_645.0), ("VN30", 1_772.0), ("HNXINDEX", 228.0), ("UPCOMINDEX", 101.5)]


def demo_tick(exchange: Exchange, price: int) -> int:
    if exchange is not Exchange.HOSE:
        return 100
    if price < 10_000:
        return 10
    if price < 50_000:
        return 50
    return 100


def _round_to_tick(exchange: Exchange, price: float, up: bool) -> int:
    tick = demo_tick(exchange, int(price))
    steps = price / tick
    steps = int(steps) if not up else -int(-steps // 1)
    return int(steps * tick)


def demo_session_time(day: date | None = None) -> datetime:
    day = day or datetime.now(VN_TZ).date()
    return datetime.combine(day, time(10, 15), tzinfo=VN_TZ)


def _snapshot(rng: random.Random, symbol: str, exchange: Exchange, base: int,
              moment: datetime) -> SymbolSnapshot:
    ref = _round_to_tick(exchange, base, up=False)
    band = _BANDS[exchange]
    ceiling = _round_to_tick(exchange, ref * (1 + band), up=False)
    floor = _round_to_tick(exchange, ref * (1 - band), up=True)
    info = DailyInfo(symbol, exchange, moment.date(), ref, ceiling, floor, source="demo")

    # Giá khớp gần nhất lệch tối đa 60% biên độ so với tham chiếu.
    last = _round_to_tick(exchange, ref * (1 + rng.uniform(-0.6, 0.6) * band), up=False)
    last = min(max(last, floor), ceiling)
    tick = demo_tick(exchange, last)
    bids = tuple(
        PriceLevel(last - i * tick, rng.randrange(1, 300) * 100)
        for i in range(3) if last - i * tick >= floor
    )
    asks = tuple(
        PriceLevel(last + (i + 1) * tick, rng.randrange(1, 300) * 100)
        for i in range(3) if last + (i + 1) * tick <= ceiling
    )
    volume = rng.randrange(50, 20_000) * 100
    open_price = min(max(_round_to_tick(exchange, ref * (1 + rng.uniform(-0.3, 0.3) * band),
                                        up=False), floor), ceiling)
    high = max(open_price, last, bids[0].price if bids else last)
    low = min(open_price, last)
    buy_value = rng.randrange(0, 50) * 100 * last
    sell_value = rng.randrange(0, 50) * 100 * last
    return SymbolSnapshot(
        symbol=symbol,
        exchange=exchange,
        info=info,
        quote=Quote(symbol, moment, bids=bids, asks=asks, source="demo"),
        last_trade=Trade(symbol, moment, last, rng.randrange(1, 50) * 100, volume, source="demo"),
        foreign=ForeignFlow(symbol, moment, buy_value // last, sell_value // last,
                            buy_value, sell_value, source="demo"),
        open_price=open_price,
        high_price=high,
        low_price=low,
        total_volume=volume,
        total_value=volume * last,
        updated_at=moment,
    )


def demo_snapshots(seed: int = 9, day: date | None = None) -> list[SymbolSnapshot]:
    rng = random.Random(seed)
    moment = demo_session_time(day)
    return [_snapshot(rng, s, e, b, moment) for s, e, b in _UNIVERSE]


def demo_indices(seed: int = 9, day: date | None = None) -> list[IndexSnapshot]:
    rng = random.Random(seed + 1)
    moment = demo_session_time(day)
    result = []
    for code, base in _INDICES:
        change = round(base * rng.uniform(-0.015, 0.015), 2)
        advances, declines = rng.randrange(50, 250), rng.randrange(50, 250)
        result.append(IndexSnapshot(
            code=code, time=moment, value=round(base + change, 2), change=change,
            change_percent=round(change / base * 100, 2), advances=advances,
            declines=declines, no_change=rng.randrange(20, 80), ceilings=rng.randrange(0, 10),
            floors=rng.randrange(0, 10), total_volume=rng.randrange(200, 900) * 1_000_000,
            total_value=rng.randrange(8, 25) * 1_000_000_000_000, source="demo",
        ))
    return result


def demo_history(snapshot: SymbolSnapshot, points: int = 60, seed: int = 9
                 ) -> list[tuple[datetime, int]]:
    """Chuỗi giá mẫu trong phiên, kết thúc ở giá khớp gần nhất. Dùng cho biểu đồ mẫu."""
    if snapshot.info is None or snapshot.last_price is None:
        return []
    rng = random.Random(f"{seed}-{snapshot.symbol}")
    info = snapshot.info
    end = snapshot.updated_at or demo_session_time()
    prices = [snapshot.last_price]
    for _ in range(points - 1):
        step = demo_tick(snapshot.exchange, prices[-1]) * rng.choice((-2, -1, 0, 0, 1, 2))
        prices.append(min(max(prices[-1] + step, info.floor), info.ceiling))
    prices.reverse()
    return [(end - timedelta(minutes=points - 1 - i), price) for i, price in enumerate(prices)]
