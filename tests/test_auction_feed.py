"""Nhận ra kết quả đợt định kỳ từ luồng lần khớp, và nối vào bàn giao dịch giả lập.

Khung tin dựng theo đúng dạng SSI thật 09/11/2026 (giờ sàn 09:15:00.031 chung cho cả sàn);
giá và khối lượng là số mẫu, không phải dữ liệu thị trường thật.
"""
from datetime import datetime, timedelta

import pytest

from src.app.auction_feed import AuctionFeed
from src.app.trading_desk import TradingDesk
from src.data.schema import VN_TZ, Exchange, Session, Trade
from src.ssi_api.normalize import SsiNormalizer

DAY = datetime(2026, 11, 9, tzinfo=VN_TZ).date()
MASTER = [{"board": "HOSE", "symbol": s, "tradingDate": "2026/11/09", "ceiling": 21800,
           "floor": 19000, "refPrice": 20400} for s in ("SSI", "HPG", "VNM", "FPT")] + [
          {"board": "HNX", "symbol": s, "tradingDate": "2026/11/09", "ceiling": 14800,
           "floor": 12200, "refPrice": 13500} for s in ("SHS", "CEO", "MBS", "PVS")]


def vn(h, m, s=0, ms=0):
    return datetime(2026, 11, 9, h, m, s, ms * 1000, tzinfo=VN_TZ)


def trade(symbol, stamp, price, qty, cum=None):
    return Trade(symbol, stamp, price, qty, cum, "B", "ssi")


# ----------------------------- AuctionFeed -----------------------------

def test_shared_stamp_of_three_symbols_is_the_auction_and_single_stamp_is_not():
    feed = AuctionFeed()
    recv = vn(9, 15, 4)
    out = []
    # VNM khớp liên tục sớm 09:15:00.133 (một mình một giờ): không phải kết quả đợt
    out += feed.feed(trade("VNM", vn(9, 15, 0, 133), 20500, 100), Exchange.HOSE, recv)
    for sym in ("SSI", "HPG", "FPT"):
        out += feed.feed(trade(sym, vn(9, 15, 0, 31), 20600, 1700), Exchange.HOSE, recv)
        out += feed.feed(trade(sym, vn(9, 15, 0, 31), 20600, 300), Exchange.HOSE, recv)
    assert out == []                          # loạt chưa đủ: chờ tin tiếp hoặc 2 giây yên
    done = feed.flush(recv + timedelta(seconds=2))
    assert sorted((r.symbol, r.price, r.volume) for r in done) == [
        ("FPT", 20600, 2000), ("HPG", 20600, 2000), ("SSI", 20600, 2000)]
    assert all(r.session == Session.ATO and r.time == vn(9, 15, 0, 31) for r in done)
    assert not feed.resolved("VNM", Session.ATO)


def test_next_continuous_trade_closes_the_batch_immediately():
    feed = AuctionFeed()
    recv = vn(9, 15, 4)
    for sym in ("SSI", "HPG", "FPT"):
        feed.feed(trade(sym, vn(9, 15, 0, 31), 20600, 500), Exchange.HOSE, recv)
    out = feed.feed(trade("SSI", vn(9, 15, 1, 200), 20650, 100), Exchange.HOSE, recv)
    assert [(r.symbol, r.volume) for r in out] == [("SSI", 500)]


def test_hnx_has_no_ato_and_plo_uses_closing_price_after_atc():
    feed = AuctionFeed()
    recv = vn(14, 45, 5)
    assert feed.feed(trade("SHS", vn(9, 15, 0, 31), 13500, 100), Exchange.HNX, vn(9, 15, 3)) == []
    feed.feed(trade("SHS", vn(14, 29), 13600, 100), Exchange.HNX, vn(14, 29))
    for sym in ("SHS", "CEO", "MBS"):
        feed.feed(trade(sym, vn(14, 45, 0, 40), 13700, 1000), Exchange.HNX, recv)
    feed.flush(recv + timedelta(seconds=3))
    assert feed.closing_price("SHS") == 13700
    plo = feed.feed(trade("SHS", vn(14, 55), 13700, 300), Exchange.HNX, vn(14, 55, 3))
    assert [(r.session, r.price, r.volume) for r in plo] == [(Session.PLO, 13700, 300)]
    assert feed.feed(trade("SHS", vn(14, 56), 13800, 300), Exchange.HNX, vn(14, 56, 3)) == []


