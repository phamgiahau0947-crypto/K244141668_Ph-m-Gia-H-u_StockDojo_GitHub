from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.data.schema import DailyInfo, Exchange, PriceLevel, Quote, Session, VN_TZ
from src.finance.account import SimAccount
from src.finance.margin import MarginFacility, MarginLevel, MarginPolicy, SecurityMargin
from src.finance.orders import OrderError, OrderRequest
from src.finance.rules import OrderSide, OrderType


def at(day=9,hour=10):
    return datetime(2026,11,day,hour,tzinfo=VN_TZ)


def policy(**kwargs):
    return MarginPolicy((SecurityMargin("SSI",Decimal("0.5"),Decimal("0.5"),25000),),**kwargs)


def info(day=9,ref=20000):
    return DailyInfo("SSI",Exchange.HOSE,date(2026,11,day),ref,
                     21400 if ref==20000 else 14950,18600 if ref==20000 else 13050)


def quote(moment=None,price=20000,volume=1000):
    return Quote("SSI",moment or at(),(PriceLevel(price-100,volume),),
                  (PriceLevel(price,volume),),"synthetic")


def account(capital=10100000):
    a = SimAccount("margin",capital,max_quote_age=timedelta(seconds=10))
    a.enable_margin(policy(),moment=at())
    return a


def buy(a,qty=1000,price=20000):
    return a.submit(OrderRequest("SSI",Exchange.HOSE,OrderSide.BUY,OrderType.LO,qty,price),
        quote(volume=qty),daily_info=info(),moment=at(),market_session=Session.CONTINUOUS)


def test_only_actual_fill_borrows_and_interest_is_calendar_days():
    a = account()
    o = a.place(OrderRequest("SSI",Exchange.HOSE,OrderSide.BUY,OrderType.LO,1000,20000),
                moment=at(),daily_info=info(),market_session=Session.CONTINUOUS)
    assert a.margin_debt == 0 and a.reserved_cash == 10100000
    a.process(quote(),daily_info=info(),moment=at(),market_session=Session.CONTINUOUS)
    assert a.margin_debt == 9930000
    a.advance(at(16))
    daily = (Decimal(9930000)*Decimal("0.135")/365).quantize(Decimal("0.01"))
    assert a.interest_cost == daily*7
    before = a.margin_debt
    a.advance(at(16))
    assert a.margin_debt == before


def test_insufficient_equity_and_unlisted_symbol_have_no_credit():
    a = account(1000000)
    with pytest.raises(OrderError):
        buy(a)
    assert not a.orders and a.margin_debt == 0
    req = OrderRequest("HPG",Exchange.HOSE,OrderSide.BUY,OrderType.LO,100,20000)
    other = DailyInfo("HPG",Exchange.HOSE,date(2026,11,9),20000,21400,18600)
    with pytest.raises(OrderError):
        a.place(req,moment=at(),daily_info=other,market_session=Session.CONTINUOUS)


def test_cancelling_unfilled_credit_reservation_creates_no_interest():
    a = account()
    o = a.place(OrderRequest("SSI",Exchange.HOSE,OrderSide.BUY,OrderType.LO,1000,20000),
                 moment=at(),daily_info=info(),market_session=Session.CONTINUOUS)
    a.cancel(o.id,moment=at(),daily_info=info(),market_session=Session.CONTINUOUS)
    a.advance(at(16))
    assert a.margin_debt == 0 and a.available_cash == 10100000


@pytest.mark.parametrize("ratio,level", [(86,MarginLevel.SAFE),(85,MarginLevel.WARNING),
    (81,MarginLevel.WARNING),(80,MarginLevel.CALL),(75,MarginLevel.CALL),(74,MarginLevel.CALL)])
def test_thresholds_use_converted_assets_over_net_debt(ratio,level):
    a = account()
    # Bộ dữ liệu tài khoản mô phỏng chủ động để kiểm tra đúng từng biên.
    a._positions={"SSI":20000}
    a._margin_refs={"SSI":20000}
    a._cash=Decimal(0)
    a._margin.principal=Decimal(100000000)
    a._margin.tranches=[(date(2026,11,9),date(2027,2,8),Decimal(100000000))]
    # 16:00 là NGOÀI phiên: giá tính TSBĐ = giá đóng cửa (marks), không phải tham chiếu.
    status=a.margin_status({"SSI":ratio*100},moment=at(9,16))
    assert status.ratio == ratio
    assert status.level == level


def test_zero_net_debt_has_no_infinite_ratio_and_no_call():
    a = account()
    status=a.margin_status({},moment=at())
    assert status.ratio is None and status.level == MarginLevel.SAFE


