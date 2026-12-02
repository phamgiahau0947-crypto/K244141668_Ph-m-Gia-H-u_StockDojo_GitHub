"""Lấy danh mục mã + giá tham chiếu/trần/sàn hôm nay qua SSI REST, lưu data/raw/<ngày>/masterdata.json.

    .venv\\Scripts\\python scripts\\lay_danh_muc.py

Bộ ghi tự động đã tự làm việc này đầu mỗi khung ghi; script để chạy tay khi cần (ví dụ bộ ghi
đã chạy từ trước khi có tính năng này). Chỉ đọc dữ liệu thị trường, không in token.
"""
from __future__ import annotations

import logging
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from src.data.raw_store import now_vn  # noqa: E402
from src.ssi_api import refdata  # noqa: E402


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("SSI_API_KEY", "").strip()
    api_secret = os.getenv("SSI_API_SECRET", "").strip()
    if not api_key or not api_secret:
        sys.exit("Thiếu SSI_API_KEY hoặc SSI_API_SECRET trong file .env")
    now = now_vn()
    folder = ROOT / "data" / "raw" / now.date().isoformat()
    ok = refdata.ensure_today(api_key, api_secret, folder, now.date(), now.isoformat())
    rows = refdata.load(folder)
    boards = Counter(str(row.get("board")) for row in rows)
    dates = Counter(str(row.get("tradingDate")) for row in rows)
    print(f"Đúng ngày hôm nay: {'có' if ok else 'KHÔNG'}; {len(rows)} mã; sàn {dict(boards)}; "
          f"ngày {dict(dates)}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
