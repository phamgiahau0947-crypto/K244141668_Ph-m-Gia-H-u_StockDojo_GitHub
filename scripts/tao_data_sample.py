"""Tạo data_sample/ từ dữ liệu bộ ghi đã thu. Chỉ ĐỌC data/, chỉ GHI vào thư mục mẫu.

Mẫu = một phần nhỏ của một phiên HOSE THẬT do bộ ghi tự động thu từ SSI FastConnect (WebSocket),
giữ NGUYÊN VĂN từng dòng tin gốc (không sửa, không làm tròn), chỉ lọc theo mã. Nhờ vậy mẫu đọc được
bằng đúng các hàm của sản phẩm (`src.data.raw_store.iter_lines`, `SsiNormalizer`) và truy vết được về
dữ liệu gốc. Mục đích: học tập, nghiên cứu, chấm đồ án (xem data_sample/README.md).

Chọn mã: N cổ phiếu HOSE (mã 3 chữ cái) có tổng giá trị khớp lớn nhất trong ngày, tính từ chính tin
khớp lệnh đã thu (giá × khối lượng mỗi lần khớp). Không dùng danh sách rổ chỉ số theo trí nhớ.

Chạy:  .venv\\Scripts\\python.exe scripts\\tao_data_sample.py --day 2026-11-18 --top 30
"""
from __future__ import annotations

import argparse
import csv
import json
import lzma
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.raw_store import iter_lines  # noqa: E402

TOPIC = re.compile(r'"topic":"([^"]+)"')
STOCK = re.compile(r"[A-Z]{3}")
INDICES = {"VNINDEX", "VN30"}                 # bộ ghi chỉ lưu thô 2 chỉ số của HOSE
KINDS_ALL = ("index", "market")               # giữ hết: nhỏ, không theo mã
KINDS_BY_SYMBOL = ("quote", "trade")
# Chuỗi không được xuất hiện trong mẫu (phòng thông tin xác thực lọt vào tin gốc).
FORBIDDEN = ("token", "apikey", "api_key", "secret", "password", "consumer")


def top_symbols(day_dir: Path, hose: set[str], top: int) -> list[tuple[str, int]]:
    value: Counter = Counter()
    for line in iter_lines(day_dir, "trade"):
        frame = json.loads(line)["frame"]
        data = frame.get("data") or {}
        symbol = str(data.get("s") or "")
        if symbol not in hose:
            continue
        try:
            value[symbol] += int(float(data["p"])) * int(float(data["q"]))
        except (KeyError, TypeError, ValueError):
            continue
    return value.most_common(top)


def write_xz(path: Path, lines: list[str]) -> int:
    payload = ("\n".join(lines) + "\n").encode("utf-8") if lines else b""
    path.write_bytes(lzma.compress(payload, preset=6))
    return len(payload)


def check_clean(path: Path) -> None:
    raw = path.read_bytes()
    text = (lzma.decompress(raw) if path.suffix == ".xz" else raw).decode("utf-8").lower()
    bad = [w for w in FORBIDDEN if w in text]
    if bad:
        raise SystemExit(f"DỪNG: {path} có chuỗi nghi là thông tin xác thực: {bad}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--day", default="2026-11-18")
    parser.add_argument("--top", type=int, default=30)
    parser.add_argument("--out", default=str(ROOT / "data_sample"))
    args = parser.parse_args()

    src_day = ROOT / "data" / "raw" / args.day
    out = Path(args.out)
    out_day = out / "raw" / args.day
    out_day.mkdir(parents=True, exist_ok=True)

    master = json.loads((src_day / "masterdata.json").read_text(encoding="utf-8"))
    want_date = args.day.replace("-", "/")
    hose = {r["symbol"] for r in master["rows"]
            if r.get("board") == "HOSE" and r.get("tradingDate") == want_date
            and STOCK.fullmatch(str(r.get("symbol", "")))}
    if not hose:
        raise SystemExit(f"Danh mục {src_day / 'masterdata.json'} không có mã HOSE của ngày {args.day}.")
    chosen = top_symbols(src_day, hose, args.top)
    symbols = {s for s, _ in chosen}

    summary = {"ngay": args.day, "tao_luc": datetime.now().astimezone().isoformat(timespec="seconds"),
               "nguon": f"data/raw/{args.day} (bộ ghi tự động, SSI FastConnect WebSocket)",
               "cach_chon_ma": f"{args.top} cổ phiếu HOSE có giá trị khớp lớn nhất ngày {args.day}",
               "ma": [{"symbol": s, "gia_tri_khop_dong": v} for s, v in chosen], "loai": {}}
    for kind in KINDS_BY_SYMBOL + KINDS_ALL:
        kept = []
        for line in iter_lines(src_day, kind):
            if kind in KINDS_BY_SYMBOL:
                m = TOPIC.search(line)
                if not m or m.group(1).split(".", 1)[-1] not in symbols:
                    continue
            elif kind == "index":
                m = TOPIC.search(line)
                if not m or m.group(1).split(".", 1)[-1] not in INDICES:
                    continue
            kept.append(line)
        target = out_day / f"{kind}.jsonl.xz"
        raw_bytes = write_xz(target, kept)
        summary["loai"][kind] = {"lines": len(kept), "raw_bytes": raw_bytes,
                                 "compressed_bytes": target.stat().st_size}

    master_out = dict(master, rows=[r for r in master["rows"] if r.get("symbol") in symbols])
    (out_day / "masterdata.json").write_text(json.dumps(master_out, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    (out_day / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                          encoding="utf-8")

    # Dữ liệu ngoài giờ: ảnh chụp cuối phiên + giá đóng cửa theo ngày của đúng các mã đã chọn.
    market_dir = ROOT / "data" / "thi_truong"
    eod_src = market_dir / "cuoi_phien" / f"{args.day}.json"
    out_market = out / "thi_truong"
    if eod_src.exists():
        eod = json.loads(eod_src.read_text(encoding="utf-8"))
        eod["rows"] = {s: r for s, r in eod["rows"].items() if s in symbols}
        eod["updated"] = {s: t for s, t in eod.get("updated", {}).items() if s in symbols}
        eod["indices"] = [i for i in eod.get("indices", []) if i and i[0] in INDICES]
        (out_market / "cuoi_phien").mkdir(parents=True, exist_ok=True)
        (out_market / "cuoi_phien" / f"{args.day}.json").write_text(
            json.dumps(eod, ensure_ascii=False), encoding="utf-8")
    daily_src = market_dir / "gia_ngay.csv"
    if daily_src.exists():
        with daily_src.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        keep = [r for r in rows if r["symbol"] in symbols | INDICES]
        out_market.mkdir(parents=True, exist_ok=True)
        with (out_market / "gia_ngay.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else [])
            writer.writeheader()
            writer.writerows(keep)

    for path in out.rglob("*"):
        if path.is_file() and path.suffix in (".xz", ".json", ".csv"):
            check_clean(path)
    total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"Đã tạo {out} ({total / 1e6:.1f} MB): {len(symbols)} mã, "
          + ", ".join(f"{k} {v['lines']:,} dòng" for k, v in summary["loai"].items()))


if __name__ == "__main__":
    main()
