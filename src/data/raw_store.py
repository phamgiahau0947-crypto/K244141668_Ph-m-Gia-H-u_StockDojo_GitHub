"""Lưu nguyên bản thông điệp thị trường ra file, phục vụ phát lại và kiểm chứng.

Nguyên tắc: tầng này KHÔNG sửa, lọc hay bỏ dữ liệu. Làm sạch (trùng, thiếu, sai kiểu)
thuộc tầng chuẩn hóa, để lúc nào cũng quay lại được dữ liệu gốc.

Mỗi dòng trong file .jsonl là một thông điệp:
    {"recv": "2026-11-09T09:15:01.123456+07:00", "source": "ssi", "frame": {...}}
Trong đó "recv" là giờ máy nhận được, theo Asia/Ho_Chi_Minh.

Nén: ngày đã ghi xong được nén từ <loại>.jsonl sang <loại>.jsonl.xz (chuẩn XZ/LZMA,
có sẵn trong Python, nhỏ hơn gzip với dữ liệu JSON lặp nhiều). Trong lúc ghi vẫn dùng .jsonl
thường để tắt máy đột ngột không làm hỏng file. Nếu cùng ngày đã có .xz rồi lại ghi thêm,
phần mới được nối thành một khối XZ tiếp theo trong cùng file; đọc lại vẫn đủ và đúng thứ tự.
Dùng iter_lines() để đọc một loại tin của một ngày bất kể đã nén hay chưa.

Nén cuốn chiếu: trong lúc ghi, cứ ROLL_SECONDS bộ ghi đóng file
đang ghi, đổi tên thành phần chờ nén `<loại>.jsonl.part<giờ>` rồi ghi tiếp vào `<loại>.jsonl` mới; một
luồng riêng nén các phần chờ (theo thứ tự) nối vào `<loại>.jsonl.xz`. Thứ tự đọc: .xz → các .part →
.jsonl. Giữ nguyên mọi tin, không bỏ bản trùng.

Tắt máy giữa lúc nén: trước khi nối khối XZ, ghi `<file>.dang_nen` (độ dài .xz lúc trước). Lần nén sau
thấy file này mà phần gốc còn thì cắt .xz về độ dài cũ rồi nén lại (không trùng dòng); phần gốc đã xóa
thì khối đã nối là đủ, chỉ bỏ file đánh dấu.
"""
from __future__ import annotations

import json
import logging
import lzma
import os
import threading
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import IO, Any
from zoneinfo import ZoneInfo

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
logger = logging.getLogger("raw_store")


def now_vn() -> datetime:
    return datetime.now(VN_TZ)


def classify(frame: dict[str, Any]) -> str:
    """Chọn file lưu theo loại thông điệp. Loại lạ vào "other" chứ không bị bỏ."""
    if "method" in frame and "status" in frame and "topic" not in frame:
        return "ack"
    topic = frame.get("topic")
    kind = topic.lower() if isinstance(topic, str) else ""
    if kind.startswith(("trade.index.", "indexsummary")):
        return "index"
    for prefix in ("trade", "quote", "room", "put", "oddlot", "market"):
        if kind.startswith(prefix):
            return prefix
    return "other"


