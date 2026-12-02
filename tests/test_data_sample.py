"""Kiểm thử trên MẪU DỮ LIỆU THẬT `data_sample/` (phiên HOSE 18/11/2026, cắt từ dữ liệu bộ ghi).

Khác các kiểm thử khác (số mẫu tự dựng): ở đây là tin gốc SSI thật, chạy qua đúng code của sản phẩm
(`raw_store.iter_lines` → `SsiNormalizer` → `AuctionFeed`), rồi ĐỐI CHIẾU CHÉO với hai nguồn độc lập:
- giá đóng cửa theo ngày lấy qua SSI REST `securitiesSummary` (kênh khác hẳn WebSocket),
- ảnh chụp cuối phiên do bộ ghi lưu.
Cách tạo mẫu: scripts/tao_data_sample.py; mô tả: data_sample/README.md.

Để bộ kiểm thử chạy nhanh, phần chuẩn hóa chi tiết chỉ làm cho 4 mã có giá REST ngày 18/11
(HPG, VIC, SSI, SHB); phần kiểm cấu trúc quét toàn bộ mẫu.
"""
from __future__ import annotations

import csv
import heapq
import json
import re
from datetime import date, datetime

import pytest

from src.app.auction_feed import AuctionFeed
from src.data.raw_store import iter_lines
from src.data.schema import VN_TZ, Exchange, IndexSnapshot, Session, Trade
from src.ssi_api.normalize import SsiNormalizer
from pathlib import Path

SAMPLE = Path(__file__).resolve().parents[1] / "data_sample"
DAY = date(2026, 11, 18)
DAY_DIR = SAMPLE / "raw" / DAY.isoformat()
CHECKED = ("HPG", "VIC", "SSI", "SHB")       # 4 mã có giá REST ngày 18/11 trong gia_ngay.csv
TOPIC = re.compile(r'"topic":"([^"]+)"')

pytestmark = pytest.mark.skipif(not DAY_DIR.exists(), reason="chưa có data_sample (scripts/tao_data_sample.py)")


def _summary():
    return json.loads((DAY_DIR / "summary.json").read_text(encoding="utf-8"))


def _rest_closes():
    with (SAMPLE / "thi_truong" / "gia_ngay.csv").open(encoding="utf-8", newline="") as fh:
        return {r["symbol"]: r for r in csv.DictReader(fh) if r["date"] == DAY.isoformat()}


def _eod():
    eod = json.loads((SAMPLE / "thi_truong" / "cuoi_phien" / f"{DAY.isoformat()}.json").read_text(encoding="utf-8"))
    return {s: dict(zip(eod["cols"], row)) for s, row in eod["rows"].items()}, eod


# ------------------------------- cấu trúc toàn mẫu -------------------------------
def test_sample_has_30_symbols_one_day_in_time_order_and_no_secrets():
    symbols = {m["symbol"] for m in _summary()["ma"]}
    assert len(symbols) == 30
    for kind in ("quote", "trade", "index", "market"):
        previous, count = "", 0
        for line in iter_lines(DAY_DIR, kind):
            recv = line[9:41]                                   # "recv":"2026-11-18T..."
            assert recv.startswith("2026-11-18T") and recv >= previous, (kind, recv, previous)
            previous = recv
            if kind in ("quote", "trade"):
                assert TOPIC.search(line).group(1).split(".", 1)[1] in symbols
            lowered = line.lower()
            assert not any(w in lowered for w in ("token", "apikey", "secret", "password"))
            count += 1
        assert count == _summary()["loai"][kind]["lines"]
    master = json.loads((DAY_DIR / "masterdata.json").read_text(encoding="utf-8"))["rows"]
    assert {r["symbol"] for r in master} == symbols
    assert all(r["board"] == "HOSE" and r["tradingDate"] == "2026/11/18" for r in master)


def test_ssi_quote_frames_have_ten_levels_in_dong():
    """Dữ liệu thật: SSI gửi 10 mức giá mỗi bên, giá tính bằng đồng (chuỗi), ô trống là "0"."""
    seen = 0
    for line in iter_lines(DAY_DIR, "quote"):
        data = json.loads(line)["frame"]["data"]
        assert len(data["bids"]) == 10 and len(data["asks"]) == 10
        prices = [int(p) for p, _ in data["bids"] + data["asks"] if p != "0"]
        assert all(1_000 <= p <= 1_000_000 for p in prices)    # đồng, không phải nghìn đồng
        seen += 1
        if seen == 2000:
            break


