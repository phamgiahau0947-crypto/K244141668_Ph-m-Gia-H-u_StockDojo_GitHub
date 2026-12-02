"""Nguồn PHÁT LẠI: đọc phiên đã ghi và trả lại tin gốc theo một ĐỒNG HỒ ẢO.

Phát lại nối nhiều phiên HOSE đã thu
(Cách B), đồng hồ theo giờ của phiên, tốc độ người dùng chọn (1x/5x/10x/15x/20x, mặc định 15x),
tự bỏ qua nghỉ trưa và ngoài giờ, tạm dừng được, KHÔNG nhìn trước tương lai.

Module này chỉ làm phần dữ liệu (lớp data, không biết tài khoản hay sàn):
- `list_sessions`: các phiên phát lại được (đã ghi xong, đã nén xong, có tin, có danh mục đúng ngày).
- `merged_frames`: trộn các loại tin của một ngày (cờ phiên, chỉ số, sổ lệnh, khớp lệnh) theo giờ máy
  nhận (`recv`), đúng thứ tự dịch vụ bảng điện đã thấy lúc trực tiếp.
- `DayReplay.due(đồng_hồ)`: trả các tin có `recv` ≤ đồng hồ. Không bao giờ trả tin sau đồng hồ;
  đây là chỗ bảo đảm "không nhìn trước tương lai".
- `ReplayClock`: đồng hồ ảo chạy theo đồng hồ thật × tốc độ, tạm dừng được, chỉ đi tới.
- `skip_dead_time`: nhảy qua quãng không giao dịch (trước 08:58, nghỉ trưa, sau 14:48).

Dùng giờ máy nhận (`recv`) làm giờ phát lại, không dùng giờ sàn (`t`): đó là lúc tin thật sự tới
app khi chạy trực tiếp (chậm hơn giờ sàn vài giây), nên lệnh giả lập trong phòng phát lại thấy đúng
những gì người dùng trực tiếp đã thấy, kể cả độ trễ của kết quả đợt ATO/ATC.

Giá tham chiếu/trần/sàn (`masterdata.json`) được nạp ngay đầu ngày phát lại: ngoài đời sàn công bố
các giá này trước 09:00, nên đây không phải nhìn trước tương lai (dù bộ ghi có thể lấy file muộn hơn).
"""
from __future__ import annotations

import heapq
import json
import logging
import shutil
import time as _time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from src.data.raw_store import JOURNAL_SUFFIX, PART_MARK, SUMMARY_FILE, VN_TZ, iter_lines

logger = logging.getLogger("replay")

KINDS = ("market", "index", "quote", "trade")  # loại tin cần để dựng bảng điện và khớp lệnh
MASTERDATA_FILE = "masterdata.json"
NO_SESSION_FILE = "no_session.json"

SPEEDS = (1, 5, 10, 15, 20)
DEFAULT_SPEED = 15

# Khung giờ của một ngày phát lại (giờ Việt Nam). Ngoài các khung này không có gì để khớp nên
# đồng hồ nhảy qua (một phiên phát lại khoảng 15–30 phút).
DAY_START = time(8, 58)    # trước ATO 09:00 một chút, để thấy cờ phiên và sổ lệnh đầu ngày
DAY_END = time(15, 0)      # hết ngày: lệnh còn lại hết hiệu lực như thật
DEAD_ZONES = (
    (time(11, 31), time(12, 59)),  # nghỉ trưa (giữ 11:30–11:31 để thấy cờ BREAK)
    (time(14, 48), DAY_END),       # HOSE hết khớp lệnh 14:45; giữ tới 14:48 để dọn lệnh đợt ATC (14:47)
)
MIN_SESSION_ROWS = 1000    # phiên có ít hơn từng này tin khớp thì coi như không có phiên


@dataclass(frozen=True)
class Mark:
    """Một mốc nhảy tới / lùi về trong phiên phát lại."""
    key: str
    label: str
    clock: time
    hint: str


