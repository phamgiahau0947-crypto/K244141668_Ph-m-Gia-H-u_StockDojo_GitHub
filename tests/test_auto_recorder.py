"""Kiểm thử bộ ghi tự động: lịch ghi, nén, ngày nghỉ, một tiến trình. Không cần mạng."""
import json
import lzma
from datetime import datetime, timedelta

import pytest

from src.data.raw_store import (VN_TZ, CompressionError, RawStore, RollingCompressor, compress_day,
                                compress_file, compress_parts, iter_lines, part_files)
from src.ssi_api import auto
from src.ssi_api.recorder import Status, looks_like_no_session


def vn(day=9, hour=9, minute=0, month=11):
    return datetime(2026, month, day, hour, minute, tzinfo=VN_TZ)


# ---------- Lịch ghi ----------

@pytest.mark.parametrize("moment, expected_end", [
    (vn(9, 8, 49), None),
    (vn(9, 8, 50), (11, 35)),
    (vn(9, 11, 34), (11, 35)),
    (vn(9, 11, 35), None),          # nghỉ trưa
    (vn(9, 12, 54), None),
    (vn(9, 12, 55), (15, 5)),
    (vn(9, 15, 4), (15, 5)),
    (vn(9, 15, 5), None),
    (vn(14, 10, 0), None),          # thứ Bảy
    (vn(15, 10, 0), None),          # Chủ nhật
])
def test_current_window(moment, expected_end):
    window = auto.current_window(moment)
    if expected_end is None:
        assert window is None
    else:
        assert (window[1].hour, window[1].minute) == expected_end


@pytest.mark.parametrize("moment, expected", [
    (vn(9, 7, 0), (8, 50)),
    (vn(9, 12, 0), (12, 55)),
    (vn(9, 15, 10), None),
    (vn(14, 7, 0), None),           # thứ Bảy
])
def test_next_window_start(moment, expected):
    start = auto.next_window_start(moment)
    assert (None if start is None else (start.hour, start.minute)) == expected


def test_day_finished():
    assert not auto.day_finished(vn(9, 15, 4))
    assert auto.day_finished(vn(9, 15, 5))
    assert auto.day_finished(vn(14, 9, 0))


def test_moc_ket_luan_khong_co_phien():
    # Bật máy sớm: tính từ 9:00. Bật máy muộn: tính từ lúc bật.
    assert auto.no_session_deadline(vn(9, 8, 50)) == vn(9, 9, 30)
    assert auto.no_session_deadline(vn(9, 13, 10)) == vn(9, 13, 40)


# ---------- Nhận ra ngày nghỉ ----------

def test_ngay_nghi_chi_khi_da_ket_noi_va_khong_co_tin():
    after = vn(9, 9, 30)
    assert looks_like_no_session({"ack": 3}, vn(9, 9, 31), after)
    assert not looks_like_no_session({"ack": 3}, vn(9, 9, 29), after)           # chưa đủ 30 phút
    assert not looks_like_no_session({}, vn(9, 9, 31), after)                  # mất mạng, chưa đăng ký
    assert not looks_like_no_session({"ack": 3, "quote": 1}, vn(9, 9, 31), after)
    assert looks_like_no_session({"ack": 3, "market": 5}, vn(9, 9, 31), after)  # chỉ có cờ trạng thái
    assert not looks_like_no_session({"ack": 3}, vn(9, 9, 31), None)           # chạy tay


# ---------- Nén và đọc lại ----------

def _write_day(root, day, frames):
    store = RawStore(root, source="ssi")
    for i, frame in enumerate(frames):
        store.append(frame, vn(day, 9, 0) + timedelta(seconds=i))
    store.close()
    return root / f"2026-11-{day:02d}"


