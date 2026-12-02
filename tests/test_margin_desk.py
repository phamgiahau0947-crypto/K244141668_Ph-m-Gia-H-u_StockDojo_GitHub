"""Margin trên bàn giao dịch giả lập — bật margin, vay khi mua, call, bán giải chấp tự động.

Dữ liệu thị trường là số mẫu tự dựng theo dạng SSI (không phải dữ liệu thật). Danh mục ký quỹ là
danh mục VPBankS thật (SSI: cho vay tối đa 50%).
"""
from datetime import datetime, timedelta

import pytest

from src.app.trading_desk import TradingDesk
from src.data.schema import VN_TZ, Session
from src.finance import margin_catalog
from src.ssi_api.normalize import SsiNormalizer


def vn(day, h, m=0):
    return datetime(2026, 11, day, h, m, tzinfo=VN_TZ)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Market:
    """Một ngày giao dịch: danh mục REST (tham chiếu/trần/sàn) + sổ lệnh."""

    def __init__(self, clock, ref, ceiling, floor):
        self.clock = clock
        day = clock().date()
        self.norm = SsiNormalizer(day)
        self.norm.load_masterdata([{"board": "HOSE", "symbol": "SSI", "tradingDate": day.strftime("%Y/%m/%d"),
                                    "ceiling": ceiling, "floor": floor, "refPrice": ref}])

    def book(self, bids, asks):
        stamp = self.clock().strftime("%Y/%m/%d %H:%M:%S")
        self.norm.feed({"topic": "quote.SSI", "data": {
            "s": "SSI", "t": stamp, "bids": [[str(p), str(v)] for p, v in bids],
            "asks": [[str(p), str(v)] for p, v in asks]}}, self.clock())

    def snapshot(self, symbol):
        return self.norm.snapshot(symbol)

    def session(self, exchange):
        return Session.CONTINUOUS

    def is_live(self):
        return True


def test_catalog_is_real_vpbanks_list():
    rows = margin_catalog.load_catalog()
    assert len(rows) == 519
    ratios = margin_catalog.loan_ratios()
    assert ratios["SSI"] == 50 and ratios["AAA"] == 30 and "PPT" not in ratios
    assert len(ratios) == 265
    policy = margin_catalog.vpbanks_policy()
    assert policy.security("HPG").collateral_ratio == policy.security("HPG").loan_ratio
    assert policy.credit_cap == 50_000_000_000 and policy.term_days == 90


@pytest.fixture
def env(tmp_path):
    clock = Clock(vn(5, 10))  # Thứ Năm 05/11: CP mua hôm nay về 13:00 Thứ Hai 09/11
    market = Market(clock, 20400, 21800, 19000)
    market.book([(20400, 5000)], [(20450, 5000)])
    desk = TradingDesk(market, tmp_path, account_id="mtest", initial_cash=10_300_000, now_fn=clock)
    return clock, market, desk, tmp_path


def buy(desk, qty, price=20450, use_margin=True):
    # Từ 10/11/2026 lệnh chỉ vay khi phiếu lệnh tích "Dùng tiền vay" (use_margin).
    return desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                        "quantity": qty, "price": price, "use_margin": use_margin})


def test_margin_on_but_order_without_flag_uses_cash_only(env):
    clock, _, desk, tmp_path = env
    assert desk.handle({"type": "margin_on"})["ok"]
    reply = buy(desk, 1000, use_margin=False)                  # 20,48 tr > vốn 10,3 tr: không được vay
    assert not reply["ok"] and desk.state()["margin"]["principal"] == 0
    # "Tối đa" cũng theo ô: không tích → chỉ tiền mặt; tích → gồm tiền vay.
    cash_max = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "BUY", "price": 20450})["quantity"]
    loan_max = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "BUY", "price": 20450,
                            "use_margin": True})["quantity"]
    assert cash_max == 500 and loan_max > cash_max
    reply = buy(desk, 500, use_margin=False)
    assert reply["ok"] and "chỉ dùng tiền mặt" in reply["message"], reply
    st = desk.state()
    assert st["margin"]["principal"] == 0 and st["orders"][0]["use_margin"] is False


