"""Kiểm thử phát lại: nguồn phát lại (src/data/replay.py) và phòng phát lại (src/ssi_api/replay_hub.py)
với bàn giao dịch giả lập ở chế độ REPLAY.

Dữ liệu thử: (1) vài ngày tự dựng nhỏ theo đúng định dạng bộ ghi (để thử nhiều phiên, T+2, phiên lỗi);
(2) mẫu dữ liệu thật data_sample/raw/2026-11-18 (để thử không nhìn trước tương lai trên tin thật).
"""
from __future__ import annotations

import json
import lzma
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from src.app.accounts import DeskGroup
from src.app.evidence import read_rows, reconcile
from src.data.raw_store import VN_TZ, classify
from src.data.replay import (DAY_END, DAY_START, AccountCheckpoints, DayReplay, ReplayClock, at, check_session,
                             list_sessions, merged_frames, skip_dead_time)
from src.finance.account import AccountMode
from src.ssi_api.live_hub import LiveHub
from src.ssi_api.replay_hub import ReplayRoom, run_until

SAMPLE = Path(__file__).resolve().parents[1] / "data_sample" / "raw"


def vn(day: date, hh: int, mm: int, ss: float = 0.0) -> datetime:
    whole = int(ss)
    return datetime(day.year, day.month, day.day, hh, mm, whole, int(round((ss - whole) * 1e6)), tzinfo=VN_TZ)


# ---------------- dựng một ngày giả theo định dạng bộ ghi ----------------

def _line(recv: datetime, frame: dict) -> str:
    return json.dumps({"recv": recv.isoformat(), "source": "ssi", "frame": frame},
                      ensure_ascii=False, separators=(",", ":"))


def _t(moment: datetime) -> str:
    return moment.strftime("%Y/%m/%d %H:%M:%S")


def flag(day, hh, mm, board, f):
    m = vn(day, hh, mm)
    return m - timedelta(seconds=1), {"channel": "DATA", "topic": "market.FLAG",
                                      "data": {"b": board, "t": _t(m), "f": f}}


def quote(day, hh, mm, ss, symbol, bid, ask, vol=5000):
    m = vn(day, hh, mm, ss)
    pad = [["0", "0"]] * 9
    return m + timedelta(seconds=1), {"channel": "DATA", "topic": f"quote.{symbol}", "data": {
        "s": symbol, "t": _t(m), "bids": [[str(bid), str(vol)], *pad], "asks": [[str(ask), str(vol)], *pad]}}


def trade(day, hh, mm, ss, symbol, price, qty, total):
    m = vn(day, hh, mm, ss)
    return m + timedelta(seconds=1), {"channel": "DATA", "topic": f"trade.{symbol}", "data": {
        "s": symbol, "t": m.strftime("%Y/%m/%d %H:%M:%S.000"), "p": str(price), "q": str(qty),
        "a": str(price), "si": "B", "o": str(price), "h": str(price), "l": str(price), "v": str(total)}}