def test_nen_roi_doc_lai_khop_tung_dong(tmp_path):
    frames = [{"topic": "quote.SSI", "data": {"i": i, "s": "giá"}} for i in range(500)]
    folder = _write_day(tmp_path, 9, frames)
    before = list(iter_lines(folder, "quote"))
    summary = compress_day(folder)
    assert not (folder / "quote.jsonl").exists()
    assert (folder / "quote.jsonl.xz").exists()
    assert list(iter_lines(folder, "quote")) == before
    assert summary["quote"]["lines"] == 500
    assert summary["quote"]["compressed_bytes"] < summary["quote"]["raw_bytes"] / 5
    saved = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert saved["quote"]["lines"] == 500


def test_ghi_them_sau_khi_nen_van_doc_du_va_dung_thu_tu(tmp_path):
    folder = _write_day(tmp_path, 9, [{"topic": "trade.SSI", "data": {"i": 1}}])
    compress_day(folder)
    store = RawStore(tmp_path, source="ssi")
    store.append({"topic": "trade.SSI", "data": {"i": 2}}, vn(9, 14, 0))
    store.close()
    # Chưa nén lần hai: đọc cả phần nén và phần chưa nén.
    assert [json.loads(x)["frame"]["data"]["i"] for x in iter_lines(folder, "trade")] == [1, 2]
    compress_day(folder)
    assert [json.loads(x)["frame"]["data"]["i"] for x in iter_lines(folder, "trade")] == [1, 2]
    saved = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert saved["trade"]["lines"] == 2


def test_dong_cuoi_do_dang_van_giu(tmp_path):
    path = tmp_path / "quote.jsonl"
    path.write_bytes(b'{"a":1}\n{"b":')
    compress_file(path)
    assert list(iter_lines(tmp_path, "quote")) == ['{"a":1}', '{"b":']


def test_file_rong_bi_xoa_khong_tao_file_nen(tmp_path):
    path = tmp_path / "ack.jsonl"
    path.write_bytes(b"")
    assert compress_file(path)["lines"] == 0
    assert not path.exists()
    assert not (tmp_path / "ack.jsonl.xz").exists()


def test_nen_loi_thi_giu_ban_goc(tmp_path, monkeypatch):
    path = tmp_path / "quote.jsonl"
    path.write_bytes(b'{"a":1}\n')
    monkeypatch.setattr(lzma, "decompress", lambda data: b"khac")
    with pytest.raises(CompressionError):
        compress_file(path)
    assert path.exists()
    assert (tmp_path / "quote.jsonl.xz").stat().st_size == 0


def test_nen_bu_ngay_cu_nhung_khong_nen_hom_nay_dang_ghi(tmp_path):
    old = _write_day(tmp_path, 6, [{"topic": "trade.SSI"}])
    today = _write_day(tmp_path, 9, [{"topic": "trade.SSI"}])
    done = auto.compress_finished_days(tmp_path, vn(9, 10, 0))
    assert list(done) == ["2026-11-06"]
    assert (old / "trade.jsonl.xz").exists()
    assert (today / "trade.jsonl").exists()
    # Sau 15:05 thì nén cả hôm nay.
    assert list(auto.compress_finished_days(tmp_path, vn(9, 15, 6))) == ["2026-11-09"]


# ---------- Một tiến trình ----------

def test_chi_mot_bo_ghi_chay_cung_luc(tmp_path):
    lock = tmp_path / "recorder.lock"
    with auto.single_instance(lock):
        with pytest.raises(auto.AlreadyRunning):
            with auto.single_instance(lock):
                pass
    with auto.single_instance(lock):  # nhả khóa xong thì lấy lại được
        pass


# ---------- Vòng chạy với đồng hồ giả ----------

class FakeClock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)


def _runner(clock, calls, end_state="stopped"):
    async def fake_record(api_key, api_secret, root, target, deadline, no_session_after=None):
        calls.append((clock.now, deadline, no_session_after))
        clock.now = deadline  # giả vờ ghi tới hết khung
        return Status(state=end_state)
    return fake_record