def test_cash_only_resting_order_never_borrows_and_survives_reload(env):
    clock, market, desk, tmp_path = env
    assert desk.handle({"type": "margin_on"})["ok"]
    assert buy(desk, 200, price=20300, use_margin=False)["ok"]   # nằm chờ, giữ 4.066.090 đ tiền mặt
    oid = desk.state()["orders"][0]["id"]
    held = desk.state()["reserved_cash"]
    assert held == 200 * 20300 + round(200 * 20300 * 0.0015)
    reloaded = TradingDesk(market, tmp_path, account_id="mtest", initial_cash=10_300_000, now_fn=clock)
    assert oid in reloaded.account.cash_only_orders            # lựa chọn được lưu cùng tài khoản
    # Lệnh vay đặt sau không được lấy mất tiền đã giữ cho lệnh chỉ dùng tiền mặt.
    clock.now += timedelta(seconds=1)
    # Mua 500 @ 20.450 có vay: cần 10.240.338 đ, tiền mặt còn tự do 6.233.910 đ → vay 4.006.428 đ.
    reply = buy(reloaded, 500, use_margin=True)
    assert reply["ok"] and "vay margin" in reply["message"], reply
    st = reloaded.state()
    assert st["margin"]["principal"] == 500 * 20450 + round(500 * 20450 * 0.0015) - (10_300_000 - held)
    resting = next(o for o in st["orders"] if o["id"] == oid)
    assert resting["active"] and resting["use_margin"] is False
    assert st["reserved_cash"] == held                          # tiền của lệnh tiền mặt vẫn được giữ


def test_margin_off_buys_only_with_cash_on_borrows(env):
    _, _, desk, _ = env
    assert not buy(desk, 1000, use_margin=False)["ok"]     # không tích vay: thiếu tiền
    assert desk.state()["margin"]["enabled"] is False
    assert desk.handle({"type": "margin_on"})["ok"]
    assert desk.meta()["margin_ratios"]["SSI"] == 50
    reply = buy(desk, 1000)
    assert reply["ok"] and "vay margin" in reply["message"], reply
    st = desk.state()
    # 1.000 × 20.450 + phí 30.675 − vốn 10.300.000 = 10.180.675 đồng vay
    assert st["margin"]["enabled"] and st["margin"]["principal"] == 10_180_675
    assert st["margin"]["level"] == "SAFE" and st["margin"]["ratio"] >= 100
    assert st["nav"] < 10_300_000                             # tài sản ròng đã trừ nợ
    assert not desk.handle({"type": "margin_off"})["ok"]      # còn nợ thì không tắt được


def test_ticking_loan_without_margin_turns_margin_on_when_ordering(env):
    """Tích "Dùng tiền vay" ở phiếu lệnh khi chưa bật margin thì đặt lệnh tự bật,
    không phải sang tab Margin trước. Vay đúng như bật tay (cùng số tiền với ca ở trên)."""
    _, _, desk, _ = env
    assert desk.state()["margin"]["enabled"] is False
    cash_max = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "BUY", "price": 20450})["quantity"]
    loan_max = desk.handle({"type": "max_qty", "symbol": "SSI", "side": "BUY", "price": 20450,
                            "use_margin": True})["quantity"]
    assert loan_max > cash_max                               # "Tối đa" tính như đã bật, tài khoản chưa đổi
    assert desk.state()["margin"]["enabled"] is False
    reply = buy(desk, 1000)
    assert reply["ok"] and reply["message"].startswith("Đã bật giao dịch ký quỹ"), reply
    assert "vay margin" in reply["message"]
    st = desk.state()
    assert st["margin"]["enabled"] and st["margin"]["principal"] == 10_180_675


