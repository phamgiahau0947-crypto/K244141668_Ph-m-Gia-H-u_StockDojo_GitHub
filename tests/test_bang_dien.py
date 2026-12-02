"""Tab Bảng điện: thiếu khóa API SSI thì báo rõ, không bật dịch vụ (không để người dùng nhầm với dữ liệu về trễ)."""
import subprocess

import dotenv
import pytest

from src.ssi_api import live_hub


def _page(monkeypatch, values, running=False):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(dotenv, "dotenv_values", lambda *a, **k: dict(values))
    monkeypatch.setattr(live_hub, "is_running", lambda port=None, timeout=0.3: running)
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    return AppTest.from_file("../src/app/views/bang_dien.py", default_timeout=30).run(), started


@pytest.mark.parametrize("values", [{}, {"SSI_API_KEY": "", "SSI_API_SECRET": ""}, {"SSI_API_KEY": "x"}])
def test_bat_ket_noi_khi_thieu_khoa_thi_bao_ro_va_khong_bat_dich_vu(monkeypatch, values):
    at, started = _page(monkeypatch, values)
    assert not at.exception, at.exception
    assert not at.error                                       # chưa bấm thì chưa báo
    next(b for b in at.button if "Bật kết nối SSI" in b.label).click().run()
    assert not started                                        # không bật dịch vụ
    assert any("Chưa có khóa API SSI" in e.value for e in at.error)


def test_dich_vu_dang_chay_ma_da_thao_khoa_thi_nhac(monkeypatch):
    at, _ = _page(monkeypatch, {}, running=True)
    assert not at.exception, at.exception
    assert any("không còn khóa API SSI" in w.value for w in at.warning)


def test_du_khoa_thi_khong_canh_bao(monkeypatch):
    at, _ = _page(monkeypatch, {"SSI_API_KEY": "k", "SSI_API_SECRET": "s"}, running=True)
    assert not at.exception, at.exception
    assert not at.warning and not at.error