def write_day(root: Path, day: date, items: list[tuple[datetime, dict]], *, master_day: date | None = None,
              symbols=("HPG",), trade_rows: int = 5000) -> Path:
    """Ghi một thư mục ngày đã nén xong: <loại>.jsonl.xz, summary.json, masterdata.json."""
    folder = root / day.isoformat()
    folder.mkdir(parents=True)
    by_kind: dict[str, list[str]] = {"market": [], "index": [], "quote": [], "trade": []}
    for recv, frame in sorted(items, key=lambda x: x[0]):
        by_kind[classify(frame)].append(_line(recv, frame))
    summary = {}
    for kind, lines in by_kind.items():
        data = ("\n".join(lines) + "\n").encode() if lines else b""
        (folder / f"{kind}.jsonl.xz").write_bytes(lzma.compress(data, format=lzma.FORMAT_XZ))
        summary[kind] = {"lines": trade_rows if kind == "trade" else len(lines), "raw_bytes": len(data),
                         "compressed_bytes": 0}
    (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    master_day = master_day or day
    rows = [{"board": "HOSE", "symbol": s, "tradingDate": master_day.strftime("%Y/%m/%d"),
             "ceiling": 21900, "floor": 19100, "refPrice": 20500} for s in symbols]
    rows.append({"board": "HNX", "symbol": "SHS", "tradingDate": master_day.strftime("%Y/%m/%d"),
                 "ceiling": 13200, "floor": 10800, "refPrice": 12000})
    (folder / "masterdata.json").write_text(json.dumps({"fetched_at": "x", "rows": rows}), encoding="utf-8")
    return folder


def normal_day(day: date) -> list[tuple[datetime, dict]]:
    """Một phiên HOSE nhỏ: cờ phiên, sổ lệnh HPG mỗi 10 giây quanh các mốc thử, vài lần khớp."""
    items = [flag(day, 9, 0, "HOSE", "ATO"), flag(day, 9, 15, "HOSE", "LO"), flag(day, 11, 30, "HOSE", "BREAK"),
             flag(day, 13, 0, "HOSE", "LO"), flag(day, 14, 30, "HOSE", "ATC"), flag(day, 14, 45, "HOSE", "C")]
    total = 0
    for hh, mm in ((9, 20), (9, 21), (13, 0), (13, 1), (14, 0)):
        for ss in range(0, 60, 10):
            items.append(quote(day, hh, mm, ss, "HPG", 20400, 20500))
            total += 100
            items.append(trade(day, hh, mm, ss + 0.5, "HPG", 20450, 100, total))
    return items


@pytest.fixture
def three_days(tmp_path):
    """18/11 (thứ Tư) dùng được, 19/11 danh mục sai ngày (như 17/11 thật), 20/11 (thứ Sáu) dùng được."""
    raw = tmp_path / "raw"
    d18, d19, d20 = date(2026, 11, 18), date(2026, 11, 19), date(2026, 11, 20)
    write_day(raw, d18, normal_day(d18))
    write_day(raw, d19, normal_day(d19), master_day=date(2026, 11, 18))
    write_day(raw, d20, normal_day(d20))
    return raw


def make_room(raw: Path, tmp_path: Path, state: Path | None = None):
    hub = LiveHub(date(2026, 11, 18))
    room = ReplayRoom(hub, lambda: list_sessions(raw), state, real=lambda: 0.0,
                      real_now=lambda: datetime(2026, 11, 19, 10, 0, tzinfo=VN_TZ))
    group = DeskGroup(hub, tmp_path / "accounts", now_fn=room.now, market_dir=None,
                      mode=AccountMode.REPLAY, replay_info=room.replay_info)
    hub.attach(group)
    return hub, room, group


# ---------------- Nguồn phát lại ----------------

def test_check_session_accepts_finished_day_and_explains_rejections(three_days, tmp_path):
    ok = check_session(three_days / "2026-11-18")
    assert ok.usable and ok.day == date(2026, 11, 18)
    wrong = check_session(three_days / "2026-11-19")
    assert not wrong.usable and "đúng ngày" in wrong.reason
    # Đang ghi (còn .jsonl) hoặc còn phần chờ nén: chưa phát lại.
    (three_days / "2026-11-20" / "quote.jsonl").write_text("", encoding="utf-8")
    assert "chưa nén xong" in check_session(three_days / "2026-11-20").reason
    (three_days / "2026-11-20" / "quote.jsonl").unlink()
    (three_days / "2026-11-20" / "quote.jsonl.part091500000000").write_text("", encoding="utf-8")
    assert not check_session(three_days / "2026-11-20").usable
    (three_days / "2026-11-20" / "quote.jsonl.part091500000000").unlink()
    (three_days / "2026-11-20" / "no_session.json").write_text("{}", encoding="utf-8")
    assert "không có phiên" in check_session(three_days / "2026-11-20").reason


def test_list_sessions_prefers_first_usable_root(three_days, tmp_path):
    other = tmp_path / "sample"
    write_day(other, date(2026, 11, 19), normal_day(date(2026, 11, 19)))   # bản đúng của 19/11
    write_day(other, date(2026, 11, 23), normal_day(date(2026, 11, 23)))
    found = list_sessions((three_days, "data"), (other, "data_sample"), tmp_path / "khong_co")
    assert [s.day.day for s in found] == [18, 19, 20, 23]
    assert found[1].usable and found[1].source == "data_sample"   # data/raw lỗi thì dùng mẫu
    assert found[0].source == "data"


def test_merged_frames_follow_receive_time_across_kinds(tmp_path):
    day = date(2026, 11, 18)
    items = [quote(day, 9, 20, 0, "HPG", 20400, 20500), trade(day, 9, 20, 0.2, "HPG", 20450, 100, 100),
             flag(day, 9, 15, "HOSE", "LO"), quote(day, 9, 20, 1, "HPG", 20400, 20500)]
    # Giờ nhận đúng tròn giây: isoformat bỏ phần micro giây, vẫn phải đứng trước 09:20:01.2.
    items.append((vn(day, 9, 20, 1), {"channel": "DATA", "topic": "indexsummary.VNINDEX",
                                      "data": {"s": "VNINDEX", "t": "2026/11/18 09:20:01", "v": "1700"}}))
    write_day(tmp_path, day, items)
    times = [recv for recv, _ in merged_frames(tmp_path / "2026-11-18")]
    assert times == sorted(times) and len(times) == 5


def test_day_replay_never_returns_frames_after_the_clock(three_days):
    replay = DayReplay(check_session(three_days / "2026-11-18"))
    total = 0
    clock = vn(date(2026, 11, 18), 8, 58)
    while not replay.finished:
        clock += timedelta(seconds=7)
        got = replay.due(clock)
        assert all(recv <= clock for recv, _ in got)
        assert replay.due(clock - timedelta(hours=1)) == []   # đồng hồ lùi: không trả thêm gì
        total += len(got)
    assert total == len(normal_day(date(2026, 11, 18))) == replay.delivered


def test_deferred_frames_never_come_from_the_future(fast_days):
    """Hoãn tin (nhảy tới mốc / nạp lại) chỉ giữ bản mới nhất ĐẾN đồng hồ; tin sau đồng hồ nằm nguyên."""
    replay = DayReplay(check_session(fast_days / "2026-11-18"))
    replay.start_defer({"HPG"})
    clock = vn(date(2026, 11, 18), 13, 0)
    got = replay.due(clock)
    assert all(recv <= clock for recv, _ in got)
    assert {f["topic"].split(".")[1] for _, f in got if f["topic"].startswith("quote.")} == {"HPG"}
    late = replay.take_deferred()
    assert late and all(recv <= clock for recv, _ in late)               # không có sổ lệnh 14:00/14:20
    assert replay.next_time > clock and replay.keep_symbols is None      # tin sau đồng hồ còn nguyên ở đầu hàng


def test_replay_clock_speed_pause_and_forward_only():
    real = [100.0]
    start = vn(date(2026, 11, 18), 9, 0)
    clock = ReplayClock(start, 15, real=lambda: real[0])
    real[0] += 2
    assert clock.now() == start + timedelta(seconds=30)
    clock.set_speed(5)
    real[0] += 2
    assert clock.now() == start + timedelta(seconds=40)
    clock.pause()
    real[0] += 100
    assert clock.now() == start + timedelta(seconds=40)
    clock.resume()
    real[0] += 1
    assert clock.now() == start + timedelta(seconds=45)
    assert clock.jump(start) == start + timedelta(seconds=45)       # không lùi
    assert clock.jump(start + timedelta(hours=1)) == start + timedelta(hours=1)
    with pytest.raises(ValueError):
        clock.set_speed(3)


def test_skip_dead_time():
    day = date(2026, 11, 18)
    assert skip_dead_time(vn(day, 11, 30, 30)) is None            # còn thấy cờ BREAK lúc 11:30
    assert skip_dead_time(vn(day, 11, 45)) == at(day, time(12, 59))
    assert skip_dead_time(vn(day, 14, 47)) is None                # chờ dọn lệnh đợt ATC 14:47
    assert skip_dead_time(vn(day, 14, 50)) == at(day, DAY_END)
    assert skip_dead_time(vn(day, 10, 0)) is None


# ---------------- phòng phát lại + tài khoản phát lại ----------------

def test_room_trades_across_sessions_with_t2_and_skips_unusable_day(three_days, tmp_path):
    hub, room, group = make_room(three_days, tmp_path)
    seen = []
    original = hub.feed

    def spy(frame, recv):
        seen.append((recv, room.clock.now()))
        original(frame, recv)
    hub.feed = spy

    d18, d20 = date(2026, 11, 18), date(2026, 11, 20)
    assert room.position == at(d18, DAY_START) and room.clock.paused   # mở dịch vụ: tạm dừng chờ bấm Phát
    assert group.handle({"type": "reset", "capital": 100_000_000})["ok"]
    run_until(room, vn(d18, 9, 20, 5), hub=hub)
    assert all(recv <= clock for recv, clock in seen)                 # không nhìn trước tương lai
    reply = group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                          "quantity": 1000, "price": 20500})
    assert reply["ok"], reply
    desk = group.active
    assert desk.account.executions and desk.account.executions[-1].quantity == 1000
    assert desk.account.available_shares("HPG") == 0                  # chưa về (T+2)

    # Mã sàn khác: không có dữ liệu sổ lệnh khi phát lại → từ chối kèm lý do.
    reply = group.handle({"type": "order", "symbol": "SHS", "side": "BUY", "order_type": "LO",
                          "quantity": 100, "price": 12000})
    assert not reply["ok"] and "HOSE" in reply["message"]

    # Bằng chứng khớp ghi hai mốc giờ và đối chiếu lại đúng.
    path = tmp_path / "accounts" / "replay" / "phat_lai_khop.jsonl"
    rows = read_rows(path)
    assert rows and rows[0]["replay"]["gio_phat_lai"].startswith("2026-11-18T09:20:05")
    assert rows[0]["replay"]["gio_that"].startswith("2026-11-19T10:00")
    assert rows[0]["replay"]["phien"] == "2026-11-18"
    assert reconcile(rows, desk.account)["problems"] == {}
    assert (tmp_path / "accounts" / "replay" / "phat_lai.json").exists()
    assert not (tmp_path / "accounts" / "live").exists()              # không lẫn tài khoản trực tiếp

    # Sang phiên kế tiếp: 19/11 lỗi danh mục bị bỏ qua (lịch vẫn trôi), vào 20/11.
    reply = room.handle({"type": "replay_next_day"})
    assert reply["ok"] and room.position == at(d18, DAY_END)
    run_until(room, vn(d20, 9, 21), hub=hub, tick=timedelta(seconds=20))
    assert room.day.day == d20
    assert any(s["day"] == "2026-11-19" for s in room.info()["sessions"] if not s["usable"])
    assert desk.account.available_shares("HPG") == 0                 # T+2 của 18/11 là 13:00 ngày 20/11
    run_until(room, vn(d20, 13, 0, 30), hub=hub, tick=timedelta(seconds=30))
    desk.state()
    assert desk.account.available_shares("HPG") == 1000
    reply = group.handle({"type": "order", "symbol": "HPG", "side": "SELL", "order_type": "LO",
                          "quantity": 1000, "price": 20400})
    assert reply["ok"] and desk.account.executions[-1].side.value == "SELL"
    assert reconcile(read_rows(path), desk.account)["problems"] == {}

    # Hết phiên mới nhất: phòng dừng chờ phiên mới, không lỗi.
    room.handle({"type": "replay_next_day"})
    run_until(room, vn(date(2026, 11, 23), 10, 0), hub=hub)
    assert room.state == "het_du_lieu" and room.day is None


