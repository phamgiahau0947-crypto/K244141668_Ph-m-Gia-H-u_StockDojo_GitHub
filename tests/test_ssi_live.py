"""Kiểm thử nguồn SSI có giá: từ file bộ ghi → chuẩn hóa → giao diện nguồn chung; chạy cả ngày → kho đã chuẩn hóa."""
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from src.data.raw_store import RawStore, compress_day
from src.data.schema import VN_TZ, Exchange, Session
from src.data.source import get_source
from src.ssi_api.live import SsiRecorderSource, normalize_folder

DAY = date(2026, 11, 9)
T0 = datetime(2026, 11, 9, 9, 0, tzinfo=VN_TZ)


def frames():
    yield {"topic": "market.SSI", "data": {"s": "SSI", "b": "HOSE", "t": "08:55:00",
                                           "ce": 21_800, "fl": 19_000, "ref": 20_400}}
    yield {"topic": "market.FLAG", "data": {"b": "HOSE", "t": "09:15:00", "f": "LO"}}
    yield {"topic": "quote.SSI", "data": {"t": "09:20:00", "s": "SSI", "bids": [[20_400, 1000]],
                                          "asks": [[20_450, 500]]}}
    yield {"topic": "trade.SSI", "data": {"t": "09:20:01", "s": "SSI", "p": 20_450, "q": 200,
                                          "v": 200, "si": "B"}}


def write(root, items, start=0):
    store = RawStore(root, source="ssi")
    for i, frame in enumerate(items):
        store.append(frame, T0 + timedelta(minutes=20, seconds=start + i))
    store.close()


def source(root):
    SsiRecorderSource._tails.clear()
    return SsiRecorderSource(raw_root=root, now_fn=lambda: T0 + timedelta(hours=1))


def test_live_source_reads_recorder_files(tmp_path):
    write(tmp_path, frames())
    src = source(tmp_path)
    snap = src.snapshots()[0]
    assert snap.symbol == "SSI" and snap.last_price == 20_450 and snap.quote.best_bid.price == 20_400
    assert src.session(Exchange.HOSE).session is Session.CONTINUOUS


def test_live_source_reads_only_new_lines_and_skips_partial_line(tmp_path):
    write(tmp_path, frames())
    src = source(tmp_path)
    assert src.snapshots()[0].last_price == 20_450
    trade_file = tmp_path / "2026-11-09" / "trade.jsonl"
    new = {"recv": (T0 + timedelta(minutes=21)).isoformat(), "source": "ssi",
           "frame": {"topic": "trade.SSI", "data": {"t": "09:21:00", "s": "SSI", "p": 20_500,
                                                    "q": 100, "v": 300}}}
    with open(trade_file, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(new) + "\n" + '{"recv": "2026-11-09T09:22')  # dòng cuối dở dang
    assert src.snapshots()[0].last_price == 20_500
    assert src.quality()["dropped"]["dong_hong"] == 0  # dòng dở chưa đọc, không tính hỏng
    with open(trade_file, "a", encoding="utf-8") as handle:
        handle.write(':00+07:00"}\n')  # dòng hoàn tất nhưng sai cấu trúc
    src.snapshots()
    assert src.quality()["dropped"]["dong_hong"] == 1


def test_registered_source_replaces_status_only_version():
    import src.ssi_api.live  # noqa: F401  (giao diện nạp module này để đăng ký)
    assert isinstance(get_source("ssi"), SsiRecorderSource)


def test_normalize_whole_day_even_after_compression(tmp_path):
    write(tmp_path, frames())
    folder = tmp_path / "2026-11-09"
    _, plain_events = normalize_folder(folder, DAY)
    compress_day(folder)
    normalizer, packed_events = normalize_folder(folder, DAY)
    assert plain_events == packed_events and len(packed_events) == 4
    assert normalizer.report.dropped == {} or sum(normalizer.report.dropped.values()) == 0


