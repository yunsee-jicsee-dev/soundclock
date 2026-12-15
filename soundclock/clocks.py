"""시계 엔진: 알람(해 뜨기·다시 울림·울림 창·휘파람 끄기), 타이머, 스톱워치, 뽀모도로, 정각 알림.

화면 스레드에서 tick한다 (whistle만 분석 스레드). 타이머·스톱워치·뽀모도로는 monotonic 시계로 재고,
알람은 벽시계로 본다. 벽시계가 뒤로 튀어도 같은 알람이 두 번 울리지 않고, 앞으로 튀면 2분 넘게
지난 알람은 울리지 않는다.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from .config import MAX_ALARMS, valid_alarm

RING_MAX_S = 300.0               # 5분 동안 안 끄면 저절로 멈춤
CATCHUP_MIN = 2                  # 벽시계가 앞으로 튀었을 때 돌아볼 분
ROUND_GAP_S = 1.2                # 알람 소리 사이 쉼 (휘파람을 듣는 틈)
WHISTLE_WINDOW_S = 3.0
WHISTLE_NEED_S = 0.8
BLINK_HZ = 2.0
DAY_KO = "월화수목금토일"
DAY_ZH = "一二三四五六日"
EVERYDAY, WEEKDAYS, WEEKEND = [True] * 7, [True] * 5 + [False] * 2, [False] * 5 + [True] * 2

_KO = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def days_preset(days: list) -> str:
    if not any(days):
        return "once"
    if days == EVERYDAY:
        return "daily"
    if days == WEEKDAYS:
        return "weekdays"
    if days == WEEKEND:
        return "weekend"
    return "custom"


def alarm_days_text(days: list, lang: str) -> str:
    p = days_preset(days)
    if p == "once":
        return _KO(lang, "한 번", "一次")
    if p == "daily":
        return _KO(lang, "매일", "每天")
    if p == "weekdays":
        return _KO(lang, "평일", "工作日")
    if p == "weekend":
        return _KO(lang, "주말", "周末")
    names = DAY_ZH if lang == "zh" else DAY_KO
    return "".join(n for n, on in zip(names, days) if on)


def new_alarm(hh: int = 7, mm: int = 0) -> dict:
    return {"hh": hh, "mm": mm, "days": list(WEEKDAYS), "on": True, "sunrise": False}


def next_alarm_dt(a: dict, wall: datetime) -> datetime | None:
    """이 알람이 다음에 울릴 시각 (지금 분 포함). 꺼져 있으면 None."""
    if not a.get("on"):
        return None
    base = wall.replace(second=0, microsecond=0)
    for d in range(8):
        day = base + timedelta(days=d)
        t = day.replace(hour=a["hh"], minute=a["mm"])
        if t < base:
            continue
        if not any(a["days"]) or a["days"][t.weekday()]:
            return t
    return None


def fmt_mmss(sec: float) -> str:
    sec = max(0, int(sec + 0.999))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


@dataclass
class Ring:
    kind: str                    # alarm · timer
    title: str
    body: str
    big: str                     # 큰 글자 (07:30, 05:00)
    started: float
    index: int = -1
    next_sound: float = 0.0
    sub: str = ""                # 작은 글자 (요일)


@dataclass
class Countdown:
    """타이머 (monotonic)."""
    total: float = 300.0
    end: float | None = None     # 도는 중이면 끝나는 시각
    left: float = 300.0          # 멈춰 있으면 남은 초

    def running(self) -> bool:
        return self.end is not None

    def remaining(self, now: float) -> float:
        return max(0.0, self.end - now) if self.end is not None else self.left


@dataclass
class Stopwatch:
    acc: float = 0.0
    start: float | None = None
    laps: list = field(default_factory=list)   # (랩 번호, 그 랩 시간, 전체)

    def elapsed(self, now: float) -> float:
        return self.acc + (now - self.start if self.start is not None else 0.0)


@dataclass
class Pomodoro:
    phase: str = "focus"         # focus · short · long
    end: float | None = None
    left: float | None = None    # None = 그 단계 처음
    done: int = 0                # 오늘 끝낸 집중 수
    day: str = ""

    def running(self) -> bool:
        return self.end is not None


class ClockEngine:
    def __init__(self, state, *, save: Callable[[str, object], None] | None = None,
                 notify: Callable[[str, str, bool], None] | None = None,
                 play: Callable[[str], None] | None = None,
                 fire: Callable[[str], int] | None = None,
                 set_pin: Callable[[str, str], str | None] | None = None,
                 pin_value: Callable[[str], str | None] | None = None,
                 on_ring: Callable[[Ring | None], None] | None = None):
        self.state = state
        self.save = save or (lambda k, v: None)
        self.notify = notify or (lambda title, body, card: None)
        self.play = play or (lambda kind: None)
        self.fire = fire or (lambda trig: 0)
        self.set_pin = set_pin or (lambda name, value: "GPIO가 꺼져 있어요")
        self.pin_value = pin_value or (lambda name: None)
        self.on_ring = on_ring or (lambda ring: None)
        self._lock = threading.RLock()
        self.ring: Ring | None = None
        self.snooze_at: tuple[float, Ring] | None = None
        self.timer = Countdown(total=float(state.timer_s), left=float(state.timer_s))
        self.sw = Stopwatch()
        self.pomo = Pomodoro()
        self.sunrise: float | None = None          # 해 뜨는 중이면 0~1 (홈 화면 노을)
        self.last_ring_note = ""                    # 기록용: 마지막으로 저절로 멈춘 알람
        self._last_min: datetime | None = None
        self._done: deque = deque(maxlen=64)       # 울린 (날짜 시:분, 알람 번호)
        self._sun_next = 0.0
        self._sun_set: dict[str, str] = {}          # 핀 → 마지막으로 넣은 값
        self._sun_off: set = set()                 # 사람이 핀을 바꿔서 멈춘 해 뜨기 (알람 시각)
        self._blink_on: bool | None = None
        self._whistle: deque = deque()

    @property
    def lang(self) -> str:
        return getattr(self.state, "language", "ko")

    # ── 매 프레임 ──
    def tick(self, now: float, wall: datetime) -> None:
        with self._lock:
            self._tick_minute(now, wall)
            self._tick_timer(now)
            self._tick_pomo(now, wall)
            self._tick_ring(now)
            if self.snooze_at is not None and now >= self.snooze_at[0] and self.ring is None:
                r = self.snooze_at[1]
                self.snooze_at = None
                self._start_ring(Ring(r.kind, r.title, r.body, r.big, now, r.index), now, sub=r.sub)
                self.fire(r.kind)                          # 다시 울림: 끄면서 되돌린 연결을 다시
            if now >= self._sun_next:
                self._sun_next = now + 1.0
                self._tick_sunrise(wall)

    def _tick_minute(self, now: float, wall: datetime) -> None:
        cur = wall.replace(second=0, microsecond=0)
        last = self._last_min
        if last is not None and cur == last:
            return
        self._last_min = cur
        if last is None or cur < last:
            minutes = [cur]
        else:
            first = max(last + timedelta(minutes=1), cur - timedelta(minutes=CATCHUP_MIN))
            minutes = []
            m = first
            while m <= cur:
                minutes.append(m)
                m += timedelta(minutes=1)
        for m in minutes:
            self._check_alarms(m, now)
        if last is not None and cur > last and cur.minute == 0 and self.state.chime:
            self._chime(cur)

    def _check_alarms(self, m: datetime, now: float) -> None:
        alarms = self.state.alarms
        for i, a in enumerate(alarms):
            if not valid_alarm(a) or not a["on"] or a["hh"] != m.hour or a["mm"] != m.minute:
                continue
            if any(a["days"]) and not a["days"][m.weekday()]:
                continue
            key = (m.strftime("%Y-%m-%d %H:%M"), i)
            if key in self._done:
                continue
            self._done.append(key)
            if not any(a["days"]):                       # 한 번만 울리는 알람은 끈다
                lst = [dict(x) for x in alarms]
                lst[i]["on"] = False
                self.save("alarms", lst)
            big = f"{a['hh']:02d}:{a['mm']:02d}"
            wd = (DAY_ZH if self.lang == "zh" else DAY_KO)[m.weekday()]
            self._start_ring(Ring("alarm", _KO(self.lang, f"알람 · {big}", f"闹钟 · {big}"),
                                  _KO(self.lang, "Enter·휘파람으로 꺼요", "按 Enter 或吹口哨关闭"), big, now, i), now,
                             sub=_KO(self.lang, f"{wd}요일", f"星期{wd}"))
            if a.get("sunrise") and self.state.sunrise_pin:
                self._sun_value(self.state.sunrise_pin, "100%")
            self.fire("alarm")
            return

    def _chime(self, cur: datetime) -> None:
        h = cur.hour % 12 or 12
        self.notify(_KO(self.lang, f"{h}시예요", f"{cur.hour}点了"), _KO(self.lang, "정각 알림", "整点报时"), False)
        if self.state.alarm_sound == "speaker":
            self.play("chime")

    # ── 울림 ──
    def _start_ring(self, ring: Ring, now: float, sub: str = "") -> None:
        if self.ring is not None:
            self._stop(now, "replaced")
        ring.sub = sub
        self.ring = ring
        self._whistle.clear()
        self.notify(ring.title, _KO(self.lang, "Enter·휘파람·카드를 누르면 꺼져요", "按 Enter、吹口哨或点击卡片即可关闭")
                    if ring.kind == "alarm" else ring.body, True)
        self.on_ring(ring)

    def _tick_ring(self, now: float) -> None:
        r = self.ring
        if r is None:
            return
        if now - r.started >= RING_MAX_S:
            self.last_ring_note = r.title
            self._stop(now, "timeout")
            self.notify(r.title, _KO(self.lang, "5분 동안 안 꺼서 멈췄어요", "5 分钟未关闭，已停止"), False)
            return
        if self.state.alarm_sound == "speaker" and now >= r.next_sound:
            self.play("alarm")
            r.next_sound = now + 0.6 + ROUND_GAP_S       # 소리 약 0.5초 + 쉼
        pin = self.state.alarm_pin
        if pin:
            on = int((now - r.started) * BLINK_HZ * 2) % 2 == 0
            if on != self._blink_on:
                self._blink_on = on
                self.set_pin(pin, "on" if on else "off")

    def _stop(self, now: float, why: str) -> None:
        kind = self.ring.kind if self.ring is not None else ""
        self.ring = None
        self._whistle.clear()
        if self.state.alarm_pin and self._blink_on is not None:
            self.set_pin(self.state.alarm_pin, "off")
        self._blink_on = None
        self.on_ring(None)
        if kind:
            self.fire("end:" + kind)                 # 울리는 동안 켠 연결 핀을 돌려놓는다

    def stop_ring(self, now: float, why: str = "key") -> bool:
        with self._lock:
            if self.ring is None:
                if self.snooze_at is not None and why == "key":
                    self.snooze_at = None
                    return True
                return False
            self._stop(now, why)
            return True

    def snooze(self, now: float) -> bool:
        with self._lock:
            r = self.ring
            if r is None:
                return False
            self._stop(now, "snooze")
            self.snooze_at = (now + self.state.snooze_min * 60.0, r)
            self.notify(r.title, _KO(self.lang, f"{self.state.snooze_min}분 뒤에 다시 울려요",
                                     f"{self.state.snooze_min} 分钟后再响"), False)
            return True

    def whistle(self, voiced: bool, dt: float, now: float, quiet: bool) -> bool:
        """분석 스레드: 울리는 동안 소리 쉼에 들린 유성음이 3초 안에 0.8초가 되면 True."""
        if self.ring is None:
            self._whistle.clear()
            return False
        if voiced and quiet:
            self._whistle.append((now, dt))
        while self._whistle and now - self._whistle[0][0] > WHISTLE_WINDOW_S:
            self._whistle.popleft()
        return sum(d for _, d in self._whistle) >= WHISTLE_NEED_S

    # ── 해 뜨기 ──
    def _tick_sunrise(self, wall: datetime) -> None:
        total = self.state.sunrise_min * 60.0
        best = None
        for a in self.state.alarms:
            if not valid_alarm(a) or not a.get("sunrise"):
                continue
            t = next_alarm_dt(a, wall)
            if t is None:
                continue
            left = (t - wall).total_seconds()
            if 0 < left <= total and (best is None or left < best[0]):
                best = (left, t)
        if best is None:
            self.sunrise = None
            return
        p = 1.0 - best[0] / total
        self.sunrise = p
        pin = self.state.sunrise_pin
        if not pin or best[1] in self._sun_off:
            return
        last = self._sun_set.get(pin)
        if last is not None and self.pin_value(pin) not in (None, last):
            self._sun_off.add(best[1])                    # 사람이 바꿨다: 이번 해 뜨기는 그만
            return
        self._sun_value(pin, f"{max(1, round(p ** 2.2 * 100))}%")

    def _sun_value(self, pin: str, value: str) -> None:
        if self._sun_set.get(pin) == value:
            return
        err = self.set_pin(pin, value)
        if not err:
            self._sun_set[pin] = self.pin_value(pin) or value

    # ── 타이머 ──
    def _tick_timer(self, now: float) -> None:
        t = self.timer
        if t.end is not None and now >= t.end:
            t.end, t.left = None, t.total
            mins = int(round(t.total / 60))
            body = (_KO(self.lang, f"{mins}분이 지났어요", f"已过 {mins} 分钟") if t.total >= 60 and t.total % 60 == 0
                    else _KO(self.lang, f"{int(t.total)}초가 지났어요", f"已过 {int(t.total)} 秒"))
            self._start_ring(Ring("timer", _KO(self.lang, "타이머 끝", "计时结束"), body, fmt_mmss(t.total), now), now)
            self.fire("timer")

    def timer_set(self, seconds: float) -> None:
        with self._lock:
            seconds = max(1.0, min(24 * 3600.0, float(seconds)))
            self.timer.total = seconds
            if self.timer.end is None:
                self.timer.left = seconds

    def timer_start(self, now: float, seconds: float | None = None) -> None:
        with self._lock:
            if seconds is not None:
                self.timer_set(seconds)
                self.timer.left = self.timer.total
            self.timer.end = now + self.timer.left

    def timer_toggle(self, now: float) -> bool:
        """돌면 멈추고, 멈춰 있으면 돈다. 돌기 시작했으면 True."""
        with self._lock:
            t = self.timer
            if t.end is not None:
                t.left, t.end = max(0.0, t.end - now), None
                return False
            if t.left <= 0:
                t.left = t.total
            t.end = now + t.left
            return True

    def timer_reset(self) -> None:
        with self._lock:
            self.timer.end, self.timer.left = None, self.timer.total

    # ── 스톱워치 ──
    def sw_toggle(self, now: float) -> bool:
        with self._lock:
            s = self.sw
            if s.start is not None:
                s.acc, s.start = s.acc + now - s.start, None
                return False
            s.start = now
            return True

    def sw_lap(self, now: float) -> None:
        with self._lock:
            s = self.sw
            if s.start is None:
                return
            total = s.elapsed(now)
            prev = s.laps[-1][2] if s.laps else 0.0
            s.laps.append((len(s.laps) + 1, total - prev, total))
            s.laps = s.laps[-99:]

    def sw_reset(self) -> None:
        with self._lock:
            self.sw = Stopwatch()

    def sw_action(self, arg: str, now: float) -> None:
        with self._lock:
            running = self.sw.start is not None
            if arg == "reset":
                self.sw_reset()
            elif arg == "toggle" or (arg == "start" and not running) or (arg == "stop" and running):
                self.sw_toggle(now)

    # ── 뽀모도로 ──
    def pomo_len(self, phase: str) -> float:
        focus, short, long_, _ = self.state.pomo
        return 60.0 * {"focus": focus, "short": short, "long": long_}[phase]

    def pomo_left(self, now: float) -> float:
        p = self.pomo
        if p.end is not None:
            return max(0.0, p.end - now)
        return p.left if p.left is not None else self.pomo_len(p.phase)

    def _tick_pomo(self, now: float, wall: datetime) -> None:
        p = self.pomo
        day = wall.strftime("%Y-%m-%d")
        if p.day != day:
            p.day, p.done = day, 0
        if p.end is None or now < p.end:
            return
        was = p.phase
        if was == "focus":
            p.done += 1
        self._advance_pomo(now, keep_running=True, completed=was == "focus")
        nxt = {"focus": _KO(self.lang, "집중", "专注"), "short": _KO(self.lang, "쉬기", "休息"),
               "long": _KO(self.lang, "긴 쉬기", "长休息")}[p.phase]
        mins = int(self.pomo_len(p.phase) // 60)
        self.notify(_KO(self.lang, "뽀모도로", "番茄钟"), _KO(self.lang, f"{nxt} {mins}분", f"{nxt} {mins} 分钟"), False)
        if self.state.alarm_sound == "speaker":
            self.play("chime")

    def _advance_pomo(self, now: float, keep_running: bool, completed: bool = False) -> None:
        p = self.pomo
        every = self.state.pomo[3]
        if p.phase == "focus":       # 집중을 다 채웠을 때만 긴 쉬기 차례를 센다 (→로 건너뛰면 짧은 쉬기)
            p.phase = "long" if completed and p.done % every == 0 else "short"
        else:
            p.phase = "focus"
        p.left = None
        p.end = now + self.pomo_len(p.phase) if keep_running else None

    def pomo_toggle(self, now: float) -> bool:
        with self._lock:
            p = self.pomo
            if p.end is not None:
                p.left, p.end = max(0.0, p.end - now), None
                return False
            p.end = now + self.pomo_left(now)
            return True

    def pomo_next(self, now: float) -> None:
        with self._lock:
            self._advance_pomo(now, keep_running=self.pomo.end is not None)

    def pomo_reset(self) -> None:
        with self._lock:
            done, day = self.pomo.done, self.pomo.day
            self.pomo = Pomodoro(done=done, day=day)

    # ── 상태 (화면 위 아이콘, 터미널) ──
    def status(self, now: float) -> dict:
        with self._lock:
            return {"ring": self.ring.kind if self.ring else None,
                    "timer": self.timer.running(), "stopwatch": self.sw.start is not None,
                    "pomodoro": self.pomo.running(), "snooze": self.snooze_at is not None,
                    "alarm": any(valid_alarm(a) and a["on"] for a in self.state.alarms)}

    def next_alarm(self, wall: datetime) -> tuple[int, datetime] | None:
        best = None
        for i, a in enumerate(self.state.alarms[:MAX_ALARMS]):
            if not valid_alarm(a):
                continue
            t = next_alarm_dt(a, wall)
            if t is not None and (best is None or t < best[1]):
                best = (i, t)
        return best
