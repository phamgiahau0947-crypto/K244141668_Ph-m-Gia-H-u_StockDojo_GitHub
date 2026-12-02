"""Tab Lưu trữ: chọn số phiên giữ lại (1–15). Dữ liệu giả trong thư mục tạm, không gọi mạng, không xóa gì."""
import json
from datetime import datetime

from src.app import recorder_control, storage
from src.app.components import layout
from src.data.raw_store import VN_TZ, compress_day
from src.ssi_api import auto

NOW = datetime(2026, 11, 27, 23, 0, tzinfo=VN_TZ)


def _setup(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    for d in (17, 18, 19, 20):
        folder = raw / f"2026-11-{d:02d}"
        folder.mkdir(parents=True)
        (folder / "quote.jsonl").write_bytes(b'{"i":0}\n')
        compress_day(folder)
    (raw / "2026-11-24").mkdir()
    auto.mark_no_session(raw, datetime(2026, 11, 24, 9, 32, tzinfo=VN_TZ))
    monkeypatch.setattr(storage, "RAW_DIR", raw)
    monkeypatch.setattr(storage, "SETTINGS_PATH", tmp_path / auto.SETTINGS_FILE)
    monkeypatch.setattr(layout, "now_vn", lambda: NOW)
    _fake_recorder(tmp_path, monkeypatch)
    return raw


def _fake_recorder(tmp_path, monkeypatch):
    """Bộ ghi giả: file điều khiển trong thư mục tạm, không bật tiến trình thật. Trả danh sách lần bật."""
    spawned = []
    for name, file in (("SETTINGS", "cai_dat_bo_ghi.json"), ("STATE", "bo_ghi_trang_thai.json"),
                       ("STOP", "recorder.stop"), ("LOCK", "recorder.lock")):
        monkeypatch.setattr(recorder_control, name, tmp_path / file)
    monkeypatch.setattr(recorder_control, "_spawn", lambda daemon: spawned.append(daemon))
    monkeypatch.setattr(recorder_control, "wait_running", lambda *a, **k: True)
    monkeypatch.setattr(recorder_control, "wait_stopped", lambda *a, **k: True)
    return spawned


def _app():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file("../src/app/views/luu_tru.py", default_timeout=30).run()


def test_tong_quan_dem_phien_khong_tinh_ngay_nghi(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    days = storage.overview(NOW, 2)
    assert [d.day.day for d in days] == [24, 20, 19, 18, 17]
    assert [d.is_session for d in days] == [False, True, True, True, True]
    assert [d.day.day for d in days if d.doomed] == [18, 17]  # 24/11 mới hơn phiên cũ nhất còn giữ nên giữ


def test_trang_luu_so_phien_va_bat_xac_nhan_khi_se_xoa(tmp_path, monkeypatch):
    raw = _setup(tmp_path, monkeypatch)
    at = _app()
    assert not at.exception
    box = at.number_input(key="luu_tru_keep")
    assert box.value == 15 and box.min == 1 and box.max == 15
    assert at.button(key="luu_tru_save").disabled                 # chưa đổi gì
    box.set_value(2).run()
    assert "17/11/2026, 18/11/2026" in at.warning[0].value
    assert at.button(key="luu_tru_save").disabled                 # chưa tích "Tôi hiểu"
    at.checkbox(key="luu_tru_agree").check().run()
    at.button(key="luu_tru_save").click().run()
    assert not at.exception
    assert json.loads((tmp_path / auto.SETTINGS_FILE).read_text(encoding="utf-8"))["keep_sessions"] == 2
    assert len([p for p in raw.iterdir() if p.is_dir()]) == 5   # trang không tự xóa


def test_trang_khong_can_xac_nhan_khi_khong_xoa(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    at = _app()
    at.number_input(key="luu_tru_keep").set_value(10).run()
    assert not at.warning and at.success
    at.button(key="luu_tru_save").click().run()
    assert auto.load_keep_sessions(tmp_path / auto.SETTINGS_FILE) == 10


# ---------- Thu dữ liệu phiên trực tiếp (01/12/2026) ----------

def test_mac_dinh_khong_tu_thu_va_het_gio_thi_khoa_nut(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    at = _app()
    assert not at.exception
    assert at.checkbox(key="bo_ghi_auto").value is False      # chưa có cài đặt: không gì tự chạy
    assert at.button(key="bo_ghi_thu").disabled                # 23:00: hết giờ giao dịch


def test_tick_bat_bo_ghi_tu_dong_va_bo_tick_thi_yeu_cau_dung(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    spawned = _fake_recorder(tmp_path, monkeypatch)
    at = _app()
    at.checkbox(key="bo_ghi_auto").check().run()
    assert not at.exception
    assert spawned and all(spawned)                            # chạy chế độ --daemon (bộ ghi giả không giữ khóa
                                                               # nên trang có thể bật lại; bộ ghi thật thứ hai tự thoát)
    assert json.loads((tmp_path / "cai_dat_bo_ghi.json").read_text(encoding="utf-8"))["auto"] is True
    assert "Bật tự động thu lúc" in " ".join(c.value for c in at.caption)
    # Giả như bộ ghi tự động đang chạy (giữ khóa), rồi bỏ tick.
    (tmp_path / "bo_ghi_trang_thai.json").write_text(json.dumps({"mode": "tu_dong"}), encoding="utf-8")
    with auto.single_instance(tmp_path / "recorder.lock"):
        at.checkbox(key="bo_ghi_auto").uncheck().run()
        assert not at.exception
        assert (tmp_path / "recorder.stop").exists()           # đã yêu cầu dừng
    assert json.loads((tmp_path / "cai_dat_bo_ghi.json").read_text(encoding="utf-8"))["auto"] is False


def test_thu_hom_nay_trong_gio_va_dung(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(layout, "now_vn", lambda: datetime(2026, 12, 1, 10, 0, tzinfo=VN_TZ))
    spawned = _fake_recorder(tmp_path, monkeypatch)
    at = _app()
    at.button(key="bo_ghi_thu").click().run()
    assert not at.exception and spawned == [False]             # chạy một lần cho hôm nay
    (tmp_path / "bo_ghi_trang_thai.json").write_text(
        json.dumps({"mode": "hom_nay", "record_start": "2026-12-01T10:00:05+07:00"}), encoding="utf-8")
    with auto.single_instance(tmp_path / "recorder.lock"):
        at.run()
        assert "Đang thu (thu hôm nay)" in " ".join(m.value for m in at.markdown)
        at.button(key="bo_ghi_dung").click().run()
        assert not at.exception and (tmp_path / "recorder.stop").exists()


def test_mo_app_khi_dang_tick_thi_tu_bat_lai(tmp_path, monkeypatch):
    spawned = _fake_recorder(tmp_path, monkeypatch)
    assert recorder_control.ensure_auto() is False             # chưa tick: không bật
    (tmp_path / "cai_dat_bo_ghi.json").write_text(json.dumps({"auto": True}), encoding="utf-8")
    assert recorder_control.ensure_auto() is True and spawned == [True]
    with auto.single_instance(tmp_path / "recorder.lock"):     # đang chạy rồi thì không bật thêm
        assert recorder_control.ensure_auto() is False