def test_go_forward_to_chosen_session_skips_middle_sessions_but_calendar_runs(tmp_path):
    """"Tới phiên": ô chọn phiên có cả phiên phía sau; nhảy từ 18/11 tới 23/11 bỏ qua 19 và 20/11 (không phát)
    nhưng lịch vẫn trôi: cổ phiếu mua 18/11 đã về (T+2 = 13:00 ngày 20/11). Phiên bị bỏ qua vẫn có mốc đầu
    phiên: quay về 20/11 thì tài khoản đúng như đầu phiên 20/11 (hàng chưa về tới 13:00)."""
    raw = tmp_path / "raw"
    d18, d19, d20, d23 = (date(2026, 11, d) for d in (18, 19, 20, 23))
    for d in (d18, d19, d20, d23):
        write_day(raw, d, normal_day(d))
    hub, room, holder = make_room_with_back(raw, tmp_path)
    group = holder["group"]
    assert group.handle({"type": "reset", "capital": 100_000_000})["ok"]
    run_until(room, vn(d18, 9, 20, 5), hub=hub)
    assert room.info()["forward_days"] == ["2026-11-19", "2026-11-20", "2026-11-23"]
    assert group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                         "quantity": 1000, "price": 20500})["ok"]
    desk = group.active
    assert desk.account.available_shares("HPG") == 0

    # Phiên đã qua / ngày không có dữ liệu: không nhận.
    assert not room.handle({"type": "replay_next_day", "day": "2026-11-18"})["ok"]
    assert not room.handle({"type": "replay_next_day", "day": "2026-11-21"})["ok"]

    reply = room.handle({"type": "replay_next_day", "day": "2026-11-23"})
    assert reply["ok"] and "23/11" in reply["message"]
    run_until(room, vn(d23, 9, 21), hub=hub, tick=timedelta(seconds=20))
    assert room.day.day == d23
    skipped = {s["day"] for s in room.info()["skipped"]}
    assert {"2026-11-19", "2026-11-20"} <= skipped
    desk.state()
    assert desk.account.available_shares("HPG") == 1000               # lịch vẫn trôi qua 19, 20/11
    assert room.info()["forward_days"] == []
    assert room.back_days() == [d18, d19, d20, d23]                   # phiên bị bỏ qua vẫn có mốc đầu phiên
    assert group.handle({"type": "order", "symbol": "HPG", "side": "SELL", "order_type": "LO",
                         "quantity": 1000, "price": 20400})["ok"]     # việc làm ở 23/11, sẽ bị hoàn tác
    assert desk.account.executions[-1].side.value == "SELL"

    # Về đầu phiên 20/11 (phiên chưa từng phát): tài khoản như lúc rời 18/11, lịch trôi tới 20/11.
    reply = room.handle({"type": "replay_back", "day": "2026-11-20", "confirm": True})
    assert reply["ok"], reply
    run_until(room, vn(d20, 9, 21), hub=hub, tick=timedelta(seconds=20))
    assert room.day.day == d20
    desk = holder["group"].active                                    # mở lại tài khoản từ mốc: đối tượng mới
    assert holder["group"] is not group
    desk.state()
    assert desk.account.available_shares("HPG") == 0                 # T+2 của 18/11 là 13:00 ngày 20/11
    assert all(e.side.value == "BUY" for e in desk.account.executions)   # lệnh bán 23/11 đã hoàn tác
    run_until(room, vn(d20, 13, 0, 30), hub=hub, tick=timedelta(seconds=30))
    desk.state()
    assert desk.account.available_shares("HPG") == 1000
    assert room.info()["forward_days"] == ["2026-11-23"]
    assert room.back_days() == [d18, d19, d20]                       # mốc sau 20/11 đã xóa (tương lai đó không còn)


def test_lunch_break_is_skipped_and_orders_wait_until_1300(three_days, tmp_path):
    hub, room, group = make_room(three_days, tmp_path)
    group.handle({"type": "reset", "capital": 50_000_000})
    d18 = date(2026, 11, 18)
    run_until(room, vn(d18, 11, 31, 10), hub=hub, tick=timedelta(minutes=1))
    assert room.position >= at(d18, time(12, 59))                     # nhảy qua nghỉ trưa
    run_until(room, vn(d18, 13, 0, 5), hub=hub)
    reply = group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                          "quantity": 500, "price": 20400})
    assert reply["ok"]


