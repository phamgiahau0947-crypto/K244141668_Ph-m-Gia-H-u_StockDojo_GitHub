"""Kiểm thử kho đã chuẩn hóa: ghi rồi đọc lại khớp, chống ghi trùng, đọc theo mã và khoảng thời gian."""
from datetime import date, datetime, timedelta, timezone

from src.data.schema import (VN_TZ, DailyInfo, Exchange, ForeignFlow, IndexSnapshot, PriceLevel,
                             Quote, Session, SessionStatus, Side, Trade)
from src.data.store import NormalizedStore

T = datetime(2026, 11, 9, 10, 0, tzinfo=VN_TZ)
INFO = DailyInfo("SSI", Exchange.HOSE, date(2026, 11, 9), 20_400, 21_800, 19_000, "ssi")


def q(sec, bid=20_400):
    return Quote("SSI", T + timedelta(seconds=sec), (PriceLevel(bid, 500),),
                 (PriceLevel(20_450, 300),), "ssi")


def tr(sec, price=20_450, total=None):
    return Trade("SSI", T + timedelta(seconds=sec), price, 100, total, Side.BUY, "ssi")


def test_round_trip_every_type(tmp_path):
    events = [
        INFO, q(0), tr(1, total=1000),
        ForeignFlow("SSI", T, 100, 50, 2_040_000, 1_020_000, 1_000_000, 400_000, "ssi"),
        IndexSnapshot("VN30", T, 1772.5, 3.2, 0.18, 20, 8, 2, 1, 0, 5_000_000, 9_000_000_000, "ssi"),
        SessionStatus(Exchange.HOSE, T, Session.CONTINUOUS, "LO", "ssi"),
    ]
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        assert store.write(events) == len(events)
    with NormalizedStore(tmp_path / "d.sqlite") as store:  # mở lại file
        assert store.daily_info("SSI", date(2026, 11, 9)) == INFO
        assert store.quotes("SSI") == [q(0)]
        assert store.trades("SSI") == [tr(1, total=1000)]
        assert store.foreign("SSI") == [events[3]]
        assert store.indices("VN30") == [events[4]]
        assert store.sessions(Exchange.HOSE) == [events[5]]
        assert store.symbols() == ["SSI"]


def test_rewriting_same_data_adds_nothing(tmp_path):
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        assert store.write([INFO, q(0), tr(1), tr(1, total=None)]) == 3  # tr(1) gửi 2 lần
        assert store.write([INFO, q(0), tr(1)]) == 0
        assert store.counts()["trades"] == 1


def test_trades_with_same_time_but_different_volume_are_kept(tmp_path):
    other = Trade("SSI", T + timedelta(seconds=1), 20_450, 200, None, Side.SELL, "ssi")
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        assert store.write([tr(1), other]) == 2


def test_time_range_is_inclusive_and_never_returns_future(tmp_path):
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        store.write([q(s, 20_400 - s * 50) for s in range(5)])
        got = store.quotes("SSI", start=T + timedelta(seconds=1), end=T + timedelta(seconds=3))
        assert [x.time.second for x in got] == [1, 2, 3]
        clock = T + timedelta(seconds=2, milliseconds=500)
        assert store.last_quote("SSI", at=clock).time.second == 2
        assert store.last_quote("SSI", at=T - timedelta(seconds=1)) is None
        assert store.last_quote("SSI").time.second == 4


def test_times_in_other_timezone_are_stored_as_vietnam_time(tmp_path):
    utc_quote = Quote("SSI", datetime(2026, 11, 9, 3, 0, 1, tzinfo=timezone.utc),
                      (PriceLevel(20_400, 500),), (), "ssi")
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        store.write([q(0), utc_quote])
        got = store.quotes("SSI", start=T + timedelta(seconds=1))
        assert len(got) == 1 and got[0].time.utcoffset() == timedelta(hours=7)


def test_generator_is_written_in_batches_and_rerun_adds_nothing(tmp_path, monkeypatch):
    import src.data.store as store_module
    monkeypatch.setattr(store_module, "BATCH_ROWS", 3)  # nhỏ: buộc ghi nhiều lô
    events = lambda: (q(s, 20_400 - s * 50) for s in range(10))  # noqa: E731  bộ sinh, không phải list
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        assert store.write(events()) == 10
        assert store.write(events()) == 0  # chạy lại: chống trùng qua mọi lô
        assert [x.time.second for x in store.quotes("SSI")] == list(range(10))


def test_key_is_short_hash_not_a_copy_of_the_order_book(tmp_path):
    big = Quote("SSI", T, tuple(PriceLevel(20_400 - 50 * i, 1_000 + i) for i in range(10)),
                tuple(PriceLevel(20_450 + 50 * i, 2_000 + i) for i in range(10)), "ssi")
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        store.write([big])
        (key,) = store._db.execute("SELECT k FROM quotes").fetchone()
        assert len(key) == 32 and store.quotes("SSI") == [big]


def test_reading_unknown_symbol_is_empty(tmp_path):
    with NormalizedStore(tmp_path / "d.sqlite") as store:
        assert store.quotes("KHONGCO") == [] and store.daily_info("KHONGCO", T.date()) is None