def test_auto_margin_is_undone_when_order_is_rejected(env):
    _, _, desk, _ = env
    reply = buy(desk, 100_000)                               # quá sức mua kể cả khi vay: bị từ chối
    assert not reply["ok"]
    st = desk.state()
    assert st["margin"]["enabled"] is False and st["margin"].get("principal") is None
    assert not any("Đã bật giao dịch ký quỹ" in a["text"] for a in st["alerts"])
    reply = buy(desk, 100, use_margin=True)                  # lệnh nhỏ đủ tiền: vẫn tự bật, chưa vay
    assert reply["ok"] and desk.state()["margin"]["enabled"] and desk.state()["margin"]["principal"] == 0


def test_position_mark_price_has_board_color(env):
    """Cột Giá TT trong danh mục tô màu như bảng điện (so với tham chiếu/trần/sàn của mã)."""
    from src.app.trading_desk import price_tone
    clock, market, desk, _ = env
    assert buy(desk, 100, use_margin=False)["ok"]
    stamp = clock().strftime("%Y/%m/%d %H:%M:%S")
    market.norm.feed({"topic": "trade.SSI", "data": {"s": "SSI", "t": stamp, "p": "20450", "q": "100",
                                                     "v": "100", "si": "B"}}, clock())
    (pos,) = desk.state()["positions"]
    assert pos["mark"] == 20450 and pos["mark_source"] == "truc_tiep"
    assert pos["tone"] == "up" and pos["ref"] == 20400          # 20.450 > tham chiếu 20.400: xanh
    band = (20400, 21800, 19000)
    assert [price_tone(p, band) for p in (21800, 21900, 19000, 20400, 20500, 20000)] == [
        "ceiling", "ceiling", "floor", "ref", "up", "down"]
    assert price_tone(20450, None) is None and price_tone(None, band) is None
    assert price_tone(20450, (20400, None, None)) == "up"       # chỉ biết tham chiếu: vẫn tô tăng/giảm


def test_eod_band_reads_reference_ceiling_floor():
    from src.data.market_store import eod_band
    eod = {"cols": ["s", "ex", "ref", "ce", "fl", "p"],
           "rows": {"HPG": ["HPG", "HOSE", 20450, 21850, 19050, 20500], "XYZ": ["XYZ", "HOSE", None, None, None, 1]}}
    assert eod_band(eod, "HPG") == (20450, 21850, 19050)
    assert eod_band(eod, "XYZ") is None and eod_band(eod, "KHONG") is None and eod_band(None, "HPG") is None


def test_call_then_forced_sale_next_working_day_with_alerts(env):
    clock, _, desk, tmp_path = env
    desk.handle({"type": "margin_on"})
    assert buy(desk, 1000)["ok"]
    # Thứ Hai 09/11: tham chiếu 15.200 (giá mẫu) → TS 7.600.000 / nợ ≈10.19 triệu ≈ 74,6% ≤ 75%
    clock.now = vn(9, 10)
    desk.market = Market(clock, 15200, 16250, 14150)
    desk.market.book([(15200, 5000)], [(15250, 5000)])
    status = desk.margin_check(force=True)
    assert status.level.value == "CALL" and status.liquidation_from.isoformat() == "2026-11-10"
    assert desk.alerts[-1]["level"] == "CALL" and "10/11/2026" in desk.alerts[-1]["text"]
    desk.margin_check(force=True)
    assert sum(a["level"] == "CALL" for a in desk.alerts) == 1  # không báo trùng
    # Thứ Ba 10/11: tới hạn xử lý → bán giải chấp giả lập vào bên mua thật
    clock.now = vn(10, 10)
    desk.market = Market(clock, 15200, 16250, 14150)
    desk.market.book([(15200, 5000)], [(15250, 5000)])
    desk.tick()
    levels = [a["level"] for a in desk.alerts]
    assert "LIQUIDATION_DUE" in levels and levels[-1] == "SOLD"
    sells = [o for o in desk.state()["orders"] if o["side"] == "SELL"]
    assert sells and sells[0]["filled"] > 0 and sells[0]["filled"] < 1000
    assert desk.margin_check(force=True).ratio >= 85         # tiền bán chờ về trừ vào nợ quy đổi
    assert [a["level"] for a in desk.alerts][-4:] == ["CALL", "LIQUIDATION_DUE", "SOLD", "SAFE"]
    # Thông báo được lưu: mở lại bàn giao dịch vẫn thấy, và không báo lại mức cũ
    again = TradingDesk(desk.market, tmp_path, account_id="mtest", now_fn=clock)
    assert [a["level"] for a in again.alerts][-2:] == ["SOLD", "SAFE"]
    again.margin_check(force=True)
    assert len(again.alerts) == len(desk.alerts)


