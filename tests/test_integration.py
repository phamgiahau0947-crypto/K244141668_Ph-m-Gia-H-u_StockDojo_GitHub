"""Kiểm thử tích hợp: dữ liệu → lệnh → khớp → T+2 → lãi/lỗ, qua nhiều ngày giao dịch.

Mỗi kịch bản đi qua đủ các lớp thật của sản phẩm, không thay hàm nào bằng bản giả:
khung tin dạng SSI (src/ssi_api/normalize.py) → bàn giao dịch (src/app/trading_desk.py) →
tài khoản giả lập, khớp lệnh, T+2, phí/thuế, margin (src/finance/) → lưu/nạp lại (persistence) →
bằng chứng khớp và đối chiếu (src/app/evidence.py).

Chỉ phần "thị trường" là tự dựng: giá/khối lượng là SỐ MẪU, không phải dữ liệu thị trường thật.
Ngày dùng lịch thật 2026: 05/11 là Thứ Năm, 09/11 Thứ Hai (T+2 qua cuối tuần).
Ví dụ tính tay ghi ngay trong từng kịch bản để đưa vào báo cáo (Mục 7).
"""
from datetime import datetime
from decimal import Decimal

import pytest

from src.app.evidence import evidence_path, read_rows, reconcile
from src.app.trading_desk import TradingDesk
from src.data.schema import VN_TZ, Session
from src.ssi_api.normalize import SsiNormalizer

ACCOUNT = "g1"


@pytest.fixture(autouse=True)
def no_silent_save_failure(caplog):
    """Bàn giao dịch chỉ GHI LOG khi không lưu được tài khoản (không ném lỗi ra giao diện), nên lỗi
    kiểu này rất dễ lọt. Mọi kịch bản ở đây phải lưu được ở mọi bước."""
    yield
    failed = [r.getMessage() for r in caplog.records if "Chưa lưu được tài khoản" in r.getMessage()]
    assert not failed, failed


def vn(day, h, m=0, s=0):
    return datetime(2026, 11, day, h, m, s, tzinfo=VN_TZ)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class DayMarket:
    """Thị trường của MỘT ngày: danh mục REST (tham chiếu/trần/sàn) + khung tin WebSocket dạng SSI."""

    def __init__(self, clock, ref, ceiling, floor, symbol="SSI"):
        self.clock, self.symbol, self.live = clock, symbol, True
        day = clock().date()
        self.norm = SsiNormalizer(day)
        self.norm.load_masterdata([{"board": "HOSE", "symbol": symbol, "tradingDate": day.strftime("%Y/%m/%d"),
                                    "ceiling": ceiling, "floor": floor, "refPrice": ref}])

    def frame(self, topic, data):
        return self.norm.feed({"topic": topic, "data": data}, self.clock())

    def book(self, bids, asks):
        stamp = self.clock().strftime("%Y/%m/%d %H:%M:%S")
        self.frame(f"quote.{self.symbol}", {"s": self.symbol, "t": stamp,
                                            "bids": [[str(p), str(v)] for p, v in bids],
                                            "asks": [[str(p), str(v)] for p, v in asks]})

    def snapshot(self, symbol):
        return self.norm.snapshot(symbol)

    def session(self, exchange):
        return Session.CONTINUOUS

    def is_live(self):
        return self.live


def new_day(desk, clock, when, ref, ceiling, floor, bids, asks):
    clock.now = when
    desk.market = DayMarket(clock, ref, ceiling, floor)
    desk.market.book(bids, asks)
    desk.tick()
    return desk.market


def order(desk, **kw):
    req = {"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO", "quantity": 100,
           "price": 20450, "use_margin": False}
    req.update(kw)
    return desk.handle(req)


def make_desk(tmp_path, clock, cash):
    market = DayMarket(clock, 20400, 21800, 19000)
    market.book([(20400, 1000)], [(20450, 300), (20500, 2000)])
    desk = TradingDesk(market, tmp_path, account_id=ACCOUNT, initial_cash=cash, now_fn=clock,
                       market_dir=tmp_path / "thi_truong")
    return desk


def evidence_ok(desk):
    rows = read_rows(evidence_path(desk.store.root / "live", ACCOUNT))
    return rows, reconcile(rows, desk.account)


