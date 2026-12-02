"""Kiểm thử nhiều tài khoản ảo: tạo song song, luôn chạy, khớp độc lập, đổi tên, xóa vào thùng rác."""
import json
from datetime import datetime, timedelta

import pytest

from src.app.accounts import MAIN_NAME, REGISTRY_NAME, TRASH_NAME, DeskGroup, deleted_accounts
from src.app.evidence import evidence_path, read_rows
from src.app.trading_desk import TradingDesk
from src.data.schema import VN_TZ, Session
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


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    market = FakeMarket(clock)
    market.book("SSI", [(20400, 1000), (20350, 5000)], [(20450, 300), (20500, 2000)])
    # Tài khoản cũ "live" đã có giao dịch, như máy đã dùng trước khi có nhiều tài khoản.
    old = TradingDesk(market, tmp_path, initial_cash=100_000_000, now_fn=clock)
    old.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                "quantity": 100, "price": 20450})
    clock.tick()
    return clock, market, DeskGroup(market, tmp_path, now_fn=clock)


def order(group, quantity, price, **kw):
    return group.handle({"type": "order", "symbol": "SSI", "side": "BUY", "order_type": "LO",
                         "quantity": quantity, "price": price, **kw})


def test_tai_khoan_cu_thanh_tai_khoan_chinh(env):
    _, _, group = env
    state = group.state()
    assert state["account_id"] == "live" and state["account_name"] == MAIN_NAME
    assert [a["name"] for a in state["accounts"]] == [MAIN_NAME]
    assert state["executions"]  # lệnh cũ còn nguyên


def test_tao_tai_khoan_moi_giu_tai_khoan_cu(env, tmp_path):
    _, _, group = env
    reply = group.handle({"type": "account_new", "name": "Thử lướt sóng", "capital": 50_000_000})
    assert reply["ok"], reply
    state = group.state()
    assert state["account_name"] == "Thử lướt sóng" and state["initial"] == 50_000_000
    assert not state["setup_needed"] and not state["orders"]
    assert len(state["accounts"]) == 2
    assert (tmp_path / "live" / f"{reply['account_id']}.json").exists()
    assert group.desks["live"].account.executions  # tài khoản chính không bị đụng
    registry = json.loads((tmp_path / "live" / REGISTRY_NAME).read_text(encoding="utf-8"))
    assert registry["active"] == reply["account_id"]


def test_hai_tai_khoan_cung_chay_khop_doc_lap(env, tmp_path):
    clock, market, group = env
    assert order(group, 500, 20400)["ok"]                    # tài khoản chính: LO chờ
    new_id = group.handle({"type": "account_new", "name": "TK2", "capital": 50_000_000})["account_id"]
    clock.tick()
    assert order(group, 500, 20400)["ok"]                    # TK2 (đang chọn): LO chờ cùng giá
    assert group.watched() == {"SSI"}
    clock.tick(5)
    market.book("SSI", [(20350, 1000)], [(20400, 600), (20450, 300)])  # chỉ 600 CP chào bán 20.400
    group.on_quotes({"SSI"})
    main = [o for o in group.desks["live"].account.orders if o.price == 20400][0]
    second = group.desks[new_id].account.orders[0]
    # Mỗi tài khoản khớp độc lập với sổ thật (không tranh 600 CP của nhau).
    assert main.filled_quantity == 500 and second.filled_quantity == 500
    # Tài khoản chính có thêm 1 lần khớp từ fixture; mỗi tài khoản ghi file bằng chứng riêng.
    assert [r["price"] for r in read_rows(evidence_path(tmp_path / "live", "live"))] == [20450, 20400]
    assert [r["account_id"] for r in read_rows(evidence_path(tmp_path / "live", new_id))] == [new_id]


def test_lenh_co_account_id_di_dung_tai_khoan(env):
    _, _, group = env
    new_id = group.handle({"type": "account_new", "name": "TK2", "capital": 50_000_000})["account_id"]
    assert group.active_id == new_id
    assert order(group, 100, 20300, account_id="live")["ok"]
    assert len(group.desks["live"].account.orders) == 2
    assert not group.desks[new_id].account.orders


def test_doi_ten_va_nap_lai(env, tmp_path):
    clock, market, group = env
    assert group.handle({"type": "account_rename", "account_id": "live", "name": "  Gốc   chính "})["ok"]
    new_id = group.handle({"type": "account_new", "name": "TK2", "capital": 50_000_000})["account_id"]
    dup = group.handle({"type": "account_rename", "account_id": new_id, "name": "gốc chính"})
    assert not dup["ok"] and "Đã có" in dup["message"]
    assert not group.handle({"type": "account_rename", "account_id": new_id, "name": "   "})["ok"]
    reopened = DeskGroup(market, tmp_path, now_fn=clock)
    assert [a["name"] for a in reopened.accounts()] == ["Gốc chính", "TK2"]
    assert reopened.active_id == new_id


def test_xoa_vao_thung_rac_va_khong_xoa_tai_khoan_cuoi(env, tmp_path):
    _, _, group = env
    last = group.handle({"type": "account_delete", "account_id": "live"})
    assert not last["ok"] and "ít nhất một" in last["message"]
    new_id = group.handle({"type": "account_new", "name": "TK2", "capital": 50_000_000})["account_id"]
    group.handle({"type": "account_select", "account_id": "live"})
    reply = group.handle({"type": "account_delete", "account_id": "live"})
    assert reply["ok"], reply
    assert group.active_id == new_id and set(group.desks) == {new_id}
    assert not (tmp_path / "live" / "live.json").exists()
    trash = list((tmp_path / TRASH_NAME).iterdir())
    assert len(trash) == 1 and (trash[0] / "live.json").exists()
    assert (trash[0] / "live_khop.jsonl").exists()            # bằng chứng khớp đi cùng
    assert deleted_accounts(tmp_path)[0]["name"] == MAIN_NAME


def test_khong_dat_lai_von_tai_khoan_da_giao_dich(env):
    _, _, group = env
    reply = group.handle({"type": "reset", "capital": 10_000_000})
    assert not reply["ok"] and "Tạo tài khoản mới" in reply["message"]
    assert group.desks["live"].account.executions


def test_tai_khoan_moi_hoan_toan_van_dat_von_lan_dau(tmp_path):
    clock = Clock()
    group = DeskGroup(FakeMarket(clock), tmp_path, now_fn=clock)
    assert group.state()["setup_needed"]
    assert group.handle({"type": "reset", "capital": 20_000_000})["ok"]
    assert group.state()["initial"] == 20_000_000 and not group.state()["setup_needed"]


def test_doi_tai_khoan_bao_giao_dien_cap_nhat(env):
    _, _, group = env
    group.take_changed()
    group.handle({"type": "account_new", "name": "TK2", "capital": 50_000_000})
    assert group.take_changed()
    assert not group.take_changed()
