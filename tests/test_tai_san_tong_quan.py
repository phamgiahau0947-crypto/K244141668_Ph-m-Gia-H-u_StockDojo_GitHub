"""Tab Tài sản: Tổng quan tài sản (vòng tròn tiền/cổ phiếu, vòng tròn theo mã, bảng Tổng tài sản / Nợ /
Tài sản ròng) và nút ẩn số tiền. Trạng thái giả, không gọi mạng, không đụng tài khoản thật."""
from src.app.components import charts


def state():
    pos = [{"symbol": s, "quantity": q, "available": q, "pending": 0, "avg_cost": c, "mark": m, "tone": "up",
            "ref": m, "value": q * m, "pnl": q * (m - c), "pnl_pct": (m - c) / c * 100, "days": 3.0,
            "weight": 10.0, "mark_source": "dong_cua", "mark_date": "19/11"}
           for s, q, c, m in (("HPG", 1000, 21_000, 22_000), ("VCB", 100, 60_000, 58_000))]
    return {"account_id": "live", "accounts": [], "nav": 40_000_000, "initial": 39_000_000, "deposits": [],
            "profit": 1_000_000, "profit_pct": 2.56, "realized": 0, "available_cash": 10_000_000,
            "reserved_cash": 2_200_000, "pending_cash": 0, "cash": 12_200_000, "market_value": 27_800_000,
            "missing_prices": [], "unrealized": 800_000, "settlements": [], "positions": pos, "notice": None,
            "nav_history": [], "orders": [], "executions": [], "fees": 0, "tax": 0,
            "fee_rates": {"buy": 0.0015, "sell": 0.0015, "tax": 0.001}, "as_of": "2026-11-19T15:00:00+07:00",
            "mark_sources": ["dong_cua:19/11"], "margin": {"enabled": True, "debt": 0}}


def test_gop_muc_nho_thanh_khac_va_mau_co_dinh():
    items = [(f"M{i}", 10 - i) for i in range(9)]
    folded = charts.fold(items)
    assert len(folded) == len(charts.CATEGORICAL) and folded[-1][0] == charts.OTHER
    assert folded[-1][1] == sum(10 - i for i in range(5, 9))
    assert charts.colors_for([n for n, _ in folded])[-1] == charts.OTHER_COLOR
    assert charts.colors_for(["A", "B"]) == list(charts.CATEGORICAL[:2])        # theo thứ tự, không xoay vòng
    assert charts.donut([], "0") is None


def test_tab_tai_san_co_tong_quan_va_an_so_tien(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from src.app.components import account_feed
    monkeypatch.setattr(account_feed, "fetch", lambda *a, **k: account_feed.AccountView(state(), live=False))
    at = AppTest.from_file("../src/app/views/tai_san.py", default_timeout=30).run()
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Tổng quan tài sản" in text and "Cổ phiếu theo mã" in text
    assert "40.000.000" in text and "Tài sản ròng (NAV)" in text                 # bảng tổng tài sản / nợ / NAV
    assert len(at.get("vega_lite_chart")) >= 2                                   # hai vòng tròn
    legends = [df.value for df in at.dataframe if "Mục" in getattr(df.value, "columns", [])]
    assert ["HPG", "VCB"] in [list(f["Mục"]) for f in legends]
    at.toggle(key="ts_hide_money").set_value(True).run()
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "40.000.000" not in text and charts.HIDDEN in text


def test_tab_tai_san_hien_no_margin_va_thong_bao_tien_ban_tra_no(monkeypatch):
    """28/11/2026: ô Nợ margin trên hàng thẻ và dòng báo tiền bán về đã tự trả nợ (chỉ thông báo trong ngày)."""
    from streamlit.testing.v1 import AppTest

    from src.app.components import account_feed
    s = state()
    s["margin"] = {"enabled": True, "debt": 30_420_000, "ratio": 182.4}
    s["alerts"] = [
        {"time": "19/11 13:00:00", "level": "INFO",
         "text": "Tiền bán về 493.563.000 đồng đã tự động trả nợ margin 493.563.000 đồng ..."},
        {"time": "18/11 13:00:00", "level": "INFO", "text": "Tiền bán về 1 đồng đã tự động trả nợ margin 1 đồng"}]
    monkeypatch.setattr(account_feed, "fetch", lambda *a, **k: account_feed.AccountView(s, live=False))
    at = AppTest.from_file("../src/app/views/tai_san.py", default_timeout=30).run()
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Nợ margin" in text and "30.420.000" in text and "Rtt 182,4%" in text
    infos = [i.value for i in at.info]
    assert any(i.startswith("19/11 13:00:00 · Tiền bán về 493.563.000") for i in infos)
    assert not any("18/11" in i for i in infos)                                   # thông báo ngày khác: không hiện
    s["alerts"] = s["alerts"][1:]                                                 # chỉ còn thông báo cũ
    at = AppTest.from_file("../src/app/views/tai_san.py", default_timeout=30).run()
    assert not any("tự động trả nợ" in i.value for i in at.info)


def test_so_lenh_va_lich_su_khop_co_nut_tai_csv(monkeypatch):
    """01/12/2026: dưới bảng Sổ lệnh và Lịch sử khớp có nút Tải CSV (UTF-8 có BOM để Excel đọc đúng dấu)."""
    from streamlit.testing.v1 import AppTest

    from src.app.components import account_feed
    s = state()
    s["orders"] = [{"date": "2026-11-30", "time": "09:33:15", "symbol": "BSR", "side": "BUY", "type": "MTL",
                    "price": None, "quantity": 10000, "filled": 10000, "avg": 24100, "status": "FILLED"}]
    s["executions"] = [{"time": "09:33:15", "symbol": "BSR", "side": "BUY", "price": 24100, "quantity": 10000,
                        "fee": 361500, "tax": 0, "due": "02/12 13:00"}]
    monkeypatch.setattr(account_feed, "fetch", lambda *a, **k: account_feed.AccountView(s, live=False))
    at = AppTest.from_file("../src/app/views/tai_san.py", default_timeout=30).run()
    assert not at.exception, at.exception
    buttons = at.get("download_button")
    assert len(buttons) == 2
    assert all(b.proto.label == "Tải CSV" for b in buttons)
