"""핀 기록: 최근 사건 200개(메모리)와 날짜별 CSV 파일.

파일은 30초마다 묶어서 쓴다 (SD카드 보호). count 핀은 1분에 한 줄(그 1분의 펄스 수).
열: time,pin,gpio,old,new,source. 7일(keep_days) 넘은 파일은 시작할 때와 자정에 지운다.
"""
from __future__ import annotations

import csv
import io
import os
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

HEADER = ("time", "pin", "gpio", "old", "new", "source")
FLUSH_S = 30.0
RECENT = 200


def default_log_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "pinlog"


def _ts(wall: float) -> str:
    return datetime.fromtimestamp(wall).strftime("%Y-%m-%d %H:%M:%S")


class PinLog:
    def __init__(self, folder: Path, gpio_of: dict[str, int], enabled: bool = True, keep_days: int = 7):
        self.folder = Path(folder)
        self.gpio_of = dict(gpio_of)
        self.enabled = enabled
        self.keep_days = keep_days
        self.recent: deque = deque(maxlen=RECENT)
        self._rows: list[tuple] = []
        self._pulse_min: dict[str, tuple[int, int]] = {}    # 핀 → (분 번호, 합계)
        self._next_flush: float | None = None
        self._day = ""
        self.error = ""

    def on_event(self, ev) -> None:
        if ev.kind == "pulse":
            minute = int(ev.wall // 60)
            cur = self._pulse_min.get(ev.name)
            if cur and cur[0] != minute:
                self._pulse_row(ev.name, *cur)
                cur = None
            self._pulse_min[ev.name] = (minute, (cur[1] if cur else 0) + ev.count)
            return
        self.recent.append(ev)
        self._rows.append((ev.wall, ev.name, self.gpio_of.get(ev.name, -1), ev.old, ev.new, ev.source))

    def _pulse_row(self, name: str, minute: int, total: int) -> None:
        self._rows.append((minute * 60.0 + 59, name, self.gpio_of.get(name, -1), "", str(total), "pulse"))

    def tick(self, mono: float, wall: float, force: bool = False) -> None:
        if self._next_flush is None:
            self._next_flush = mono + FLUSH_S
        day = datetime.fromtimestamp(wall).strftime("%Y-%m-%d")
        if day != self._day:
            self._day = day
            self.prune(wall)
        minute = int(wall // 60)
        for name, (m, total) in list(self._pulse_min.items()):
            if m != minute or force:
                self._pulse_row(name, m, total)
                del self._pulse_min[name]
        if force or mono >= self._next_flush:
            self._next_flush = mono + FLUSH_S
            self.flush()

    def flush(self) -> None:
        rows, self._rows = self._rows, []
        if not self.enabled or not rows:
            return
        by_day: dict[str, list[tuple]] = {}
        for r in rows:
            by_day.setdefault(datetime.fromtimestamp(r[0]).strftime("%Y-%m-%d"), []).append(r)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            for day, day_rows in by_day.items():
                path = self.folder / f"{day}.csv"
                new = not path.exists()
                buf = io.StringIO()
                w = csv.writer(buf, lineterminator="\n")
                if new:
                    w.writerow(HEADER)
                for r in day_rows:
                    w.writerow((_ts(r[0]),) + tuple(r[1:]))
                with open(path, "a", encoding="utf-8") as f:
                    f.write(buf.getvalue())
            self.error = ""
        except OSError as e:
            self.error = str(e)[:60]

    def prune(self, wall: float) -> None:
        cut = (datetime.fromtimestamp(wall) - timedelta(days=self.keep_days)).strftime("%Y-%m-%d")
        try:
            for f in self.folder.glob("*.csv"):
                if f.stem < cut:
                    f.unlink()
        except OSError:
            pass


def read_log(folder: Path, name: str | None = None, n: int = 50) -> list[dict]:
    """기록 파일에서 최근 n줄 (오래된 것부터). 프로그램이 꺼져 있을 때 터미널이 쓴다."""
    folder = Path(folder)
    out: list[dict] = []
    try:
        files = sorted(folder.glob("*.csv"), reverse=True)
    except OSError:
        return out
    for f in files:
        try:
            with open(f, encoding="utf-8", newline="") as fh:
                rows = [r for r in csv.DictReader(fh) if name is None or r.get("pin") == name]
        except (OSError, csv.Error):
            continue
        out = rows + out
        if len(out) >= n:
            break
    return out[-n:]