def _run(tmp_path, clock, record_fn):
    return auto.run(api_key="k", api_secret="s", root=tmp_path, target=None,
                    record_fn=record_fn, now_fn=clock, sleep_fn=clock.sleep)


def test_bat_may_luc_7h_ghi_ca_ngay_bo_nghi_trua(tmp_path):
    clock, calls = FakeClock(vn(9, 7, 0)), []
    assert _run(tmp_path, clock, _runner(clock, calls)) == "done"
    assert [(c[0].strftime("%H:%M"), c[1].strftime("%H:%M")) for c in calls] == [
        ("08:50", "11:35"), ("12:55", "15:05")]
    state = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert state["state"] == "waiting"


def test_bat_may_giua_phien_chieu(tmp_path):
    clock, calls = FakeClock(vn(9, 13, 20)), []
    _run(tmp_path, clock, _runner(clock, calls))
    assert len(calls) == 1
    assert calls[0][0] == vn(9, 13, 20)
    assert calls[0][2] == vn(9, 13, 50)


def test_cuoi_tuan_khong_ghi(tmp_path):
    clock, calls = FakeClock(vn(14, 10, 0)), []
    assert _run(tmp_path, clock, _runner(clock, calls)) == "done"
    assert calls == []


def test_ngay_nghi_ghi_dau_va_khong_ghi_buoi_chieu(tmp_path):
    clock, calls = FakeClock(vn(24, 8, 50)), []
    assert _run(tmp_path, clock, _runner(clock, calls, "no_session")) == "no_session"
    assert auto.no_session_marked(tmp_path, vn(24).date())
    clock.now = vn(24, 12, 55)  # bộ ghi được bật lại lúc 12:55
    assert _run(tmp_path, clock, _runner(clock, calls)) == "no_session"
    assert len(calls) == 1


def test_lay_danh_muc_dau_moi_khung_ghi_loi_cung_khong_dung(tmp_path):
    clock, calls, refs = FakeClock(vn(9, 7, 0)), [], []

    def reference(folder, now):
        refs.append((folder.name, now.strftime("%H:%M")))
        raise RuntimeError("mat mang")  # lỗi không được làm dừng bộ ghi

    reason = auto.run(api_key="k", api_secret="s", root=tmp_path, target=None,
                      record_fn=_runner(clock, calls), now_fn=clock, sleep_fn=clock.sleep,
                      reference_fn=reference)
    assert reason == "done" and len(calls) == 2
    assert refs == [("2026-11-09", "08:50"), ("2026-11-09", "12:55")]


# ---------- Nén cuốn chiếu ----------

def _ids(folder, kind="quote"):
    return [json.loads(x)["frame"]["data"]["i"] for x in iter_lines(folder, kind)]


def test_nen_cuon_chieu_giu_moi_tin_va_dung_thu_tu(tmp_path):
    store = RawStore(tmp_path, source="ssi")
    roller = RollingCompressor(store, every=30 * 60)
    t = vn(9, 9, 0)
    folder = tmp_path / "2026-11-09"
    sent = 0
    for minute in range(0, 95):                       # 95 phút ghi liên tục
        now = t + timedelta(minutes=minute)
        for _ in range(3):
            store.append({"topic": "quote.SSI", "data": {"i": sent}}, now)
            sent += 1
        store.append({"topic": "quote.SSI", "data": {"i": sent - 1}}, now)  # bản trùng y hệt: vẫn giữ
        store.flush()
        roller.tick(now)
        roller.wait()
        # Bất kỳ lúc nào đọc cũng đủ, đúng thứ tự (gồm cả bản trùng).
    ids = _ids(folder)
    expected = [i for k in range(95) for i in (3 * k, 3 * k + 1, 3 * k + 2, 3 * k + 2)]
    assert ids == expected                            # đủ mọi tin (cả bản trùng), đúng thứ tự
    assert (folder / "quote.jsonl.xz").exists() and not part_files(folder)
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    assert summary["quote"]["lines"] == 91 * 4         # xoay ở phút 30, 60, 90 (sau khi ghi phút đó)
    store.close()
    compress_day(folder)                               # hết ngày: nén nốt phần đang ghi
    assert _ids(folder) == ids
    assert json.loads((folder / "summary.json").read_text(encoding="utf-8"))["quote"]["lines"] == 95 * 4