def test_closing_price_falls_back_to_last_continuous_trade_when_atc_has_no_match():
    feed = AuctionFeed()
    feed.feed(trade("PVS", vn(14, 20), 13900, 100), Exchange.HNX, vn(14, 20))
    assert feed.closing_price("PVS") is None    # chưa biết ATC có khớp hay không
    feed.mark_resolved("PVS", Session.ATC)
    assert feed.closing_price("PVS") == 13900


# ----------------------------- bàn giao dịch -----------------------------

class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Market:
    def __init__(self, clock):
        self.clock = clock
        self.norm = SsiNormalizer(DAY)
        self.norm.load_masterdata(MASTER)
        self.sessions = {Exchange.HOSE: Session.ATO, Exchange.HNX: Session.CONTINUOUS}

    def snapshot(self, symbol):
        return self.norm.snapshot(symbol)

    def session(self, exchange):
        return self.sessions.get(exchange)

    def is_live(self):
        return True

    def book(self, symbol, bids, asks):
        stamp = self.clock().strftime("%Y/%m/%d %H:%M:%S")
        self.norm.feed({"topic": f"quote.{symbol}", "data": {
            "s": symbol, "t": stamp, "bids": [[str(p), str(v)] for p, v in bids],
            "asks": [[str(p), str(v)] for p, v in asks]}}, self.clock())

    def trades(self, symbol, stamp, price, qtys):
        events, cum = [], 0
        for q in qtys:
            cum += q
            events += self.norm.feed({"topic": f"trade.{symbol}", "data": {
                "s": symbol, "t": stamp, "p": str(price), "q": str(q), "v": str(cum), "si": "B"}},
                self.clock())
        return [e for e in events if isinstance(e, Trade)]


@pytest.fixture
def desk_env(tmp_path):
    clock = Clock(vn(9, 5))
    market = Market(clock)
    desk = TradingDesk(market, tmp_path, account_id="test", initial_cash=100_000_000, now_fn=clock)
    return clock, market, desk


def test_desk_ato_order_waits_then_fills_at_open_price(desk_env):
    clock, market, desk = desk_env
    assert desk.meta()["types"]["HOSE"] == ["LO", "ATO"]           # phiên ATO: có lệnh ATO
    reply = desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "ATO",
                         "quantity": 300})
    assert reply["ok"] and "chờ kết quả đợt ATO" in reply["message"], reply
    lo = desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                      "quantity": 200, "price": 20700})
    assert lo["ok"]
    # 09:15: sàn chuyển phiên liên tục; sổ lệnh đổi trước khi tin kết quả ATO tới.
    clock.now = vn(9, 15, 2)
    market.sessions[Exchange.HOSE] = Session.CONTINUOUS
    assert desk.meta()["types"]["HOSE"] == ["LO", "MTL"]
    market.book("SSI", [(20500, 1000)], [(20550, 5000)])
    desk.on_quotes({"SSI"})
    assert all(o["filled"] == 0 for o in desk.state()["orders"])  # chưa khớp liên tục khi chờ ATO
    assert not desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "MTL",
                            "quantity": 100})["ok"]
    # Tin kết quả ATO tới (giờ sàn 09:15:00.031), 3 mã cùng giờ.
    clock.now = vn(9, 15, 4)
    found = []
    for sym in ("SSI", "HPG", "FPT"):
        found += market.trades(sym, "2026/11/09 09:15:00.031", 20600, [1000, 400])
    desk.on_trades(found)
    clock.now = vn(9, 15, 7)
    desk.tick()
    orders = {o["type"]: o for o in desk.state()["orders"]}
    assert orders["ATO"]["filled"] == 300 and orders["ATO"]["avg"] == 20600
    assert orders["LO"]["filled"] == 200 and orders["LO"]["avg"] == 20600
    assert desk.state()["cash"] == 100_000_000 - 500 * 20600 - round(500 * 20600 * 0.0015)
    # Bằng chứng khớp: 2 dòng định kỳ, giá/KL thật của đợt, đối chiếu đạt.
    from src.app.evidence import evidence_path, read_rows, reconcile  # noqa: PLC0415
    rows = read_rows(evidence_path(desk.store.root / "live", "test"))
    assert {r["kind"] for r in rows} == {"dinh_ky"} and sum(r["quantity"] for r in rows) == 500
    assert all(r["auction"] == {"session": "ATO", "time": "2026-11-09T09:15:00.031000+07:00",
                                "price": 20600, "volume": 1400} for r in rows)
    assert not reconcile(rows, desk.account)["problems"]


