"""Đặt lệnh trong giờ nghỉ trưa (quy ước của app).

11:30–13:00: nhận LO nằm chờ, không khớp; hủy/sửa được; lệnh thị trường bị từ chối.
Từ 13:00 lệnh vào khớp liên tục theo sổ lệnh thật. Nguồn giả trong test luôn báo cờ "LO"
(CONTINUOUS), để kiểm tra đồng hồ nghỉ trưa thắng cờ nguồn chưa đổi.
"""
from datetime import datetime

from src.app.trading_desk import effective_session
from src.data.schema import VN_TZ, Exchange, Session

from tests.test_trading_desk import Clock, FakeMarket, TradingDesk, order


def vn(hour, minute, second=0):
    return datetime(2026, 11, 9, hour, minute, second, tzinfo=VN_TZ)


def lunch_env(tmp_path):
    clock = Clock()
    clock.now = vn(12, 0)
    market = FakeMarket(clock)
    market.book("SSI", [(20400, 1000)], [(20450, 300), (20500, 2000)])
    desk = TradingDesk(market, tmp_path, initial_cash=100_000_000, now_fn=clock)
    return clock, market, desk


def test_effective_session_lunch_clock_beats_stale_lo_flag():
    assert effective_session(Exchange.HOSE, vn(12, 0), Session.CONTINUOUS) == Session.BREAK
    assert effective_session(Exchange.HOSE, vn(12, 0), None) == Session.BREAK
    assert effective_session(Exchange.HOSE, vn(12, 0), Session.HALT) == Session.HALT  # nguồn thắng
    assert effective_session(Exchange.HOSE, vn(13, 0), Session.CONTINUOUS) == Session.CONTINUOUS
    assert effective_session(Exchange.HOSE, vn(11, 29), Session.CONTINUOUS) == Session.CONTINUOUS


def test_lunch_lo_rests_even_if_crossing_then_fills_after_13(tmp_path):
    clock, market, desk = lunch_env(tmp_path)
    reply = order(desk, quantity=200, price=20450)  # chạm giá bán tốt nhất nhưng đang nghỉ trưa
    assert reply["ok"], reply
    assert "nghỉ trưa" in reply["message"]
    st = desk.state()
    o = st["orders"][0]
    assert o["status"] == "OPEN" and o["filled"] == 0 and st["reserved_cash"] > 0
    # Sổ lệnh đổi trong giờ nghỉ: vẫn không khớp.
    clock.tick(60)
    market.book("SSI", [(20400, 1000)], [(20400, 500)])
    desk.on_quotes({"SSI"})
    assert desk.state()["orders"][0]["status"] == "OPEN"
    # 13:00 vào khớp liên tục ở lần sổ lệnh đổi đầu tiên; LO nằm chờ khớp tại giá đặt.
    clock.now = vn(13, 0, 2)
    market.book("SSI", [(20400, 1000)], [(20450, 300), (20500, 2000)])
    desk.on_quotes({"SSI"})
    o = desk.state()["orders"][0]
    assert o["status"] == "FILLED" and o["avg"] == 20450


def test_lunch_rejects_market_orders_with_reason(tmp_path):
    _, _, desk = lunch_env(tmp_path)
    reply = order(desk, order_type="MTL", price=None)
    assert not reply["ok"] and "LO" in reply["message"]
    assert desk.state()["orders"] == []


def test_lunch_cancel_and_amend(tmp_path):
    clock, _, desk = lunch_env(tmp_path)
    assert order(desk, quantity=500, price=20300)["ok"]
    oid = desk.state()["orders"][0]["id"]
    clock.tick()
    assert desk.handle({"type": "amend", "order_id": oid, "price": 20350})["ok"]
    assert desk.state()["orders"][0]["price"] == 20350
    clock.tick()
    assert desk.handle({"type": "cancel", "order_id": oid})["ok"]
    st = desk.state()
    assert st["orders"][0]["status"] == "CANCELLED" and st["reserved_cash"] == 0


def test_lunch_meta_only_lo_and_note(tmp_path):
    _, _, desk = lunch_env(tmp_path)
    meta = desk.meta()
    assert meta["sessions"]["HOSE"] == "BREAK"
    assert all(types == ["LO"] for types in meta["types"].values())
    assert "13:00" in meta["break_note"]
