"""Kiểm thử bàn giao dịch giả lập (không mạng): dữ liệu chuẩn hóa → SimAccount."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from src.app.trading_desk import TradingDesk
from src.data.schema import VN_TZ, Exchange, Session
from src.ssi_api.normalize import SsiNormalizer

DAY = datetime(2026, 11, 9, tzinfo=VN_TZ).date()
T0 = datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ)
MASTER = [{"board": "HOSE", "symbol": "SSI", "tradingDate": "2026/11/09", "ceiling": 21800,
           "floor": 19000, "refPrice": 20400},
          {"board": "HNX", "symbol": "SHS", "tradingDate": "2026/11/09", "ceiling": 14800,
           "floor": 12200, "refPrice": 13500}]


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def tick(self, seconds=1):
        self.now += timedelta(seconds=seconds)


class FakeMarket:
    """MarketView giả: dùng chính bộ chuẩn hóa với khung tin dạng SSI thật."""

    def __init__(self, clock):
        self.clock = clock
        self.norm = SsiNormalizer(DAY)
        self.norm.load_masterdata(MASTER)
        self.live = True

    def book(self, symbol, bids, asks):
        stamp = self.clock().strftime("%Y/%m/%d %H:%M:%S")
        self.norm.feed({"topic": f"quote.{symbol}", "data": {
            "s": symbol, "t": stamp, "bids": [[str(p), str(v)] for p, v in bids],
            "asks": [[str(p), str(v)] for p, v in asks]}}, self.clock())

    def snapshot(self, symbol):
        return self.norm.snapshot(symbol)

    def session(self, exchange):
        return Session.CONTINUOUS

    def is_live(self):
        return self.live


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    market = FakeMarket(clock)
    market.book("SSI", [(20400, 1000), (20350, 5000)], [(20450, 300), (20500, 2000)])
    desk = TradingDesk(market, tmp_path, initial_cash=100_000_000, now_fn=clock)
    return clock, market, desk


def order(desk, **kw):
    req = {"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
           "quantity": 100, "price": 20450}
    req.update(kw)
    return desk.handle(req)


def test_buy_lo_crossing_ask_fills_now_with_fee_and_t2(env):
    clock, _, desk = env
    reply = order(desk, quantity=200, price=20450)
    assert reply["ok"], reply
    st = desk.state()
    assert st["orders"][0]["filled"] == 200 and st["orders"][0]["status"] == "FILLED"
    cost = 200 * 20450
    fee = round(cost * 0.0015)
    assert st["cash"] == 100_000_000 - cost - fee
    pos = st["positions"][0]
    assert pos["symbol"] == "SSI" and pos["quantity"] == 200 and pos["pending"] == 200
    assert pos["available"] == 0  # chưa về T+2 thì chưa bán được
    clock.tick()
    sell = order(desk, side="SELL", price=20400)
    assert not sell["ok"] and "cổ phiếu" in sell["message"].lower()


def test_buy_bigger_than_best_ask_walks_levels_then_rests(env):
    _, _, desk = env
    reply = order(desk, quantity=1000, price=20500)
    assert reply["ok"]
    o = desk.state()["orders"][0]
    # 300 @ 20.450 + 700 @ 20.500 (đủ ở mức 2)
    assert o["filled"] == 1000 and abs(o["avg"] - (300 * 20450 + 700 * 20500) / 1000) < 1e-9


def test_resting_lo_fills_when_book_moves_at_order_price(env):
    clock, market, desk = env
    assert order(desk, quantity=500, price=20400)["ok"]
    st = desk.state()
    assert st["orders"][0]["status"] == "OPEN" and st["reserved_cash"] > 0
    assert desk.watched() == {"SSI"}
    clock.tick(5)
    market.book("SSI", [(20350, 1000)], [(20400, 800), (20450, 300)])
    desk.on_quotes({"SSI"})
    o = desk.state()["orders"][0]
    # LO nằm chờ từ trước nên khớp ở giá đặt (docs/quy_tac_giao_dich.md)
    assert o["status"] == "FILLED" and o["avg"] == 20400
    assert desk.watched() == set()


def test_cancel_releases_reserved_cash(env):
    clock, _, desk = env
    assert order(desk, quantity=500, price=20300)["ok"]
    oid = desk.state()["orders"][0]["id"]
    clock.tick()
    assert desk.handle({"type": "cancel", "order_id": oid})["ok"]
    st = desk.state()
    assert st["orders"][0]["status"] == "CANCELLED" and st["reserved_cash"] == 0
    assert st["available_cash"] == 100_000_000


def test_amend_price_can_cross_and_fill(env):
    clock, _, desk = env
    assert order(desk, quantity=300, price=20300)["ok"]
    oid = desk.state()["orders"][0]["id"]
    clock.tick()
    assert desk.handle({"type": "amend", "order_id": oid, "price": 20450})["ok"]
    assert desk.state()["orders"][0]["status"] == "FILLED"


def test_market_order_hose_mtl(env):
    _, _, desk = env
    reply = order(desk, order_type="MTL", price=None, quantity=300)
    assert reply["ok"] and desk.state()["orders"][0]["filled"] == 300


def test_rejections_explain_reason(env):
    clock, _, desk = env
    outside = order(desk, price=25000)
    assert not outside["ok"] and "trần" in outside["message"].lower()
    clock.tick()
    odd = order(desk, quantity=150)
    assert not odd["ok"] and "100" in odd["message"]
    clock.tick()
    mok = order(desk, order_type="MOK", price=None)  # MOK không có ở HOSE
    assert not mok["ok"]
    unknown = desk.handle({"type": "order", "symbol": "XYZ", "side": "BUY", "order_type": "LO",
                           "quantity": 100, "price": 10000})
    assert not unknown["ok"] and "XYZ" in unknown["message"]


def test_disconnected_feed_does_not_match_on_stale_book(env):
    clock, market, desk = env
    market.live = False
    clock.tick(60)  # sổ lệnh đã cũ 60 giây, kết nối mất
    reply = order(desk)
    assert not reply["ok"] and "cũ" in reply["message"]


def test_max_quantity_buy_and_sell(env):
    _, _, desk = env
    buy = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "BUY", "price": 20000})
    assert buy["ok"] and buy["quantity"] % 100 == 0
    assert buy["quantity"] * 20000 * Decimal("1.0015") <= 100_000_000
    assert (buy["quantity"] + 100) * 20000 * Decimal("1.0015") > 100_000_000
    sell = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "SELL"})
    assert sell == {"ok": True, "quantity": 0}


def test_account_survives_restart_and_reset(env, tmp_path):
    clock, market, desk = env
    assert order(desk, quantity=200, price=20450)["ok"]
    cash = desk.state()["cash"]
    again = TradingDesk(market, tmp_path, now_fn=clock)
    assert again.state()["cash"] == cash and again.state()["positions"][0]["quantity"] == 200
    clock.tick()
    assert again.handle({"type": "reset", "capital": 50_000_000})["ok"]
    third = TradingDesk(market, tmp_path, now_fn=clock)
    assert third.state()["cash"] == 50_000_000 and third.state()["positions"] == []
    assert not third.handle({"type": "reset", "capital": 10})["ok"]


def test_profit_follows_market_price(env):
    clock, market, desk = env
    assert order(desk, quantity=300, price=20450)["ok"]
    clock.tick()
    market.norm.feed({"topic": "trade.SSI", "data": {"s": "SSI", "t": "2026/11/09 10:00:01",
                      "p": "21000", "q": "100", "v": "1000"}}, clock())
    pos = desk.state()["positions"][0]
    assert pos["mark"] == 21000 and pos["pnl"] > 0


def test_hub_routes_quotes_and_keeps_watched_symbols(env):
    from src.ssi_api.live_hub import LiveHub
    clock, _, _ = env
    hub = LiveHub(DAY, {"exchanges": ["HOSE", "HNX", "UPCOM"], "kinds": ["co_phieu"],
                        "foreign": True})
    hub.load_masterdata(MASTER)
    desk = TradingDesk(hub, None, now_fn=clock)
    hub.attach(desk)
    hub.status.update(state="connected", last_message_at=clock().isoformat())
    hub.feed({"topic": "quote.SSI", "data": {"s": "SSI", "t": "2026/11/09 10:00:00",
              "bids": [["20400", "1000"]], "asks": [["20450", "300"]]}}, clock())
    assert desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                        "quantity": 200, "price": 20300})["ok"]
    hub.refresh_watched()
    assert hub._watched == {"SSI"}
    full = hub.full()
    assert full["desk"]["orders"][0]["status"] == "OPEN" and "HOSE" in full["desk_meta"]["types"]


# ---------- Chờ về (T+), nhập vốn, đọc khi dịch vụ tắt ----------

def test_settlement_stage_counts_settlement_business_days():
    from datetime import date
    from src.app.trading_desk import settlement_stage
    from src.finance.calendar import TradingCalendar
    cal = TradingCalendar()
    mon = date(2026, 11, 9)
    assert [settlement_stage(cal, mon, date(2026, 11, d)) for d in (9, 10, 11, 12)] == [0, 1, 2, 2]
    fri = date(2026, 11, 13)  # thứ Sáu: T+1 là thứ Hai 16/11, cuối tuần không tính
    assert settlement_stage(cal, fri, date(2026, 11, 15)) == 0
    assert settlement_stage(cal, fri, date(2026, 11, 16)) == 1
    mon23 = date(2026, 11, 23)  # 24/11 nghỉ thanh toán: T+1 là 25/11
    assert settlement_stage(cal, mon23, date(2026, 11, 24)) == 0
    assert settlement_stage(cal, mon23, date(2026, 11, 25)) == 1
    assert settlement_stage(cal, date(2031, 1, 6), date(2031, 1, 7)) == -1  # ngoài lịch đã xác minh


def test_state_lists_pending_settlements_with_stage_and_due(env):
    clock, _, desk = env
    assert order(desk, quantity=200, price=20450)["ok"]
    st = desk.state()
    (item,) = st["settlements"]
    assert item["kind"] == "CP" and item["symbol"] == "SSI" and item["quantity"] == 200
    assert item["stage"] == 0 and item["due"] == "11/11/2026 13:00" and item["price"] == 20450
    clock.now = datetime(2026, 11, 10, 10, 0, tzinfo=VN_TZ)
    assert desk.state()["settlements"][0]["stage"] == 1
    clock.now = datetime(2026, 11, 11, 13, 1, tzinfo=VN_TZ)
    st = desk.state()
    assert st["settlements"] == [] and st["positions"][0]["available"] == 200  # đã về, bán được


def test_fresh_account_asks_for_capital_then_not(tmp_path):
    clock = Clock()
    market = FakeMarket(clock)
    desk = TradingDesk(market, tmp_path, now_fn=clock)
    assert desk.state()["setup_needed"] is True
    assert desk.handle({"type": "reset", "capital": 250_000_000})["ok"]
    st = desk.state()
    assert st["setup_needed"] is False and st["initial"] == 250_000_000
    assert TradingDesk(market, tmp_path, now_fn=clock).state()["setup_needed"] is False
    reply = desk.handle({"type": "desk_state"})
    assert reply["ok"] and reply["state"]["initial"] == 250_000_000 and "types" in reply["meta"]


def test_account_feed_offline_reads_saved_account(tmp_path, monkeypatch):
    from src.app.components import account_feed
    monkeypatch.setattr(account_feed, "ACCOUNTS_DIR", tmp_path)
    monkeypatch.setattr(account_feed.live_hub, "is_running", lambda port=0: False)
    view = account_feed.fetch()
    assert not view.live and view.state["setup_needed"]
    assert account_feed.set_capital(80_000_000)["ok"]
    view = account_feed.fetch()
    assert view.state["initial"] == 80_000_000 and not view.state["setup_needed"]


# ----- Bổ sung vốn -----

def test_deposit_keeps_positions_and_profit_and_survives_reload(env, tmp_path):
    clock, market, desk = env
    assert order(desk, quantity=200, price=20450)["ok"]
    before = desk.state()
    reply = desk.handle({"type": "deposit", "amount": 50_000_000})
    assert reply["ok"], reply
    after = desk.state()
    assert after["initial"] == before["initial"] + 50_000_000
    assert after["cash"] == before["cash"] + 50_000_000
    assert after["profit"] == before["profit"]            # nạp thêm không phải lãi
    # Danh mục giữ nguyên; chỉ tỷ trọng giảm vì tài sản ròng tăng.
    strip = lambda rows: [{k: v for k, v in p.items() if k != "weight"} for p in rows]  # noqa: E731
    assert strip(after["positions"]) == strip(before["positions"])
    assert after["positions"][0]["weight"] < before["positions"][0]["weight"]
    assert len(after["orders"]) == len(before["orders"])
    assert after["first_capital"] == 100_000_000 and after["deposits"][0]["amount"] == 50_000_000
    again = TradingDesk(market, tmp_path, now_fn=clock)
    assert again.state()["initial"] == 150_000_000


@pytest.mark.parametrize("amount", [0, 999_999, 100_000_000_001])
def test_deposit_amount_limits(env, amount):
    _, _, desk = env
    reply = desk.handle({"type": "deposit", "amount": amount})
    assert not reply["ok"] and desk.state()["initial"] == 100_000_000