# ------------------------------------------------------------------------------------------
# Kịch bản 1: mua → chưa về chưa bán được → T+2 qua cuối tuần → bán → tiền về T+2 → lãi/lỗ
# ------------------------------------------------------------------------------------------
def test_full_cycle_buy_t2_sell_t2_profit_matches_hand_calculation(tmp_path):
    clock = Clock(vn(5, 10))                          # Thứ Năm 05/11
    desk = make_desk(tmp_path, clock, 100_000_000)

    # Mua LO 1.000 SSI giá 20.500: ăn qua 2 mức chào → 300 × 20.450 + 700 × 20.500 = 20.485.000 đ
    # Phí mua 0,15% = 30.727,5 → làm tròn HALF_UP 30.728 đ. Tiền còn 100.000.000 − 20.515.728.
    reply = order(desk, quantity=1000, price=20500)
    assert reply["ok"], reply
    st = desk.state()
    assert st["orders"][0]["filled"] == 1000 and st["orders"][0]["avg"] == 20485
    assert st["cash"] == 79_484_272
    assert st["settlements"][0]["due"] == "09/11/2026 13:00"   # T+2 bỏ Thứ Bảy, Chủ nhật
    assert not order(desk, side="SELL", quantity=1000, price=20400)["ok"]  # chưa về

    # Tắt/mở lại dịch vụ giữa chừng (T+1): không mất lệnh, tiền, khoản chờ về.
    clock.now = vn(6, 10)
    reopened = TradingDesk(desk.market, tmp_path, account_id=ACCOUNT, now_fn=clock,
                           market_dir=tmp_path / "thi_truong")
    assert reopened.state()["cash"] == 79_484_272 and reopened.state()["positions"][0]["pending"] == 1000
    desk = reopened
    new_day(desk, clock, vn(6, 10), 20500, 21900, 19100, [(20500, 1000)], [(20550, 1000)])
    assert not order(desk, side="SELL", quantity=1000, price=20500)["ok"]  # T+1: vẫn chưa về

    # Thứ Hai 09/11 10:00: là ngày T+2 nhưng chưa tới 13:00 → vẫn chưa bán được.
    new_day(desk, clock, vn(9, 10), 20600, 22000, 19200, [(21000, 2000)], [(21050, 1000)])
    assert not order(desk, side="SELL", quantity=1000, price=21000)["ok"]

    # 13:01: cổ phiếu về. Bán LO 1.000 giá 21.000 vào bên mua 21.000.
    clock.now = vn(9, 13, 1)
    desk.market.book([(21000, 2000)], [(21050, 1000)])
    desk.tick()
    assert desk.state()["positions"][0]["available"] == 1000
    assert order(desk, side="SELL", quantity=1000, price=21000)["ok"]
    # Bán: 21.000.000; phí 31.500; thuế 0,1% = 21.000. Tiền bán ròng 20.947.500 chờ về T+2 (11/11).
    # Lãi đã chốt = 20.947.500 − giá vốn (20.485.000 + phí mua 30.728) = 431.772 đ.
    st = desk.state()
    assert st["realized"] == 431_772 and st["pending_cash"] == 20_947_500
    assert st["cash"] == 79_484_272                    # tiền bán chưa về
    assert st["settlements"][0]["due"] == "11/11/2026 13:00"

    # Thứ Tư 11/11 13:01: tiền bán về. Tài sản = 100.000.000 + 431.772.
    new_day(desk, clock, vn(11, 13, 1), 21000, 22450, 19550, [(21000, 1000)], [(21050, 1000)])
    st = desk.state()
    assert st["cash"] == 100_431_772 and st["pending_cash"] == 0 and st["positions"] == []
    assert st["nav"] == 100_431_772 and st["profit"] == 431_772
    assert st["fees"] == 30_728 + 31_500 and st["tax"] == 21_000

    # Bằng chứng khớp: 3 lần khớp (2 mức mua + 1 bán), tính lại từ sổ lệnh đã lưu đều đúng.
    rows, check = evidence_ok(desk)
    assert len(rows) == 3 and not check["problems"], check


