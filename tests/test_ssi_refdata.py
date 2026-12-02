"""Kiểm thử lấy danh mục mã REST (không gọi mạng: dùng phiên giả)."""
from datetime import date

import pytest

from src.ssi_api import refdata

DAY = date(2026, 11, 9)


class FakeResponse:
    def __init__(self, body, status=200):
        self._body, self.status_code, self.ok = body, status, status < 400

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, pages, token="tok"):
        self.pages, self.token, self.calls = pages, token, []

    def post(self, url, json, timeout, headers=None):
        assert headers and headers["User-Agent"] == refdata.USER_AGENT
        return FakeResponse({"data": {"accessToken": self.token}} if self.token else {}, 200)

    def get(self, url, headers, params, timeout):
        self.calls.append(params["pageIndex"])
        assert headers["Authorization"] == "Bearer tok"
        assert headers["User-Agent"] == refdata.USER_AGENT
        return FakeResponse(self.pages[params["pageIndex"] - 1])


def row(symbol, day="2026/11/09"):
    return {"board": "HOSE", "symbol": symbol, "tradingDate": day, "ceiling": 2, "floor": 1,
            "refPrice": 1}


def test_fetch_reads_every_page():
    session = FakeSession([{"data": [row("A")], "pagesCount": 2},
                           {"data": [row("B")], "pagesCount": 2}])
    rows = refdata.fetch_masterdata("k", "s", session=session, sleep=lambda _: None)
    assert [r["symbol"] for r in rows] == ["A", "B"] and session.calls == [1, 2]


def test_fetch_without_token_raises_without_secret():
    with pytest.raises(refdata.RefDataError) as err:
        refdata.fetch_masterdata("k", "bimat", session=FakeSession([], token=None),
                                 sleep=lambda _: None)
    assert "bimat" not in str(err.value)


def test_ensure_today_saves_once_and_skips_when_present(tmp_path):
    calls = []

    def fetch(key, secret):
        calls.append(1)
        return [row("A")]

    assert refdata.ensure_today("k", "s", tmp_path, DAY, "now", fetch=fetch)
    assert refdata.ensure_today("k", "s", tmp_path, DAY, "now", fetch=fetch)
    assert len(calls) == 1 and refdata.load(tmp_path)[0]["symbol"] == "A"


def test_ensure_today_stale_data_saved_but_retried(tmp_path):
    calls = []

    def fetch(key, secret):
        calls.append(1)
        return [row("A", day="2026/11/06")]

    assert not refdata.ensure_today("k", "s", tmp_path, DAY, "now", fetch=fetch)
    assert not refdata.ensure_today("k", "s", tmp_path, DAY, "now", fetch=fetch)
    assert len(calls) == 2


def test_ensure_today_error_returns_false(tmp_path):
    def fetch(key, secret):
        raise refdata.RefDataError("mang")

    assert not refdata.ensure_today("k", "s", tmp_path, DAY, "now", fetch=fetch)
    assert refdata.load(tmp_path) == []


def test_tag_stream_gan_user_agent_vao_header_websocket():
    class Ws:
        _headers = {"Accept": "application/json"}

    class Stream:
        _ws = Ws()

    stream = Stream()
    refdata.tag_stream(stream)
    assert stream._ws._headers["User-Agent"] == refdata.USER_AGENT
    assert stream._ws._headers["Accept"] == "application/json"
    refdata.tag_stream(object())  # SDK đổi cấu trúc: không ném lỗi


class _SlowConnection:
    """Kết nối mà máy chủ không trả lời bắt tay đóng: close() mất 10 giây (như close_timeout)."""

    def __init__(self):
        self.closed = False

    async def close(self):
        import asyncio
        await asyncio.sleep(10)
        self.closed = True


def _fake_stream():
    class Ws:
        _connection = None
        _closing = False

        async def _close_connection(self):  # bản gốc của SDK: chờ đóng xong
            connection, self._connection = self._connection, None
            await connection.close()

    class Stream:
        _ws = Ws()

    return Stream()


def test_fast_cycle_doi_token_khong_cho_dong_ket_noi_cu():
    import asyncio
    import time as _time

    async def run():
        stream = _fake_stream()
        refdata.fast_cycle(stream)
        old = _SlowConnection()
        stream._ws._connection = old
        start = _time.monotonic()
        await stream._ws._close_connection()          # lúc đổi token
        waited = _time.monotonic() - start
        assert waited < 0.5 and stream._ws._connection is None and not old.closed
        assert len(refdata._CLOSING_IN_BACKGROUND) == 1  # đang đóng ở nền
        for task in list(refdata._CLOSING_IN_BACKGROUND):
            task.cancel()
        await asyncio.sleep(0)

    asyncio.run(run())


def test_fast_cycle_dung_han_van_dong_tu_te():
    import asyncio

    class QuickConnection:
        closed = False

        async def close(self):
            self.closed = True

    async def run():
        stream = _fake_stream()
        refdata.fast_cycle(stream)
        conn = QuickConnection()
        stream._ws._connection, stream._ws._closing = conn, True
        await stream._ws._close_connection()
        assert conn.closed and stream._ws._connection is None
        await stream._ws._close_connection()          # không còn kết nối: không lỗi

    asyncio.run(run())
    refdata.fast_cycle(object())  # SDK đổi cấu trúc: chỉ cảnh báo, không ném lỗi


def test_fast_cycle_dung_dung_cho_cua_ssi_sdk_3_3_2():
    import inspect
    from ssi_sdk import Config
    from ssi_sdk.transport.websocket_client import AsyncWebSocketClient
    ws = AsyncWebSocketClient(Config())
    assert all(hasattr(ws, name) for name in ("_close_connection", "_connection", "_closing"))
    source = inspect.getsource(AsyncWebSocketClient._supervise)
    assert "await self._close_connection()" in source  # lúc đổi token SDK gọi qua thuộc tính này
    assert inspect.signature(AsyncWebSocketClient._close_connection).parameters.keys() == {"self"}


def test_tag_stream_dung_dung_cho_cua_ssi_sdk_3_3_2():
    from ssi_sdk import Config
    from ssi_sdk.transport.websocket_client import AsyncWebSocketClient
    import inspect
    assert "self._headers" in inspect.getsource(AsyncWebSocketClient._open)
    assert Config(user_agent=refdata.USER_AGENT).user_agent == refdata.USER_AGENT
