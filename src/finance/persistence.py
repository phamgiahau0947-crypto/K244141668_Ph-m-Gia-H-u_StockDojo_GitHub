"""Snapshot JSON có phiên bản, checksum, ghi thay thế nguyên tử.

Tách root/live/<id>.json và root/replay/<id>.json. Không dùng pickle hoặc
import tên lớp từ dữ liệu. Khôi phục cả ngân sách thanh khoản, benchmark,
ưu tiên lệnh và khoản vay để mở lại không khớp lặp hay mất tiền chờ T+2.
Khóa một người ghi và revision ngăn hai phiên cũ ghi đè nhau. Lock còn lại
sau sự cố sẽ báo rõ; chỉ xóa thủ công sau khi chắc chắn không còn người ghi.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from src.data.schema import DailyInfo, Exchange, PriceLevel, Quote, Session, VN_TZ
from src.finance.account import AccountMode, Execution, FeeSchedule, Settlement, SimAccount
from src.finance.calendar import TradingCalendar
from src.finance.matching import ContinuousMatcher, _Liquidity
from src.finance.margin import MarginFacility, MarginPolicy, SecurityMargin
from src.finance.orders import Fill, Order, OrderBook, OrderRequest, OrderStatus, Rejection
from src.finance.rules import OrderSide, OrderType, RuleIssue, local_time, valid_tick


class PersistenceError(ValueError):
    pass


class StorageConflict(PersistenceError):
    pass


_DATACLASSES = {c.__name__:c for c in (DailyInfo,PriceLevel,Quote,FeeSchedule,Execution,
    Settlement,TradingCalendar,_Liquidity,MarginPolicy,SecurityMargin,Fill,Order,
    OrderRequest,Rejection,RuleIssue)}
_ENUMS = {c.__name__:c for c in (Exchange,Session,AccountMode,OrderStatus,OrderSide,OrderType)}
_ACCOUNT_FIELDS = ("initial_cash","fees","_cash","_positions","_pending","_executions",
    "_reservations","_caps","_charges","_clock","_credit_reservations","_margin_marks","_margin_refs","_credit_drawn",
    "_deposits","_cash_only","_closed_margin_interest")
# Trường thêm sau khi đã có file lưu: file cũ thiếu trường này thì dùng giá trị mặc định.
# _cash_only (10/11/2026): file cũ chưa có → mọi lệnh cũ giữ hành vi cũ (được vay nếu bật margin).
# _closed_margin_interest (18/11/2026): lãi đã trả của các lần bật margin trước; file cũ = 0.
_ACCOUNT_DEFAULTS = {"_deposits": list, "_cash_only": frozenset, "_closed_margin_interest": Decimal}
_BOOK_FIELDS = ("calendar","_orders","_history","_rejections","_sequence","_clock")
_MATCH_FIELDS = ("max_quote_age","_liquidity","_benchmarks","_resting","_clock")
_MARGIN_FIELDS = ("policy","principal","interest","paid_interest","last_date","call_since",
    "liquidation_since","tranches")
_MARGIN_DEFAULTS = {"liquidation_since": lambda: None, "tranches": list}


def _encode(value):
    if isinstance(value,Enum):
        return {"enum":type(value).__name__,"value":value.value}
    if value is None or type(value) in (str,int,bool):
        return value
    if isinstance(value,datetime):
        return {"datetime":local_time(value).isoformat()}
    if type(value) is date:
        return {"date":value.isoformat()}
    if isinstance(value,timedelta):
        return {"duration":(value.days*86400+value.seconds)*1000000+value.microseconds}
    if isinstance(value,Decimal):
        if not value.is_finite():
            raise PersistenceError("Snapshot có số tiền không hữu hạn.")
        return {"decimal":str(value)}
    if isinstance(value,Fraction):
        return {"fraction":[value.numerator,value.denominator]}
    if is_dataclass(value) and type(value).__name__ in _DATACLASSES:
        return {"class":type(value).__name__,"fields":{f.name:_encode(getattr(value,f.name)) for f in fields(value)}}
    if isinstance(value,dict):
        return {"map":[[_encode(k),_encode(v)] for k,v in value.items()]}
    for cls,tag in ((tuple,"tuple"),(list,"list"),(frozenset,"frozenset")):
        if isinstance(value,cls):
            return {tag:[_encode(v) for v in value]}
    raise PersistenceError(f"Kiểu không được phép lưu: {type(value).__name__}.")


def _decode(value):
    if value is None or type(value) in (str,int,bool):
        return value
    if not isinstance(value,dict):
        raise PersistenceError("Kiểu JSON không hợp lệ.")
    if set(value)=={"enum","value"}:
        return _ENUMS[value["enum"]](value["value"])
    if set(value)=={"class","fields"}:
        cls = _DATACLASSES[value["class"]]
        if set(value["fields"]) != {f.name for f in fields(cls)}:
            raise PersistenceError("Các trường của đối tượng không khớp phiên bản.")
        return cls(**{k:_decode(v) for k,v in value["fields"].items()})
    if len(value)!=1:
        raise PersistenceError("Thẻ snapshot không hợp lệ.")
    tag,data = next(iter(value.items()))
    if tag=="datetime":
        return local_time(datetime.fromisoformat(data))
    if tag=="date":
        return date.fromisoformat(data)
    if tag=="duration":
        return timedelta(microseconds=data)
    if tag=="decimal":
        result=Decimal(data)
        if not result.is_finite():
            raise PersistenceError("Tiền không hữu hạn.")
        return result
    if tag=="fraction":
        return Fraction(*data)
    if tag=="map":
        pairs=[(_decode(k),_decode(v)) for k,v in data]
        result=dict(pairs)
        if len(result)!=len(pairs):
            raise PersistenceError("Khóa bị trùng trong snapshot.")
        return result
    if tag in ("list","tuple","frozenset"):
        return {"list":list,"tuple":tuple,"frozenset":frozenset}[tag](_decode(v) for v in data)
    raise PersistenceError("Thẻ snapshot không được hỗ trợ.")


def _state(obj,names):
    return {name:getattr(obj,name) for name in names}


def _assign(obj,state,names):
    if set(state)!=set(names):
        raise PersistenceError("Snapshot thiếu hoặc thừa trường trạng thái.")
    obj.__dict__.update(state)


def _validate(account: SimAccount) -> None:
    """Đối chiếu sổ khớp với tiền, cổ phiếu, phí và khoản chờ thanh toán."""
    clock=account._clock
    book=account._book
    if clock is not None:
        clock=local_time(clock)
    if book._clock!=clock or (account._matcher._clock is not None and
                            (clock is None or account._matcher._clock>clock)):
        raise PersistenceError("Đồng hồ các lớp không nhất quán.")
    if type(book._sequence) is not int or book._sequence<0:
        raise PersistenceError("Thứ tự ưu tiên không hợp lệ.")
    if account._cash<0:
        raise PersistenceError("Tiền mặt âm.")
    if account._margin:
        facility=account._margin
        if any(type(v) is not Decimal or not v.is_finite() or v<0 for v in
               (facility.principal,facility.interest,facility.paid_interest)):
            raise PersistenceError("Dư nợ không hợp lệ.")
        if clock is None or facility.last_date!=clock.date() or (
            facility.call_since is not None and facility.call_since>clock.date()):
            raise PersistenceError("Ngày tính lãi/call không nhất quán.")
        tranches=facility.tranches
        if (not isinstance(tranches,list) or any(not isinstance(t,tuple) or len(t)!=3
                or type(t[0]) is not date or type(t[1]) is not date or t[1]<t[0]
                or type(t[2]) is not Decimal or t[2]<=0 for t in tranches)
                or sum((t[2] for t in tranches),Decimal(0))!=facility.principal):
            raise PersistenceError("Các khoản giải ngân không khớp dư nợ gốc.")
    # Đối chiếu lịch sử cuối cùng với trạng thái hiện tại.
    latest={}
    for order in book.history:
        if not isinstance(order,Order) or (clock is None or local_time(order.updated_at)>clock):
            raise PersistenceError("Lịch sử lệnh sai kiểu hoặc có thời điểm tương lai.")
        latest[order.id]=order
    if latest!=book._orders:
        raise PersistenceError("Trạng thái lệnh không khớp lịch sử.")
    expected_fills={}
    for oid,o in book._orders.items():
        if (oid!=o.id or not isinstance(o.side,OrderSide) or not isinstance(o.exchange,Exchange)
            or not isinstance(o.status,OrderStatus) or not isinstance(o.order_type,OrderType)
            or type(o.quantity) is not int or o.quantity<=0 or o.quantity%100
            or type(o.priority) is not int or not 0<o.priority<=book._sequence
            or o.remaining_quantity<0 or local_time(o.created_at)>local_time(o.updated_at)):
            raise PersistenceError("Bất biến lệnh không hợp lệ.")
        if o.active!=(o.remaining_quantity>0) or (o.status==OrderStatus.FILLED and o.filled_quantity!=o.quantity):
            raise PersistenceError("Trạng thái kết thúc lệnh không hợp lệ.")
        cumulative=0
        for f in o.fills:
            if (type(f.quantity) is not int or f.quantity<=0 or f.quantity%100
                or not valid_tick(o.exchange,f.price) or not o.created_at<=f.time<=o.updated_at):
                raise PersistenceError("Lần khớp không hợp lệ.")
            cumulative+=f.quantity
            expected_fills[f"{oid}:{cumulative}"]=(o,f)
    expected_pending=[]
    expected_positions={}
    expected_cash=account.initial_cash
    if (not isinstance(account._cash_only,frozenset)
            or any(oid not in book._orders or book._orders[oid].side!=OrderSide.BUY for oid in account._cash_only)):
        raise PersistenceError("Danh sách lệnh không dùng margin không hợp lệ.")
    if not isinstance(account._deposits,list):
        raise PersistenceError("Sổ bổ sung vốn không hợp lệ.")
    closed_interest=account._closed_margin_interest
    if type(closed_interest) is not Decimal or closed_interest<0:
        raise PersistenceError("Lãi margin đã trả của lần bật trước không hợp lệ.")
    expected_cash-=closed_interest
    previous=None
    for entry in account._deposits:
        if (not isinstance(entry,tuple) or len(entry)!=2 or not isinstance(entry[0],datetime)
                or type(entry[1]) is not Decimal or entry[1]<=0 or entry[1]!=entry[1].to_integral_value()
                or clock is None or local_time(entry[0])>clock
                or (previous is not None and local_time(entry[0])<previous)):
            raise PersistenceError("Lần bổ sung vốn sai kiểu, số tiền hoặc thời điểm.")
        previous=local_time(entry[0])
        expected_cash+=entry[1]
    expected_charges={}
    seen=set()
    last=None
    for e in account.executions:
        if not isinstance(e,Execution) or e.id in seen or e.id not in expected_fills:
            raise PersistenceError("Sổ khớp thiếu/trùng hoặc có khớp không thuộc lệnh.")
        stamp=local_time(e.time)
        if clock is None or stamp>clock or (last is not None and stamp<last):
            raise PersistenceError("Sổ khớp sai thứ tự thời gian.")
        o,f=expected_fills[e.id]
        due=datetime.combine(book.calendar.settlement_date(stamp.date()),time(13),tzinfo=VN_TZ)
        if ((e.order_id,e.symbol,e.exchange,e.side,e.price,e.quantity,e.time,e.due_at)!=
            (o.id,o.symbol,o.exchange,o.side,f.price,f.quantity,f.time,due)):
            raise PersistenceError("Sổ khớp không khớp dữ liệu lệnh/thanh toán.")
        value,fee,tax=expected_charges.get(o.id,(0,Decimal(0),Decimal(0)))
        new_fee,new_tax=account.fees.charge(value+e.notional,e.side)
        if e.fee!=new_fee-fee or e.tax!=new_tax-tax:
            raise PersistenceError("Phí/thuế không khớp giá trị lũy kế.")
        expected_charges[o.id]=(value+e.notional,new_fee,new_tax)
        seen.add(e.id)
        last=stamp
        if e.side==OrderSide.BUY:
            expected_cash-=Decimal(e.notional)+e.fee
            pending=Settlement(e.id,e.symbol,e.quantity,Decimal(0),due)
            if due<=clock:
                expected_positions[e.symbol]=expected_positions.get(e.symbol,0)+e.quantity
        else:
            expected_positions[e.symbol]=expected_positions.get(e.symbol,0)-e.quantity
            pending=Settlement(e.id,e.symbol,0,Decimal(e.notional)-e.fee-e.tax,due)
            if due<=clock:
                expected_cash+=pending.cash
        if due>clock:
            expected_pending.append(pending)
    if seen!=set(expected_fills) or expected_pending!=account._pending:
        raise PersistenceError("Khoản chờ thanh toán không khớp sổ khớp.")
    # Matcher ghi cả lệnh không có fill vào charges với tổng 0.
    actual_charges={k:v for k,v in account._charges.items() if v!=(0,Decimal(0),Decimal(0))}
    if expected_charges!=actual_charges:
        raise PersistenceError("Tổng phí theo lệnh không nhất quán.")
    if account._margin:
        expected_cash+=account._margin.principal-account._margin.paid_interest
        for oid,drawn in account._credit_drawn.items():
            if oid not in book._orders or type(drawn) is not Decimal or drawn<0:
                raise PersistenceError("Khoản vay phân bổ theo lệnh không hợp lệ.")
            order=book.get(oid)
            limit=sum((account._margin.credit_limit(order.symbol,f.price,f.quantity) for f in order.fills),Decimal(0))
            if order.side!=OrderSide.BUY or drawn>limit:
                raise PersistenceError("Khoản vay vượt hạn mức theo lệnh.")
        if sum(account._credit_drawn.values(),Decimal(0))<account._margin.principal:
            raise PersistenceError("Dư nợ không khớp khoản vay phân bổ.")
    if expected_cash!=account._cash:
        raise PersistenceError("Tiền không khớp sổ giao dịch và dư nợ.")
    if ({k:v for k,v in expected_positions.items() if v} !=
        {k:v for k,v in account._positions.items() if v}):
        raise PersistenceError("Cổ phiếu đã về không khớp sổ giao dịch.")
    for symbol,qty in account._positions.items():
        if type(qty) is not int or qty<0 or qty%100:
            raise PersistenceError("Số lượng cổ phiếu không hợp lệ.")
    trial=deepcopy(account)
    trial._sync_reservations()
    if trial._reservations!=account._reservations or trial._credit_reservations!=account._credit_reservations:
        raise PersistenceError("Phong tỏa tiền/cổ phiếu không khớp lệnh đang chờ.")
    account._check_balances()
    matcher=account._matcher
    if any(oid not in book._orders or (v is not None and (type(v) is not int or v<=0))
           for oid,v in matcher._benchmarks.items()):
        raise PersistenceError("Benchmark không hợp lệ.")
    for (exchange,symbol),liquidity in matcher._liquidity.items():
        if not isinstance(exchange,Exchange) or symbol!=liquidity.quote.symbol or clock is None or liquidity.quote.time>clock:
            raise PersistenceError("Ngữ cảnh thanh khoản không hợp lệ.")
        for name in ("bids","asks"):
            levels={l.price:l.volume for l in getattr(liquidity.quote,name)}
            budget=getattr(liquidity,name)
            if set(levels)!=set(budget) or any(type(v) is not int or v<0 or v%100 or v>levels[p] for p,v in budget.items()):
                raise PersistenceError("Ngân sách thanh khoản không hợp lệ.")


def _canonical(value) -> bytes:
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")


class AccountStore:
    def __init__(self, root: str | Path):
        self.root=Path(root).resolve()

    def _path(self, account_id: str, mode: AccountMode) -> Path:
        if not isinstance(account_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",account_id):
            raise PersistenceError("Tên tài khoản không hợp lệ.")
        path=(self.root/AccountMode(mode).value/f"{account_id}.json").resolve()
        if not path.is_relative_to(self.root) or path.parent!=self.root/AccountMode(mode).value:
            raise PersistenceError("Đường dẫn vượt khỏi thư mục tài khoản.")
        return path

    def _read(self,path: Path):
        try:
            record=json.loads(path.read_text(encoding="utf-8"))
            if set(record)!={"version","account_id","mode","revision","payload","sha256"}:
                raise PersistenceError("Định dạng snapshot không đúng.")
            checksum=record.pop("sha256")
            if hashlib.sha256(_canonical(record)).hexdigest()!=checksum:
                raise PersistenceError("Checksum không khớp; snapshot có thể bị hỏng.")
            if record["version"]!=1 or type(record["revision"]) is not int or record["revision"]<1:
                raise PersistenceError("Phiên bản/revision snapshot không được hỗ trợ.")
            return record
        except (OSError,ValueError,TypeError,KeyError,RecursionError) as exc:
            if isinstance(exc,PersistenceError):
                raise
            raise PersistenceError("Không đọc được snapshot tài khoản.") from exc

    def save(self, account: SimAccount) -> Path:
        _validate(account)
        path=self._path(account.account_id,account.mode)
        path.parent.mkdir(parents=True,exist_ok=True)
        lock=path.with_suffix(".lock")
        temp=path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        except FileExistsError as exc:
            raise StorageConflict("Tài khoản đang được ghi hoặc còn lock sau sự cố; kiểm tra tiến trình trước khi xóa lock.") from exc
        try:
            os.close(fd)
            previous=self._read(path) if path.exists() else None
            revision=previous["revision"] if previous else 0
            if previous and (previous["account_id"]!=account.account_id or previous["mode"]!=account.mode.value):
                raise PersistenceError("Danh tính snapshot không đúng đường dẫn.")
            if getattr(account,"_storage_revision",0)!=revision:
                raise StorageConflict("Có phiên khác đã lưu tài khoản; nạp bản mới trước khi ghi tiếp.")
            payload={"account":_state(account,_ACCOUNT_FIELDS),"book":_state(account._book,_BOOK_FIELDS),
                "matcher":_state(account._matcher,_MATCH_FIELDS),
                "margin":_state(account._margin,_MARGIN_FIELDS) if account._margin else None}
            record={"version":1,"account_id":account.account_id,"mode":account.mode.value,
                    "revision":revision+1,"payload":_encode(payload)}
            record["sha256"]=hashlib.sha256(_canonical(record)).hexdigest()
            with temp.open("xb") as handle:
                handle.write(_canonical(record))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp,path)
            account._storage_revision=revision+1
            return path
        finally:
            temp.unlink(missing_ok=True)
            lock.unlink(missing_ok=True)

    def load(self, account_id: str, mode: AccountMode) -> SimAccount:
        record=self._read(self._path(account_id,mode))
        if record["account_id"]!=account_id or record["mode"]!=AccountMode(mode).value:
            raise PersistenceError("Snapshot không thuộc tài khoản/nhánh được yêu cầu.")
        try:
            payload=_decode(record["payload"])
            if set(payload)!={"account","book","matcher","margin"}:
                raise PersistenceError("Cấu trúc trạng thái không đúng.")
            state=payload["account"]
            if not isinstance(state,dict):
                raise PersistenceError("Cấu trúc trạng thái không đúng.")
            for name,default in _ACCOUNT_DEFAULTS.items():
                state.setdefault(name,default())
            account=SimAccount(account_id,state["initial_cash"],mode=mode,fees=state["fees"],
                calendar=payload["book"]["calendar"],max_quote_age=payload["matcher"]["max_quote_age"])
            _assign(account,state,_ACCOUNT_FIELDS)
            _assign(account._book,payload["book"],_BOOK_FIELDS)
            _assign(account._matcher,payload["matcher"],_MATCH_FIELDS)
            account._matcher.book=account._book
            if payload["margin"] is not None:
                for name,default in _MARGIN_DEFAULTS.items():
                    payload["margin"].setdefault(name,default())
                account._margin=MarginFacility(payload["margin"]["policy"])
                _assign(account._margin,payload["margin"],_MARGIN_FIELDS)
            account._storage_revision=record["revision"]
            _validate(account)
            return account
        except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError) as exc:
            if isinstance(exc,PersistenceError):
                raise
            raise PersistenceError("Trạng thái tài khoản trong snapshot không hợp lệ.") from exc
