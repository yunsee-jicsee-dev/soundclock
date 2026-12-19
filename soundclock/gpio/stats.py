"""핀 활동 통계: 시간 칸(날짜별 24칸), 출처별 횟수, 최근 60분 1분 칸, 처음부터 합계.

켜진 시간은 켜진 순간을 기억했다가, 꺼질 때·저장할 때·읽을 때마다 그때까지의 시간을
칸 경계(정시·자정)에서 나눠 더한다. 길이는 monotonic으로 재고, 칸은 벽시계로 정한다.
벽시계가 뒤로 튀면 그 시각의 칸에 이어서 더한다 (음수 시간은 없다).
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

METRICS = ("changes", "on_s", "duty_s", "presses", "pulses", "moves")
_IDX = {m: i for i, m in enumerate(METRICS)}
KEEP_DAYS = 8
RING_MIN = 60


def _hour_floor(t: float) -> float:
    d = datetime.fromtimestamp(t)
    return d.replace(minute=0, second=0, microsecond=0).timestamp()


def _minute_floor(t: float) -> float:
    return (t // 60) * 60


def split_interval(end_wall: float, seconds: float, floor=_hour_floor) -> list[tuple[float, float]]:
    """end_wall에서 끝난 seconds초 길이를 칸 경계에서 나눈다. [(칸 시작 시각, 초), ...] 늦은 칸부터."""
    out = []
    remaining = max(0.0, seconds)
    t_end = end_wall
    while remaining > 1e-9:
        start = floor(t_end - 1e-6)
        part = min(remaining, t_end - start)
        out.append((start, part))
        remaining -= part
        t_end = start
    return out


def date_key(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d")


def _empty_day() -> dict:
    return {"h": [[0.0] * len(METRICS) for _ in range(24)], "src": {}, "sess": [0, 0.0, 0.0]}


class _PinStat:
    def __init__(self):
        self.totals = {m: 0.0 for m in METRICS}
        self.days: dict[str, dict] = {}
        self.ring: dict[int, list] = {}         # 분 번호(wall//60) → [켜진 초, 바뀐 수]
        self.on_from: tuple[float, float, float] | None = None   # (mono, wall, duty)
        self.marks: list[float] = []            # 최근 60분 동안 바뀐 순간(wall)
        self.extra = _empty_extra()             # 켜짐 세션 통계 (처음부터)
        self.sess_from: float | None = None     # 지금 켜짐 세션이 시작된 monotonic


def _empty_extra() -> dict:
    """켜짐 세션: 끝난 세션 수·합계·최장(초), 마지막 켜짐/꺼짐 시각, 처음 본 시각."""
    return {"sessions": 0, "sess_s": 0.0, "max_on_s": 0.0, "last_on": 0.0, "last_off": 0.0, "first": 0.0}


class PinStats:
    def __init__(self, mode_of: dict[str, str] | None = None):
        self.mode_of = dict(mode_of or {})      # 핀 이름 → mode (presses·moves 판단)
        self.pins: dict[str, _PinStat] = {}
        self._lock = threading.RLock()
        self.dirty = False

    def _pin(self, name: str) -> _PinStat:
        p = self.pins.get(name)
        if p is None:
            p = self.pins[name] = _PinStat()
        return p

    def _day(self, p: _PinStat, t: float) -> dict:
        key = date_key(t)
        d = p.days.get(key)
        if d is None:
            d = p.days[key] = _empty_day()
            if len(p.days) > KEEP_DAYS:
                for old in sorted(p.days)[:-KEEP_DAYS]:
                    del p.days[old]
        return d

    def _add(self, p: _PinStat, t: float, metric: str, v: float) -> None:
        hour = datetime.fromtimestamp(t).hour
        self._day(p, t)["h"][hour][_IDX[metric]] += v
        p.totals[metric] += v
        self.dirty = True

    def _close_on(self, p: _PinStat, mono: float, wall: float) -> None:
        if p.on_from is None:
            return
        m0, w0, duty = p.on_from
        secs = max(0.0, mono - m0)
        for start, part in split_interval(wall, secs):
            self._add(p, start + 1, "on_s", part)
            self._add(p, start + 1, "duty_s", part * duty)
        for start, part in split_interval(wall, secs, _minute_floor):
            cell = p.ring.setdefault(int(start // 60), [0.0, 0])
            cell[0] = min(60.0, cell[0] + part)
        p.on_from = (mono, wall, duty)

    def _prune_ring(self, p: _PinStat, wall: float) -> None:
        cut = int(wall // 60) - RING_MIN
        for k in [k for k in p.ring if k <= cut]:
            del p.ring[k]
        p.marks = [m for m in p.marks if m > wall - RING_MIN * 60]

    # ── 사건 받기 (서비스 스레드) ──
    def on_event(self, ev) -> None:
        with self._lock:
            p = self._pin(ev.name)
            if ev.kind == "pulse":
                self._add(p, ev.wall, "pulses", ev.count)
                return
            self._close_on(p, ev.mono, ev.wall)
            self._session(p, ev)
            if ev.source != "start":
                self._add(p, ev.wall, "changes", 1)
                day = self._day(p, ev.wall)
                day["src"][ev.source] = day["src"].get(ev.source, 0) + 1
                mode = self.mode_of.get(ev.name, "")
                if mode == "in" and ev.on_after and not ev.on_before:
                    self._add(p, ev.wall, "presses", 1)
                if mode == "servo":
                    self._add(p, ev.wall, "moves", 1)
                cell = p.ring.setdefault(int(ev.wall // 60), [0.0, 0])
                cell[1] += 1
                p.marks.append(ev.wall)
            p.on_from = (ev.mono, ev.wall, ev.duty if ev.duty > 0 else 1.0) if ev.on_after else None
            self._prune_ring(p, ev.wall)

    def _session(self, p: _PinStat, ev) -> None:
        """켜짐 세션: 꺼짐→켜짐에서 시작, 켜짐→꺼짐에서 끝 (길이·횟수·최장을 센다)."""
        x = p.extra
        if not x["first"]:
            x["first"] = ev.wall
        if ev.on_after and p.sess_from is None:
            p.sess_from = ev.mono
            if ev.source != "start" or not x["last_on"]:
                x["last_on"] = ev.wall
        elif not ev.on_after and p.sess_from is not None:
            secs = max(0.0, ev.mono - p.sess_from)
            p.sess_from = None
            x["sessions"] += 1
            x["sess_s"] += secs
            x["max_on_s"] = max(x["max_on_s"], secs)
            x["last_off"] = ev.wall
            d = self._day(p, ev.wall)
            sess = d.setdefault("sess", [0, 0.0, 0.0])
            sess[0] += 1
            sess[1] += secs
            sess[2] = max(sess[2], secs)
            self.dirty = True

    def flush(self, mono: float, wall: float) -> None:
        """켜져 있는 핀의 시간을 지금까지 더한다 (읽기·저장 전에)."""
        with self._lock:
            for p in self.pins.values():
                self._close_on(p, mono, wall)
                self._prune_ring(p, wall)

    # ── 읽기 ──
    def day_values(self, name: str, date: str) -> dict:
        with self._lock:
            p = self.pins.get(name)
            out = {m: 0.0 for m in METRICS}
            if p and date in p.days:
                for row in p.days[date]["h"]:
                    for m in METRICS:
                        out[m] += row[_IDX[m]]
            return out

    def last_days(self, name: str, wall: float, n: int = 7) -> list[tuple[str, dict]]:
        """오래된 날부터 n일 [(날짜, 값들)]."""
        base = datetime.fromtimestamp(wall)
        keys = [(base - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)]
        return [(k, self.day_values(name, k)) for k in keys]

    def sum_days(self, name: str, wall: float, n: int) -> dict:
        out = {m: 0.0 for m in METRICS}
        for _, vals in self.last_days(name, wall, n):
            for m in METRICS:
                out[m] += vals[m]
        return out

    def hours(self, name: str, date: str, metric: str) -> list[float]:
        with self._lock:
            p = self.pins.get(name)
            if not p or date not in p.days:
                return [0.0] * 24
            return [row[_IDX[metric]] for row in p.days[date]["h"]]

    def sources(self, name: str, wall: float, n: int = 1) -> dict[str, int]:
        base = datetime.fromtimestamp(wall)
        out: dict[str, int] = {}
        with self._lock:
            p = self.pins.get(name)
            if not p:
                return out
            for i in range(n):
                d = p.days.get((base - timedelta(days=i)).strftime("%Y-%m-%d"))
                if d:
                    for k, v in d["src"].items():
                        out[k] = out.get(k, 0) + v
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def minutes(self, name: str, wall: float) -> list[tuple[float, int]]:
        """최근 60분, 오래된 분부터 [(켜져 있던 비율 0~1, 바뀐 수)]."""
        now_min = int(wall // 60)
        with self._lock:
            p = self.pins.get(name)
            ring = p.ring if p else {}
            return [(min(1.0, ring.get(k, [0.0, 0])[0] / 60.0), ring.get(k, [0.0, 0])[1])
                    for k in range(now_min - RING_MIN + 1, now_min + 1)]

    def marks(self, name: str) -> list[float]:
        with self._lock:
            p = self.pins.get(name)
            return list(p.marks) if p else []

    def totals(self, name: str) -> dict:
        with self._lock:
            p = self.pins.get(name)
            return dict(p.totals) if p else {m: 0.0 for m in METRICS}

    def extra(self, name: str) -> dict:
        """처음부터의 켜짐 세션 통계 (_empty_extra 모양)."""
        with self._lock:
            p = self.pins.get(name)
            return dict(p.extra) if p else _empty_extra()

    def session_open(self, name: str) -> float | None:
        """지금 켜짐 세션이 시작된 monotonic (꺼져 있으면 None)."""
        with self._lock:
            p = self.pins.get(name)
            return p.sess_from if p else None

    def day_sessions(self, name: str, wall: float, n: int = 1) -> tuple[int, float, float]:
        """최근 n일 끝난 켜짐 세션 (횟수, 합계 초, 최장 초)."""
        base = datetime.fromtimestamp(wall)
        cnt, tot, mx = 0, 0.0, 0.0
        with self._lock:
            p = self.pins.get(name)
            if not p:
                return 0, 0.0, 0.0
            for i in range(n):
                d = p.days.get((base - timedelta(days=i)).strftime("%Y-%m-%d"))
                if d and "sess" in d:
                    c, t, m = d["sess"]
                    cnt, tot, mx = cnt + int(c), tot + float(t), max(mx, float(m))
        return cnt, tot, mx

    def busiest_hour(self, name: str, wall: float, metric: str = "changes", n: int = 7) -> tuple[int, float]:
        """최근 n일을 시간대(0~23)별로 더했을 때 가장 바쁜 시간과 그 값."""
        base = datetime.fromtimestamp(wall)
        acc = [0.0] * 24
        for i in range(n):
            for h, val in enumerate(self.hours(name, (base - timedelta(days=i)).strftime("%Y-%m-%d"), metric)):
                acc[h] += val
        best = max(range(24), key=lambda h: (acc[h], -h))
        return best, acc[best]

    def hour_profile(self, names: list[str], wall: float, metric: str = "changes", n: int = 7) -> list[list[float]]:
        """핀 여러 개를 더한 n일 × 24시간 표 (오래된 날부터)."""
        base = datetime.fromtimestamp(wall)
        out = []
        for i in range(n - 1, -1, -1):
            key = (base - timedelta(days=i)).strftime("%Y-%m-%d")
            row = [0.0] * 24
            for nm in names:
                for h, val in enumerate(self.hours(nm, key, metric)):
                    row[h] += val
            out.append(row)
        return out

    def ranking(self, names: list[str], metric: str, wall: float, n_days: int) -> list[tuple[str, float]]:
        rows = [(nm, self.sum_days(nm, wall, n_days)[metric]) for nm in names]
        return sorted(rows, key=lambda r: (-r[1], r[0]))

    def clear(self) -> None:
        with self._lock:
            for p in self.pins.values():
                on, sess = p.on_from, p.sess_from
                p.__init__()
                p.on_from, p.sess_from = on, sess
            self.dirty = True

    # ── 저장 ──
    def to_json(self) -> dict:
        with self._lock:
            return {"version": 1, "pins": {
                name: {"totals": p.totals, "days": p.days, "extra": p.extra} for name, p in self.pins.items()}}

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self.to_json(), ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        os.replace(tmp, path)
        self.dirty = False

    def load(self, path: Path) -> None:
        """틀린 곳이 있으면 그 핀만 비우고 계속한다."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        pins = data.get("pins") if isinstance(data, dict) else None
        if not isinstance(pins, dict):
            return
        with self._lock:
            for name, raw in pins.items():
                p = _PinStat()
                try:
                    tot = raw["totals"]
                    p.totals = {m: float(tot.get(m, 0.0)) for m in METRICS}
                    for key, day in raw["days"].items():
                        datetime.strptime(key, "%Y-%m-%d")
                        h = day["h"]
                        if len(h) != 24 or any(len(r) != len(METRICS) for r in h):
                            raise ValueError
                        sess = day.get("sess", [0, 0.0, 0.0])
                        if not (isinstance(sess, list) and len(sess) == 3):
                            sess = [0, 0.0, 0.0]
                        p.days[key] = {"h": [[float(x) for x in r] for r in h],
                                       "src": {str(k): int(v) for k, v in day.get("src", {}).items()},
                                       "sess": [int(sess[0]), float(sess[1]), float(sess[2])]}
                    ex = raw.get("extra")
                    if isinstance(ex, dict):
                        base = _empty_extra()
                        for k in base:
                            if isinstance(ex.get(k), (int, float)) and not isinstance(ex.get(k), bool):
                                base[k] = type(base[k])(ex[k])
                        p.extra = base
                    for old in sorted(p.days)[:-KEEP_DAYS]:
                        del p.days[old]
                except (KeyError, TypeError, ValueError, AttributeError):
                    p = _PinStat()
                self.pins[str(name)] = p


def default_stats_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "pinstats.json"
