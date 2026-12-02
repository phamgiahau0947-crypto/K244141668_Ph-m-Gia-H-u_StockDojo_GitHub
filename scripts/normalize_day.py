"""Chuẩn hóa dữ liệu thô một ngày rồi lưu vào kho đã chuẩn hóa.

    python scripts/normalize_day.py 2026-11-09

Đọc data/raw/<ngày>/ (đã nén hay chưa đều được), ghi data/normalized/<ngày>.sqlite và báo cáo
chất lượng data/normalized/<ngày>_chat_luong.json (số tin nhận, dùng được, bị bỏ theo lý do).
Chạy lại nhiều lần không tạo dòng trùng.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data.store import NormalizedStore  # noqa: E402
from src.ssi_api.live import iter_folder_events  # noqa: E402
from src.ssi_api.normalize import SsiNormalizer  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Chuẩn hóa và lưu dữ liệu một ngày")
    parser.add_argument("day", help="ngày YYYY-MM-DD")
    args = parser.parse_args()
    day = date.fromisoformat(args.day)
    folder = ROOT / "data" / "raw" / day.isoformat()
    if not folder.exists():
        sys.exit(f"Không có dữ liệu thô ngày {day:%d/%m/%Y} ở {folder}")
    out = ROOT / "data" / "normalized"
    normalizer = SsiNormalizer(day)
    with NormalizedStore(out / f"{day.isoformat()}.sqlite") as store:
        added = store.write(iter_folder_events(folder, normalizer))  # ghi dần, không giữ cả ngày
        counts = store.counts()
    report = normalizer.report.as_dict() | {"luu_moi": added, "so_dong_trong_kho": counts}
    (out / f"{day.isoformat()}_chat_luong.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