def test_desk_ato_without_result_expires_after_one_minute(desk_env):
    clock, market, desk = desk_env
    desk.handle({"type": "order", "symbol": "VNM", "side": "BUY", "order_type": "ATO", "quantity": 100})
    market.sessions[Exchange.HOSE] = Session.CONTINUOUS
    clock.now = vn(9, 15, 59)
    desk.tick()
    assert desk.state()["orders"][0]["status"] == "OPEN"
    clock.now = vn(9, 16, 1)
    desk.tick()
    st = desk.state()
    assert st["orders"][0]["status"] == "EXPIRED" and st["reserved_cash"] == 0


def test_desk_plo_works_when_ssi_flags_hnx_closed_at_1445(desk_env):
    """Dữ liệu thật 17–18/11: SSI báo HNX "C" từ 14:45, không có cờ "PLO"."""
    clock, market, desk = desk_env
    clock.now = vn(14, 45, 5)
    market.sessions = {Exchange.HOSE: Session.CLOSED, Exchange.HNX: Session.CLOSED}
    found = []
    for sym in ("SHS", "CEO", "MBS"):  # đợt ATC HNX: 3 mã cùng giờ sàn → giá đóng cửa 13.700
        found += market.trades(sym, "2026/11/09 14:45:00.040", 13700, [1000])
    desk.on_trades(found)
    clock.now = vn(14, 50)
    desk.tick()
    meta = desk.meta()
    assert meta["sessions"]["HNX"] == "PLO" and meta["types"]["HNX"] == ["PLO"]
    assert meta["sessions"]["HOSE"] == "C"                       # HOSE vẫn theo cờ nguồn
    reply = desk.handle({"type": "order", "symbol": "SHS", "side": "BUY", "order_type": "PLO",
                         "quantity": 300})
    assert reply["ok"], reply
    # 14:55 có lần khớp PLO thật của SHS tại giá đóng cửa (KL lũy kế 1.000 → 1.300).
    clock.now = vn(14, 55, 3)
    plo = [e for e in market.norm.feed({"topic": "trade.SHS", "data": {
        "s": "SHS", "t": "2026/11/09 14:55:00", "p": "13700", "q": "300", "v": "1300", "si": "B"}},
        clock()) if isinstance(e, Trade)]
    desk.on_trades(plo)
    clock.now = vn(14, 55, 6)
    desk.tick()
    placed = desk.state()["orders"][0]
    assert placed["type"] == "PLO" and placed["filled"] == 300 and placed["avg"] == 13700


def test_effective_session_closed_flag_only_becomes_plo_for_hnx_1445_to_1500():
    from src.app.trading_desk import effective_session  # noqa: PLC0415
    assert effective_session(Exchange.HNX, vn(14, 45), Session.CLOSED) == Session.PLO
    assert effective_session(Exchange.HNX, vn(14, 59, 59), Session.CLOSED) == Session.PLO
    assert effective_session(Exchange.HNX, vn(15, 0), Session.CLOSED) == Session.CLOSED
    assert effective_session(Exchange.HNX, vn(10, 0), Session.CLOSED) == Session.CLOSED  # sàn đóng giữa phiên: nguồn thắng
    assert effective_session(Exchange.HOSE, vn(14, 50), Session.CLOSED) == Session.CLOSED
    assert effective_session(Exchange.UPCOM, vn(14, 50), Session.CLOSED) == Session.CLOSED
    assert effective_session(Exchange.HNX, vn(14, 50), Session.HALT) == Session.HALT
    sunday = datetime(2026, 11, 8, 14, 50, tzinfo=VN_TZ)
    assert effective_session(Exchange.HNX, sunday, Session.CLOSED) == Session.CLOSED


def test_desk_max_qty_for_ato_uses_ceiling(desk_env):
    _, _, desk = desk_env
    reply = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "BUY", "order_type": "ATO"})
    # 100 triệu / (21.800 × 1,0015) = 4.580 → 4.500 CP
    assert reply == {"ok": True, "quantity": 4500}