def test_room_resumes_mid_session_without_replaying_to_accounts(three_days, tmp_path):
    state = tmp_path / "phong.json"
    hub, room, group = make_room(three_days, tmp_path, state)
    group.handle({"type": "reset", "capital": 100_000_000})
    d18 = date(2026, 11, 18)
    run_until(room, vn(d18, 9, 20, 5), hub=hub)
    assert group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                         "quantity": 300, "price": 20000})["ok"]      # nằm chờ, chưa khớp
    room.handle({"type": "replay_speed", "speed": 5})
    room.save()

    # Mở lại dịch vụ: phòng về đúng vị trí đã lưu, dựng lại sổ lệnh, lệnh chờ vẫn còn.
    hub2, room2, group2 = make_room(three_days, tmp_path, state)
    assert room2.position == vn(d18, 9, 20, 5) and room2.clock.speed == 5 and room2.clock.paused
    room2.step(budget=1e9)
    assert room2.state == "dang_nap" or hub2.plugin is group2
    while room2._loading_to is not None:  # pylint: disable=protected-access
        room2.step(budget=1e9)
    assert hub2.plugin is group2
    assert hub2.snapshot("HPG").quote is not None
    assert [o.quantity for o in group2.active.account.orders if o.active] == [300]


# ---------------- Về phiên trước ----------------

def make_room_with_back(raw: Path, tmp_path: Path):
    """Như scripts/phat_lai.py: phòng có mốc đầu phiên và hàm mở lại tài khoản từ file."""
    hub = LiveHub(date(2026, 11, 18))
    folder = tmp_path / "accounts" / "replay"
    room = ReplayRoom(hub, lambda: list_sessions(raw), folder / "phong.json", real=lambda: 0.0,
                      real_now=lambda: datetime(2026, 11, 19, 10, 0, tzinfo=VN_TZ),
                      checkpoints=AccountCheckpoints(folder))
    holder = {}

    def open_group():
        holder["group"] = DeskGroup(hub, tmp_path / "accounts", now_fn=room.now, market_dir=None,
                                    mode=AccountMode.REPLAY, replay_info=room.replay_info)
        hub.attach(holder["group"])

    open_group()
    room.flush_accounts = lambda: holder["group"].save_all()
    room.reload_accounts = open_group
    return hub, room, holder


def test_back_to_earlier_session_undoes_later_orders_and_fills(three_days, tmp_path):
    hub, room, holder = make_room_with_back(three_days, tmp_path)
    d18, d20 = date(2026, 11, 18), date(2026, 11, 20)
    capital = 100_000_000
    assert holder["group"].handle({"type": "reset", "capital": capital})["ok"]
    run_until(room, vn(d18, 9, 20, 5), hub=hub)
    group = holder["group"]
    assert group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                         "quantity": 1000, "price": 20500})["ok"]       # khớp ngay
    assert group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                         "quantity": 300, "price": 20000})["ok"]        # nằm chờ
    assert room.handle({"type": "replay_next_day"}).get("need_confirm")  # còn lệnh chờ: hỏi lại
    room.handle({"type": "replay_next_day", "confirm": True})
    run_until(room, vn(d20, 9, 21), hub=hub, tick=timedelta(seconds=20))
    assert group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                         "quantity": 200, "price": 20500})["ok"]
    assert room.info()["back_days"] == ["2026-11-18", "2026-11-20"]     # 19/11 không dùng được
    evidence = tmp_path / "accounts" / "replay" / "phat_lai_khop.jsonl"
    assert len(read_rows(evidence)) == 2
    assert group.handle({"type": "account_new", "name": "Tạo sau mốc", "capital": 10_000_000})["ok"]
    assert group.handle({"type": "account_select", "account_id": "phat_lai"})["ok"]

    # Chưa xác nhận: chưa đổi gì, báo trước tài khoản tạo sau mốc sẽ mất.
    ask = room.handle({"type": "replay_back", "day": "2026-11-18"})
    assert ask.get("need_confirm_back") and ask["lost"] == ["Tạo sau mốc"] and ask["day"] == "2026-11-18"
    assert holder["group"] is group and room.day.day == d20
    reply = room.handle({"type": "replay_back", "day": "2026-11-18", "confirm": True})
    assert reply["ok"], reply
    assert room.position == at(d18, DAY_START) and room.clock.paused and room.day is None
    fresh = holder["group"]
    assert fresh is not group and hub.plugin is fresh
    assert list(fresh.desks) == ["phat_lai"]                            # tài khoản tạo sau mốc đã mất
    account = fresh.active.account
    assert not account.orders and not account.executions                # chờ: hủy; đã khớp: hoàn tác
    assert account.snapshot().cash == capital and account.snapshot().pending == ()
    assert not evidence.exists() or read_rows(evidence) == []           # bằng chứng sau mốc bỏ khỏi sổ
    assert room.info()["back_days"] == ["2026-11-18"]                   # mốc 20/11 (tương lai) đã xóa
    undo = list((tmp_path / "accounts" / "replay" / "moc_phien" / "da_hoan_tac").iterdir())
    assert len(undo) == 1 and (undo[0] / "phat_lai_khop.jsonl").exists()  # bản trước hoàn tác còn giữ

    # Phát lại từ đầu 18/11: giao dịch bình thường, lệnh khớp lại theo sổ lệnh thật.
    run_until(room, vn(d18, 9, 20, 5), hub=hub)
    assert room.day.day == d18
    assert fresh.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO",
                         "quantity": 1000, "price": 20500})["ok"]
    assert fresh.active.account.executions[-1].quantity == 1000


def test_back_only_to_sessions_still_kept(three_days, tmp_path):
    import shutil  # noqa: PLC0415
    hub, room, holder = make_room_with_back(three_days, tmp_path)
    holder["group"].handle({"type": "reset", "capital": 50_000_000})
    run_until(room, vn(date(2026, 11, 18), 9, 20), hub=hub)
    room.handle({"type": "replay_next_day"})
    run_until(room, vn(date(2026, 11, 20), 9, 20), hub=hub, tick=timedelta(seconds=30))
    # Dữ liệu thô phiên 18/11 bị xóa: không quay về được nữa.
    shutil.rmtree(three_days / "2026-11-18")
    assert room.info()["back_days"] == ["2026-11-20"]
    reply = room.handle({"type": "replay_back", "day": "2026-11-18"})
    assert not reply["ok"] and "đã bị xóa" in reply["message"]
    assert room.day.day == date(2026, 11, 20)                           # không đổi gì
    # Không chọn phiên tương lai hay phiên chưa phát tới.
    assert not room.handle({"type": "replay_back", "day": "2026-11-23"})["ok"]


