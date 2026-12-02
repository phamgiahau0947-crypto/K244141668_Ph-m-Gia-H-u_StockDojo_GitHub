"""Dịch vụ PHÒNG PHÁT LẠI: phát lại các phiên HOSE đã ghi lên bảng điện, cho đặt lệnh
giả lập như trực tiếp.

Cách phát lại:
- Một phòng chạy LẦN LƯỢT các phiên đã thu theo thứ tự thời gian (Cách B). Từ 19/11/2026 được
  QUAY VỀ đầu một phiên đã phát: tài khoản phát lại trở về đúng mốc lúc mở phiên đó (AccountCheckpoints
  trong src/data/replay.py), những gì đặt/khớp sau mốc bị hoàn tác.
- Đồng hồ theo giờ của phiên, tốc độ 1x/5x/10x/15x/20x (mặc định 15x ≈ 17 phút một phiên), tự bỏ qua
  nghỉ trưa và ngoài giờ, có Tạm dừng để đặt lệnh, có nút sang phiên kế tiếp.
- Không nhìn trước tương lai: bảng điện và bộ khớp chỉ thấy tin có giờ nhận ≤ đồng hồ (src/data/replay.py).
- Ngày không có dữ liệu (dữ liệu thô đã bị xóa, ngày nghỉ, phiên lỗi) thì lịch vẫn trôi:
  T+2 vẫn về, lãi vay vẫn cộng, lệnh hết hiệu lực cuối ngày như thật; chỉ là không giao dịch được.
- Hết phiên mới nhất thì phòng dừng chờ phiên mới (bộ ghi thu thêm thì tự chạy tiếp).
- "Sang phiên sau" khi còn lệnh chờ: giao diện hỏi lại (liệt kê lệnh), đồng ý
  thì phòng CHẠY NHANH phần còn lại của phiên: vẫn đưa tin theo đúng thứ tự giờ nhận, vẫn "tick" bàn giao
  dịch như khi phát, nhưng không theo đồng hồ thật và bỏ qua sổ lệnh, tin khớp của các mã không có lệnh
  chờ/không đang giữ (không ảnh hưởng tới lệnh nào). Riêng tin khớp mang giờ kết quả đợt ATO/ATC (09:15,
  14:45) của MỌI mã vẫn giữ, vì kết quả đợt được nhận ra từ việc nhiều mã cùng khớp một giờ sàn.
  Kết quả lệnh vì vậy giống như xem hết phiên. Không còn lệnh chờ thì nhảy thẳng tới hết phiên như cũ.

Cấu trúc: dùng lại nguyên `LiveHub` (bộ chuẩn hóa + bảng điện) và các bàn giao dịch giả lập; chỉ thay
nguồn tin: thay vì WebSocket SSI, `ReplayRoom` lấy tin từ file theo đồng hồ ảo rồi gọi `hub.feed` như
lúc trực tiếp. Bàn giao dịch, khớp lệnh, T+2, margin là cùng một mã với trực tiếp; tài khoản phát lại
lưu riêng ở data/accounts/replay/.

Giờ dùng cho mọi tính toán = `ReplayRoom.now()` = giờ nhận của tin cuối cùng đã đưa vào bảng (hoặc
đồng hồ, khi đã đưa hết tin tới đồng hồ). Nhờ vậy máy chậm không làm lệnh thấy sổ lệnh "cũ" với giờ
"mới": bảng, bộ khớp và tài khoản luôn ở cùng một thời điểm.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time as _time
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from src.data.raw_store import VN_TZ, now_vn
from src.data.replay import (DAY_END, DAY_START, DEFAULT_SPEED, LUNCH_TEXT, MARKS, SPEEDS, AccountCheckpoints,
                             DayReplay, Mark, ReplayClock, SessionDay, at, mark_of, masterdata_rows,
                             skip_dead_time)
from src.ssi_api.live_hub import IDLE_SECONDS, LiveHub, _Server

logger = logging.getLogger("replay_hub")

REPLAY_PORT = 8766
STEP_SECONDS = 0.1          # mỗi 0,1 giây đưa các tin tới hạn vào bảng
STEP_BUDGET = 0.08          # giây máy tối đa cho một bước (để dịch vụ vẫn trả lời giao diện)
BATCH = 400
LOAD_BUDGET = 0.25          # lúc nạp lại giữa phiên: mỗi bước làm lâu hơn
NEW_SESSION_CHECK = 60.0    # hết phiên: mỗi 60 giây xem bộ ghi có phiên mới chưa
DAY_GAP_SECONDS = 1.0       # hết ngày: dừng ở 15:00 một giây cho bàn giao dịch chốt cuối ngày
SAVE_SECONDS = 5.0
AUTO_PAUSE_SECONDS = 60     # không ai mở bảng điện phát lại 60 giây thì tự tạm dừng
REPLAY_CONFIG = {"exchanges": ["HOSE"], "kinds": ["co_phieu", "etf", "khac"], "foreign": False}
# Chạy nhanh phần còn lại của phiên. Mỗi bước giờ ảo tiến tối đa FAST_TICK rồi "tick" bàn giao dịch
# (kiểm định 19/11: nhịp 1 giây và 20 giây cho cùng kết quả từng lệnh, nên 2 giây không làm đổi kết quả).
FAST_TICK = timedelta(seconds=2)
FAST_BUDGET = 0.25          # giây máy tối đa cho một bước chạy nhanh (dịch vụ vẫn trả lời giao diện)
# Ước tính thời gian chạy nhanh: giây máy cho mỗi phút giao dịch còn lại ≈ FAST_COST_BASE + FAST_COST_PER_SYMBOL
# × số mã có lệnh chờ. Đo 20/11/2026 trên phiên thật 19/11 (HPG, SSI, VCB là các mã giao dịch nhiều; máy lúc
# nhanh lúc hạ xung, chênh 3–4 lần): Sang phiên sau 1 mã từ 09:20 ~52 giây, từ 13:30 ~19 giây, 3 mã từ 09:20
# ~93 giây; nhảy mốc 09:00→13:00 không lệnh ~5 giây, 09:00→14:30 có 1 mã ~44 giây. Báo một khoảng.
FAST_COST_BASE = 0.05
FAST_COST_PER_SYMBOL = 0.15
# Nhảy tới mốc: mã không có lệnh chỉ cần bản mới nhất (hoãn, DayReplay.start_defer) nên tốn như chạy nhanh.
JUMP_COST_BASE = FAST_COST_BASE
FAST_BUSY = ("Đang chạy nhanh để khớp các lệnh đang chờ (tới mốc đã chọn hoặc hết phiên). "
             "Chờ chạy xong (đồng hồ trên thanh phát lại cho biết đang tới đâu) rồi thao tác tiếp.")

STATE_VI = {"khoi_dong": "Đang chuẩn bị", "dang_nap": "Đang nạp lại phiên", "dang_phat": "Đang phát",
            "tam_dung": "Tạm dừng", "giua_phien": "Chuyển sang phiên kế tiếp",
            "chay_nhanh": "Đang chạy nhanh",
            "het_du_lieu": "Đã phát hết phiên mới nhất, chờ phiên mới",
            "khong_co_phien": "Chưa có phiên nào phát lại được"}


def _parse(text: Any) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=VN_TZ)


class ReplayRoom:
    """Điều khiển một phòng phát lại: chọn phiên, đưa tin theo đồng hồ, nhận lệnh điều khiển."""

    requests = {"replay_state", "replay_play", "replay_pause", "replay_speed", "replay_next_day",
                "replay_back", "replay_jump"}

    def __init__(self, hub: LiveHub, sessions_fn: Callable[[], list[SessionDay]],
                 state_path: Path | None = None, *, real: Callable[[], float] = _time.monotonic,
                 real_now: Callable[[], datetime] = now_vn,
                 checkpoints: AccountCheckpoints | None = None) -> None:
        self.hub = hub
        self.sessions_fn = sessions_fn
        self.state_path = Path(state_path) if state_path else None
        # "Về phiên trước": mốc đầu phiên của tài khoản phát lại. Hai hàm dưới do nơi gắn tài khoản
        # cấp (scripts/phat_lai.py): lưu hết tài khoản xuống file / mở lại tài khoản từ file.
        self.checkpoints = checkpoints
        self.flush_accounts: Callable[[], None] | None = None
        self.reload_accounts: Callable[[], None] | None = None
        self.real = real
        self.real_now = real_now
        saved = self._load_state()
        speed = saved.get("speed") if saved.get("speed") in SPEEDS else DEFAULT_SPEED
        sessions = self._sessions()
        first = next((s for s in sessions if s.usable), None)
        start = _parse(saved.get("position"))
        if start is None:
            start = at(first.day, DAY_START) if first else real_now()
        self.position = start
        # Mở dịch vụ lúc nào cũng ở trạng thái tạm dừng: người dùng bấm Phát khi sẵn sàng.
        self.clock = ReplayClock(start, speed, paused=True, real=real)
        self.day: DayReplay | None = None
        self.state = "khoi_dong"
        self._loading_to: datetime | None = None
        self._detached: Any = None
        self._next_open_at = 0.0
        self._last_check = -1e9
        self._last_save = real()
        self._skipped: list[dict] = []       # phiên bị bỏ qua (không dùng được) trên đường đi
        self._target_day: date | None = None  # "Tới phiên": hết phiên này thì mở thẳng phiên đã chọn
        self.message = ""
        self._fast: dict | None = None       # Đang chạy nhanh phần còn lại của phiên
        self._carry_message = ""             # thông báo giữ qua lúc mở phiên kế tiếp
        self.fast_report: dict | None = None  # kết quả lần chạy nhanh gần nhất (giao diện hiện hộp báo)
        self._report_seq = 0
        self.hub.config = dict(REPLAY_CONFIG)
        self.hub.now_fn = self.now

    # ----- giờ của phòng -----
    def now(self) -> datetime:
        return self.position

    def ensure_after(self, moment: datetime | None) -> None:
        """Tài khoản đã đi tới `moment` (đồng hồ tài khoản không lùi) thì phòng không bắt đầu sớm hơn."""
        if moment is not None and moment > self.position:
            self.position = moment
            self.clock.jump(moment)

    def replay_info(self) -> dict:
        """Ghi kèm mỗi dòng bằng chứng khớp: giờ thật lúc khớp và giờ của phiên đang phát lại."""
        return {"gio_that": self.real_now().isoformat(), "gio_phat_lai": self.position.isoformat(),
                "phien": self.day.day.isoformat() if self.day else self.position.date().isoformat()}

    # ----- lưu vị trí phòng (tài khoản do bàn giao dịch tự lưu) -----
    def _load_state(self) -> dict:
        if self.state_path is None:
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self) -> None:
        self._last_save = self.real()
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.state_path.with_suffix(".tmp")
            temp.write_text(json.dumps({"position": self.position.isoformat(), "speed": self.clock.speed,
                                        "saved_at": self.real_now().isoformat()},
                                       ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, self.state_path)
        except OSError as exc:
            logger.warning("Không lưu được vị trí phòng phát lại: %s", exc)

    # ----- chọn phiên -----
    def _sessions(self) -> list[SessionDay]:
        try:
            return list(self.sessions_fn())
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Không đọc được danh sách phiên đã ghi")
            return []

    def _open_next(self) -> bool:
        if self.real() < self._next_open_at:
            return False
        sessions = self._sessions()
        day, clock = self.position.date(), self.position.timetz().replace(tzinfo=None)
        ahead = [s for s in sessions if s.day > day or (s.day == day and clock < DAY_END)]
        self._skipped = [{"day": s.day.isoformat(), "reason": s.reason} for s in ahead if not s.usable]
        target = next((s for s in ahead if s.usable), None)
        passed: list[date] = []   # phiên dùng được bị "Tới phiên" bỏ qua: vẫn có mốc đầu phiên để quay về
        if self._target_day is not None:
            # "Tới phiên": bỏ qua các phiên dùng được nằm giữa (không phát) nhưng lịch vẫn trôi như phiên đã xóa
            # dữ liệu: T+2 vẫn về, lãi vay vẫn tính theo ngày. Mỗi phiên bị bỏ qua vẫn được chụp mốc đầu phiên
            # để sau này "Về đầu phiên" như phiên đã phát.
            chosen = next((s for s in ahead if s.usable and s.day >= self._target_day), None)
            if chosen is not None:
                target = chosen
                passed = [s.day for s in ahead if s.usable and s.day < chosen.day]
                self._skipped += [{"day": s.day.isoformat(), "reason": "bỏ qua theo lựa chọn Tới phiên"}
                                  for s in ahead if s.usable and s.day < chosen.day]
                self._skipped = sorted((x for x in self._skipped if x["day"] < chosen.day.isoformat()),
                                       key=lambda x: x["day"])
            self._target_day = None
        if target is None:
            self.state = "het_du_lieu" if any(s.usable for s in sessions) else "khong_co_phien"
            self._next_open_at = self.real() + NEW_SESSION_CHECK
            self.hub.status["state"] = "replay_idle"
            return False
        start = at(target.day, DAY_START)
        self.hub.reset_day(target.day)
        self.hub.load_masterdata(masterdata_rows(target.folder))
        self.day = DayReplay(target)
        self.message, self._carry_message = self._carry_message, ""
        if self.position > start:
            # Mở lại dịch vụ giữa phiên: dựng lại sổ lệnh tới vị trí đã lưu mà KHÔNG đưa cho bàn giao
            # dịch (các lệnh trước vị trí này đã được xử lý và lưu ở lần chạy trước).
            self._loading_to = self.position
            self._detached, self.hub.plugin = self.hub.plugin, None
            # Không có tài khoản nghe trong lúc nạp: chỉ cần trạng thái cuối của mỗi mã (cho nhanh).
            self.day.start_defer(set(), auction=False)
            self.state = "dang_nap"
            logger.info("Nạp lại phiên %s tới %s", target.day, self.position.time())
        else:
            self.position = start
            self.clock.jump(start)
            self.state = "tam_dung" if self.clock.paused else "dang_phat"
            self._checkpoint(target.day, sessions, passed)
            logger.info("Bắt đầu phát lại phiên %s", target.day)
        self.hub.status["state"] = "connected"
        self.hub.status["replay_day"] = target.day.isoformat()
        return True

    # ----- mốc đầu phiên, về phiên trước -----
    def _checkpoint(self, day: date, sessions: list[SessionDay], passed: list[date] | None = None) -> None:
        """Chụp tài khoản lúc mở phiên (trước khi đưa tin nào của phiên vào bàn giao dịch).

        `passed`: các phiên "Tới phiên" vừa bỏ qua. Mốc đầu phiên của chúng là cùng bộ file tài khoản này
        (từ lúc rời phiên cũ tới giờ không có giao dịch nào). Tài khoản tự tính lịch theo giờ (T+2, lãi vay,
        hủy lệnh hết ngày) mỗi khi đồng hồ đi tới, nên quay về mốc đó rồi phát tiếp ra đúng trạng thái đầu
        phiên ấy như khi đã phát qua thật."""
        if self.checkpoints is None:
            return
        try:
            if self.flush_accounts is not None:
                self.flush_accounts()
            for skipped in passed or ():
                self.checkpoints.save(skipped, at(skipped, DAY_START))
            self.checkpoints.save(day, self.position)
            self.checkpoints.prune({s.day for s in sessions if s.usable})
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Không chụp được mốc đầu phiên %s", day)

    def back_days(self) -> list[date]:
        """Các phiên quay về được: có mốc đầu phiên, còn dữ liệu, không sau phiên đang phát."""
        if self.checkpoints is None or self.reload_accounts is None:
            return []
        current = self.day.day if self.day else self.position.date()
        usable = {s.day for s in self._sessions() if s.usable}
        try:
            return [d for d in self.checkpoints.days() if d in usable and d <= current]
        except OSError:
            return []

    def forward_days(self) -> list[date]:
        """Các phiên dùng được nằm sau phiên đang phát: chọn "Tới phiên" để nhảy thẳng tới."""
        current = self.day.day if self.day else self.position.date()
        return [s.day for s in self._sessions() if s.usable and s.day > current]

    def _go_back(self, request: dict) -> dict:
        try:
            day = date.fromisoformat(str(request.get("day")))
        except ValueError:
            return {"ok": False, "message": "Chưa chọn phiên để quay về.", "replay": self.info()}
        if day not in self.back_days():
            return {"ok": False, "replay": self.info(),
                    "message": f"Không quay về phiên {day:%d/%m} được: phiên chưa phát tới, chưa có mốc đầu phiên "
                               "hoặc dữ liệu thô của phiên đã bị xóa."}
        if not request.get("confirm"):
            return {"ok": True, "need_confirm_back": True, "day": day.isoformat(),
                    "lost": self._lost_accounts(day, None), "replay": self.info()}
        return self._restore_to(day, None)

    def _lost_accounts(self, day: date, clock: time | None) -> list[str]:
        """Tên các tài khoản phát lại đang có nhưng chưa có ở mốc (tạo sau mốc): quay về thì mất. Quay về trả
        CẢ thư mục tài khoản về mốc (mọi tài khoản dùng chung đồng hồ phòng), nên báo trước cho người dùng."""
        try:
            now, then = self.checkpoints.account_names(), self.checkpoints.account_names(day, clock)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Không đọc được danh sách tài khoản ở mốc %s %s", day, clock)
            return []
        return [name for key, name in now.items() if key not in then]

    def _restore_to(self, day: date, clock: time | None) -> dict:
        """Trả tài khoản phát lại về mốc (ngày, giờ; None = đầu phiên) rồi phát lại từ mốc đó. Mốc giữa
        phiên thì bảng điện được dựng lại tới mốc (chế độ nạp lại, không đưa tin cho tài khoản)."""
        self.clock.pause()
        try:
            undo = self.checkpoints.restore(day, self.real_now().strftime("%Y%m%d-%H%M%S"), at_time=clock)
        except OSError as exc:
            logger.exception("Không trả được tài khoản về mốc %s %s", day, clock)
            return {"ok": False, "message": f"Không quay về được: {exc}", "replay": self.info()}
        moment = at(day, clock or DAY_START)
        logger.info("Quay về mốc %s; tài khoản trước khi hoàn tác giữ ở %s", moment, undo)
        self.position = moment
        self.clock.hold_at(moment)   # đồng hồ chỉ đi tới; hold_at là chỗ duy nhất được đặt lùi
        self.day = None
        self._skipped = []
        self._target_day = None
        self.reload_accounts()
        self.hub.refresh_watched()
        self.state = "giua_phien"
        self._next_open_at = 0.0
        where = f"đầu phiên {day:%d/%m} (08:58)" if clock in (None, DAY_START) else \
            f"mốc {clock:%H:%M} phiên {day:%d/%m}"
        rebuild = "" if clock in (None, DAY_START) else " Bảng điện đang được dựng lại tới mốc, chờ vài chục giây."
        return {"ok": True, "message": (
            f"Đã quay về {where}. Tài khoản phát lại trở về đúng như lúc đó: lệnh đặt từ đó về sau coi như "
            "chưa có (lệnh chờ đã hủy, lệnh đã khớp được hoàn tác, tiền và cổ phiếu trả lại)." + rebuild
            + " Bấm Phát để chạy lại.")}

    # ----- Mốc trong phiên (nhảy tới / lùi về) -----
    def _next_mark(self, target: datetime) -> datetime | None:
        """Mốc giữa phiên đầu tiên nằm trong (vị trí, target]: phòng phải dừng đúng mốc để chụp tài khoản."""
        if self.checkpoints is None or self.day is None:
            return None
        for mark in MARKS:
            moment = at(self.day.day, mark.clock)
            if mark.clock != DAY_START and self.position < moment <= target:
                return moment
        return None

    def _checkpoint_mark(self, moment: datetime) -> None:
        """Chụp tài khoản khi phòng đi qua một mốc giữa phiên (để sau này lùi về được)."""
        try:
            if self.flush_accounts is not None:
                self.flush_accounts()
            self.checkpoints.save(moment.date(), moment, at_time=moment.timetz().replace(tzinfo=None))
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Không chụp được mốc %s", moment)

    def _can_back(self, day: date, mark: Mark) -> bool:
        if self.checkpoints is None or self.reload_accounts is None:
            return False
        try:
            return self.checkpoints.has(day, mark.clock)
        except OSError:
            return False

    def marks_info(self) -> list[dict]:
        if self.day is None:
            return []
        day = self.day.day
        out = []
        for mark in MARKS:
            moment = at(day, mark.clock)
            gap = (self.position - moment).total_seconds()
            where = "tai" if abs(gap) < 1 else ("qua" if gap > 0 else "toi")
            out.append({"key": mark.key, "label": mark.label, "time": f"{mark.clock:%H:%M}", "hint": mark.hint,
                        "where": where, "can_back": where != "toi" and self._can_back(day, mark)})
        return out

    def _jump(self, request: dict) -> dict:
        mark = mark_of(str(request.get("mark")))
        if mark is None:
            return {"ok": False, "message": "Mốc không hợp lệ.", "replay": self.info()}
        day = self.day.day
        moment = at(day, mark.clock)
        name = f"{mark.label} {mark.clock:%H:%M}"
        if abs((self.position - moment).total_seconds()) < 1:
            return {"ok": True, "message": f"Đang ở mốc {name}.", "replay": self.info()}
        if moment > self.position:
            pending = self._pending_orders()
            estimate = self.fast_estimate(pending, until=moment, filtered=False)
            if pending and not request.get("confirm"):
                return {"ok": True, "need_confirm": True, "day": day.isoformat(), "orders": pending,
                        "from": self.position.isoformat(), "to": moment.isoformat(), "to_label": name,
                        "next_day": False, "estimate": estimate, "replay": self.info()}
            self._start_fast(pending, until=moment, next_day=False, filtered=False)
            return {"ok": True, "message": (
                f"Đang chạy nhanh tới {name} ({estimate}). Đồng hồ trên thanh phát lại cho biết đang tới đâu; "
                "tới mốc thì dừng ở trạng thái tạm dừng.")}
        if not self._can_back(day, mark):
            return {"ok": False, "replay": self.info(), "message": (
                f"Không lùi về {name} được: chưa có ảnh chụp tài khoản ở mốc này. App chỉ chụp khi phòng phát đi qua "
                "mốc (phiên đã phát qua mốc trước khi có tính năng này, hoặc phòng được mở lại giữa phiên sau mốc, "
                "thì không có).")}
        if not request.get("confirm"):
            return {"ok": True, "need_confirm_back": True, "mark": mark.key, "label": name, "day": day.isoformat(),
                    "lost": self._lost_accounts(day, mark.clock), "replay": self.info()}
        return self._restore_to(day, mark.clock)

    def _close_day(self) -> None:
        if self.day is not None:
            logger.info("Hết phiên %s", self.day.day)
        self.day = None
        self.state = "giua_phien"
        self._next_open_at = self.real() + DAY_GAP_SECONDS

    # ----- Chạy nhanh phần còn lại của phiên -----
    @property
    def busy_message(self) -> str | None:
        """Khác None khi phòng không nhận thao tác (đặt/hủy lệnh, điều khiển)."""
        return FAST_BUSY if self._fast is not None else None

    def _pending_orders(self) -> list[dict]:
        plugin = self.hub.plugin
        if plugin is None or not hasattr(plugin, "pending_orders"):
            return []
        return self.hub._plugin_call("pending_orders") or []  # pylint: disable=protected-access

    def _held_symbols(self) -> set[str]:
        plugin = self.hub.plugin
        if plugin is None or not hasattr(plugin, "held_symbols"):
            return set()
        return set(self.hub._plugin_call("held_symbols") or ())  # pylint: disable=protected-access

    def fast_estimate(self, pending: list[dict], until: datetime | None = None, filtered: bool = True) -> str:
        """Khoảng thời gian chờ ước tính (chữ) cho lần chạy nhanh từ giờ đang phát tới `until` (mặc định hết
        phiên). filtered=False (nhảy tới mốc): đọc mọi tin nên tốn hơn."""
        day = self.position.date()
        until = until or at(day, DAY_END)
        minutes = 0.0
        for start, end in ((time(9, 0), time(11, 31)), (time(12, 59), time(14, 48))):
            lo = max(self.position, at(day, start))
            hi = min(until, at(day, end))
            if hi > lo:
                minutes += (hi - lo).total_seconds() / 60
        base = FAST_COST_BASE if filtered else JUMP_COST_BASE
        cost = minutes * (base + FAST_COST_PER_SYMBOL * len({o["symbol"] for o in pending}))

        def text(seconds: float) -> str:
            return f"{max(5, round(seconds / 5) * 5)} giây" if seconds < 90 else f"{max(2, round(seconds / 60))} phút"
        low, high = text(cost * 0.7), text(cost * 2)
        span = low if low == high else f"{low} – {high}"
        return f"khoảng {span} (tùy máy, số mã có lệnh chờ và thời gian còn lại của phiên)"

    def _start_fast(self, pending: list[dict], *, until: datetime | None = None, next_day: bool = True,
                    filtered: bool = True) -> None:
        """Bắt đầu chạy nhanh tới `until` (mặc định hết phiên).

        next_day: xong thì sang phiên kế tiếp hay dừng tạm ở `until` (nhảy tới mốc).
        filtered: chỉ đọc tin cần cho lệnh (bảng điện sẽ dựng lại ở phiên sau) hay đọc mọi tin (bảng
        điện còn được xem tiếp sau mốc nên phải đúng cho mọi mã)."""
        was_paused = self.clock.paused
        self.clock.pause()
        self.clock.hold_at(self.position)
        self.hub.refresh_watched()
        # Sổ lệnh cần đọc: mã có lệnh chờ (khớp liên tục) + mã đang giữ (nếu margin phải bán giải chấp thì
        # lệnh bán dùng sổ lệnh mới nhất của mã đó). Mã có lệnh mới phát sinh trong lúc chạy cũng được thêm.
        base = self._held_symbols() | {o["symbol"] for o in pending}
        if filtered:
            self.day.keep_symbols = base | self.hub.watched_symbols()
        else:
            # Mã khác chỉ cần trạng thái cuối cùng lúc tới mốc: hoãn, giữ bản mới nhất, đưa vào bảng khi tới.
            self.day.start_defer(base | self.hub.watched_symbols())
        self._fast = {"day": self.day.day, "end": until or at(self.day.day, DAY_END), "base": base,
                      "keys": [(o["account_id"], o["id"]) for o in pending], "was_paused": was_paused,
                      "from": self.position, "started": _time.perf_counter(), "next_day": next_day,
                      "filtered": filtered}
        self.state = "chay_nhanh"
        logger.info("Chạy nhanh phiên %s từ %s tới %s cho %d lệnh chờ", self.day.day, self.position.time(),
                    self._fast["end"].time(), len(pending))

    def _fast_step(self, budget: float) -> bool:
        """Một bước chạy nhanh. Trả True nếu chưa xong (vòng lặp gọi lại ngay, không chờ)."""
        fast = self._fast
        end = fast["end"]
        started = _time.perf_counter()
        while self.position < end:
            target = min(self.position + FAST_TICK, end)
            dead = skip_dead_time(target)
            if dead is not None and dead.date() == self.day.day:
                target = min(dead, end)   # nghỉ trưa, sau 14:48: nhảy qua như khi phát
            mark = self._next_mark(target)
            if mark is not None:
                target = mark             # Dừng đúng mốc để chụp tài khoản
            while True:
                batch = self.day.due(target, limit=BATCH)
                for recv, frame in batch:
                    if recv > self.position:
                        self.position = recv
                    self.hub.feed(frame, recv)
                if len(batch) < BATCH:
                    break
            self.position = max(self.position, target)
            self.hub.tick_plugin()
            if mark is not None:
                self._checkpoint_mark(mark)
            self.day.keep_symbols = fast["base"] | self.hub.watched_symbols()   # (giữ nguyên phần đã hoãn)
            if self.day.finished and self.position < end:
                self.position = end   # bộ ghi dừng giữa phiên: sang cuối ngày như khi phát
            if _time.perf_counter() - started > budget:
                break
        if self.position >= end:
            self._finish_fast()
            return False
        return True

    @staticmethod
    def _money(value: int) -> str:
        return f"{value:,}".replace(",", ".")

    def _outcome_text(self, row: dict, with_account: bool) -> str:
        side = "MUA" if row["side"] == "BUY" else "BÁN"
        head = f"{side} {self._money(row['quantity'])} {row['symbol']} ({row['type']}"
        head += f" {self._money(row['price'])})" if row.get("price") else ")"
        if with_account:
            head = f"[{row['account']}] {head}"
        filled, avg, status = row["filled"], row.get("avg_price"), row["status"]
        when = _parse(row.get("last_fill"))
        at_text = f" lúc {when:%H:%M:%S}" if when else ""
        if status == "FILLED":
            return f"{head}: khớp hết, giá TB {self._money(avg)}{at_text}"
        part = (f"khớp {self._money(filled)}/{self._money(row['quantity'])} CP, giá TB {self._money(avg)}"
                if filled else "")
        if status in ("OPEN", "PARTIAL"):
            return f"{head}: {part + '; phần còn lại ' if part else ''}vẫn đang chờ khớp"
        if status == "EXPIRED":
            return (f"{head}: {part}; phần còn lại đã hết hiệu lực" if part else
                    f"{head}: không khớp, đã hết hiệu lực (giá thật không chạm giá đặt, hoặc hết đợt/hết phiên)")
        if status == "CANCELLED":
            return f"{head}: {part + '; ' if part else ''}đã hủy"
        return f"{head}: {status}"

    def _finish_fast(self) -> None:
        fast, self._fast = self._fast, None
        if fast["filtered"]:
            self.day.keep_symbols = None
        else:
            self.hub.feed_catch_up(self.day.take_deferred())   # bản mới nhất của các mã đã hoãn (giờ ≤ mốc)
            self.hub.tick_plugin()
        day, end = fast["day"], fast["end"]
        plugin = self.hub.plugin
        rows = []
        if plugin is not None and hasattr(plugin, "order_outcomes"):
            rows = self.hub._plugin_call("order_outcomes", fast["keys"]) or []  # pylint: disable=protected-access
        many = len({r["account"] for r in rows}) > 1
        lines = [self._outcome_text(r, many) for r in rows]
        seconds = _time.perf_counter() - fast["started"]
        self._report_seq += 1
        self.fast_report = {"id": self._report_seq, "day": day.isoformat(), "from": fast["from"].isoformat(),
                            "to": end.isoformat(), "next_day": fast["next_day"], "seconds": round(seconds, 1),
                            "lines": lines}
        logger.info("Chạy nhanh xong phiên %s tới %s trong %.1f giây: %s", day, end.time(), seconds,
                    " | ".join(lines))
        result = " · ".join(lines) if lines else "Không có lệnh chờ nào."
        if fast["next_day"]:
            self.position = self.clock.jump(end)
            self._close_day()
            text = f"Đã chạy nhanh hết phiên {day:%d/%m} ({seconds:.0f} giây). {result}"
            self.message = self._carry_message = text
            if not fast["was_paused"]:
                self.clock.resume()
        else:
            # Tới mốc thì dừng ở trạng thái tạm dừng để người dùng xem bảng, đặt lệnh rồi tự bấm Phát.
            self.position = max(self.position, end)
            self.clock.pause()
            self.clock.hold_at(self.position)
            self.state = "tam_dung"
            self.message = (f"Đã chạy nhanh tới {end:%H:%M} phiên {day:%d/%m} ({seconds:.0f} giây), đang tạm dừng. "
                            f"{result} Bấm ▶ Phát để chạy tiếp.")
        self.save()

    # ----- một bước -----
    def step(self, budget: float = STEP_BUDGET) -> bool:
        """Đưa các tin tới hạn vào bảng. Trả True nếu còn tin tới hạn chưa đưa hết (máy đang chậm)."""
        started = _time.perf_counter()
        if self.day is None and not self._open_next():
            return False
        if self._fast is not None:
            return self._fast_step(max(budget, FAST_BUDGET))
        loading = self._loading_to is not None
        end = at(self.day.day, DAY_END)
        if loading:
            target = self._loading_to
            budget = max(budget, LOAD_BUDGET)
        else:
            target = self.clock.now()
            dead = skip_dead_time(target)
            if dead is not None and dead.date() == self.day.day:
                target = self.clock.jump(dead)
            target = min(target, end)
        mark = None if loading else self._next_mark(target)
        if mark is not None:
            target = mark   # Đưa tin đúng tới mốc, chụp tài khoản, bước sau phát tiếp
        backlog = False
        while True:
            batch = self.day.due(target, limit=BATCH)
            for recv, frame in batch:
                if recv > self.position:
                    self.position = recv
                self.hub.feed(frame, recv)
            if len(batch) < BATCH:
                break
            if _time.perf_counter() - started > budget:
                backlog = True
                break
        if backlog:
            return True
        self.position = max(self.position, target)
        if mark is not None:
            self._checkpoint_mark(mark)
        if loading:
            self._loading_to = None
            self.hub.feed_catch_up(self.day.take_deferred())
            self.hub.plugin, self._detached = self._detached, None
            if self.hub.plugin is not None and hasattr(self.hub.plugin, "on_quotes"):
                self.hub.refresh_watched()
            self.clock.jump(self.position)
            logger.info("Đã nạp lại phiên %s tới %s", self.day.day, self.position.time())
        if self.day.finished and self.position < end:
            # Hết dữ liệu sớm (bộ ghi dừng giữa phiên): sang cuối ngày như thật.
            self.position = self.clock.jump(end)
        if self.position >= end:
            self._close_day()
        else:
            self.state = "tam_dung" if self.clock.paused else "dang_phat"
        if self.real() - self._last_save >= SAVE_SECONDS:
            self.save()
        return False

    # ----- điều khiển từ giao diện -----
    def info(self) -> dict:
        day = self.day.day if self.day else self.position.date()
        return {"state": self.state, "state_vi": STATE_VI.get(self.state, self.state),
                "day": day.isoformat(), "clock": self.position.isoformat(),
                "speed": self.clock.speed, "speeds": list(SPEEDS), "paused": self.clock.paused,
                "behind": (self.clock.now() - self.position).total_seconds() if self.day else 0.0,
                "skipped": self._skipped[-5:], "message": self.message,
                "busy": self._fast is not None,
                "fast": ({"from": self._fast["from"].isoformat(), "to": self._fast["end"].isoformat()}
                         if self._fast is not None else None),
                "fast_report": self.fast_report,
                "marks": self.marks_info(), "lunch": LUNCH_TEXT, "loading": self._loading_to is not None,
                "back_days": [d.isoformat() for d in self.back_days()],
                "forward_days": [d.isoformat() for d in self.forward_days()],
                "sessions": [{"day": s.day.isoformat(), "usable": s.usable, "reason": s.reason,
                              "source": s.source} for s in self._sessions()]}

    def handle(self, request: dict) -> dict:
        kind = request.get("type")
        if self._fast is not None and kind != "replay_state":
            return {"ok": False, "message": FAST_BUSY, "replay": self.info()}
        if kind == "replay_play":
            if self._loading_to is not None:
                return {"ok": False, "message": "Đang nạp lại phiên, chờ vài giây.", "replay": self.info()}
            self.clock.hold_at(self.position)  # bỏ phần đồng hồ chạy trước dữ liệu (nếu có)
            self.clock.resume()
            self.state = "dang_phat" if self.day else self.state
            message = f"Đang phát {self.clock.speed}x."
        elif kind == "replay_pause":
            self.clock.pause()
            self.clock.hold_at(self.position)  # dừng đúng ở giờ bảng đang hiện
            if self.day:
                self.state = "tam_dung"
            message = "Đã tạm dừng. Đặt lệnh rồi bấm Phát để chạy tiếp."
        elif kind == "replay_speed":
            try:
                self.clock.set_speed(int(request.get("speed")))
            except (TypeError, ValueError):
                return {"ok": False, "message": f"Tốc độ phải là một trong {list(SPEEDS)}."}
            message = f"Tốc độ {self.clock.speed}x."
        elif kind == "replay_next_day":
            if self._loading_to is not None:
                return {"ok": False, "message": "Đang nạp lại phiên, chờ vài giây.", "replay": self.info()}
            target_day = None
            if request.get("day"):
                # "Tới phiên": chỉ nhận phiên dùng được nằm sau phiên đang phát.
                try:
                    target_day = date.fromisoformat(str(request.get("day")))
                except ValueError:
                    target_day = None
                if target_day not in self.forward_days():
                    return {"ok": False, "replay": self.info(),
                            "message": "Phiên đã chọn không nằm sau phiên đang phát hoặc không còn dữ liệu."}
            if self.day is None:
                if target_day is None:
                    return {"ok": False, "message": "Chưa có phiên nào đang phát.", "replay": self.info()}
                self._target_day, self._next_open_at = target_day, 0.0
                message = f"Đang mở phiên {target_day:%d/%m}."
                self.message = message
                return {"ok": True, "message": message, "replay": self.info()}
            day = self.day.day
            pending = self._pending_orders()
            if pending and not request.get("confirm"):
                # Còn lệnh chờ → giao diện hiện hộp nhắc, người dùng đồng ý thì gửi lại kèm confirm.
                return {"ok": True, "need_confirm": True, "day": day.isoformat(), "orders": pending,
                        "from": self.position.isoformat(), "estimate": self.fast_estimate(pending),
                        "target_day": target_day.isoformat() if target_day else None,
                        "replay": self.info()}
            self._target_day = target_day
            if pending:
                estimate = self.fast_estimate(pending)
                self._start_fast(pending)
                message = (f"Đang chạy nhanh phần còn lại của phiên {day:%d/%m} cho {len(pending)} lệnh đang chờ "
                           f"({estimate}). Đồng hồ trên thanh phát lại cho biết đang chạy tới đâu. Xong sẽ báo "
                           "kết quả từng lệnh rồi "
                           + (f"tới phiên {target_day:%d/%m}." if target_day else "sang phiên kế tiếp."))
            else:
                self.position = self.clock.jump(at(day, DAY_END))
                self._close_day()
                message = (f"Phiên {day:%d/%m} không còn lệnh đang chờ: "
                           + (f"tới phiên {target_day:%d/%m}." if target_day else "sang phiên kế tiếp."))
        elif kind in ("replay_back", "replay_jump"):
            if self._loading_to is not None:
                return {"ok": False, "message": "Đang nạp lại phiên, chờ vài giây.", "replay": self.info()}
            if kind == "replay_jump" and self.day is None:
                return {"ok": False, "message": "Chưa có phiên nào đang phát.", "replay": self.info()}
            reply = self._go_back(request) if kind == "replay_back" else self._jump(request)
            if not reply["ok"] or reply.get("need_confirm") or reply.get("need_confirm_back") \
                    or "replay" in reply:
                return reply
            message = reply["message"]
        elif kind == "replay_state":
            return {"ok": True, "replay": self.info()}
        else:
            return {"ok": False, "message": "Yêu cầu lạ."}
        self.message = message
        self.save()
        self.hub.status["replay"] = self.info()
        return {"ok": True, "message": message, "replay": self.info()}

    def auto_pause(self) -> None:
        if self._fast is not None:
            self._fast["was_paused"] = True   # chạy nhanh vẫn chạy cho xong; xong thì đứng yên
            return
        if not self.clock.paused:
            self.clock.pause()
            self.clock.hold_at(self.position)
            if self.day:
                self.state = "tam_dung"
            self.message = "Tự tạm dừng vì không ai mở bảng điện phát lại."
            self.save()
            logger.info(self.message)


class _ReplayServer(_Server):
    def __init__(self, hub: LiveHub, room: ReplayRoom, port: int) -> None:
        super().__init__(hub, port)
        self.room = room
        self.controls = room

    async def watchdog(self, deadline: datetime | None = None) -> None:  # noqa: ARG002
        last_seen = _time.monotonic()
        while not self.stop.is_set():
            await asyncio.sleep(2)
            if self.clients:
                last_seen = _time.monotonic()
                continue
            idle = _time.monotonic() - last_seen
            if idle > AUTO_PAUSE_SECONDS:
                self.room.auto_pause()
            if idle > IDLE_SECONDS:
                logger.info("Không ai xem phòng phát lại trong %s phút, dừng dịch vụ", IDLE_SECONDS // 60)
                self.stop.set()

    async def room_loop(self) -> None:
        while not self.stop.is_set():
            try:
                behind = self.room.step()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Lỗi khi phát lại")
                self.room.clock.pause()
                self.room.message = "Lỗi khi phát lại (xem log data/logs/phat_lai_<ngày>.log); đã tạm dừng."
                behind = False
            self.hub.status["replay"] = self.room.info()
            await asyncio.sleep(0 if behind else STEP_SECONDS)


async def serve(roots, state_path: Path | None, port: int = REPLAY_PORT, attach: Any = None) -> None:
    """Chạy dịch vụ phòng phát lại tới khi có lệnh dừng hoặc lâu không ai xem.

    roots: các thư mục dữ liệu thô theo thứ tự ưu tiên, ví dụ [(data/raw, "data"),
    (data_sample/raw, "data_sample")]. attach(hub, room): gắn bàn giao dịch giả lập (ghép ở scripts/
    để lớp ssi_api không import app)."""
    from websockets.asyncio.server import serve as ws_serve  # noqa: PLC0415
    from src.data.replay import list_sessions  # noqa: PLC0415
    hub = LiveHub(now_vn().date(), dict(REPLAY_CONFIG), eod=None)
    checkpoints = AccountCheckpoints(Path(state_path).parent, keep_names=(Path(state_path).name,)) \
        if state_path else None
    room = ReplayRoom(hub, lambda: list_sessions(*roots), state_path, checkpoints=checkpoints)
    if attach is not None:
        attach(hub, room)
    server = _ReplayServer(hub, room, port)
    async with ws_serve(server.handler, "127.0.0.1", port, max_size=2**20):
        logger.info("Phòng phát lại: ws://127.0.0.1:%s", port)
        tasks = [asyncio.create_task(coro) for coro in (
            server.push_loop(), server.watchdog(), server.room_loop())]
        await server.stop.wait()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        room.save()
    logger.info("Đã dừng phòng phát lại")


def run_until(room: ReplayRoom, until: datetime, *, tick: timedelta = timedelta(seconds=1),
              on_tick: Callable[[datetime], None] | None = None, hub: LiveHub | None = None) -> None:
    """Chạy phòng KHÔNG theo đồng hồ thật (cho kiểm định và kiểm thử): tiến đồng hồ ảo từng `tick`
    tới `until`, sau mỗi bước gọi hub.delta() (bàn giao dịch chốt đợt, kiểm margin như dịch vụ thật) và
    on_tick(giờ). Kết quả không phụ thuộc máy nhanh hay chậm."""
    room.clock.resume()
    while room.position < until and room.state not in ("het_du_lieu", "khong_co_phien"):
        if room.day is None:
            room._next_open_at = 0.0  # pylint: disable=protected-access
            if not room._open_next():  # pylint: disable=protected-access
                break
        target = min(until, room.position + tick)
        room.clock.pause()
        room.clock.jump(target)
        while room.step(budget=1e9):
            pass
        if hub is not None:
            hub.delta()
        if on_tick is not None:
            on_tick(room.position)
    room.clock.pause()
