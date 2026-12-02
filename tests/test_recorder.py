"""Kiểm thử phần logic của bộ ghi, không cần mạng."""
import json
from datetime import datetime, timedelta

import pytest

from src.data.raw_store import VN_TZ, RawStore, classify
from src.ssi_api.recorder import Status, Target, _subscribe, in_session, is_silent


class FakeStream:
    """Ghi lại các lần đăng ký thay cho kết nối SSI thật."""

    def __init__(self):
        self.calls = []

    async def subscribe_market_flag(self):
        self.calls.append(("flag",))

    async def subscribe_index_summary(self, indices):
        self.calls.append(("index", list(indices)))

    async def subscribe_symbol(self, symbols):
        self.calls.append(("symbol", list(symbols)))

    async def subscribe_board(self, boards):
        self.calls.append(("board", [b.value for b in boards]))


def _subscribed(target):
    import asyncio
    stream = FakeStream()
    asyncio.run(_subscribe(stream, target))
    return stream.calls


def test_target_mac_dinh_van_ghi_ca_3_san():
    calls = _subscribed(Target())
    assert ("board", ["HOSE", "HNX", "UPCOM"]) in calls
    assert ("index", ["VNINDEX", "VN30", "HNXINDEX", "HNX30", "UPCOMINDEX"]) in calls


def test_target_chi_hose_chi_dang_ky_hose_va_chi_so_hose():
    from ssi_sdk.enums import Board
    calls = _subscribed(Target(boards=[Board.HOSE]))
    assert ("board", ["HOSE"]) in calls
    assert ("index", ["VNINDEX", "VN30"]) in calls
    assert ("flag",) in calls


def test_target_theo_ma_khong_dang_ky_ca_san():
    from ssi_sdk.enums import Board
    calls = _subscribed(Target(["SSI"], [Board.HOSE]))
    assert ("symbol", ["SSI"]) in calls
    assert not any(c[0] == "board" for c in calls)


def vn(year, month, day, hour=9, minute=30):
    return datetime(year, month, day, hour, minute, tzinfo=VN_TZ)


@pytest.mark.parametrize(
    "frame, expected",
    [
        ({"topic": "trade.SSI", "data": {}}, "trade"),
        ({"topic": "quote.HOSE@*", "data": {}}, "quote"),
        ({"topic": "room.SSI", "data": {}}, "room"),
        ({"topic": "trade.index.VN30", "data": {}}, "index"),
        ({"topic": "indexsummary.VNINDEX", "data": {}}, "index"),
        ({"topic": "market.FLAG", "data": {}}, "market"),
        ({"method": "subscribe", "status": "ok"}, "ack"),
        ({"topic": 123}, "other"),
        ({}, "other"),
    ],
)
def test_classify(frame, expected):
    assert classify(frame) == expected


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_giu_nguyen_khung_tin_va_gio_vn(tmp_path):
    store = RawStore(tmp_path, source="ssi")
    frame = {"topic": "trade.SSI", "data": {"p": "20400", "truong_la": [1, None]}}
    store.append(frame, vn(2026, 11, 9))
    store.close()
    row = read_lines(tmp_path / "2026-11-09" / "trade.jsonl")[0]
    assert row["frame"] == frame
    assert row["source"] == "ssi"
    assert row["recv"].endswith("+07:00")


def test_thong_diep_la_khong_bi_bo(tmp_path):
    store = RawStore(tmp_path, source="ssi")
    assert store.append({"la": "khong ro loai"}, vn(2026, 11, 9)) == "other"
    store.close()
    assert len(read_lines(tmp_path / "2026-11-09" / "other.jsonl")) == 1


def test_doi_ngay_sang_thu_muc_moi(tmp_path):
    store = RawStore(tmp_path, source="ssi")
    store.append({"topic": "trade.SSI"}, vn(2026, 11, 9, 23, 59))
    store.append({"topic": "trade.SSI"}, vn(2026, 11, 10, 0, 1))
    store.close()
    assert (tmp_path / "2026-11-09" / "trade.jsonl").exists()
    assert (tmp_path / "2026-11-10" / "trade.jsonl").exists()


def test_ghi_noi_tiep_khi_khoi_dong_lai(tmp_path):
    for _ in range(2):
        store = RawStore(tmp_path, source="ssi")
        store.append({"topic": "trade.SSI"}, vn(2026, 11, 9))
        store.close()
    assert len(read_lines(tmp_path / "2026-11-09" / "trade.jsonl")) == 2


@pytest.mark.parametrize(
    "moment, expected",
    [
        (vn(2026, 11, 9, 9, 0), True),
        (vn(2026, 11, 9, 12, 0), False),
        (vn(2026, 11, 9, 14, 45), True),
        (vn(2026, 11, 9, 14, 46), False),
        (vn(2026, 11, 8, 10, 0), False),  # Chủ nhật
    ],
)
def test_in_session(moment, expected):
    assert in_session(moment) is expected


def test_is_silent():
    started = vn(2026, 11, 9, 9, 0)
    moment = started + timedelta(seconds=121)
    assert is_silent(moment, None, started) is True
    assert is_silent(moment, moment - timedelta(seconds=5), started) is False
    # Ngoài giờ giao dịch thì im lặng là bình thường.
    assert is_silent(vn(2026, 11, 8, 10, 0), None, started) is False


def test_status_ghi_file(tmp_path):
    path = tmp_path / "status.json"
    Status(state="connected", counts={"trade": 3}).write(path)
    assert json.loads(path.read_text(encoding="utf-8"))["counts"] == {"trade": 3}
    assert not path.with_suffix(".tmp").exists()


def test_status_write_does_not_raise_when_file_is_locked(tmp_path, monkeypatch):
    """09/11/2026: giao diện đang đọc status.json làm os.replace lỗi và ngắt cả phiên ghi."""
    import src.ssi_api.recorder as rec
    from src.ssi_api.recorder import Status

    calls = []

    def locked(src, dst):
        calls.append(1)
        raise PermissionError("file dang mo")

    monkeypatch.setattr(rec.os, "replace", locked)
    monkeypatch.setattr(rec.systime, "sleep", lambda _: None)
    assert Status(state="connected").write(tmp_path / "status.json") is False
    assert len(calls) == 5
    monkeypatch.undo()
    assert Status(state="connected").write(tmp_path / "status.json") is True