def test_deposit_repays_debt_then_margin_can_be_turned_off(env):
    clock, _, desk, _ = env
    desk.handle({"type": "margin_on"})
    buy(desk, 1000)
    clock.now += timedelta(minutes=1)
    debt = desk.state()["margin"]["debt"]
    assert debt > 0
    reply = desk.handle({"type": "deposit", "amount": 20_000_000})
    assert reply["ok"]
    # Thông báo nói rõ tiền nạp đã tự trả nợ (người dùng từng tưởng khoản vay "biến mất").
    assert f"{debt:,.0f} đồng trong số tiền nạp đã tự động trả nợ" in reply["message"]
    assert "đã hết nợ vay" in reply["message"]
    st = desk.state()
    assert st["margin"]["debt"] == 0 and st["margin"]["interest"] == 0
    assert st["positions"][0]["quantity"] == 1000           # cổ phiếu mua bằng tiền vay vẫn giữ
    assert desk.handle({"type": "margin_off"})["ok"]
    assert desk.state()["margin"]["enabled"] is False


def test_small_deposit_repays_part_of_debt_and_says_what_is_left(env):
    clock, _, desk, _ = env
    desk.handle({"type": "margin_on"})
    buy(desk, 1000)
    clock.now += timedelta(minutes=1)
    debt = desk.state()["margin"]["debt"]
    reply = desk.handle({"type": "deposit", "amount": 1_000_000})
    assert "1,000,000 đồng trong số tiền nạp đã tự động trả nợ" in reply["message"]
    assert f"dư nợ còn {debt - 1_000_000:,.0f} đồng" in reply["message"]
    assert desk.state()["margin"]["debt"] == debt - 1_000_000


def test_deposit_without_debt_says_nothing_about_repaying(env):
    _, _, desk, _ = env
    reply = desk.handle({"type": "deposit", "amount": 1_000_000})
    assert reply["ok"] and "trả nợ" not in reply["message"]


