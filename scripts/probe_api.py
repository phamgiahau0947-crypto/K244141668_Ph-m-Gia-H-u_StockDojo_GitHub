"""Kiểm tra kết nối SSI FastConnect bằng các lệnh CHỈ ĐỌC.

Cách chạy:
    .venv\\Scripts\\python scripts\\probe_api.py ssi

An toàn:
- Chỉ có một POST duy nhất là lấy token. Mọi lệnh còn lại đều là GET dữ liệu thị trường.
- Script không có đường dẫn nào tới API đặt, sửa, hủy lệnh.
- Không in mật khẩu, secret hay token ra màn hình hoặc file.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta
from getpass import getpass
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "probe"
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
TIMEOUT = 20
PAUSE = 0.3  # Nghỉ giữa các lần gọi để không dồn yêu cầu lên máy chủ.


def need_env(*names: str) -> list[str]:
    """Lấy biến môi trường; dừng lại và nêu tên biến nếu thiếu."""
    missing = [n for n in names if not os.getenv(n)]
    if missing:
        sys.exit(f"Thiếu trong file .env: {', '.join(missing)}")
    return [os.environ[n] for n in names]


def save(name: str, payload: object) -> None:
    """Lưu phản hồi dữ liệu thị trường để xem lại cấu trúc trường."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      Đã lưu: {path.relative_to(ROOT)}")


def get_json(label: str, url: str, headers: dict, params: dict) -> object | None:
    """Gọi GET; báo rõ lỗi thay vì dừng cả script."""
    time.sleep(PAUSE)
    try:
        r = requests.get(url, headers=headers, params=params, timeout=TIMEOUT)
    except requests.RequestException as exc:
        print(f"[LỖI] {label}: không kết nối được ({type(exc).__name__})")
        return None
    limit = r.headers.get("X-RATELIMIT-LIMIT")
    note = f", rate limit={limit}" if limit else ""
    print(f"[{r.status_code}] {label}{note}")
    try:
        body = r.json()
    except ValueError:
        print(f"      Phản hồi không phải JSON: {r.text[:200]}")
        return None
    if not r.ok:
        print(f"      Chi tiết: {str(body)[:300]}")
        return None
    return body


NOT_SAVED = ("Khóa vừa dán CHỈ dùng cho lần kiểm tra này, KHÔNG được lưu: file .env vẫn trống, app (bảng điện) "
             "vẫn chưa có khóa. Muốn app dùng khóa: điền SSI_API_KEY và SSI_API_SECRET vào file .env (README, mục "
             "gắn khóa SSI), lưu file là xong (chạy lại file kiểm tra này chỉ khi muốn kiểm tra lại).")


def ssi_credentials() -> tuple[str, str, bool]:
    """Lấy key từ .env; nếu trống thì hỏi trực tiếp và không lưu lại. Trả thêm from_env: khóa có lấy từ .env
    không (để cuối cùng báo rõ khóa đã gắn vào app hay chỉ được thử)."""
    api_key = os.getenv("SSI_API_KEY", "").strip()
    api_secret = os.getenv("SSI_API_SECRET", "").strip()
    if api_key and api_secret:
        print("Đang kiểm tra khóa SSI trong file .env (khóa app sẽ dùng).")
        return api_key, api_secret, True
    print("File .env CHƯA CÓ khóa SSI (SSI_API_KEY, SSI_API_SECRET): app chưa lấy được dữ liệu trực tiếp.")
    if not sys.stdin.isatty():
        sys.exit("Điền khóa vào file .env rồi chạy lại.")
    print("Có thể dán khóa vào đây để THỬ khóa đó có dùng được không (chữ không hiện ra màn hình).")
    print(NOT_SAVED)
    print("Không muốn thử: đóng cửa sổ này.")
    api_key = api_key or getpass("SSI API Key (Consumer ID): ").strip()
    api_secret = api_secret or getpass("SSI API Secret (Consumer Secret): ").strip()
    if not api_key or not api_secret:
        sys.exit("Chưa nhập đủ API Key và API Secret.")
    return api_key, api_secret, False


def result_line(from_env: bool, ok: bool) -> str:
    """Dòng kết luận cuối cùng: khóa dùng được không, và đã gắn vào app chưa."""
    if not ok:
        where = "Khóa trong file .env" if from_env else "Khóa vừa dán"
        return (f"KẾT QUẢ: {where} KHÔNG dùng được (SSI không cấp token). Xem lại đã dùng đúng khóa loại "
                "FastConnect Data và dán đủ cả hai phần chưa.")
    if from_env:
        return "KẾT QUẢ: khóa trong file .env DÙNG ĐƯỢC. App đã có khóa: mở tab Bảng điện, bấm Bật kết nối SSI."
    return "KẾT QUẢ: khóa vừa dán DÙNG ĐƯỢC, nhưng CHƯA GẮN VÀO APP. " + NOT_SAVED


def probe_ssi() -> None:
    api_key, api_secret, from_env = ssi_credentials()
    print("Bước 1: lấy token SSI KHÔNG dùng OTP (tài liệu ghi chỉ có quyền Market Data)")
    base = "https://api.ssi.com.vn"
    try:
        r = requests.post(
            f"{base}/api/v3/auth/token",
            json={"apiKey": api_key, "apiSecret": api_secret},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        sys.exit(f"[LỖI] Không kết nối được SSI ({type(exc).__name__})")
    body = r.json() if "json" in r.headers.get("content-type", "") else {}
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    token = data.get("accessToken")
    print(f"[{r.status_code}] Có token: {'có' if token else 'không'}")
    hidden = {k: v for k, v in body.items() if "token" not in k.lower() and k != "data"}
    save("ssi_token_status", {"http_status": r.status_code, "has_token": bool(token), "response": hidden})
    if not token:
        print(f"Không lấy được token. Phản hồi: {str(hidden)[:300]}")
        sys.exit(result_line(from_env, ok=False))
    print(f"      expiresAt={data.get('expiresAt')}, refreshExpiresAt={data.get('refreshExpiresAt')}")

    headers = {"Authorization": f"Bearer {token}"}
    today = datetime.now(VN_TZ).date()
    start = today - timedelta(days=10)
    print("Bước 2: đọc dữ liệu thị trường")
    calls = [
        ("ssi_master_data", "masterdata", "/api/v3/data/masterdata", {"pageSize": 5}),
        ("ssi_security", "securitiesByBoard", "/api/v3/data/securitiesByBoard", {"symbol": "SSI"}),
        (
            "ssi_ohlc",
            "ohlc",
            "/api/v3/data/ohlc",
            {
                "symbol": "SSI",
                # Tài liệu ghi YYYY/MM/DD cho nến ngày, nhưng API thực tế (08/11/2026)
                # trả lỗi 400213 nếu thiếu phần giờ.
                "from": start.strftime("%Y/%m/%d 00:00:00"),
                "to": today.strftime("%Y/%m/%d 23:59:59"),
                "timeFrame": "1d",
                "pageSize": 10,
            },
        ),
    ]
    for name, label, path, params in calls:
        result = get_json(label, f"{base}{path}", headers, params)
        if result is not None:
            save(name, result)
            print(f"      Mẫu: {json.dumps(result, ensure_ascii=False)[:300]}")
    print()
    print(result_line(from_env, ok=True))


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] != "ssi":
        sys.exit("Cách dùng: python scripts/probe_api.py ssi")
    load_dotenv(ROOT / ".env")
    now = datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S %z")
    print(f"Thời điểm kiểm tra: {now}")
    probe_ssi()
    print("Hoàn tất.")


if __name__ == "__main__":
    main()
