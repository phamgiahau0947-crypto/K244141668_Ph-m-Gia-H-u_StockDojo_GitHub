"""Đối chiếu bằng chứng khớp lệnh giả lập của một tài khoản.

    .venv\\Scripts\\python scripts\\doi_chieu_khop.py            tài khoản "live" (Tài khoản chính)
    .venv\\Scripts\\python scripts\\doi_chieu_khop.py <mã TK>     tài khoản khác

Đọc data/accounts/live/<mã TK>_khop.jsonl, kiểm từng lần khớp theo sổ lệnh thật đã lưu (giá có trong
các mức chào đối ứng, KL không vượt KL chào, LO chờ khớp đúng giá đặt, khớp định kỳ đúng giá/KL đợt),
rồi so với sổ khớp trong file tài khoản. Chỉ đọc, không sửa gì.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.app.evidence import evidence_path, read_rows, reconcile  # noqa: E402
from src.finance.account import AccountMode  # noqa: E402
from src.finance.persistence import AccountStore, PersistenceError  # noqa: E402

ACCOUNTS = ROOT / "data" / "accounts"


def main() -> None:
    account_id = sys.argv[1] if len(sys.argv) > 1 else "live"
    path = evidence_path(ACCOUNTS / AccountMode.LIVE.value, account_id)
    if not path.exists():
        sys.exit(f"Chưa có bằng chứng khớp: {path.relative_to(ROOT)}")
    rows = read_rows(path)
    try:
        account = AccountStore(ACCOUNTS).load(account_id, AccountMode.LIVE)
    except PersistenceError as exc:
        print(f"Không mở được file tài khoản ({exc}); chỉ kiểm theo sổ lệnh đã lưu.")
        account = None
    report = reconcile(rows, account)
    print(f"Tài khoản {account_id}: {report['rows']} lần khớp "
          f"({report['continuous']} liên tục, {report['auction']} định kỳ)")
    print(f"Đúng: {report['ok']}/{report['rows']}")
    for key, issues in report["problems"].items():
        print(f"  [SAI] {key}: " + "; ".join(issues))
    if report["missing_in_account"]:
        print(f"  Không thấy trong sổ khớp tài khoản: {len(report['missing_in_account'])} lần "
              "(tài khoản có thể đã tạo lại sau khi ghi)")
    sys.exit(1 if report["problems"] else 0)


if __name__ == "__main__":
    main()