# ---------------- Sang phiên sau khi còn lệnh chờ → chạy nhanh ----------------

FAST_SYMBOLS = ("HPG", "VCB", "FPT", "MWG")


def fast_day(day: date) -> list[tuple[datetime, dict]]:
    """Phiên thử cho chạy nhanh: HPG có giá bán giảm xuống 20.300 lúc 14:00 (LO mua 20.400 đang chờ sẽ khớp);
    VCB, FPT có sổ lệnh suốt ngày (FPT giá bán không bao giờ xuống 20.900); kết quả đợt ATC 14:45 của
    4 mã cùng một giờ sàn (nhận ra kết quả đợt khi có từ 3 mã)."""
    items = [flag(day, 9, 0, "HOSE", "ATO"), flag(day, 9, 15, "HOSE", "LO"), flag(day, 11, 30, "HOSE", "BREAK"),
             flag(day, 13, 0, "HOSE", "LO"), flag(day, 14, 30, "HOSE", "ATC"), flag(day, 14, 45, "HOSE", "C")]
    totals = dict.fromkeys(FAST_SYMBOLS, 0)
    for hh, mm in ((9, 20), (9, 21), (10, 0), (13, 0), (14, 0), (14, 1), (14, 20)):
        for ss in range(0, 60, 10):
            ask = 20300 if (hh, mm) == (14, 0) and ss >= 30 else 20500
            items.append(quote(day, hh, mm, ss, "HPG", 20200, ask))
            items.append(quote(day, hh, mm, ss + 1, "VCB", 20000, 20100))
            items.append(quote(day, hh, mm, ss + 2, "FPT", 21000, 21100))
            totals["HPG"] += 100
            items.append(trade(day, hh, mm, ss + 0.5, "HPG", 20450, 100, totals["HPG"]))
            totals["VCB"] += 200
            items.append(trade(day, hh, mm, ss + 1.5, "VCB", 20050 + (mm % 3) * 50, 200, totals["VCB"]))
    for symbol, price in (("HPG", 20450), ("VCB", 20050), ("FPT", 21050), ("MWG", 20600)):
        totals[symbol] += 5000
        items.append(trade(day, 14, 45, 0.01, symbol, price, 5000, totals[symbol]))
    # Tin chỉ số tới sau 15:00 như dữ liệu thật (bộ ghi nhận tới ~15:03): dữ liệu không "hết sớm".
    moment = vn(day, 14, 30)
    while moment <= vn(day, 15, 2):
        items.append((moment, {"channel": "DATA", "topic": "indexsummary.VNINDEX",
                               "data": {"s": "VNINDEX", "t": _t(moment), "v": "1700"}}))
        moment += timedelta(seconds=5)
    return items


@pytest.fixture
def fast_days(tmp_path):
    raw = tmp_path / "raw_fast"
    for day in (date(2026, 11, 18), date(2026, 11, 20)):
        write_day(raw, day, fast_day(day), symbols=FAST_SYMBOLS)
    return raw


def _orders_view(group) -> list[tuple]:
    """Mã, bên, loại, KL, giá đặt, trạng thái, KL khớp, giá TB, từng lần khớp (giá, KL) — như kiểm định
    19/11. Giờ ghi nhận khớp ĐỢT phụ thuộc nhịp "tick" (khớp đợt ghi lúc tick chốt loạt kết quả) nên so
    riêng ở _fill_times_close."""
    out = []
    for desk in group.desks.values():
        for o in desk.account.orders:
            out.append((o.symbol, o.side.value, o.order_type.value, o.quantity, o.price, o.status.value,
                        o.filled_quantity, o.average_price, tuple((f.price, f.quantity) for f in o.fills)))
    return out


def _fill_times_close(group_a, group_b, seconds: float = 6) -> bool:
    def times(group):
        return [f.time for d in group.desks.values() for o in d.account.orders for f in o.fills]
    a, b = times(group_a), times(group_b)
    return len(a) == len(b) and all(abs((x - y).total_seconds()) <= seconds for x, y in zip(a, b))


def _place(group, orders):
    for order in orders:
        reply = group.handle({"type": "order", **order})
        assert reply["ok"], reply


def _fast_vs_full(fast_days, tmp_path, at_time: tuple[int, int, int], orders: list[dict]):
    """Cùng dữ liệu, cùng bộ lệnh: phòng A phát hết phiên, phòng B bấm Sang phiên sau → chạy nhanh."""
    d18 = date(2026, 11, 18)
    end = at(d18, DAY_END)
    hub_a, room_a, group_a = make_room(fast_days, tmp_path / "a")
    hub_b, room_b, group_b = make_room(fast_days, tmp_path / "b")
    for hub, room, group in ((hub_a, room_a, group_a), (hub_b, room_b, group_b)):
        assert group.handle({"type": "reset", "capital": 500_000_000})["ok"]
        run_until(room, vn(d18, *at_time), hub=hub)
        _place(group, orders)
    run_until(room_a, end, hub=hub_a, tick=timedelta(seconds=5))
    for desk in group_a.desks.values():
        desk.state()   # đồng hồ tài khoản tới 15:00: lệnh quá giờ hết hiệu lực

    ask = room_b.handle({"type": "replay_next_day"})
    assert ask["ok"] and ask["need_confirm"] and room_b.day.day == d18 and room_b._fast is None
    assert sorted(o["symbol"] for o in ask["orders"]) == sorted(o["symbol"] for o in orders)
    reply = room_b.handle({"type": "replay_next_day", "confirm": True})
    assert reply["ok"] and room_b.info()["busy"] and room_b.state == "chay_nhanh"
    filtered_day = room_b.day
    room_b.step()
    while room_b._fast is not None:
        room_b.step()
    assert room_b.day is None and room_b.position == end and not room_b.info()["busy"]
    room_b.filtered_stats = filtered_day.stats
    return group_a, group_b, room_b