MARKS = (
    Mark("dau_phien", "Đầu phiên", DAY_START, "08:58: trước đợt mở cửa, thấy cờ phiên và sổ lệnh đầu ngày"),
    Mark("ato", "ATO", time(9, 0), "09:00–09:15: đợt khớp lệnh định kỳ mở cửa (ATO)"),
    Mark("lien_tuc", "Khớp lệnh liên tục", time(9, 15), "09:15: hết ATO, vào khớp lệnh liên tục buổi sáng"),
    Mark("chieu", "Phiên chiều", time(13, 0), "13:00: hết nghỉ trưa (11:30–13:00), khớp lệnh liên tục buổi chiều"),
    Mark("atc", "ATC", time(14, 30), "14:30–14:45: đợt khớp lệnh định kỳ đóng cửa (ATC)"),
)
LUNCH_TEXT = "Nghỉ trưa 11:30–13:00 (tự bỏ qua)"


def mark_of(key: str) -> Mark | None:
    return next((m for m in MARKS if m.key == key), None)


@dataclass(frozen=True)
class SessionDay:
    """Một phiên đã ghi phát lại được (hoặc không, kèm lý do)."""
    day: date
    folder: Path
    usable: bool
    reason: str = ""          # lý do không dùng được (rỗng nếu dùng được)
    source: str = "data"      # "data" (bộ ghi) hoặc "data_sample" (mẫu nộp kèm)