def test_phan_cho_nen_doc_dung_thu_tu_truoc_file_dang_ghi(tmp_path):
    store = RawStore(tmp_path, source="ssi")
    for i in range(3):
        store.append({"topic": "quote.SSI", "data": {"i": i}}, vn(9, 9, 0))
    folder = store.rotate(vn(9, 9, 30))
    store.append({"topic": "quote.SSI", "data": {"i": 3}}, vn(9, 9, 31))
    store.flush()
    assert len(part_files(folder)) == 1 and (folder / "quote.jsonl").exists()
    assert _ids(folder) == [0, 1, 2, 3]                # phần chờ nén đọc trước file đang ghi
    compress_parts(folder)                            # không đụng file đang ghi
    assert (folder / "quote.jsonl").exists() and _ids(folder) == [0, 1, 2, 3]
    store.close()


def test_tat_may_giua_luc_noi_khoi_xz_thi_nen_lai_khong_trung(tmp_path):
    folder = tmp_path
    (folder / "quote.jsonl").write_bytes(b'{"i":0}\n')
    compress_file(folder / "quote.jsonl")
    part = folder / "quote.jsonl.part093000000000"
    part.write_bytes(b'{"i":1}\n')
    # Giả lập: đã ghi file đánh dấu và nối nửa khối XZ thì mất điện.
    before = (folder / "quote.jsonl.xz").stat().st_size
    (folder / "quote.jsonl.part093000000000.dang_nen").write_text(str(before), encoding="utf-8")
    with open(folder / "quote.jsonl.xz", "ab") as handle:
        handle.write(lzma.compress(b'{"i":1}\n')[:20])
    compress_day(folder)
    assert list(iter_lines(folder, "quote")) == ['{"i":0}', '{"i":1}']
    assert not list(folder.glob("*.dang_nen"))


def test_tat_may_sau_khi_noi_xong_va_xoa_ban_goc_thi_khong_cat(tmp_path):
    (tmp_path / "quote.jsonl").write_bytes(b'{"i":0}\n')
    compress_file(tmp_path / "quote.jsonl")
    (tmp_path / "quote.jsonl.part1.dang_nen").write_text("0", encoding="utf-8")  # bản gốc đã xóa
    compress_day(tmp_path)
    assert list(iter_lines(tmp_path, "quote")) == ['{"i":0}']


def test_ngay_co_phan_cho_nen_van_duoc_nen_bu(tmp_path):
    folder = tmp_path / "2026-11-06"
    folder.mkdir()
    (folder / "trade.jsonl.part1").write_bytes(b'{"i":0}\n')
    assert list(auto.compress_finished_days(tmp_path, vn(9, 10, 0))) == ["2026-11-06"]
    assert list(iter_lines(folder, "trade")) == ['{"i":0}']


# ---------- Chỉ giữ 5 phiên gần nhất ----------

def _session_day(root, day, month=11, compressed=True):
    folder = root / f"2026-{month:02d}-{day:02d}"
    folder.mkdir(parents=True)
    (folder / "quote.jsonl").write_bytes(b'{"i":0}\n')
    if compressed:
        compress_day(folder)
    return folder