def test_next_day_fast_forward_fills_resting_lo_like_full_play(fast_days, tmp_path):
    orders = [{"symbol": "HPG", "side": "BUY", "order_type": "LO", "quantity": 1000, "price": 20400},
              {"symbol": "FPT", "side": "BUY", "order_type": "LO", "quantity": 500, "price": 20900}]
    group_a, group_b, room_b = _fast_vs_full(fast_days, tmp_path, (9, 20, 5), orders)
    view_a, view_b = _orders_view(group_a), _orders_view(group_b)
    assert view_a == view_b and _fill_times_close(group_a, group_b, seconds=0)   # khớp liên tục: trùng cả giờ
    assert room_b.filtered_stats.get("bo_qua_loc", 0) > 0     # đã bỏ sổ lệnh VCB (không có lệnh, không giữ)
    by_symbol = {row[0]: row for row in view_b}
    assert by_symbol["HPG"][5] == "FILLED" and by_symbol["HPG"][7] == 20400   # LO nằm chờ khớp ở giá đặt
    hpg = next(o for o in group_b.active.account.orders if o.symbol == "HPG")
    assert hpg.fills[0].time.time() >= time(14, 0, 30)
    assert by_symbol["FPT"][5] == "EXPIRED" and by_symbol["FPT"][6] == 0
    report = room_b.info()["fast_report"]
    assert report["day"] == "2026-11-18" and len(report["lines"]) == 2
    assert any("HPG" in line and "khớp hết" in line and "20.400" in line for line in report["lines"])
    assert any("FPT" in line and "không khớp" in line for line in report["lines"])
    assert "Đã chạy nhanh hết phiên 18/11" in room_b.message
    # Bằng chứng khớp của lần chạy nhanh vẫn đối chiếu đúng.
    desk = group_b.active
    path = tmp_path / "b" / "accounts" / "replay" / "phat_lai_khop.jsonl"
    assert reconcile(read_rows(path), desk.account)["problems"] == {}
    # Phòng sang phiên kế tiếp và mang thông báo kết quả theo.
    hub_b = room_b.hub
    run_until(room_b, vn(date(2026, 11, 20), 9, 0), hub=hub_b, tick=timedelta(minutes=1))
    assert room_b.day.day == date(2026, 11, 20) and "18/11" in room_b.message


def test_next_day_fast_forward_settles_atc_like_full_play(fast_days, tmp_path):
    orders = [{"symbol": "MWG", "side": "BUY", "order_type": "ATC", "quantity": 100},
              {"symbol": "HPG", "side": "BUY", "order_type": "LO", "quantity": 200, "price": 20500}]
    group_a, group_b, room_b = _fast_vs_full(fast_days, tmp_path, (14, 35, 0), orders)
    view_a, view_b = _orders_view(group_a), _orders_view(group_b)
    assert view_a == view_b and _fill_times_close(group_a, group_b)
    by_symbol = {row[0]: row for row in view_b}
    assert by_symbol["MWG"][5] == "FILLED" and by_symbol["MWG"][7] == 20600   # giá đợt ATC thật
    assert by_symbol["HPG"][5] == "FILLED" and by_symbol["HPG"][7] == 20450   # LO mua ≥ giá đợt → giá đợt


def test_next_day_without_pending_orders_jumps_and_busy_blocks_controls(fast_days, tmp_path):
    hub, room, group = make_room(fast_days, tmp_path)
    d18 = date(2026, 11, 18)
    assert group.handle({"type": "reset", "capital": 100_000_000})["ok"]
    run_until(room, vn(d18, 9, 20, 5), hub=hub)
    reply = room.handle({"type": "replay_next_day"})                  # không có lệnh chờ: đi ngay
    assert reply["ok"] and not reply.get("need_confirm") and room.day is None
    assert room.position == at(d18, DAY_END) and "không còn lệnh đang chờ" in reply["message"]

    run_until(room, vn(date(2026, 11, 20), 9, 20, 5), hub=hub, tick=timedelta(minutes=1))
    _place(group, [{"symbol": "FPT", "side": "BUY", "order_type": "LO", "quantity": 100, "price": 20900}])
    room.handle({"type": "replay_next_day", "confirm": True})
    assert room.busy_message
    for kind in ("replay_play", "replay_pause", "replay_speed", "replay_next_day", "replay_back"):
        blocked = room.handle({"type": kind, "speed": 5, "day": "2026-11-18"})
        assert not blocked["ok"] and "chạy nhanh" in blocked["message"]
    assert room.handle({"type": "replay_state"})["ok"]
    room.auto_pause()                                                  # không ai xem: chạy nốt, xong thì dừng
    while room._fast is not None:
        room.step()
    assert room.busy_message is None and room.clock.paused


# ---------------- Nút mốc trong phiên (nhảy tới / lùi về) ----------------

def _finish(room):
    """Chạy các bước tới khi phòng hết bận (chạy nhanh / nạp lại) — không theo đồng hồ thật."""
    for _ in range(1000):
        room.step(budget=1e9)
        if room._fast is None and room._loading_to is None and room.day is not None:
            return
    raise AssertionError("phòng không xong")


def _order(group, price, qty=1000, symbol="HPG"):
    reply = group.handle({"type": "order", "symbol": symbol, "side": "BUY", "order_type": "LO",
                          "quantity": qty, "price": price})
    assert reply["ok"], reply
    return reply


def _board(hub) -> dict:
    """Đúng các dòng bảng điện hiện cho mỗi mã (tham chiếu/trần/sàn, 3 mức giá, khớp cuối, mở/cao/thấp, tổng
    KL, giá trị = giá bình quân `a` × tổng KL), toàn bộ 10 mức sổ lệnh và giờ lần khớp cuối.
    Không so giờ của sổ lệnh: khi phát, bản sổ lệnh gửi lại y hệt bị bỏ (trùng) nên giờ là của bản đầu; khi
    dựng lại từ bản mới nhất thì là giờ bản mới nhất — cùng nội dung."""
    return {s.symbol: (hub._row(s), (s.quote.bids, s.quote.asks) if s.quote else None,
                       s.last_trade.time if s.last_trade else None) for s in hub.normalizer.snapshots()}