def test_normalize_folder_emits_reference_prices_from_masterdata(tmp_path):
    from src.data.schema import DailyInfo
    from src.ssi_api import refdata
    folder = tmp_path / "2026-11-09"
    refdata.save(folder, [{"board": "HOSE", "symbol": "SSI", "tradingDate": "2026/11/09",
                           "ceiling": 21800, "floor": 19000, "refPrice": 20400},
                          {"board": "HOSE", "symbol": "HPG", "tradingDate": "2026/11/06",
                           "ceiling": 22000, "floor": 19200, "refPrice": 20600}],
                 T0.isoformat())
    write(tmp_path, list(frames())[1:])  # như dữ liệu thật: không có tin market.<mã>
    _, events = normalize_folder(folder, DAY)
    infos = [e for e in events if isinstance(e, DailyInfo)]
    # Chỉ dòng đúng ngày giao dịch thành giá tham chiếu; dòng ngày khác (HPG) bị bỏ.
    assert [(i.symbol, i.ref_price, i.ceiling, i.floor) for i in infos] == [
        ("SSI", 20_400, 21_800, 19_000)]
    assert events[0] is infos[0]  # tham chiếu đứng trước mọi tin trong ngày


def test_normalize_day_script_writes_store_and_report(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    raw = root / "data" / "raw" / "2000-01-03"
    out = root / "data" / "normalized"
    try:
        store = RawStore(root / "data" / "raw", source="ssi")
        moment = datetime(2000, 1, 3, 9, 20, tzinfo=VN_TZ)
        store.append({"topic": "market.SSI", "data": {"s": "SSI", "b": "HOSE", "t": "08:55:00",
                                                      "ce": 21_800, "fl": 19_000, "ref": 20_400}},
                     moment)
        store.close()
        for _ in range(2):  # chạy hai lần: lần hai không thêm dòng
            result = subprocess.run([sys.executable, str(root / "scripts" / "normalize_day.py"),
                                     "2000-01-03"], capture_output=True, text=True,
                                    encoding="utf-8", check=True)
        report = json.loads(result.stdout)
        assert report["luu_moi"] == 0 and report["so_dong_trong_kho"]["daily_info"] == 1
    finally:
        for path in (out / "2000-01-03.sqlite", out / "2000-01-03_chat_luong.json",
                     out / "2000-01-03.sqlite-wal", out / "2000-01-03.sqlite-shm"):
            path.unlink(missing_ok=True)
        for path in raw.glob("*"):
            path.unlink()
        raw.rmdir()


def test_live_source_exposes_tape_and_history(tmp_path):
    write(tmp_path, frames())
    src = source(tmp_path)
    assert [t.price for t in src.recent_trades("SSI")] == [20_450]
    assert src.price_history("SSI") == [(datetime(2026, 11, 9, 9, 20, tzinfo=VN_TZ), 20_450)]
    assert src.recent_trades("KHONGCO") == []


def test_live_source_uses_masterdata_and_latest_quote_only(tmp_path):
    from src.ssi_api import refdata
    from src.ssi_api.live import latest_per_topic
    folder = tmp_path / "2026-11-09"
    refdata.save(folder, [{"board": "HNX", "symbol": "SHS", "tradingDate": "2026/11/09",
                           "ceiling": 14800, "floor": 12200, "refPrice": 13500}], T0.isoformat())
    items = [{"topic": "quote.SHS", "data": {"s": "SHS", "t": f"2026/11/09 09:20:0{i}",
                                             "bids": [[str(13_300 + 100 * i), "100"]],
                                             "asks": [["0", "0"]]}} for i in range(3)]
    write(tmp_path, items)
    src = source(tmp_path)
    snap = src.snapshots()[0]
    assert snap.exchange is Exchange.HNX and snap.info.ref_price == 13_500
    assert snap.quote.best_bid.price == 13_500  # bản cuối
    assert src.quality()["notes"]["so_lenh_cu_bo_qua"] == 2
    kept, skipped = latest_per_topic([b'{"topic":"quote.A"}', b'{"topic":"quote.B"}',
                                      b'{"topic":"quote.A","x":1}', b"hong"])
    assert kept == [b'{"topic":"quote.B"}', b'{"topic":"quote.A","x":1}', b"hong"] and skipped == 1


def test_live_source_reads_big_file_in_chunks(tmp_path, monkeypatch):
    import src.ssi_api.live as live
    monkeypatch.setattr(live, "CHUNK_BYTES", 300)  # nhỏ hơn vài dòng: buộc đọc nhiều khối
    items = list(frames()) + [{"topic": "trade.SSI", "data": {"t": f"09:2{i}:00", "s": "SSI",
                                                              "p": 20_500, "q": 100,
                                                              "v": 300 + 100 * i}}
                              for i in range(1, 8)]
    write(tmp_path, items)
    src = source(tmp_path)
    snap = src.snapshots()[0]
    assert snap.total_volume == 1000 and len(src.recent_trades("SSI")) == 8
    assert src.quality()["dropped"]["dong_hong"] == 0
