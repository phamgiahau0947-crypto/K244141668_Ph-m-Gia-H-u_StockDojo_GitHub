"""Kiểm thử dịch vụ xem trực tiếp (phần không có mạng) và khuôn bảng điện."""
import re
from datetime import date, datetime, timedelta

from src.data.schema import VN_TZ
from src.ssi_api.live_hub import COLS, LiveHub

DAY = date(2026, 11, 9)
T0 = datetime(2026, 11, 9, 9, 45, tzinfo=VN_TZ)
MASTER = [{"board": "HOSE", "symbol": "SSI", "tradingDate": "2026/11/09", "ceiling": 21800,
           "floor": 19000, "refPrice": 20400},
          {"board": "HNX", "symbol": "SHS", "tradingDate": "2026/11/09", "ceiling": 14800,
           "floor": 12200, "refPrice": 13500}]


def trade(t="2026/11/09 09:45:01.100", p="20450", q="200", v="891500", a="20430.5"):
    return {"topic": "trade.SSI", "data": {"s": "SSI", "t": t, "p": p, "q": q, "v": v, "a": a,
                                           "si": "B", "o": "20400", "h": "20500", "l": "20300"}}


def row(message, symbol):
    return next(dict(zip(COLS, r)) for r in message["rows"] if r[0] == symbol)


def hub():
    h = LiveHub(DAY)
    h.load_masterdata(MASTER)
    return h


def test_full_has_every_symbol_with_reference_prices():
    full = hub().full()
    assert full["type"] == "full" and full["cols"] == COLS and len(full["rows"]) == 2
    assert row(full, "SHS")["ref"] == 13_500 and row(full, "SSI")["ce"] == 21_800


def test_delta_only_changed_symbols_then_nothing():
    h = hub()
    h.delta()  # bỏ phần nạp danh mục
    h.feed({"topic": "quote.SSI", "data": {"s": "SSI", "t": "2026/11/09 09:45:00",
            "bids": [["20400", "116300"], ["20350", "500"], ["0", "0"]],
            "asks": [["20450", "16900"], ["0", "0"]]}}, T0)
    h.feed(trade(), T0)
    msg = h.delta()
    assert [r[0] for r in msg["rows"]] == ["SSI"]
    r = row(msg, "SSI")
    assert (r["b1"], r["bv1"], r["b2"], r["a1"], r["a2"]) == (20_400, 116_300, 20_350, 20_450, None)
    assert (r["p"], r["q"], r["vol"]) == (20_450, 200, 891_500)
    assert r["val"] == round(20430.5 * 891_500)  # bình quân × KL lũy kế, đúng cả khi bật giữa phiên
    assert msg["trades"] == [["09:45:01", "SSI", 20_450, 200, "B"]]
    assert h.delta() is None
    assert h.delta(include_status=True)["rows"] == []


def test_late_trade_not_pushed_to_tape():
    h = hub()
    h.feed(trade(t="2026/11/09 09:45:05", v="1000"), T0)
    h.delta()
    h.feed(trade(t="2026/11/09 09:44:00", p="20300", v="900"), T0 + timedelta(seconds=1))
    msg = h.delta()
    assert msg is None or msg["trades"] == []
    assert h.full()["trades"] == [["09:45:05", "SSI", 20_450, 200, "B"]]


def test_index_and_session_changes_are_sent():
    h = hub()
    h.delta()
    h.feed({"topic": "indexsummary.VNINDEX", "data": {"s": "VNINDEX", "t": "2026/11/09 09:45:00",
            "v": "1717.55", "c": "-7.81", "cr": "-0.45", "tv": "1343620000000"}}, T0)
    h.feed({"topic": "market.FLAG", "data": {"b": "HOSE", "t": "2026/11/09 09:15:00", "f": "LO"}}, T0)
    msg = h.delta()
    assert msg["indices"][0][:4] == ["VNINDEX", 1717.55, -7.81, -0.45]
    assert msg["sessions"] == {"HOSE": "LO"}


def test_bad_frames_do_not_break_hub():
    h = hub()
    h.delta()
    for frame in (None, {"topic": "trade.SSI"}, {"topic": "trade.SSI", "data": {"s": "SSI", "p": "x"}}):
        h.feed(frame, T0)
    assert h.delta() is None