def test_marks_are_checkpointed_and_back_to_afternoon_undoes_later_orders(fast_days, tmp_path):
    hub, room, holder = make_room_with_back(fast_days, tmp_path)
    d18 = date(2026, 11, 18)
    assert holder["group"].handle({"type": "reset", "capital": 500_000_000})["ok"]
    run_until(room, vn(d18, 9, 20, 5), hub=hub, tick=timedelta(seconds=30))
    _order(holder["group"], 20500)                                       # khớp ngay, trước mốc 13:00
    run_until(room, vn(d18, 13, 0, 31), hub=hub, tick=timedelta(seconds=30))
    _order(holder["group"], 20500, qty=200)                              # khớp ngay, sau mốc 13:00
    points = room.checkpoints.points()
    assert [(d, c.strftime("%H:%M")) for d, c in points] == [
        (d18, "08:58"), (d18, "09:00"), (d18, "09:15"), (d18, "13:00")]   # chụp khi phòng đi qua mốc
    marks = {m["key"]: m for m in room.info()["marks"]}
    assert marks["chieu"]["where"] == "qua" and marks["chieu"]["can_back"]
    assert marks["atc"]["where"] == "toi" and not marks["atc"]["can_back"]

    ask = room.handle({"type": "replay_jump", "mark": "chieu"})
    assert ask["ok"] and ask["need_confirm_back"] and room.day.day == d18   # chưa làm gì khi chưa đồng ý
    reply = room.handle({"type": "replay_jump", "mark": "chieu", "confirm": True})
    assert reply["ok"] and room.position == vn(d18, 13, 0)
    _finish(room)                                                        # dựng lại bảng điện tới 13:00
    assert room.day.day == d18 and room.position == vn(d18, 13, 0) and room.state == "tam_dung"
    account = holder["group"].active.account
    assert [o.quantity for o in account.orders] == [1000]                 # lệnh sau 13:00 đã hoàn tác
    assert account.executions[-1].quantity == 1000
    hub_ref, room_ref, _group_ref = make_room(fast_days, tmp_path / "ref")
    run_until(room_ref, vn(d18, 13, 0), hub=hub_ref, tick=timedelta(seconds=30))
    assert _board(hub) == _board(hub_ref)                                 # bảng dựng lại = phát thẳng tới 13:00
    assert sorted(map(tuple, hub._tape)) == sorted(map(tuple, hub_ref._tape))
    marks = {m["key"]: m for m in room.info()["marks"]}
    assert marks["chieu"]["where"] == "tai" and marks["lien_tuc"]["can_back"]


def test_jump_forward_to_atc_matches_full_play_and_keeps_board(fast_days, tmp_path):
    d18 = date(2026, 11, 18)
    hub_a, room_a, group_a = make_room(fast_days, tmp_path / "a")
    hub_b, room_b, holder = make_room_with_back(fast_days, tmp_path / "b")
    group_b = holder["group"]
    for hub, room, group in ((hub_a, room_a, group_a), (hub_b, room_b, group_b)):
        assert group.handle({"type": "reset", "capital": 500_000_000})["ok"]
        run_until(room, vn(d18, 9, 20, 5), hub=hub, tick=timedelta(seconds=30))
        _order(group, 20400)                                              # nằm chờ, khớp lúc 14:00:30
    run_until(room_a, vn(d18, 14, 30), hub=hub_a, tick=timedelta(seconds=5))

    ask = room_b.handle({"type": "replay_jump", "mark": "atc"})
    assert ask["need_confirm"] and ask["next_day"] is False and ask["to_label"] == "ATC 14:30"
    assert room_b.handle({"type": "replay_jump", "mark": "atc", "confirm": True})["ok"]
    assert room_b.info()["busy"]
    _finish(room_b)
    assert room_b.position == vn(d18, 14, 30) and room_b.state == "tam_dung" and room_b.clock.paused
    assert room_b.day.day == d18                                         # vẫn trong phiên, chưa sang ngày
    assert _orders_view(group_a) == _orders_view(group_b) and _fill_times_close(group_a, group_b, seconds=0)
    assert group_b.active.account.orders[0].status.value == "FILLED"
    assert _board(hub_a) == _board(hub_b)                                # bảng điện đúng cho cả mã không có lệnh
    assert sorted(map(tuple, hub_a._tape)) == sorted(map(tuple, hub_b._tape))   # băng khớp lệnh như khi phát
    assert hub_b.take_full_needed()                                       # trình duyệt nhận lại cả bảng
    report = room_b.info()["fast_report"]
    assert report["next_day"] is False and any("khớp hết" in line for line in report["lines"])
    assert room_b.checkpoints.has(d18, time(13, 0))                      # đi qua 13:00 lúc chạy nhanh: có mốc


def test_jump_forward_without_orders_and_back_without_checkpoint(fast_days, tmp_path):
    hub, room, group = make_room(fast_days, tmp_path)                   # phòng không có mốc (checkpoints=None)
    d18 = date(2026, 11, 18)
    assert group.handle({"type": "reset", "capital": 100_000_000})["ok"]
    run_until(room, vn(d18, 9, 0, 30), hub=hub, tick=timedelta(seconds=30))
    reply = room.handle({"type": "replay_jump", "mark": "chieu"})      # không có lệnh chờ: chạy luôn
    assert reply["ok"] and not reply.get("need_confirm") and room._fast is not None
    _finish(room)
    assert room.position == vn(d18, 13, 0) and "Đã chạy nhanh tới 13:00" in room.message
    assert room.info()["fast_report"]["lines"] == []                    # không có lệnh: giao diện không hiện hộp
    blocked = room.handle({"type": "replay_jump", "mark": "ato"})
    assert not blocked["ok"] and "chưa có ảnh chụp" in blocked["message"]
    assert room.handle({"type": "replay_jump", "mark": "khong_co"})["ok"] is False


def test_fast_estimate_grows_with_time_left_and_symbols(fast_days, tmp_path):
    hub, room, group = make_room(fast_days, tmp_path)
    d18 = date(2026, 11, 18)
    one = [{"symbol": "HPG"}]
    room.position = vn(d18, 13, 30)        # còn 78 phút giao dịch, 1 mã: ~16 giây máy (đo thật 19/11: ~19 giây)
    assert room.fast_estimate(one).startswith("khoảng 10 giây – 30 giây")
    room.position = vn(d18, 9, 20)         # còn ~4 giờ, 3 mã: ~120 giây (đo thật: ~93 giây lúc máy chậm)
    assert room.fast_estimate(one + [{"symbol": "SSI"}, {"symbol": "VCB"}]).startswith("khoảng 85 giây – 4 phút")
    room.position = vn(d18, 9, 0)          # nhảy tới 13:00 không có lệnh: ~7 giây (đo thật: ~5 giây)
    assert room.fast_estimate([], until=vn(d18, 13, 0), filtered=False).startswith("khoảng 5 giây – 15 giây")


