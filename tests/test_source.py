"""Kiểm thử nguồn dữ liệu chung và trạng thái kết nối (không cần streamlit)."""
import json
from datetime import datetime, timedelta

import pytest

from src.data.demo import demo_history, demo_indices, demo_snapshots, demo_tick
from src.data.source import (
    DemoSource,
    SourceState,
    RecorderSource,
    assess_recorder_status,
    market_open,
)
from src.data.schema import VN_TZ, Exchange

MONDAY_1000 = datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ)
MONDAY_2000 = datetime(2026, 11, 9, 20, 0, tzinfo=VN_TZ)
SUNDAY_1000 = datetime(2026, 11, 8, 10, 0, tzinfo=VN_TZ)


def running(last_message, state="connected"):
    return {"state": state, "last_message_at": last_message.isoformat() if last_message else None,
            "reconnects": 1, "last_error": None}


def test_market_open():
    assert market_open(MONDAY_1000)
    assert not market_open(MONDAY_2000)
    assert not market_open(SUNDAY_1000)
    assert not market_open(MONDAY_1000.replace(hour=12))


def test_no_status_file():
    assert assess_recorder_status(None, None, MONDAY_1000).state is SourceState.NO_DATA


def test_fresh_message_is_live():
    now = MONDAY_1000
    status = assess_recorder_status(running(now - timedelta(seconds=5)), now, now)
    assert status.state is SourceState.LIVE
    assert status.last_update == now - timedelta(seconds=5)


def test_silent_in_session_is_stale():
    now = MONDAY_1000
    status = assess_recorder_status(running(now - timedelta(minutes=5)), now, now)
    assert status.state is SourceState.STALE
    assert "5 phút" in status.message


def test_connected_without_any_message_is_stale():
    status = assess_recorder_status(running(None), MONDAY_1000, MONDAY_1000)
    assert status.state is SourceState.STALE


def test_stopped_in_session_is_offline():
    now = MONDAY_1000
    raw = running(now - timedelta(minutes=10), state="stopped")
    assert assess_recorder_status(raw, now, now).state is SourceState.OFFLINE


def test_dead_heartbeat_in_session_is_offline():
    now = MONDAY_1000
    raw = running(now - timedelta(minutes=10))
    status = assess_recorder_status(raw, now - timedelta(minutes=2), now)
    assert status.state is SourceState.OFFLINE


def test_stopped_after_hours_is_closed():
    raw = running(MONDAY_2000 - timedelta(hours=5), state="stopped")
    assert assess_recorder_status(raw, MONDAY_2000, MONDAY_2000).state is SourceState.CLOSED


def test_error_detail_is_reported():
    raw = {"state": "error", "last_error": "TimeoutError", "reconnects": 3}
    status = assess_recorder_status(raw, MONDAY_1000, MONDAY_1000)
    assert status.state is SourceState.OFFLINE
    assert "TimeoutError" in status.detail


def test_no_session_today_is_closed_not_offline():
    now = MONDAY_1000
    raw = running(None, state="no_session")
    status = assess_recorder_status(raw, now - timedelta(minutes=20), now)
    assert status.state is SourceState.CLOSED
    assert "không có phiên" in status.message
    # Dấu ngày nghỉ của hôm trước không được dùng cho hôm nay.
    stale = assess_recorder_status(raw, now - timedelta(days=1), now)
    assert stale.state is SourceState.OFFLINE


def test_waiting_recorder_shows_note():
    now = MONDAY_1000.replace(hour=12)
    raw = running(None, state="waiting") | {"note": "Chờ tới 12:55 mới ghi"}
    status = assess_recorder_status(raw, now, now)
    assert status.state is SourceState.CLOSED
    assert status.message == "Chờ tới 12:55 mới ghi"


def test_recorder_feed_reads_file(tmp_path):
    path = tmp_path / "status.json"
    feed = RecorderSource(path)
    assert feed.status(MONDAY_1000).state is SourceState.NO_DATA
    path.write_text("{hỏng", encoding="utf-8")
    assert feed.status(SUNDAY_1000).state is not SourceState.LIVE  # file hỏng không làm lỗi
    path.write_text(json.dumps(running(None, state="stopped")), encoding="utf-8")
    assert feed.status(SUNDAY_1000).state is SourceState.CLOSED
    assert feed.snapshots() == [] and feed.indices() == []


def test_demo_feed_is_labelled():
    feed = DemoSource()
    assert feed.is_demo
    assert feed.status(MONDAY_1000).state is SourceState.DEMO


@pytest.mark.parametrize("seed", [1, 9, 42])
def test_demo_snapshots_respect_band_and_tick(seed):
    snaps = demo_snapshots(seed)
    assert {s.exchange for s in snaps} == set(Exchange)
    for snap in snaps:
        info = snap.info
        assert info.floor <= snap.last_price <= info.ceiling
        for level in snap.quote.bids + snap.quote.asks:
            assert info.floor <= level.price <= info.ceiling
            assert level.price % demo_tick(snap.exchange, level.price) == 0
            assert level.volume % 100 == 0


def test_demo_is_deterministic():
    assert demo_snapshots(9) == demo_snapshots(9)
    assert [i.value for i in demo_indices(9)] == [i.value for i in demo_indices(9)]


def test_demo_history_ends_at_last_price():
    snap = demo_snapshots(9)[0]
    history = demo_history(snap, points=30)
    assert len(history) == 30
    assert history[-1][1] == snap.last_price
    assert all(snap.info.floor <= price <= snap.info.ceiling for _, price in history)


# ---------- Giao diện chung ----------

def test_find_snapshot_and_unknown_symbol():
    from src.data.source import find_snapshot
    source = DemoSource()
    assert find_snapshot(source, " ssi ").symbol == "SSI"
    assert find_snapshot(source, "KHONGCO") is None


def test_sources_do_not_invent_session_status():
    # Chưa có bộ chuẩn hóa thì không nguồn nào được tự nhận là "đang mở cửa".
    for source in (DemoSource(), RecorderSource()):
        assert all(source.session(exchange) is None for exchange in Exchange)


def test_get_source_falls_back_to_labelled_demo():
    from src.data.source import get_source
    assert get_source("ssi").key == "ssi"
    fallback = get_source("khong-ton-tai")
    assert fallback.is_demo and fallback.status(MONDAY_1000).state is SourceState.DEMO


def test_usable_only_when_live_or_demo():
    from src.data.source import SourceStatus
    assert SourceStatus(SourceState.LIVE, "").usable
    assert SourceStatus(SourceState.DEMO, "").usable
    assert not SourceStatus(SourceState.STALE, "").usable
    assert not SourceStatus(SourceState.OFFLINE, "").usable


def test_data_layer_does_not_import_app_or_finance():
    import pathlib
    for path in pathlib.Path("src/data").glob("*.py"):
        text = path.read_text(encoding="utf-8-sig")
        assert "src.app" not in text and "src.finance" not in text, path.name


def test_demo_tape_and_history_are_labelled_and_consistent():
    source = DemoSource()
    tape = source.recent_trades("SSI")
    history = source.price_history("SSI")
    assert tape and all(t.source == "demo" for t in tape)
    assert tape[0].price == history[-1][1]  # mới nhất trước, khớp giá cuối của đường giá
    assert source.recent_trades("KHONGCO") == [] and source.price_history("KHONGCO") == []
    assert RecorderSource().recent_trades("SSI") == []
