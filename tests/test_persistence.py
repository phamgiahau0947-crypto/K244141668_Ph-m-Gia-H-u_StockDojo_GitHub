from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import json

import pytest

from src.data.schema import DailyInfo, Exchange, PriceLevel, Quote, Session, VN_TZ
from src.finance.account import AccountMode, SimAccount
from src.finance.margin import MarginPolicy, SecurityMargin
from src.finance.orders import OrderRequest
from src.finance.persistence import AccountStore, PersistenceError, StorageConflict, _canonical, _decode, _encode
from src.finance.rules import OrderSide, OrderType


def at(day=9,hour=10):
    return datetime(2026,11,day,hour,tzinfo=VN_TZ)


def info(day=9):
    return DailyInfo("SSI",Exchange.HOSE,date(2026,11,day),20000,21400,18600)


def account(mode=AccountMode.LIVE,capital=10000000):
    return SimAccount("same_id",capital,mode=mode,max_quote_age=timedelta(seconds=10))


def place(a,qty=100,side=OrderSide.BUY,moment=None):
    moment=moment or at()
    return a.place(OrderRequest("SSI",Exchange.HOSE,side,OrderType.LO,qty,20000),
                moment=moment,daily_info=info(moment.day),market_session=Session.CONTINUOUS)


def process(a,volume=100,moment=None):
    moment=moment or at()
    q=Quote("SSI",moment,(PriceLevel(19900,volume),),(PriceLevel(20000,volume),),"synthetic")
    return a.process(q,daily_info=info(moment.day),moment=moment,market_session=Session.CONTINUOUS)


def rewrite_record(path,mutate):
    record=json.loads(path.read_text(encoding="utf-8"))
    record.pop("sha256")
    mutate(record)
    record["sha256"]=hashlib.sha256(_canonical(record)).hexdigest()
    path.write_bytes(_canonical(record))


def test_roundtrip_orders_reservations_history_and_no_reused_liquidity(tmp_path):
    a=account()
    place(a,qty=200)
    process(a)
    store=AccountStore(tmp_path)
    store.save(a)
    loaded=store.load("same_id",AccountMode.LIVE)
    assert loaded.snapshot()==a.snapshot() and loaded.orders==a.orders
    assert loaded.history==a.history and loaded.executions==a.executions
    assert loaded._matcher.book is loaded._book
    assert process(loaded)[0].order.filled_quantity == 100
    assert loaded.snapshot().cash == a.snapshot().cash
    store.save(loaded)
    assert store.load("same_id","live").snapshot()==loaded.snapshot()


def test_t2_and_pending_sale_cash_survive_restart_exactly_once(tmp_path):
    a=account()
    place(a)
    process(a)
    store=AccountStore(tmp_path)
    store.save(a)
    b=store.load("same_id","live")
    b.advance(at(11,13))
    assert b.available_shares("SSI")==100
    place(b,side=OrderSide.SELL,moment=at(11,13))
    q=Quote("SSI",at(11,13),(PriceLevel(20000,100),),(PriceLevel(20100,100),),"synthetic")
    b.process(q,daily_info=info(11),moment=at(11,13),market_session=Session.CONTINUOUS)
    store.save(b)
    c=store.load("same_id","live")
    c.advance(at(13,13))
    assert c.available_cash==9992000  # mua 2.003.000; bán ròng 1.995.000
    before=c.snapshot()
    c.advance(at(13,13))
    assert c.snapshot()==before


def test_live_replay_same_id_use_separate_paths_and_state(tmp_path):
    store=AccountStore(tmp_path)
    live=account()
    replay=account(AccountMode.REPLAY,20000000)
    place(replay)
    assert store.save(live)!=store.save(replay)
    assert not store.load("same_id","live").orders
    assert store.load("same_id","replay").reserved_cash==2003000


def test_margin_debt_interest_and_call_deadline_survive_restart(tmp_path):
    a=account(capital=10100000)
    a.enable_margin(MarginPolicy((SecurityMargin("SSI",Decimal("0.5"),Decimal("0.5"),25000),)),moment=at())
    place(a,qty=1000)
    process(a,volume=1000)
    a.margin_status({"SSI":14000},moment=at(11,13))
    store=AccountStore(tmp_path)
    store.save(a)
    b=store.load("same_id","live")
    assert b.margin_status({"SSI":14000},moment=at(16,13))==a.margin_status({"SSI":14000},moment=at(16,13))
    assert b.liquidation_plan({"SSI":14000},moment=at(16,13))==a.liquidation_plan({"SSI":14000},moment=at(16,13))