class RawStore:
    """Ghi nối tiếp vào data/raw/<ngày>/<loại>.jsonl; tự sang thư mục mới khi đổi ngày."""

    def __init__(self, root: Path, source: str) -> None:
        self.root = Path(root)
        self.source = source
        self._day: date | None = None
        self._files: dict[str, IO[str]] = {}

    def append(self, frame: dict[str, Any], received_at: datetime | None = None) -> str:
        """Ghi một thông điệp và trả về loại của nó."""
        recv = received_at or now_vn()
        if recv.date() != self._day:
            self.close()
            self._day = recv.date()
        kind = classify(frame)
        line = json.dumps(
            {"recv": recv.isoformat(), "source": self.source, "frame": frame},
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        self._file(kind).write(line + "\n")
        return kind

    def _file(self, kind: str) -> IO[str]:
        if kind not in self._files:
            folder = self.root / self._day.isoformat()
            folder.mkdir(parents=True, exist_ok=True)
            self._files[kind] = (folder / f"{kind}.jsonl").open("a", encoding="utf-8")
        return self._files[kind]

    def flush(self) -> None:
        for handle in self._files.values():
            handle.flush()

    def close(self) -> None:
        for handle in self._files.values():
            handle.close()
        self._files.clear()

    def rotate(self, now: datetime | None = None) -> Path | None:
        """Đóng file đang ghi và đổi tên mọi <loại>.jsonl của ngày đang ghi thành phần chờ nén.
        Tin tiếp theo ghi vào <loại>.jsonl mới. Trả thư mục ngày (None nếu chưa ghi gì)."""
        if self._day is None:
            return None
        self.close()
        folder = self.root / self._day.isoformat()
        stamp = (now or now_vn()).strftime("%H%M%S%f")
        for path in sorted(folder.glob("*.jsonl")):
            os.replace(path, path.with_name(f"{path.name}{PART_MARK}{stamp}"))
        return folder


# ---------- Nén và đọc lại ----------

COMPRESSED_SUFFIX = ".xz"
PART_MARK = ".part"          # quote.jsonl.part093000123456: phần đã ghi xong, chờ nén
JOURNAL_SUFFIX = ".dang_nen"  # đánh dấu đang nối khối XZ (chống trùng khi tắt máy giữa chừng)
XZ_PRESET = 6  # mức mặc định của xz: nén tốt, tốn khoảng 100 MB RAM khi nén
SUMMARY_FILE = "summary.json"
ROLL_SECONDS = 30 * 60  # Nén cuốn chiếu 30 phút/lần
_compress_lock = threading.Lock()  # một lúc chỉ một nơi nén (luồng cuốn chiếu và nén cuối ngày)


class CompressionError(RuntimeError):
    """Nén xong đọc lại không khớp bản gốc; bản gốc được giữ nguyên."""


def _kind_of(path: Path) -> str:
    return path.name.split(".jsonl", 1)[0]


def _packed_for(path: Path) -> Path:
    return path.with_name(f"{_kind_of(path)}.jsonl{COMPRESSED_SUFFIX}")


def part_files(folder: Path, kind: str | None = None) -> list[Path]:
    """Các phần chờ nén, theo thứ tự ghi."""
    pattern = f"{kind or '*'}.jsonl{PART_MARK}*"
    return sorted((p for p in Path(folder).glob(pattern) if not p.name.endswith(JOURNAL_SUFFIX)),
                  key=lambda p: p.name)


def _recover(folder: Path) -> None:
    """Xử lý file đánh dấu còn sót do tắt máy giữa lúc nén."""
    for journal in Path(folder).glob(f"*{JOURNAL_SUFFIX}"):
        source = journal.with_name(journal.name[:-len(JOURNAL_SUFFIX)])
        if source.exists():  # chưa xóa được bản gốc → khối XZ có thể dở hoặc đủ: cắt về như cũ
            try:
                before = int(journal.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                before = None
            packed = _packed_for(source)
            if before is not None and packed.exists() and packed.stat().st_size > before:
                with open(packed, "r+b") as handle:
                    handle.truncate(before)
                logger.warning("Cắt %s về %d byte để nén lại %s", packed.name, before, source.name)
        journal.unlink()


def compress_file(path: Path) -> dict[str, int]:
    """Nén <loại>.jsonl (hoặc một phần chờ nén) nối vào <loại>.jsonl.xz, kiểm tra đọc lại khớp
    từng byte rồi mới xóa bản gốc.

    Dòng cuối dở dang (tắt máy lúc đang ghi) được giữ nguyên và thêm xuống dòng,
    tầng chuẩn hóa sẽ quyết định bỏ hay không.
    """
    path = Path(path)
    packed = _packed_for(path)
    data = path.read_bytes()
    if not data:
        path.unlink()
        return {"lines": 0, "raw_bytes": 0, "compressed_bytes": 0}
    if not data.endswith(b"\n"):
        data += b"\n"
    before = packed.stat().st_size if packed.exists() else 0
    block = lzma.compress(data, format=lzma.FORMAT_XZ, preset=XZ_PRESET)
    journal = path.with_name(path.name + JOURNAL_SUFFIX)
    journal.write_text(str(before), encoding="utf-8")
    with open(packed, "ab") as handle:
        handle.write(block)
        handle.flush()
        os.fsync(handle.fileno())
    with open(packed, "rb") as handle:
        handle.seek(before)
        written = handle.read()
    if written != block or lzma.decompress(written) != data:
        with open(packed, "r+b") as handle:
            handle.truncate(before)
        journal.unlink()
        raise CompressionError(f"Nén {path.name} không khớp khi đọc lại; giữ bản gốc")
    path.unlink()
    journal.unlink()
    return {"lines": data.count(b"\n"), "raw_bytes": len(data), "compressed_bytes": len(block)}


def _add_summary(folder: Path, result: dict[str, dict[str, int]]) -> None:
    summary_path = folder / SUMMARY_FILE
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if not isinstance(summary, dict):
            summary = {}
    except (FileNotFoundError, json.JSONDecodeError):
        summary = {}
    for kind, stats in result.items():
        old = summary.get(kind, {})
        summary[kind] = {key: int(old.get(key, 0)) + value for key, value in stats.items()}
    temp = summary_path.with_suffix(".tmp")
    temp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, summary_path)


def _compress(folder: Path, include_plain: bool) -> dict[str, dict[str, int]]:
    folder = Path(folder)
    result: dict[str, dict[str, int]] = {}
    with _compress_lock:
        _recover(folder)
        paths = part_files(folder)  # phần cũ trước, đúng thứ tự ghi
        if include_plain:
            paths += sorted(folder.glob("*.jsonl"))
        try:
            for path in paths:
                stats = compress_file(path)
                old = result.get(_kind_of(path), {})
                result[_kind_of(path)] = {k: old.get(k, 0) + v for k, v in stats.items()}
        finally:
            if result:
                _add_summary(folder, result)
    return result


def compress_parts(folder: Path) -> dict[str, dict[str, int]]:
    """Nén các phần chờ nén (cuốn chiếu trong lúc ghi); không đụng file đang ghi."""
    return _compress(folder, include_plain=False)


def compress_day(folder: Path) -> dict[str, dict[str, int]]:
    """Nén mọi phần chờ nén rồi mọi file .jsonl của một ngày đã ghi xong; cộng dồn vào summary.json."""
    return _compress(folder, include_plain=True)


def has_uncompressed(folder: Path) -> bool:
    folder = Path(folder)
    return any(folder.glob("*.jsonl")) or bool(part_files(folder)) or any(folder.glob(f"*{JOURNAL_SUFFIX}"))


class RollingCompressor:
    """Nén cuốn chiếu cho bộ ghi: gọi tick(bây giờ) đều đặn; cứ `every` giây thì xoay file và nén
    phần vừa xoay ở luồng riêng (không chặn vòng nhận tin). wait() trước khi thoát."""

    def __init__(self, store: RawStore, every: float = ROLL_SECONDS) -> None:
        self.store = store
        self.every = every
        self._last: datetime | None = None
        self._thread: threading.Thread | None = None

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def tick(self, now: datetime) -> bool:
        if self._last is None:
            self._last = now
            return False
        if (now - self._last).total_seconds() < self.every or self.busy():
            return False
        self._last = now
        folder = self.store.rotate(now)
        if folder is None:
            return False
        self._thread = threading.Thread(target=self._run, args=(folder,), daemon=True,
                                        name="nen_cuon_chieu")
        self._thread.start()
        return True

    @staticmethod
    def _run(folder: Path) -> None:
        try:
            result = compress_parts(folder)
            raw = sum(s["raw_bytes"] for s in result.values())
            packed = sum(s["compressed_bytes"] for s in result.values())
            logger.info("Nén cuốn chiếu %s: %s byte -> %s byte", folder.name, raw, packed)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Nén cuốn chiếu lỗi; phần chờ nén giữ nguyên, sẽ nén lại sau")

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


def iter_lines(folder: Path, kind: str) -> Iterator[str]:
    """Đọc mọi dòng của một loại tin trong một ngày: phần đã nén, rồi phần chờ nén, rồi phần đang ghi."""
    folder = Path(folder)
    packed = folder / f"{kind}.jsonl{COMPRESSED_SUFFIX}"
    plain = folder / f"{kind}.jsonl"
    if packed.exists():
        with lzma.open(packed, "rt", encoding="utf-8") as handle:
            for line in handle:
                yield line.rstrip("\n")
    for path in [*part_files(folder, kind), plain]:
        if path.exists():
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    yield line.rstrip("\n")
