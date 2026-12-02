"""Tab Tài khoản: nhập vốn lần đầu, bổ sung vốn, tạo/đổi tên tài khoản ảo
ở một chỗ; loại tài khoản mặc định theo tab vừa giao dịch. Chạy bằng AppTest trên thư mục tạm, không gọi mạng,
không đụng tài khoản thật."""
import json

import pytest


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    from src.app.components import account_feed
    from src.ssi_api import live_hub
    monkeypatch.setattr(live_hub, "is_running", lambda port=None, timeout=0.3: False)
    monkeypatch.setattr(account_feed, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(account_feed, "refresh_closes", lambda group: 0)   # không gọi SSI REST
    return tmp_path / "accounts", account_feed


def _page():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file("../src/app/views/tai_khoan.py", default_timeout=30)


def test_tab_tai_khoan_setup_deposit_create_rename(app_env):
    accounts_dir, _ = app_env
    at = _page().run()
    assert not at.exception, at.exception
    assert any("Bắt đầu giả lập" in b.label for b in at.button)          # chưa có vốn: mời nhập vốn
    at.button(key="tk_setup_go").click().run()
    assert not at.exception, at.exception
    assert any("Bổ sung vốn" in b.label for b in at.button)              # đã có tài khoản: hiện mục quản lý

    at.button(key="tk_add_go").click().run()                             # mặc định +50 triệu
    assert not at.exception, at.exception
    data = json.loads((accounts_dir / "live" / "live.json").read_text(encoding="utf-8"))
    assert "deposits" in json.dumps(data)

    at.text_input(key="tk_new_name_live").input("Tập lướt sóng")
    at.button(key="tk_new_account_go").click().run()
    assert not at.exception, at.exception
    names = json.loads((accounts_dir / "live" / "danh_sach_tai_khoan.json").read_text(encoding="utf-8"))
    assert [a["name"] for a in names["accounts"]][-1] == "Tập lướt sóng"
    new_id = names["active"]

    at.text_input(key=f"tk_rename_live_{new_id}").input("Lướt sóng HPG")
    at.button(key="tk_rename_go").click().run()
    assert not at.exception, at.exception
    names = json.loads((accounts_dir / "live" / "danh_sach_tai_khoan.json").read_text(encoding="utf-8"))
    assert any(a["name"] == "Lướt sóng HPG" for a in names["accounts"])
    assert not (accounts_dir / "replay").exists()                        # tài khoản phát lại không bị đụng


def test_default_account_kind_follows_last_trading_tab(app_env):
    _, account_feed = app_env
    at = _page()
    at.session_state[account_feed.PREF_KEY] = account_feed.REPLAY        # như vừa mở tab Phát lại
    at.run()
    assert not at.exception, at.exception
    assert at.session_state[account_feed.SOURCE_KEY] == account_feed.REPLAY
    assert any("phát lại" in m.value.lower() for m in [*at.markdown, *at.caption])

    at = _page()
    at.session_state[account_feed.PREF_KEY] = account_feed.LIVE          # như vừa mở Bảng điện
    at.run()
    assert at.session_state[account_feed.SOURCE_KEY] == account_feed.LIVE