def test_board_html_fills_every_placeholder():
    from src.app.components.live_board import board_html  # noqa: PLC0415
    for theme in ("dark", "light", None):
        page = board_html(theme, port=8765)
        assert not re.search(r"__[A-Z_]+__", page)
        assert "ws://127.0.0.1:${PORT}" in page and "const PORT = 8765;" in page
        # có đủ hai bộ màu đúng config.toml để tự đổi theo nền trang
        assert "--bg: #0A0D14" in page and "--bg: #F4F6FA" in page
        assert f'data-theme="{theme or "dark"}"' in page


# ---------- Cài đặt bỏ bớt dữ liệu ----------

def test_security_kind_patterns():
    from src.ssi_api.live_hub import security_kind
    assert [security_kind(s) for s in ("SSI", "CVIC2614", "CHPG2616", "E1VFVN30", "FUEVFVND",
                                       "VNXALLSHARE")] == [
        "co_phieu", "chung_quyen", "chung_quyen", "etf", "etf", "khac"]


def test_default_config_hides_covered_warrants_before_normalizing():
    h = LiveHub(DAY)
    h.load_masterdata(MASTER + [{"board": "HOSE", "symbol": "CVIC2614", "tradingDate": "2026/11/09",
                                 "ceiling": 3500, "floor": 3000, "refPrice": 3250}])
    assert "chung_quyen" not in h.config["kinds"]
    assert [r[0] for r in h.full()["rows"]] == ["SHS", "SSI"]
    h.delta()
    h.feed({"topic": "quote.CVIC2614", "data": {"s": "CVIC2614", "t": "2026/11/09 09:45:00",
            "bids": [["3260", "101000"]], "asks": [["3270", "104100"]]}}, T0)
    assert h.skipped == 1 and h.delta() is None
    assert h.normalizer.report.received.get("quote", 0) == 0  # bị bỏ trước bộ chuẩn hóa


def test_set_config_filters_rows_tape_and_reports_resubscribe():
    h = hub()
    h.feed(trade(), T0)
    assert h.set_config({"exchanges": ["HOSE", "HNX", "UPCOM"], "kinds": ["co_phieu"],
                         "foreign": True}) is False  # chỉ đổi loại: không cần đăng ký lại
    assert h.set_config({"exchanges": ["HNX"], "kinds": ["co_phieu"], "foreign": True}) is True
    full = h.full()
    assert [r[0] for r in full["rows"]] == ["SHS"] and full["trades"] == []
    assert full["config"]["exchanges"] == ["HNX"]


def test_foreign_off_drops_room_frames_and_topics():
    from src.ssi_api.live_hub import clean_config, data_topics
    h = LiveHub(DAY, {"exchanges": ["HOSE"], "kinds": ["co_phieu"], "foreign": False})
    h.load_masterdata(MASTER)
    h.feed({"topic": "room.SSI", "data": {"s": "SSI", "t": "2026/11/09 09:45:00", "bq": "100"}}, T0)
    assert h.skipped == 1
    assert data_topics(h.config) == [("trade", ["HOSE"]), ("quote", ["HOSE"])]
    assert data_topics(clean_config({"exchanges": [], "kinds": [], "foreign": True})) == []


def test_bad_config_falls_back_to_defaults(tmp_path):
    from src.ssi_api.live_hub import DEFAULT_CONFIG, clean_config, load_config, save_config
    assert clean_config("rac") == DEFAULT_CONFIG
    assert clean_config({"exchanges": ["XYZ", "HNX"], "kinds": ["la"], "foreign": 0}) == {
        "exchanges": ["HNX"], "kinds": [], "foreign": False}
    path = tmp_path / "s.json"
    path.write_text("{hong", encoding="utf-8")
    assert load_config(path) == DEFAULT_CONFIG
    save_config(path, {"exchanges": ["HOSE"], "kinds": ["etf"], "foreign": True})
    assert load_config(path)["kinds"] == ["etf"]


def test_retry_delay_gian_dan_khi_bi_tu_choi_xac_thuc():
    from src.ssi_api.live_hub import AUTH_RETRY_MAX_SECONDS, RETRY_SECONDS, retry_delay
    assert retry_delay(0) == RETRY_SECONDS  # lỗi mạng thường
    assert [retry_delay(n) for n in (1, 2, 3, 4)] == [15, 30, 60, 120]
    assert retry_delay(50) == AUTH_RETRY_MAX_SECONDS