def test_giu_5_phien_xoa_phien_cu_nhat_khi_co_phien_thu_6(tmp_path):
    days = [9, 17, 18, 19, 20]
    for d in days:
        _session_day(tmp_path, d)
    test_day = tmp_path / "2026-11-08"                 # ngày thử, không có phiên
    test_day.mkdir()
    (test_day / "ack.jsonl.xz").write_bytes(b"")
    holiday = tmp_path / "2026-11-24"
    normalized = tmp_path.parent / f"{tmp_path.name}_norm"
    normalized.mkdir()
    (normalized / "2026-11-09.sqlite").write_bytes(b"x")
    (normalized / "2026-11-09_chat_luong.json").write_bytes(b"x")
    (normalized / "2026-11-17.sqlite").write_bytes(b"x")
    # Đủ 5 phiên: chưa xóa gì.
    assert auto.prune_old_sessions(tmp_path, vn(21, 8, 0), 5, (normalized,)) == []
    # Phiên thứ 6 (23/11) đang ghi: chưa xóa.
    today = _session_day(tmp_path, 23, compressed=False)
    assert auto.prune_old_sessions(tmp_path, vn(23, 10, 0), 5, (normalized,)) == []
    # Ngày lễ đánh dấu không có phiên: không tính là phiên.
    holiday.mkdir()
    auto.mark_no_session(tmp_path, vn(24, 9, 31))
    # 23/11 đã nén xong (sau 15:05): xóa 08/11 (ngày thử) và 09/11 (phiên cũ nhất).
    compress_day(today)
    removed = auto.prune_old_sessions(tmp_path, vn(24, 15, 10), 5, (normalized,))
    assert removed == ["2026-11-08", "2026-11-09"]
    left = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert left == ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24"]
    assert sorted(p.name for p in normalized.iterdir()) == ["2026-11-17.sqlite"]


def test_run_tu_xoa_phien_cu_khi_het_ngay(tmp_path):
    for d in (2, 3, 4, 5, 6, 9):
        _session_day(tmp_path, d)
    reason = auto.run(api_key="k", api_secret="s", root=tmp_path, target=None, record_fn=None,
                      now_fn=lambda: vn(9, 16, 0), keep_sessions=5)
    assert reason == "done"
    assert not (tmp_path / "2026-11-02").exists() and (tmp_path / "2026-11-03").exists()


def test_tat_xoa_thi_giu_het_phien(tmp_path):
    # Tắt việc xóa: keep None (hoặc 0) thì không xóa phiên nào.
    days = (2, 3, 4, 5, 6, 9, 10)
    for d in days:
        _session_day(tmp_path, d)
    assert auto.prune_old_sessions(tmp_path, vn(10, 16, 0), None) == []
    assert auto.prune_old_sessions(tmp_path, vn(10, 16, 0), 0) == []
    reason = auto.run(api_key="k", api_secret="s", root=tmp_path, target=None, record_fn=None,
                      now_fn=lambda: vn(10, 16, 0), keep_sessions=None)
    assert reason == "done"
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == [f"2026-11-{d:02d}" for d in days]


def test_mac_dinh_khi_chua_co_cai_dat_la_15_phien(tmp_path):
    # Người dùng chọn 1–15 phiên ở tab Lưu trữ; chưa có file cài đặt thì giữ tối đa 15.
    assert auto.KEEP_SESSIONS == auto.MAX_KEEP_SESSIONS == 15
    assert auto.load_keep_sessions(tmp_path / auto.SETTINGS_FILE) == 15


def test_luu_va_doc_so_phien(tmp_path):
    path = tmp_path / "data" / auto.SETTINGS_FILE
    auto.save_keep_sessions(path, 7, vn(27, 23, 0))
    assert auto.load_keep_sessions(path) == 7
    assert json.loads(path.read_text(encoding="utf-8"))["keep_sessions"] == 7
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("bad", [0, 16, -1, 5.5, "5", True, None])
def test_khong_luu_so_phien_ngoai_1_15(tmp_path, bad):
    with pytest.raises(ValueError):
        auto.save_keep_sessions(tmp_path / auto.SETTINGS_FILE, bad, vn(27, 23, 0))


@pytest.mark.parametrize("content", ['{"keep_sessions": 40}', '{"keep_sessions": "3"}', "không phải json", "[]"])
def test_file_cai_dat_hong_thi_dung_mac_dinh(tmp_path, content):
    path = tmp_path / auto.SETTINGS_FILE
    path.write_text(content, encoding="utf-8")
    assert auto.load_keep_sessions(path) == auto.KEEP_SESSIONS