def info_at(day, ref):
    """HOSE ±7%: trần làm tròn xuống, sàn làm tròn lên theo bước 50đ (vùng 10.000–49.950)."""
    return DailyInfo("SSI",Exchange.HOSE,date(2026,11,day),ref,int(ref*1.07)//50*50,-(-int(ref*0.93)//50)*50)


def test_call_between_75_and_80_waits_for_deadline_then_sells_to_85():
    """VPBankS mục 15.1: Rtt < 80% → có 3 ngày làm việc bổ sung; hết hạn mà Rtt < 85% thì bán."""
    a=account()
    buy(a)  # 1.000 SSI × 20.000 + phí 30.000, vốn 10.100.000 → nợ 9.930.000
    # 15:30 thứ Tư 11/11 (ngoài phiên): giá đóng cửa 15.500 → TS 7.750.000 / 9.930.000 = 78,05%
    first=a.margin_status({"SSI":15500},moment=at(11,15))
    assert first.level == MarginLevel.CALL and first.deadline == date(2026,11,16)  # 12, 13, 16
    assert first.liquidation_from is None and not first.reasons
    # Nợ đã gồm 2 ngày lãi: 9.930.000 × 13,5%/365 = 3.672,74/ngày → 9.937.345,48.
    # Nộp thêm để về 85%: 9.937.345,48 − 7.750.000/0,85 (9.117.647,06) = 819.698,42 → 819.699
    assert first.net_debt == Decimal("9937345.48") and first.required_cash == 819699
    assert not a.liquidation_plan({"SSI":15500},moment=at(16,13),refs={"SSI":15500}).items
    plan=a.liquidation_plan({"SSI":15500},moment=at(17,13),refs={"SSI":15500})
    assert plan.status.level == MarginLevel.LIQUIDATION_DUE and "Hết hạn bổ sung" in plan.status.reasons[0]
    assert plan.items and not plan.shortfall and 0 < plan.items[0].quantity < 1000
    q=Quote("SSI",at(17,13),(PriceLevel(15500,1000),),(PriceLevel(15550,1000),),"synthetic")
    orders=a.liquidate({"SSI":15500},{"SSI":q},{"SSI":info_at(17,15500)},
                       moment=at(17,13),market_sessions={"SSI":Session.CONTINUOUS})
    assert orders and orders[0].filled_quantity == plan.items[0].quantity
    assert a.margin_debt > 9900000  # tiền bán vẫn chờ T+2
    assert a.margin_status({"SSI":15500},moment=at(17,13)).ratio >= 85
    a.advance(at(19,13))
    assert a.margin_debt < 9900000


def test_ratio_at_or_below_75_sells_from_next_working_day():
    """VPBankS mục 15.2: Rtt ≤ 75% → xử lý từ ngày làm việc liền sau, không chờ hết hạn bổ sung."""
    a=account()
    buy(a)
    # Giá đóng cửa 14.000: TS 7.000.000 / 9.930.000 = 70,49%
    status=a.margin_status({"SSI":14000},moment=at(11,15))
    assert status.level == MarginLevel.CALL and status.liquidation_from == date(2026,11,12)
    plan=a.liquidation_plan({"SSI":14000},moment=at(12,10),refs={"SSI":14000})
    assert plan.status.level == MarginLevel.LIQUIDATION_DUE and "≤ 75%" in plan.status.reasons[0]
    assert plan.items and not plan.shortfall


def test_ratio_uses_reference_price_during_session_not_live_price():
    """Trong phiên giá tính TSBĐ = tham chiếu: giá khớp giảm mạnh trong phiên không tạo call ngay."""
    a=account()
    buy(a)
    assert a.margin_status({"SSI":14000},moment=at(9,11)).level == MarginLevel.SAFE
    assert a.margin_status({"SSI":14000},moment=at(9,15)).level == MarginLevel.CALL  # sau 15:00


def test_no_forced_sale_of_unsettled_shares_even_zero_grace():
    a=account()
    a._margin.policy=policy(grace_days=0)
    buy(a)
    a.margin_status({"SSI":14000},moment=at(9,16))
    # 10/11: Rtt ≤ 75% từ hôm trước → tới hạn xử lý, nhưng CP mua 09/11 chưa về (T+2 là 11/11).
    plan=a.liquidation_plan({"SSI":14000},moment=at(10,10),refs={"SSI":14000})
    assert plan.status.level == MarginLevel.LIQUIDATION_DUE
    assert not plan.items and plan.shortfall


def test_reference_and_price_cap_limit_collateral_and_missing_marks_rejected():
    a=account()
    buy(a)
    status=a.margin_status({"SSI":30000},moment=at())
    assert status.collateral == 10000000  # trong phiên: min(tham chiếu 20k, chặn 25k)
    status=a.margin_status({"SSI":30000},moment=at(9,16))
    assert status.collateral == 12500000  # ngoài phiên: min(đóng cửa 30k, chặn 25k)
    a._margin_refs={}
    with pytest.raises(OrderError,match="Thiếu giá"):
        a.margin_status({},moment=at(9,16))


def test_loan_term_90_days_overdue_interest_and_forced_sale():
    """VPBankS mục 5, 15.3: khoản vay 90 ngày; quá hạn lãi 150% và xử lý tài sản thu nợ quá hạn."""
    f=MarginFacility(policy())
    f.borrow(Decimal(10000000),date(2026,11,9))
    # 09/11 + 90 ngày = Chủ nhật 07/02/2027 → ngày làm việc kế tiếp Thứ Hai 08/02/2027
    assert f.next_due() == date(2027,2,8)
    f.accrue(date(2027,2,8))
    normal=(Decimal(10000000)*Decimal("0.135")/365).quantize(Decimal("0.01"))
    assert f.interest == normal*91
    f.accrue(date(2027,2,9))   # ngày đầu quá hạn: 150%
    assert f.interest - normal*91 == (Decimal(15000000)*Decimal("0.135")/365).quantize(Decimal("0.01"))
    assert f.overdue_principal(date(2027,2,9)) == 10000000


def test_credit_cap_50_billion():
    f=MarginFacility(policy())
    f.borrow(Decimal(49_999_999_000),date(2026,11,9))
    with pytest.raises(OrderError,match="hạn mức"):
        f.borrow(Decimal(2_000),date(2026,11,9))


def test_repay_oldest_tranche_first():
    f=MarginFacility(policy())
    f.borrow(Decimal(1000),date(2026,11,9))
    f.borrow(Decimal(2000),date(2026,11,10))
    f.repay(Decimal(1500)+f.interest,date(2026,11,10))
    assert [t[2] for t in f.tranches] == [Decimal(1500)] and f.tranches[0][0] == date(2026,11,10)


def test_repayment_pays_interest_before_principal():
    f=MarginFacility(policy())
    f.borrow(Decimal(10000000),date(2026,11,9))
    f.accrue(date(2026,11,10))
    interest=f.interest
    assert f.repay(interest+100,date(2026,11,10)) == interest+100
    assert f.interest == 0 and f.principal == 9999900 and f.total_interest == interest


def test_invalid_configuration_rejected():
    with pytest.raises(ValueError):
        SecurityMargin("SSI",Decimal("0.6"),Decimal("0.5"),20000)
    with pytest.raises(ValueError):
        policy(liquidation=90)
    with pytest.raises(ValueError):
        policy(grace_days=-1)


def test_margin_fill_preserves_cash_held_for_another_nonmargin_symbol():
    a=account(4020000)
    hpg=DailyInfo("HPG",Exchange.HOSE,date(2026,11,9),20000,21400,18600)
    a.place(OrderRequest("HPG",Exchange.HOSE,OrderSide.BUY,OrderType.LO,100,20000),
            moment=at(),daily_info=hpg,market_session=Session.CONTINUOUS)
    buy(a,qty=200)
    assert a.margin_debt == 1989000
    assert a.reserved_cash == 2003000
    assert a.available_cash == 0


def test_buying_power_includes_fees_is_read_only_and_differs_with_credit():
    a=account()
    p=a.buying_power(20000,daily_info=info(),moment=at(),market_session=Session.CONTINUOUS)
    assert p.quantity == 1000 and p.reserved_credit == 9930000
    assert not a.orders and a.margin_debt == 0
    cash=SimAccount("cash",10100000,max_quote_age=timedelta(seconds=10))
    assert cash.buying_power(20000,daily_info=info(),moment=at(),market_session=Session.CONTINUOUS).quantity == 500


def test_multilevel_fill_uses_cumulative_loan_limit_not_last_fill_only(tmp_path):
    a=account(10160000)
    q=Quote("SSI",at(),(PriceLevel(19900,1000),),
        (PriceLevel(20000,300),PriceLevel(20100,700)),"synthetic")
    order=a.submit(OrderRequest("SSI",Exchange.HOSE,OrderSide.BUY,OrderType.LO,1000,20100),
        q,daily_info=info(),moment=at(),market_session=Session.CONTINUOUS)
    assert order.filled_quantity==1000
    assert a.margin_debt==9940105  # 20.070.000 + phí 30.105 - vốn 10.160.000
    from src.finance.persistence import AccountStore
    store=AccountStore(tmp_path)
    store.save(a)
    loaded=store.load("margin","live")
    assert loaded.margin_debt==a.margin_debt and loaded.executions==a.executions
