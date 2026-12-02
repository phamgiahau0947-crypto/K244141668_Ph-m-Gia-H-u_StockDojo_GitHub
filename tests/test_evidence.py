"""Kiểm thử bằng chứng khớp: ghi đúng lúc khớp, giữ giờ gốc của sổ lệnh, đối chiếu bắt được sai."""
from datetime import datetime, timedelta

from src.app.evidence import check_row, evidence_path, read_rows, reconcile
from src.app.trading_desk import TradingDesk
from src.data.schema import VN_TZ, Session
from src.finance.account import AccountMode
from src.ssi_api.normalize import SsiNormalizer

DAY = datetime(2026, 11, 9, tzinfo=VN_TZ).date()
T0 = datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ)
MASTER = [{"board": "HOSE", "symbol": "SSI", "tradingDate": "2026/11/09", "ceiling": 21800,
           "floor": 19000, "refPrice": 20400}]


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def tick(self, seconds=1):
        self.now += timedelta(seconds=seconds)


class FakeMarket:
    def __init__(self, clock):
        self.clock = clock
        self.norm = SsiNormalizer(DAY)
        self.norm.load_masterdata(MASTER)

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
        return True


def make(tmp_path):
    clock = Clock()
    market = FakeMarket(clock)
    market.book("SSI", [(20400, 1000), (20350, 5000)], [(20450, 300), (20500, 2000)])
    desk = TradingDesk(market, tmp_path, initial_cash=100_000_000, now_fn=clock)
    return clock, market, desk


def buy(desk, quantity, price):
    return desk.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                        "quantity": quantity, "price": price})


def rows_of(tmp_path, account_id="live"):
    path = evidence_path(tmp_path / AccountMode.LIVE.value, account_id)
    return read_rows(path) if path.exists() else []


def test_khop_ngay_qua_hai_muc_ghi_hai_dong_giu_gio_goc_so_lenh(tmp_path):
    clock, _, desk = make(tmp_path)
    clock.tick(3)  # sổ lệnh gửi lúc 10:00:00, lệnh đặt lúc 10:00:03 (bàn giao dịch đóng dấu lại giờ)
    assert buy(desk, 1000, 20500)["ok"]
    rows = rows_of(tmp_path)
    assert [(r["price"], r["quantity"]) for r in rows] == [(20450, 300), (20500, 700)]
    row = rows[0]
    assert row["kind"] == "lien_tuc" and row["session"] == "LO" and row["side"] == "BUY"
    assert row["book"]["source_time"] == T0.isoformat()  # giờ SSI gửi, không phải giờ khớp
    assert row["time"] == (T0 + timedelta(seconds=3)).isoformat()
    assert row["book"]["asks"] == [[20450, 300], [20500, 2000]]
    assert row["order"]["limit"] == 20500 and row["order"]["benchmark"] == 20450
    assert row["left_after"]["asks"] == [[20450, 0], [20500, 1300]]
    report = reconcile(rows, desk.account)
    assert report["ok"] == 2 and not report["problems"] and not report["missing_in_account"]


def test_lenh_chua_khop_khong_ghi_gi(tmp_path):
    _, _, desk = make(tmp_path)
    assert buy(desk, 500, 20300)["ok"]
    assert rows_of(tmp_path) == []


def test_lo_nam_cho_khop_sau_ghi_dung_gia_dat(tmp_path):
    clock, market, desk = make(tmp_path)
    assert buy(desk, 500, 20400)["ok"]
    clock.tick(5)
    market.book("SSI", [(20350, 1000)], [(20400, 800), (20450, 300)])
    desk.on_quotes({"SSI"})
    rows = rows_of(tmp_path)
    assert len(rows) == 1 and rows[0]["price"] == 20400 and rows[0]["quantity"] == 500
    assert check_row(rows[0]) == []
    assert not reconcile(rows, desk.account)["problems"]


def test_mo_lai_ban_giao_dich_khong_ghi_bu_lan_khop_cu(tmp_path):
    clock, market, desk = make(tmp_path)
    assert buy(desk, 300, 20450)["ok"]
    assert len(rows_of(tmp_path)) == 1
    clock.tick(2)
    reopened = TradingDesk(market, tmp_path, now_fn=clock)
    market.book("SSI", [(20400, 1000)], [(20500, 2000)])
    assert buy(reopened, 100, 20500)["ok"]
    rows = rows_of(tmp_path)
    assert len(rows) == 2 and rows[1]["price"] == 20500
    assert not reconcile(rows, reopened.account)["problems"]


def test_doi_chieu_bat_duoc_dong_bi_sua(tmp_path):
    clock, _, desk = make(tmp_path)
    clock.tick()
    assert buy(desk, 300, 20450)["ok"]
    row = dict(rows_of(tmp_path)[0])
    row["price"] = 20400  # giá tốt hơn mọi mức chào bán thật
    assert any("không có trong các mức chào" in i for i in check_row(row))
    row = dict(rows_of(tmp_path)[0], quantity=400)
    assert any("vượt KL chào" in i for i in check_row(row))
    report = reconcile([row], desk.account)
    assert any("khác sổ khớp" in i for i in report["problems"][row["execution_id"]])


def test_khop_dinh_ky_kiem_gia_va_tong_kl_dot():
    base = {"execution_id": "e1", "symbol": "HPG", "kind": "dinh_ky", "side": "BUY", "price": 21350, "quantity": 600,
            "order": {"type": "LO", "now_type": "LO", "limit": 21400},
            "auction": {"session": "ATO", "time": "2026-11-09T09:15:00.031000+07:00",
                        "price": 21350, "volume": 1000}}
    assert check_row(base) == []
    assert any("không chạm giá đợt" in i for i in check_row(
        dict(base, order={"type": "LO", "now_type": "LO", "limit": 21300})))
    assert any("khác giá đợt" in i for i in check_row(dict(base, price=21400)))
    second = dict(base, execution_id="e2")
    report = reconcile([base, second])  # 600 + 600 > 1.000 KL thật của đợt
    assert any("vượt KL thật của đợt" in i for v in report["problems"].values() for i in v)