def test_xem_truoc_khop_voi_xoa_that(tmp_path):
    for d in (2, 3, 4, 5, 6, 9):
        _session_day(tmp_path, d)
    now = vn(9, 16, 0)
    sessions, doomed = auto.prune_plan(tmp_path, now, 4)
    assert len(sessions) == 6
    planned = [day.isoformat() for day, _ in doomed]
    assert planned == ["2026-11-02", "2026-11-03"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"2026-11-{d:02d}" for d in (2, 3, 4, 5, 6, 9)]
    assert auto.prune_old_sessions(tmp_path, now, 4) == planned


# ---------- Dừng theo yêu cầu và chạy nhiều ngày (tab Lưu trữ, 01/12/2026) ----------

def test_next_day_start_bo_qua_cuoi_tuan():
    assert auto.next_day_start(vn(26, 16, 0)) == vn(27, 8, 50)   # thứ Năm → thứ Sáu
    assert auto.next_day_start(vn(27, 16, 0)) == vn(30, 8, 50)   # thứ Sáu → thứ Hai


def test_run_dung_ngay_khi_co_yeu_cau(tmp_path):
    clock, calls = FakeClock(vn(9, 10, 0)), []
    reason = auto.run(api_key="k", api_secret="s", root=tmp_path, target=None,
                      record_fn=_runner(clock, calls), now_fn=clock, sleep_fn=clock.sleep,
                      should_stop=lambda: True)
    assert reason == "stopped" and calls == []


def test_run_dung_giua_luc_cho_nghi_trua(tmp_path):
    clock, calls = FakeClock(vn(9, 11, 40)), []
    stop = lambda: clock.now >= vn(9, 12, 0)  # noqa: E731  bấm Dừng lúc 12:00, trước khung chiều
    reason = auto.run(api_key="k", api_secret="s", root=tmp_path, target=None,
                      record_fn=_runner(clock, calls), now_fn=clock, sleep_fn=clock.sleep,
                      should_stop=stop)
    assert reason == "stopped" and calls == []
    assert clock.now < vn(9, 12, 5)  # thoát trong vài giây, không ngủ tới 12:55


def test_run_truyen_co_dung_cho_ham_ghi(tmp_path):
    clock, seen = FakeClock(vn(9, 10, 0)), []

    async def record(api_key, api_secret, root, target, deadline, no_session_after=None, should_stop=None):
        seen.append(should_stop)
        clock.now = deadline
        return Status(state="stopped")

    flag = {"stop": False}

    def stop():
        return flag["stop"]

    auto.run(api_key="k", api_secret="s", root=tmp_path, target=None, record_fn=record,
             now_fn=clock, sleep_fn=clock.sleep, should_stop=stop)
    assert seen and all(fn is stop for fn in seen)


def test_run_daily_thu_moi_ngay_lam_viec():
    clock, days = FakeClock(vn(27, 8, 0)), []   # thứ Sáu

    def run_day():
        days.append(clock.now)
        clock.now = clock.now.replace(hour=15, minute=10)
        return "done"

    reason = auto.run_daily(run_day, should_stop=lambda: False, now_fn=clock, sleep_fn=clock.sleep,
                            max_days=2)
    assert reason == "done"
    assert [(d.day, d.hour, d.minute) for d in days] == [(27, 8, 0), (30, 8, 50)]  # bỏ thứ Bảy, CN


def test_run_daily_dung_khi_bo_tick():
    clock = FakeClock(vn(27, 15, 10))
    stop_at = vn(28, 10, 0)
    reason = auto.run_daily(lambda: "done", should_stop=lambda: clock.now >= stop_at,
                            now_fn=clock, sleep_fn=clock.sleep)
    assert reason == "stopped" and clock.now < stop_at + timedelta(seconds=5)