# ------------------------------------------------------------------------------------------
# Kịch bản 2: margin — vay khi mua, lãi theo ngày, bán, tiền về tự trả nợ
# ------------------------------------------------------------------------------------------
def test_margin_cycle_borrow_interest_sell_and_auto_repay(tmp_path):
    clock = Clock(vn(5, 10))
    desk = make_desk(tmp_path, clock, 10_300_000)
    assert desk.handle({"type": "margin_on"})["ok"]

    # Mua 1.000 SSI giá 20.450, sổ bán chỉ có 300 ở 20.450: 300 khớp ngay bằng TIỀN MẶT, 700 nằm chờ
    # có dùng tiền vay. Lỗi cũ (sửa 18/11/2026): hạn mức vay chỉ tính trên 700 CP còn lại nên lệnh
    # bị từ chối oan; đúng là tính trên cả lệnh: vay 10.180.675 ≤ 50% × 20.450.000 = 10.225.000.
    assert order(desk, quantity=1000, price=20450, use_margin=True)["ok"]
    st = desk.state()
    assert st["orders"][0]["filled"] == 300 and st["margin"]["principal"] == 0
    # 5 giây sau có thêm người bán ở 20.450 → khớp nốt 700, lúc này mới thiếu tiền nên mới vay.
    # Tổng cần 20.450.000 + phí 30.675 = 20.480.675; có 10.300.000 → vay 10.180.675.
    clock.now = vn(5, 10, 0, 5)
    desk.market.book([(20400, 1000)], [(20450, 1000)])
    desk.on_quotes({"SSI"})
    principal = desk.state()["margin"]["principal"]
    assert desk.state()["orders"][0]["filled"] == 1000
    assert principal == 10_180_675 and desk.state()["cash"] == 0

    # Giữ qua cuối tuần; 09/11 13:01 bán 1.000 giá 21.000 (CP về lúc 13:00).
    new_day(desk, clock, vn(9, 13, 1), 20600, 22000, 19200, [(21000, 2000)], [(21050, 1000)])
    assert order(desk, side="SELL", quantity=1000, price=21000)["ok"]
    assert desk.state()["margin"]["principal"] == principal  # tiền bán chưa về: chưa trả nợ

    # 11/11 13:01 tiền bán về (20.947.500) → tự trả lãi rồi gốc, hết nợ.
    new_day(desk, clock, vn(11, 13, 1), 21000, 22450, 19550, [(21000, 1000)], [(21050, 1000)])
    st = desk.state()
    interest = Decimal(str(desk.account.interest_cost))
    # Lãi 13,5%/năm theo ngày lịch trên 10.180.675 đ, từ 05/11 tới 11/11 (6 ngày) ≈ 3.765,3 đ/ngày.
    per_day = Decimal(10_180_675) * Decimal("0.135") / 365
    assert abs(interest - per_day * 6) < Decimal("0.1"), interest
    assert st["margin"]["principal"] == 0 and st["margin"]["debt"] == 0
    # Tiền cuối = tiền bán ròng − nợ gốc − lãi = 20.947.500 − 10.180.675 − lãi.
    assert abs(Decimal(str(st["cash"])) - (Decimal(20_947_500 - 10_180_675) - interest)) < Decimal("0.01")
    # Lãi/lỗ tổng = lãi giao dịch 431.772 − (phí mua chênh do giá 20.450) − lãi vay; kiểm qua NAV.
    assert abs(Decimal(str(st["profit"])) - (Decimal(str(st["cash"])) - 10_300_000)) < Decimal("0.01")
    # Tắt margin sau khi đã trả lãi. Lỗi cũ (sửa 18/11/2026): tắt margin làm mất số lãi đã trả nên
    # tài khoản không lưu được nữa ("Tiền không khớp sổ giao dịch và dư nợ") và lãi vay về 0.
    assert desk.handle({"type": "margin_off"})["ok"]
    assert desk.account.interest_cost == interest
    reopened = TradingDesk(desk.market, tmp_path, account_id=ACCOUNT, now_fn=clock,
                           market_dir=tmp_path / "thi_truong")
    assert reopened.account.margin is None and reopened.account.interest_cost == interest
    assert reopened.state()["cash"] == st["cash"]
    # Bật lại margin vẫn lưu/nạp được, lãi cũ vẫn được tính vào tổng chi phí.
    assert reopened.handle({"type": "margin_on"})["ok"]
    again = TradingDesk(desk.market, tmp_path, account_id=ACCOUNT, now_fn=clock,
                        market_dir=tmp_path / "thi_truong")
    assert again.account.margin is not None and again.account.interest_cost == interest
    rows, check = evidence_ok(again)
    assert len(rows) == 3 and not check["problems"], check   # 300 + 700 khi mua, 1.000 khi bán