def test_old_copy_cannot_overwrite_newer_revision(tmp_path):
    store=AccountStore(tmp_path)
    a=account()
    store.save(a)
    b=store.load("same_id","live")
    c=store.load("same_id","live")
    place(b)
    store.save(b)
    with pytest.raises(StorageConflict):
        store.save(c)
    assert store.load("same_id","live").orders==b.orders


def test_failed_replace_preserves_last_good_snapshot_and_cleans_lock(tmp_path,monkeypatch):
    store=AccountStore(tmp_path)
    a=account()
    path=store.save(a)
    before=path.read_bytes()
    place(a)
    def fail_replace(*args):
        raise OSError("giả lập tắt khi thay thế")
    monkeypatch.setattr("src.finance.persistence.os.replace",fail_replace)
    with pytest.raises(OSError):
        store.save(a)
    assert path.read_bytes()==before
    assert not path.with_suffix(".lock").exists()
    assert not list(path.parent.glob("*.tmp"))
    assert not store.load("same_id","live").orders


def test_truncated_checksum_version_and_identity_errors_are_clear(tmp_path):
    store=AccountStore(tmp_path)
    path=store.save(account())
    valid=path.read_bytes()
    path.write_bytes(valid[:30])
    with pytest.raises(PersistenceError):
        store.load("same_id","live")
    path.write_bytes(valid)
    rewrite_record(path,lambda r:r.update(version=99))
    with pytest.raises(PersistenceError,match="Phiên bản"):
        store.load("same_id","live")
    path.write_bytes(valid)
    rewrite_record(path,lambda r:r.update(mode="replay"))
    with pytest.raises(PersistenceError,match="không thuộc"):
        store.load("same_id","live")


def test_recomputed_checksum_does_not_hide_inconsistent_cash(tmp_path):
    store=AccountStore(tmp_path)
    path=store.save(account())
    def corrupt(record):
        state=_decode(record["payload"])
        state["account"]["_cash"]+=1
        record["payload"]=_encode(state)
    rewrite_record(path,corrupt)
    with pytest.raises(PersistenceError,match="Tiền không khớp"):
        store.load("same_id","live")


def test_lock_does_not_get_removed_by_another_writer(tmp_path):
    store=AccountStore(tmp_path)
    a=account()
    path=store.save(a)
    lock=path.with_suffix(".lock")
    lock.write_text("another process",encoding="utf-8")
    with pytest.raises(StorageConflict):
        store.save(a)
    assert lock.exists()


@pytest.mark.parametrize("bad",["../other","..\\other","x/y","", "name.json"])
def test_account_path_cannot_escape_namespace(tmp_path,bad):
    with pytest.raises(PersistenceError):
        AccountStore(tmp_path).load(bad,"live")


# ----- Bổ sung vốn -----

def test_deposit_roundtrip_and_tampered_deposit_rejected(tmp_path):
    a=account()
    place(a,qty=200)
    process(a)
    a.deposit(5_000_000,moment=at(9,11))
    store=AccountStore(tmp_path)
    path=store.save(a)
    b=store.load("same_id",AccountMode.LIVE)
    assert b.deposits==a.deposits and b.contributed_capital==15_000_000
    assert b.snapshot().cash==a.snapshot().cash
    def bump(record):  # sửa số tiền nạp mà không sửa tiền mặt: phải bị phát hiện
        text=json.dumps(record["payload"]).replace('"5000000"','"6000000"')
        record["payload"]=json.loads(text)
    rewrite_record(path,bump)
    with pytest.raises(PersistenceError):
        store.load("same_id",AccountMode.LIVE)


def test_old_snapshot_without_deposits_field_still_loads(tmp_path):
    a=account()
    place(a)
    process(a)
    store=AccountStore(tmp_path)
    path=store.save(a)
    def drop(record):  # giả lập file lưu trước khi có tính năng bổ sung vốn
        pairs=record["payload"]["map"]
        for pair in pairs:
            if pair[0]=="account":
                pair[1]["map"]=[kv for kv in pair[1]["map"] if kv[0]!="_deposits"]
    rewrite_record(path,drop)
    b=store.load("same_id",AccountMode.LIVE)
    assert b.deposits==() and b.contributed_capital==10_000_000