def test_evidence_check_tolerates_measured_clock_skew_only():
    """Đồng hồ máy chậm hơn sàn ~0,6 s (đo 18/11): tin vừa nhận có giờ sàn "sau" giờ khớp vài trăm ms.
    Phép kiểm cho phép lệch tới 2 giây; lệch nhiều hơn vẫn bị báo là nhìn trước tương lai."""
    from src.app.evidence import check_row
    base = {"price": 20500, "quantity": 100, "side": "BUY", "kind": "lien_tuc",
            "time": "2026-11-18T09:31:00.400000+07:00",
            "order": {"type": "MTL", "now_type": "MTL", "limit": None,
                      "created_at": "2026-11-18T09:31:00.400000+07:00"}}

    def book(source_time):
        return {**base, "book": {"source": "ssi", "source_time": source_time,
                                 "bids": [[20400, 500]], "asks": [[20500, 500]]}}
    assert check_row(book("2026-11-18T09:31:01.600000+07:00")) == []
    issues = check_row(book("2026-11-18T09:31:05.400000+07:00"))
    assert issues and "nhìn trước tương lai" in issues[0]


def test_pause_freezes_at_what_the_board_shows(three_days, tmp_path):
    real = [0.0]
    hub = LiveHub(date(2026, 11, 18))
    room = ReplayRoom(hub, lambda: list_sessions(three_days), None, real=lambda: real[0])
    room.step()
    start = room.position
    room.handle({"type": "replay_play"})
    real[0] += 100                     # máy chậm: đồng hồ đã chạy 25 phút nhưng chưa đưa tin nào
    room.handle({"type": "replay_pause"})
    for _ in range(3):
        room.step()
    assert room.position == start      # dừng đúng ở giờ bảng đang hiện, không chạy tiếp phần tồn
    room.handle({"type": "replay_play"})
    real[0] += 4
    room.step(budget=1e9)
    assert room.position == start + timedelta(minutes=1)   # 4 giây × 15x


def test_account_pages_keep_replay_clock_when_room_is_off(three_days, tmp_path, monkeypatch):
    """Phòng tắt: trang Tài sản đọc tài khoản phát lại nhưng KHÔNG cho đồng hồ tài khoản chạy tới hôm nay
    (đồng hồ tài khoản không lùi được, nếu chạy tới hôm nay thì không phát lại được các phiên cũ nữa)."""
    from src.app.components import account_feed
    from src.finance.persistence import AccountStore
    hub, room, group = make_room(three_days, tmp_path)
    group.handle({"type": "reset", "capital": 100_000_000})
    run_until(room, vn(date(2026, 11, 18), 9, 20, 5), hub=hub)
    group.handle({"type": "order", "symbol": "HPG", "side": "BUY", "order_type": "LO", "quantity": 100,
                  "price": 20500})
    clock = AccountStore(tmp_path / "accounts").load("phat_lai", AccountMode.REPLAY).snapshot().updated_at
    assert clock.date() == date(2026, 11, 18)
    monkeypatch.setattr(account_feed, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(account_feed, "source", lambda: account_feed.REPLAY)
    monkeypatch.setattr(account_feed.live_hub, "is_running", lambda port=None, timeout=0.3: False)
    view = account_feed.fetch()
    assert view.state["replay"] and view.state["as_of"].startswith("2026-11-18T09:20")
    assert account_feed.add_capital(1_000_000)["ok"] is False          # cần mở phòng để có giờ đúng
    after = AccountStore(tmp_path / "accounts").load("phat_lai", AccountMode.REPLAY).snapshot().updated_at
    assert after == clock
    assert not (tmp_path / "accounts" / "live").exists()


def test_replay_tab_and_account_tab_render(three_days, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    import src.data.replay as replay_module
    from src.app.components import account_feed
    from src.ssi_api import live_hub
    monkeypatch.setattr(replay_module, "list_sessions", lambda *roots: list_sessions(three_days))
    monkeypatch.setattr(live_hub, "is_running", lambda port=None, timeout=0.3: False)
    monkeypatch.setattr(account_feed, "ACCOUNTS_DIR", tmp_path / "accounts")
    at = AppTest.from_file("../src/app/views/phat_lai.py", default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("Mở phòng phát lại" in b.label for b in at.button)
    text = " ".join(m.value for m in at.markdown)
    assert "✅ **18/11/2026**" in text and "✅ **20/11/2026**" in text
    assert "⛔ 19/11/2026" in text and "đúng ngày" in text           # phiên lỗi có lý do

    monkeypatch.setattr(account_feed, "refresh_closes", lambda group: 0)
    at = AppTest.from_file("../src/app/views/tai_san.py", default_timeout=30)
    at.session_state[account_feed.SOURCE_KEY] = account_feed.REPLAY
    at.run()
    assert not at.exception, at.exception
    assert not (tmp_path / "accounts" / "live").exists()

    # Lỗi từng gặp 19/11: đường tài sản ròng qua nhiều phiên có giờ lúc kèm phần lẻ giây, lúc tròn
    # (15:00:00) → pandas đoán định dạng theo dòng đầu rồi báo ValueError.
    original = account_feed.fetch

    def fetch_mixed(*args, **kwargs):
        view = original(*args, **kwargs)
        view.state["setup_needed"] = False   # bỏ màn hình nhập vốn để tới biểu đồ
        view.state["nav_history"] = [("2026-11-09T09:20:05.123456+07:00", 100_000_000.0),
                                     ("2026-11-09T15:00:00+07:00", 101_000_000.0),
                                     ("2026-11-18T10:00:00.500000+07:00", 102_000_000.0)]
        return view
    monkeypatch.setattr(account_feed, "fetch", fetch_mixed)
    at = AppTest.from_file("../src/app/views/tai_san.py", default_timeout=30)
    at.session_state[account_feed.SOURCE_KEY] = account_feed.REPLAY
    at.run()
    assert not at.exception, at.exception
    assert any("qua các phiên" in m.value for m in at.markdown)


@pytest.mark.skipif(not (SAMPLE / "2026-11-18").exists(), reason="thiếu data_sample")
def test_real_sample_replay_has_no_look_ahead_and_sees_ato(tmp_path):
    hub = LiveHub(date(2026, 11, 18))
    room = ReplayRoom(hub, lambda: list_sessions((SAMPLE, "data_sample")), None, real=lambda: 0.0)
    assert room.position == at(date(2026, 11, 18), DAY_START)
    late = []
    original = hub.feed

    def spy(frame, recv):
        if recv > room.clock.now():
            late.append(recv)
        original(frame, recv)
    hub.feed = spy
    run_until(room, vn(date(2026, 11, 18), 9, 16), hub=hub, tick=timedelta(seconds=5))
    assert late == []
    hpg = hub.snapshot("HPG")
    assert hpg.info is not None and hpg.info.ref_price > 0           # danh mục nạp đầu ngày
    assert hpg.last_trade is not None and hpg.last_trade.time.time() >= time(9, 15)
    assert hub.session(hpg.exchange).value == "LO"                    # đã sang khớp liên tục
    assert room.info()["state"] in ("tam_dung", "dang_phat")