def _summary(folder: Path) -> dict:
    try:
        data = json.loads((folder / SUMMARY_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _rows_of(summary: dict, kind: str) -> int:
    stats = summary.get(kind)
    return int(stats.get("lines", 0)) if isinstance(stats, dict) else 0


def masterdata_rows(folder: Path) -> list[dict]:
    """Danh mục REST (giá tham chiếu/trần/sàn) đã lưu cùng ngày; không có thì rỗng."""
    try:
        data = json.loads((Path(folder) / MASTERDATA_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("rows") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def check_session(folder: Path, source: str = "data") -> SessionDay:
    """Phiên dùng được khi: tên thư mục là ngày; đã ghi xong và nén xong (không còn .jsonl, phần chờ
    nén, file đang nén); không có dấu "không có phiên"; có tin khớp lệnh; danh mục đúng ngày."""
    folder = Path(folder)
    try:
        day = date.fromisoformat(folder.name)
    except ValueError:
        return SessionDay(date.min, folder, False, "tên thư mục không phải ngày", source)

    def bad(reason: str) -> SessionDay:
        return SessionDay(day, folder, False, reason, source)

    if (folder / NO_SESSION_FILE).exists():
        return bad("sàn không có phiên hôm đó")
    if (any(folder.glob("*.jsonl")) or any(folder.glob(f"*{PART_MARK}*"))
            or any(folder.glob(f"*{JOURNAL_SUFFIX}"))):
        return bad("phiên đang ghi hoặc chưa nén xong")
    summary = _summary(folder)
    if not summary:
        return bad("chưa có summary.json (chưa nén xong)")
    if not (folder / "trade.jsonl.xz").exists() or not (folder / "quote.jsonl.xz").exists():
        return bad("thiếu dữ liệu sổ lệnh hoặc khớp lệnh")
    if _rows_of(summary, "trade") and _rows_of(summary, "trade") < MIN_SESSION_ROWS:
        return bad("quá ít tin khớp lệnh")
    rows = masterdata_rows(folder)
    wanted = day.strftime("%Y/%m/%d")
    if not any(r.get("tradingDate") == wanted for r in rows):
        # Ví dụ 17/11/2026: 08:50 SSI còn trả danh mục ngày 16/11 (lỗi đã sửa từ 19/11). Không tự tính
        # trần/sàn từ giá cũ: thiếu giá tham chiếu đúng ngày thì không đặt lệnh đúng được.
        return bad("thiếu giá tham chiếu/trần/sàn đúng ngày (danh mục lưu là của ngày khác)")
    return SessionDay(day, folder, True, "", source)


def list_sessions(*roots: tuple[Path, str] | Path) -> list[SessionDay]:
    """Mọi thư mục ngày trong các gốc (theo thứ tự ưu tiên), mỗi ngày một dòng, sắp theo ngày.

    roots: (đường dẫn, tên nguồn) hoặc đường dẫn. Cùng một ngày ở nhiều gốc thì lấy gốc đầu tiên mà
    phiên dùng được (ví dụ data/raw đã xóa phiên 18/11 thì dùng data_sample/raw/2026-11-18)."""
    found: dict[date, SessionDay] = {}
    for root in roots:
        path, source = root if isinstance(root, tuple) else (root, "data")
        path = Path(path)
        if not path.is_dir():
            continue
        for folder in sorted(p for p in path.iterdir() if p.is_dir()):
            item = check_session(folder, source)
            if item.day == date.min:
                continue
            old = found.get(item.day)
            if old is None or (not old.usable and item.usable):
                found[item.day] = item
    return [found[d] for d in sorted(found)]


# ----- đọc tin của một ngày theo thứ tự giờ nhận -----

def _recv_key(line: str) -> str:
    """Giờ nhận dạng chuỗi ISO cắt thẳng từ dòng (nhanh hơn json.loads). Cùng múi giờ +07:00 nên so
    chuỗi đúng thứ tự thời gian, kể cả khi isoformat bỏ phần micro giây ("…:01+07:00" < "…:01.5+07:00")."""
    start = line.find('"recv":"')
    if start < 0:
        return ""
    start += 8
    end = line.find('"', start)
    return line[start:end] if end > 0 else ""


def _keyed(folder: Path, kind: str) -> Iterator[tuple[str, str, str]]:
    for line in iter_lines(folder, kind):
        if line:
            yield _recv_key(line), line, kind


def line_symbol(line: str) -> str | None:
    """Mã chứng khoán của một dòng tin, cắt thẳng từ "topic" (không json.loads). Ví dụ
    '..."topic":"quote.HPG"...' → "HPG". Không đọc được thì None."""
    start = line.find('"topic":"')
    if start < 0:
        return None
    start += 9
    end = line.find('"', start)
    if end < 0:
        return None
    _, dot, rest = line[start:end].partition(".")
    return rest.split("@")[0].upper() if dot and rest else None


def merged_frames(folder: Path, kinds: tuple[str, ...] = KINDS, stats: dict | None = None,
                  keep: Callable[[str, str], bool] | None = None) -> Iterator[tuple[datetime, dict]]:
    """(giờ nhận, khung tin gốc) của mọi loại tin trong ngày, theo giờ nhận tăng dần.

    Mỗi file đã theo thứ tự giờ nhận (bộ ghi ghi nối tiếp), heapq.merge trộn mà không phải đọc hết
    vào bộ nhớ. Dòng hỏng (tắt máy lúc đang ghi) bị bỏ và đếm ở stats["dong_hong"].

    keep(loại, dòng): nếu có, dòng nào trả False thì bỏ qua TRƯỚC khi giải mã JSON (đếm ở
    stats["bo_qua_loc"]). Dùng khi chạy nhanh phần còn lại của phiên: chỉ cần sổ lệnh của vài mã."""
    stats = stats if stats is not None else {}
    for key, line, kind in _merged_raw(folder, kinds):
        if keep is not None and not keep(kind, line):
            stats["bo_qua_loc"] = stats.get("bo_qua_loc", 0) + 1
            continue
        parsed = _parse_line(key, line, stats)
        if parsed is not None:
            yield parsed


def _merged_raw(folder: Path, kinds: tuple[str, ...]) -> Iterator[tuple[str, str, str]]:
    """(khóa giờ nhận dạng chuỗi, dòng thô, loại tin) của mọi loại tin trong ngày, theo giờ nhận; chưa giải mã."""
    streams = [_keyed(Path(folder), kind) for kind in kinds]
    return heapq.merge(*streams, key=lambda item: item[0])


def _parse_line(key: str, line: str, stats: dict) -> tuple[datetime, dict] | None:
    try:
        row = json.loads(line)
        recv = datetime.fromisoformat(key or row["recv"])
        frame = row["frame"]
    except (ValueError, KeyError, TypeError):
        stats["dong_hong"] = stats.get("dong_hong", 0) + 1
        return None
    if recv.tzinfo is None:
        recv = recv.replace(tzinfo=VN_TZ)
    return recv.astimezone(VN_TZ), frame


# Giờ sàn (hh:mm:ss) của loạt kết quả đợt định kỳ HOSE: ATO 09:15, ATC 14:45, trong 2 giây đầu
# (src/app/auction_feed.py WINDOW). Tin khớp mang các giờ này luôn được giữ khi lọc theo mã, vì app nhận
# ra kết quả đợt từ việc NHIỀU mã cùng khớp một giờ sàn.
AUCTION_RESULT_CLOCKS = ("09:15:00", "09:15:01", "14:45:00", "14:45:01")


def line_clock(line: str) -> str | None:
    """Giờ sàn "hh:mm:ss" của một dòng tin, cắt từ khóa "t" ("YYYY/MM/DD hh:mm:ss..."). Không có thì None."""
    start = line.find('"t":"')
    if start < 0:
        return None
    value = line[start + 5:start + 5 + 19]
    return value[11:19] if len(value) == 19 and value[10] == " " else None


DEFER_TAPE = 200   # số lần khớp gần nhất giữ lại cho băng khớp lệnh khi hoãn tin (nhảy tới mốc)


def _symbol_keeper(holder: dict) -> Callable[[str, str], bool]:
    def keep(kind: str, line: str) -> bool:
        wanted = holder["symbols"]
        if wanted is None or kind not in ("quote", "trade"):
            return True
        symbol = line_symbol(line)
        if symbol is None or symbol in wanted:
            return True   # không đọc được mã thì giữ (để bộ chuẩn hóa đếm lỗi)
        if holder["auction"] and kind == "trade" and line_clock(line) in AUCTION_RESULT_CLOCKS:
            return True
        deferred = holder["deferred"]
        if deferred is not None:
            # Nhảy tới mốc: chỉ giữ bản MỚI NHẤT của mỗi mã (sổ lệnh; lần khớp mang sẵn giá mở/cao/thấp,
            # KL lũy kế của ngày) và vài trăm lần khớp gần nhất; đưa vào bảng một lần khi tới mốc.
            # (DayReplay chỉ gọi hàm này cho tin đã tới giờ, nên không bao giờ hoãn tin của tương lai.)
            item = (_recv_key(line), line)
            deferred[(kind, symbol)] = item
            if kind == "trade":
                holder["tape"].append(item)
        return False
    return keep


class DayReplay:
    """Phát lại một ngày: due(đồng hồ) trả các tin có giờ nhận ≤ đồng hồ, theo thứ tự.

    Tin chỉ đi một chiều: đã trả thì không trả lại; đồng hồ lùi thì không trả thêm gì.

    `keep_symbols`: nếu đặt (tập mã), tin sổ lệnh và tin khớp của mã ngoài tập bị bỏ qua (trừ tin khớp
    mang giờ kết quả đợt ATO/ATC) cho tới khi đặt lại None. Cờ phiên, chỉ số luôn được giữ. Dùng khi
    chạy nhanh phần còn lại của phiên."""

    def __init__(self, session: SessionDay, kinds: tuple[str, ...] = KINDS) -> None:
        self.session = session
        self.day = session.day
        self.stats: dict = {}
        # Bộ lọc giữ trong một dict riêng. Đọc dòng thô, CHỈ xếp loại (giữ / hoãn / bỏ) và giải mã khi
        # đồng hồ đã tới giờ của dòng: dòng sau đồng hồ nằm nguyên ở đầu hàng, không bị đụng tới.
        self._filter: dict = {"symbols": None, "auction": True, "deferred": None, "tape": None}
        self._keep = _symbol_keeper(self._filter)
        self._raw = _merged_raw(session.folder, kinds)
        self._raw_next: tuple[str, str, str] | None = None
        self._done = False
        self.delivered = 0
        self.last_time: datetime | None = None   # giờ nhận của tin cuối đã trả

    @property
    def keep_symbols(self) -> set[str] | None:
        return self._filter["symbols"]

    @keep_symbols.setter
    def keep_symbols(self, symbols: set[str] | None) -> None:
        self._filter["symbols"] = None if symbols is None else set(symbols)

    def start_defer(self, symbols: set[str], *, auction: bool = True) -> None:
        """Hoãn tin của mã ngoài `symbols` (nhảy tới mốc / nạp lại giữa phiên): thay vì bỏ hẳn, giữ bản
        mới nhất của mỗi mã + DEFER_TAPE lần khớp gần nhất; lấy ra bằng take_deferred() khi tới đích.
        auction=False: không cần giữ riêng tin kết quả đợt (không có tài khoản nghe, ví dụ lúc nạp lại)."""
        from collections import deque  # noqa: PLC0415
        self._filter.update(symbols=set(symbols), auction=auction, deferred={}, tape=deque(maxlen=DEFER_TAPE))

    def take_deferred(self) -> list[tuple[datetime, dict]]:
        """Các tin đã hoãn (bản mới nhất mỗi mã + lần khớp gần nhất), theo giờ nhận, rồi thôi hoãn/lọc."""
        holder = self._filter
        items = dict.fromkeys(sorted({*holder["deferred"].values(), *holder["tape"]} if holder["deferred"]
                                     is not None else ()))
        holder.update(symbols=None, auction=True, deferred=None, tape=None)
        out = []
        for key, line in items:
            try:
                row = json.loads(line)
                recv = datetime.fromisoformat(key or row["recv"])
                frame = row["frame"]
            except (ValueError, KeyError, TypeError):
                self.stats["dong_hong"] = self.stats.get("dong_hong", 0) + 1
                continue
            out.append(((recv if recv.tzinfo else recv.replace(tzinfo=VN_TZ)).astimezone(VN_TZ), frame))
        self.stats["hoan_dua_vao"] = self.stats.get("hoan_dua_vao", 0) + len(out)
        return out

    def _peek(self) -> tuple[datetime | None, str, str] | None:
        """Dòng thô kế tiếp (giờ nhận, dòng, loại), chưa xếp loại, chưa giải mã."""
        while self._raw_next is None and not self._done:
            item = next(self._raw, None)
            if item is None:
                self._done = True
                break
            key, line, kind = item
            try:
                recv = datetime.fromisoformat(key) if key else None
            except ValueError:
                recv = None
            if recv is None:
                self.stats["dong_hong"] = self.stats.get("dong_hong", 0) + 1   # dòng thiếu giờ nhận: bỏ
                continue
            if recv.tzinfo is None:
                recv = recv.replace(tzinfo=VN_TZ)
            self._raw_next = (recv, line, kind)
        return self._raw_next

    @property
    def next_time(self) -> datetime | None:
        """Giờ nhận của tin kế tiếp (None nếu đã hết). Chỉ để đồng hồ biết khi nào hết dữ liệu; không
        đưa nội dung tin ra ngoài."""
        item = self._peek()
        return item[0] if item else None

    @property
    def finished(self) -> bool:
        return self._peek() is None

    def due(self, until: datetime, limit: int | None = None) -> list[tuple[datetime, dict]]:
        """Các tin có giờ nhận ≤ until (tối đa limit tin). Không bao giờ trả tin sau until.

        Bộ lọc (khi bật) chỉ xếp loại tin đã tới giờ (≤ until): tin sau đó nằm nguyên ở đầu hàng."""
        out: list[tuple[datetime, dict]] = []
        while limit is None or len(out) < limit:
            item = self._peek()
            if item is None or item[0] > until:
                break
            self._raw_next = None
            recv, line, kind = item
            if not self._keep(kind, line):
                self.stats["bo_qua_loc"] = self.stats.get("bo_qua_loc", 0) + 1
                continue
            try:
                frame = json.loads(line)["frame"]
            except (ValueError, KeyError, TypeError):
                self.stats["dong_hong"] = self.stats.get("dong_hong", 0) + 1
                continue
            out.append((recv.astimezone(VN_TZ), frame))
        if out:
            self.delivered += len(out)
            self.last_time = out[-1][0]
        return out


# ----- đồng hồ ảo -----

class ReplayClock:
    """Đồng hồ của phòng phát lại: giờ ảo = mốc ảo + (đồng hồ thật − mốc thật) × tốc độ.

    Chỉ đi tới (không tua lại). Tạm dừng thì giờ ảo đứng yên. `real` là hàm đồng hồ thật (giây),
    thay được trong kiểm thử."""

    def __init__(self, start: datetime, speed: int = DEFAULT_SPEED, *, paused: bool = False,
                 real: Callable[[], float] = _time.monotonic) -> None:
        if start.tzinfo is None:
            raise ValueError("Giờ bắt đầu phải có múi giờ")
        self._real = real
        self._anchor_virtual = start.astimezone(VN_TZ)
        self._anchor_real = real()
        self.speed = self._check_speed(speed)
        self.paused = paused

    @staticmethod
    def _check_speed(speed: int) -> int:
        speed = int(speed)
        if speed not in SPEEDS:
            raise ValueError(f"Tốc độ phải là một trong {SPEEDS}")
        return speed

    def now(self) -> datetime:
        if self.paused:
            return self._anchor_virtual
        elapsed = (self._real() - self._anchor_real) * self.speed
        return self._anchor_virtual + timedelta(seconds=max(0.0, elapsed))

    def _rebase(self) -> None:
        self._anchor_virtual = self.now()
        self._anchor_real = self._real()

    def set_speed(self, speed: int) -> None:
        speed = self._check_speed(speed)
        self._rebase()
        self.speed = speed

    def pause(self) -> None:
        if not self.paused:
            self._rebase()
            self.paused = True

    def resume(self) -> None:
        if self.paused:
            self._anchor_real = self._real()
            self.paused = False

    def hold_at(self, delivered: datetime) -> None:
        """Đặt đồng hồ về đúng chỗ dữ liệu đã đưa ra (dùng khi Tạm dừng/Phát lúc máy đang chậm hơn đồng
        hồ). Được lùi đồng hồ vì phần sau `delivered` chưa ai thấy; không bao giờ lùi quá dữ liệu đã đưa."""
        self._anchor_virtual = delivered.astimezone(VN_TZ)
        self._anchor_real = self._real()

    def jump(self, to: datetime) -> datetime:
        """Nhảy tới `to` nếu `to` ở sau giờ hiện tại (không lùi). Trả giờ sau khi nhảy."""
        current = self.now()
        target = to.astimezone(VN_TZ)
        self._anchor_virtual = max(current, target)
        self._anchor_real = self._real()
        return self._anchor_virtual


def at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, tzinfo=VN_TZ)


class AccountCheckpoints:
    """Mốc đầu phiên của tài khoản phát lại: cho người dùng QUAY VỀ một
    phiên đã phát (ví dụ lỡ bấm "Sang phiên sau" quá nhanh).

    - Lúc phòng mở một phiên (08:58), chép mọi file trong thư mục tài khoản phát lại (tài khoản, danh
      sách tài khoản, thông báo margin, bằng chứng khớp) vào `moc_phien/<ngày>/`.
    - Quay về phiên X = trả thư mục tài khoản về đúng mốc đầu phiên X. Mọi thứ xảy ra từ đó về sau coi
      như chưa có: lệnh đang chờ bị hủy, lệnh đã khớp được hoàn tác (trả lại tiền/cổ phiếu, phí, thuế,
      lãi vay), nạp thêm vốn hay tạo tài khoản sau mốc cũng mất. Lý do: tài khoản không được giữ kết
      quả của những gì đã "nhìn thấy trước" ở phần sau của dữ liệu (không nhìn trước tương lai).
    - Mốc của các phiên sau X bị xóa (tương lai đó không còn). File hiện tại trước khi trả về được
      chuyển sang `moc_phien/da_hoan_tac/<giờ>/` (giữ 10 lần gần nhất) để còn truy vết.
    - Chỉ giữ mốc của phiên còn dữ liệu (quy tắc giữ 5 phiên thô): phiên đã bị xóa thì mốc cũng xóa,
      không quay về được.

    Lớp data: chỉ chép file, không đọc nội dung tài khoản.
    """

    DIR = "moc_phien"
    UNDO_DIR = "da_hoan_tac"
    UNDO_KEEP = 10
    MARKER = "_moc.json"          # có file này = mốc đã chép xong (tắt máy giữa chừng thì không dùng)
    SKIP_SUFFIXES = (".lock", ".tmp")

    def __init__(self, folder: Path, keep_names: tuple[str, ...] = ("phong.json",)) -> None:
        self.folder = Path(folder)
        self.root = self.folder / self.DIR
        self.keep_names = set(keep_names)   # file của phòng (vị trí, tốc độ), không thuộc tài khoản

    def _account_files(self, folder: Path) -> list[Path]:
        if not folder.exists():
            return []
        return sorted(p for p in folder.iterdir()
                      if p.is_file() and p.name not in self.keep_names and p.name != self.MARKER
                      and not p.name.endswith(self.SKIP_SUFFIXES))

    # Ngoài mốc đầu phiên (thư mục <ngày>, 08:58) còn mốc giữa phiên khi phòng đi qua các
    # mốc ATO 09:00, khớp liên tục 09:15, phiên chiều 13:00, ATC 14:30: thư mục <ngày>_<hhmm>.
    @staticmethod
    def _name(day: date, at_time: time | None = None) -> str:
        if at_time is None or at_time == DAY_START:
            return day.isoformat()
        return f"{day.isoformat()}_{at_time:%H%M}"

    @staticmethod
    def _parse(name: str) -> tuple[date, time] | None:
        head, _, tail = name.partition("_")
        try:
            day = date.fromisoformat(head)
            clock = time(int(tail[:2]), int(tail[2:])) if tail else DAY_START
        except ValueError:
            return None
        if tail and len(tail) != 4:
            return None
        return day, clock

    def points(self) -> list[tuple[date, time]]:
        """Mọi mốc đã chụp xong (ngày, giờ), theo thời gian."""
        found = []
        for path in self.root.iterdir() if self.root.exists() else ():
            point = self._parse(path.name)
            if point is not None and (path / self.MARKER).exists():
                found.append(point)
        return sorted(found)

    def has(self, day: date, at_time: time | None = None) -> bool:
        return (self.root / self._name(day, at_time) / self.MARKER).exists()

    def days(self) -> list[date]:
        """Các ngày có mốc ĐẦU PHIÊN."""
        return [day for day, clock in self.points() if clock == DAY_START]

    def save(self, day: date, moment: datetime | None = None, at_time: time | None = None) -> Path:
        name = self._name(day, at_time)
        target = self.root / name
        temp = self.root / f"{name}.dang_chep"
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(parents=True)
        for path in self._account_files(self.folder):
            shutil.copy2(path, temp / path.name)
        (temp / self.MARKER).write_text(json.dumps(
            {"day": day.isoformat(), "moment": moment.isoformat() if moment else None},
            ensure_ascii=False), encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        temp.rename(target)
        return target

    def restore(self, day: date, stamp: str, at_time: time | None = None) -> Path:
        """Trả thư mục tài khoản về mốc (`day`, `at_time`; mặc định đầu phiên). Mốc sau đó bị xóa (tương
        lai đó không còn). Trả thư mục giữ bản trước khi hoàn tác."""
        source = self.root / self._name(day, at_time)
        if not (source / self.MARKER).exists():
            raise FileNotFoundError(f"Không có mốc {self._name(day, at_time)}")
        undo = self.root / self.UNDO_DIR / stamp
        n = 1
        while undo.exists():
            n += 1
            undo = self.root / self.UNDO_DIR / f"{stamp}_{n}"
        undo.mkdir(parents=True)
        for path in self._account_files(self.folder):
            shutil.move(str(path), str(undo / path.name))
        for path in self._account_files(source):
            shutil.copy2(path, self.folder / path.name)
        here = (day, at_time or DAY_START)
        for point in self.points():
            if point > here:
                shutil.rmtree(self.root / self._name(*point))
        undos = sorted((p for p in (self.root / self.UNDO_DIR).iterdir() if p.is_dir()),
                       key=lambda p: p.stat().st_mtime)
        for old in undos[:-self.UNDO_KEEP]:
            shutil.rmtree(old, ignore_errors=True)
        return undo

    REGISTRY = "danh_sach_tai_khoan.json"   # cùng tên file danh sách tài khoản của lớp giao diện (accounts.py)

    def account_names(self, day: date | None = None, at_time: time | None = None) -> dict[str, str]:
        """{mã tài khoản: tên} hiện có (day=None) hoặc có trong mốc (day, at_time). Dùng để báo trước khi quay
        về: tài khoản nào tạo sau mốc sẽ mất. Chưa có file danh sách thì lấy theo tên file tài khoản."""
        folder = self.folder if day is None else self.root / self._name(day, at_time)
        try:
            data = json.loads((folder / self.REGISTRY).read_text(encoding="utf-8"))
            return {str(a["id"]): str(a.get("name") or a["id"]) for a in data.get("accounts", [])}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return {p.stem: p.stem for p in self._account_files(folder)
                if p.suffix == ".json" and not p.stem.endswith("_thong_bao") and p.name != self.REGISTRY}

    def prune(self, keep_days: set[date]) -> None:
        """Xóa mốc của các phiên không còn dữ liệu (quy tắc giữ 5 phiên)."""
        for point in self.points():
            if point[0] not in keep_days:
                shutil.rmtree(self.root / self._name(*point), ignore_errors=True)


def skip_dead_time(moment: datetime) -> datetime | None:
    """Nếu giờ đang nằm trong quãng không giao dịch của ngày (nghỉ trưa, sau 14:48) thì trả mốc cuối
    quãng để đồng hồ nhảy tới; không thì None."""
    moment = moment.astimezone(VN_TZ)
    clock = moment.time()
    for start, end in DEAD_ZONES:
        if start <= clock < end:
            return at(moment.date(), end)
    return None