def test_sale_proceeds_settle_and_auto_repay_debt_with_alert(env):
    """Tiền bán cổ phiếu về (T+2) tự động trả nợ margin như VPBankS (chính sách eMargin mục 17);
    app gộp một tài khoản nên bất kỳ tiền bán nào cũng bị trừ vào nợ (khác thực tế chỉ tiểu khoản ký
    quỹ). Quy ước của app: ghi rõ bằng thông báo, không tách tiểu khoản."""
    clock, _, desk, _ = env
    desk.handle({"type": "margin_on"})
    assert buy(desk, 1000)["ok"]                              # vay ~10.180.675 (cùng ca với test trên)
    assert desk.state()["margin"]["debt"] == 10_180_675
    clock.now = vn(9, 13, 1)                                  # CP về sau T+2 của 05/11
    desk.market = Market(clock, 20400, 21800, 19000)
    desk.market.book([(20400, 5000)], [(20450, 5000)])
    before_alerts = len(desk.state()["alerts"])               # cho đồng hồ chạy tới đây (CP về, lãi dồn)
    assert desk.account.available_shares("SSI") == 1000
    reply = desk.handle({"type": "order", "symbol": "SSI", "side": "SELL", "order_type": "LO",
                        "quantity": 1000, "price": 20400})
    assert reply["ok"]
    order = desk.state()["orders"][0]                         # mới nhất trước (đảo ngược)
    assert order["side"] == "SELL" and order["filled"] == 1000
    # Bán xong (tiền chờ T+2): chưa có thông báo trả nợ (tiền chưa về).
    debt = desk.state()["margin"]["debt"]                     # nợ gốc 10.180.675 + vài ngày lãi dồn
    assert debt > 10_180_675
    assert len(desk.state()["alerts"]) == before_alerts
    proceeds = 1000 * 20400 - round(1000 * 20400 * 0.0015) - round(1000 * 20400 * 0.001)
    clock.now = vn(11, 13, 1)                                 # tiền bán về sau T+2 của 09/11
    desk.market = Market(clock, 20400, 21800, 19000)
    desk.market.book([(20400, 5000)], [(20450, 5000)])
    st = desk.state()
    assert st["margin"]["debt"] == 0 and st["margin"]["principal"] == 0 and st["margin"]["interest"] == 0
    assert proceeds > debt                                    # đủ trả hết, còn dư thành tiền khả dụng
    alert = st["alerts"][0]                                   # mới nhất trước (đảo ngược)
    assert alert["level"] == "INFO"
    assert f"Tiền bán về {proceeds:,.0f} đồng" in alert["text"]
    # Số đã trả = gốc + toàn bộ lãi tới lúc tiền về (lớn hơn dư nợ đọc lúc bán vì lãi còn chạy 2 ngày).
    repaid = 10_180_675 + desk.account.margin.paid_interest
    assert repaid > debt
    assert f"trả nợ margin {repaid:,.0f} đồng" in alert["text"]
    assert "đã hết nợ vay" in alert["text"]
    assert "gộp một tài khoản" in alert["text"]
    assert len(st["alerts"]) == before_alerts + 1              # chỉ báo đúng một lần


def test_repay_alert_survives_margin_check_running_first(env):
    """Lỗi tìm ra 28/11/2026: trên dịch vụ thật, vòng `tick` (kiểm tra margin) cho đồng hồ tài khoản chạy
    và trả nợ TRƯỚC khi giao diện gọi `state()`, nên cách cũ (so nợ trước/sau trong state) không báo."""
    clock, _, desk, _ = env
    desk.handle({"type": "margin_on"})
    assert buy(desk, 1000)["ok"]
    clock.now = vn(9, 13, 1)
    desk.market = Market(clock, 20400, 21800, 19000)
    desk.market.book([(20400, 5000)], [(20450, 5000)])
    desk.state()
    assert desk.handle({"type": "order", "symbol": "SSI", "side": "SELL", "order_type": "LO",
                        "quantity": 1000, "price": 20400})["ok"]
    before = len(desk.state()["alerts"])
    clock.now = vn(11, 13, 1)                                 # tiền bán về
    desk.market = Market(clock, 20400, 21800, 19000)
    desk.market.book([(20400, 5000)], [(20450, 5000)])
    desk.tick()                                               # vòng định kỳ chạy trước: trả nợ ở đây
    st = desk.state()
    assert st["margin"]["debt"] == 0
    assert len(st["alerts"]) == before + 1
    assert "tự động trả nợ margin" in st["alerts"][0]["text"]
    assert len(desk.state()["alerts"]) == before + 1          # không báo lặp


def test_sale_proceeds_without_debt_do_not_alert(env):
    """Không nợ thì tiền bán về như bình thường, không có thông báo trả nợ."""
    clock, _, desk, _ = env
    assert buy(desk, 100, use_margin=False)["ok"]
    clock.now = vn(9, 13, 1)
    desk.market = Market(clock, 20400, 21800, 19000)
    desk.market.book([(20400, 5000)], [(20450, 5000)])
    assert desk.handle({"type": "order", "symbol": "SSI", "side": "SELL", "order_type": "LO",
                        "quantity": 100, "price": 20400})["ok"]
    clock.now = vn(11, 13, 1)
    desk.market = Market(clock, 20400, 21800, 19000)
    desk.market.book([(20400, 5000)], [(20450, 5000)])
    st = desk.state()
    assert not any("trả nợ margin" in a["text"] for a in st["alerts"])