# ------------------------- chuẩn hóa + đối chiếu chéo (4 mã) -------------------------
@pytest.fixture(scope="module")
def replayed():
    """Chuẩn hóa 4 mã + chỉ số + cờ phiên theo đúng thứ tự giờ nhận, như phát lại."""
    # Đối chiếu giá/KL/đợt chỉ cần tin khớp; sổ lệnh chỉ cần cho báo cáo chất lượng → lấy 1 mã cho nhanh.
    wanted = {f"trade.{s}" for s in CHECKED} | {"quote.SSI"}

    def only_checked(kind):
        for line in iter_lines(DAY_DIR, kind):
            start = line.find('"topic":"', 60) + 9                # vị trí cố định gần đầu dòng
            if line[start:line.find('"', start)] in wanted:
                yield line

    streams = [iter_lines(DAY_DIR, "market"), iter_lines(DAY_DIR, "index"),
               only_checked("quote"), only_checked("trade")]
    norm = SsiNormalizer(DAY)
    norm.load_masterdata(json.loads((DAY_DIR / "masterdata.json").read_text(encoding="utf-8"))["rows"])
    feed, auctions, index_last = AuctionFeed(), [], {}
    for line in heapq.merge(*streams, key=lambda l: l[9:41]):
        row = json.loads(line)
        recv = datetime.fromisoformat(row["recv"])
        for event in norm.feed(row["frame"], recv):
            if isinstance(event, Trade):
                auctions += feed.feed(event, Exchange.HOSE, recv)
            elif isinstance(event, IndexSnapshot):
                index_last[event.code] = event.value
    auctions += feed.flush(datetime(2026, 11, 18, 15, 0, tzinfo=VN_TZ))
    return norm, auctions, index_last


def test_close_and_volume_match_ssi_rest_and_end_of_session_snapshot(replayed):
    norm, _, _ = replayed
    rest, (eod, _) = _rest_closes(), _eod()
    for symbol in CHECKED:
        snap = norm.snapshot(symbol)
        assert snap.info is not None and snap.info.floor <= snap.last_price <= snap.info.ceiling
        # REST (kênh khác) và WebSocket cho cùng giá đóng cửa và cùng tổng khối lượng khớp.
        assert snap.last_price == int(float(rest[symbol]["close"])), symbol
        assert snap.total_volume == int(float(rest[symbol]["volume"])), symbol
        assert snap.last_price == eod[symbol]["p"] and snap.total_volume == eod[symbol]["vol"]


def test_index_matches_rest_and_snapshot(replayed):
    _, _, index_last = replayed
    _, eod = _eod()
    assert index_last["VNINDEX"] == float(_rest_closes()["VNINDEX"]["close"]) == 1703.01
    assert {i[0]: i[1] for i in eod["indices"]}["VN30"] == index_last["VN30"]


def test_ato_and_atc_batches_detected_on_real_data(replayed):
    """Nhận ra kết quả đợt định kỳ từ lần khớp thật. ATC 14:45 lần đầu kiểm chứng (18/11/2026):
    các mã cùng một giờ sàn 14:45:00.009, giá đợt ATC = giá đóng cửa."""
    norm, auctions, _ = replayed
    by = {(a.symbol, a.session): a for a in auctions}
    ato_stamps = {by[(s, Session.ATO)].time for s in CHECKED}
    atc_stamps = {by[(s, Session.ATC)].time for s in CHECKED}
    assert ato_stamps == {datetime(2026, 11, 18, 9, 15, 0, 30000, tzinfo=VN_TZ)}
    assert atc_stamps == {datetime(2026, 11, 18, 14, 45, 0, 9000, tzinfo=VN_TZ)}
    for symbol in CHECKED:
        atc = by[(symbol, Session.ATC)]
        assert atc.price == norm.snapshot(symbol).last_price and atc.volume > 0
        assert by[(symbol, Session.ATO)].volume > 0


def test_quality_report_on_real_data(replayed):
    norm, _, _ = replayed
    report = norm.report
    assert report.accepted["quote"] > 0 and report.accepted["trade"] > 0
    # Lý do bỏ tin trên dữ liệu thật chỉ là tin trùng y hệt và mã/sàn ngoài phạm vi.
    assert set(report.dropped) <= {"trung", "san_khong_ho_tro", "den_muon"}
    assert "nghi_sai_don_vi_gia" not in report.notes and "muc_chao_ngoai_bien_do" not in report.notes