# ------------------------------------------------------------------------------------------
# Kịch bản 3: mất kết nối giữa phiên rồi nối lại
# ------------------------------------------------------------------------------------------
def test_disconnect_rejects_on_stale_book_keeps_account_then_recovers(tmp_path):
    clock = Clock(vn(5, 10))
    desk = make_desk(tmp_path, clock, 100_000_000)
    assert order(desk, quantity=500, price=20400)["ok"]           # LO nằm chờ (dưới giá bán tốt nhất)
    before = desk.state()

    # Mất kết nối 60 giây: sổ lệnh cũ. Lệnh mới bị từ chối có giải thích; lệnh chờ không khớp
    # bằng sổ lệnh cũ dù sổ đó có mức giá chạm giá đặt.
    desk.market.live = False
    clock.now = vn(5, 10, 1)
    reply = order(desk, quantity=100, price=20500)
    assert not reply["ok"] and "cũ" in reply["message"]
    desk.on_quotes({"SSI"})
    after = desk.state()
    assert after["cash"] == before["cash"] and after["orders"][0]["filled"] == 0

    # Nối lại: sổ lệnh mới có người bán 20.400 → lệnh chờ khớp đúng giá đặt (docs/quy_tac_giao_dich.md).
    desk.market.live = True
    desk.market.book([(20350, 1000)], [(20400, 800)])
    desk.on_quotes({"SSI"})
    o = desk.state()["orders"][0]
    assert o["status"] == "FILLED" and o["avg"] == 20400
    rows, check = evidence_ok(desk)
    assert len(rows) == 1 and not check["problems"], check


# ------------------------------------------------------------------------------------------
# Kịch bản 4: dữ liệu lỗi từ nguồn không làm sai tài khoản
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad, reason", [
    ({"topic": "quote.SSI", "data": {"s": "SSI", "t": "2026/11/05 10:00:00",
                                     "bids": [["abc", "100"]], "asks": [["20450", "100"]]}}, None),
    ({"topic": "trade.SSI", "data": {"s": "SSI", "t": "2026/11/05 10:00:00", "p": "xyz",
                                     "q": "100", "v": "100"}}, None),
    ({"topic": "trade.SSI", "data": {"s": "SSI", "t": "2026/11/05 10:00:00", "p": "99000",
                                     "q": "100", "v": "200"}}, None),          # ngoài trần/sàn
    ({"topic": "trade.", "data": {"t": "2026/11/05 10:00:00", "p": "20450", "q": "100"}}, None),
    ({"topic": "quote.SSI", "data": "khong-phai-json"}, None),
    ({"topic": "la.lung", "data": {"x": 1}}, None),
])
def test_bad_frames_are_counted_and_never_reach_the_account(tmp_path, bad, reason):
    clock = Clock(vn(5, 10))
    desk = make_desk(tmp_path, clock, 100_000_000)
    market = desk.market
    good = market.snapshot("SSI")
    dropped_before = sum(market.norm.report.dropped.values())
    events = market.norm.feed(bad, clock())                       # không bao giờ ném lỗi
    snap = market.snapshot("SSI")
    assert snap.quote == good.quote and snap.last_trade == good.last_trade
    assert events == [] or all(getattr(e, "symbol", "SSI") == "SSI" for e in events)
    assert sum(market.norm.report.dropped.values()) + sum(market.norm.report.notes.values()) > dropped_before
    # Tài khoản vẫn khớp theo sổ lệnh tốt gần nhất, không theo tin lỗi.
    reply = order(desk, quantity=300, price=20450)
    assert reply["ok"] and desk.state()["orders"][0]["avg"] == 20450


def test_duplicate_and_late_trades_do_not_double_count(tmp_path):
    clock = Clock(vn(5, 10))
    market = DayMarket(clock, 20400, 21800, 19000)
    first = {"s": "SSI", "t": "2026/11/05 10:00:00", "p": "20450", "q": "100", "v": "1000"}
    assert market.frame("trade.SSI", first)
    assert market.frame("trade.SSI", first) == []                 # gửi lại y hệt
    late = dict(first, t="2026/11/05 09:59:00", v="900", p="20400")  # KL lũy kế giảm = đến muộn
    market.frame("trade.SSI", late)
    snap = market.snapshot("SSI")
    assert snap.total_volume == 1000 and snap.last_trade.price == 20450
    assert market.norm.report.dropped.get("trung", 0) + market.norm.report.dropped.get("den_muon", 0) >= 1
