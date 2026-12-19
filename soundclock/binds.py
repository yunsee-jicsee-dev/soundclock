"""동작 연결: "언제(when) → 무엇을(do)".

config.toml의 [[bind]]와 LCD에서 만든 연결(상태 파일 binds)이 같은 엔진에서 돈다.
- fire(trigger): 소리·버튼 같은 사건이 정해진 말("note:C", "clap:2", "pin:door:press" …)로 들어온다.
- tick(): 길게 누르기, N초 넘게 켜짐/꺼짐, 온도를 본다 (서비스 스레드 20Hz).
- on_minute(): 시각 연결과 매시 정각.
- update_loud(): 큰 소리.
어느 스레드에서 불러도 된다 (잠금 하나).

끝이 있는 조건(오래 켜짐·온도·큰 소리·연결 끊김/붙음·알람/타이머 울림, 고르면 누름)은 조건이 끝날 때
그 연결이 바꾼 핀을 원래 값으로 돌린다 (revert). 그사이 사람이나 다른 규칙이 그 핀을 바꿨으면 손대지 않고,
같은 핀을 여러 연결이 잡고 있으면 마지막 연결이 끝날 때 돌린다.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .gpio.actions import Action, parse_action

NOTE_NATURALS = ("C", "D", "E", "F", "G", "A", "B")
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
DOREMI = {"도": "C", "레": "D", "미": "E", "파": "F", "솔": "G", "라": "A", "시": "B"}
SOUND_KINDS = ("note", "melody", "clap", "knock", "morse", "loud")
PIN_EVENTS = ("press", "release", "long")
PIN_HOLDS = ("on_for", "off_for")
WORD_KINDS = ("alarm", "timer", "hour", "start")
MAX_LCD_BINDS = 20
LOUD_REST_S = 10.0
TEMP_HYST = 2.0
TEMP_EVERY_S = 2.0
LONG_S = 1.0
LOUD_END_S = 5.0          # 큰 소리 연결: 마지막 큰 소리 뒤 이만큼 조용하면 끝
END_PREFIX = "end:"       # 시계가 알리는 끝 ("end:alarm", "end:timer")

# 연결에서 생긴 핀 사건의 출처
SOURCE_OF = {"note": "note", "melody": "melody", "clap": "clap", "knock": "knock", "morse": "morse",
             "pin": "button", "time": "schedule", "alarm": "alarm", "zero": "zero",
             "usb": "net", "lan": "net", "wifi": "net", "net": "net"}
# 연결·네트워크 사건 (4단계): 종류 → 될 수 있는 말
LINK_EVENTS = {"zero": ("online", "offline"), "usb": ("added", "removed"), "lan": ("up", "down"),
               "wifi": ("up", "down"), "net": ("online", "offline")}
# 제로가 여러 대면 (3.3): 제로 1은 예전 그대로 "zero:online", 제로 2~4는 "zero2:online"…
ZERO_KINDS = ("zero", "zero2", "zero3", "zero4")
for _k in ZERO_KINDS[1:]:
    LINK_EVENTS[_k] = ("online", "offline")
    SOURCE_OF[_k] = "zero"

_NAME_RE = re.compile(r"^(zero[2-4]?\.)?[a-z][a-z0-9_]{0,15}$")
_WORD_RE = re.compile(r"^[A-Z0-9]{1,16}$")


def end_key(w: "When") -> str | None:
    """이 조건이 끝났다고 알려 주는 사건 말. 따로 살펴서 끝을 아는 조건(오래 켜짐·온도·큰 소리)과
    끝이 없는 조건은 None."""
    if w.kind == "pin" and w.event in ("press", "long"):
        return f"pin:{w.pin}:release"
    if w.kind in LINK_EVENTS:
        a, b = LINK_EVENTS[w.kind]
        return f"{w.kind}:{b if w.arg == a else a}"
    if w.kind in ("alarm", "timer"):
        return END_PREFIX + w.kind
    return None


def has_end(w: "When") -> bool:
    """조건이 '이어지다가 끝나는' 것인지 (되돌리기를 고를 수 있는지)."""
    if w.kind == "pin":
        return w.event in ("press", "long", "on_for", "off_for")
    return w.kind in ("temp", "loud", "alarm", "timer") or w.kind in LINK_EVENTS


def default_revert(w: "When") -> bool:
    """기본은 끝나면 되돌리기. 누름·길게는 원래처럼 켜 둔다 (고르면 뗄 때 되돌리기)."""
    return has_end(w) and not (w.kind == "pin" and w.event in ("press", "long"))


def note_name(tok: str) -> str:
    """'c', 'C#', '도', '도#' → 'C', 'C#'. 틀리면 ValueError."""
    t = tok.strip()
    sharp = t.endswith("#")
    base = t[:-1] if sharp else t
    base = DOREMI.get(base, base.upper())
    name = base + ("#" if sharp else "")
    if name not in NOTE_NAMES:
        raise ValueError(f"모르는 음이에요: {tok!r}")
    return name


def parse_melody(text: str) -> tuple[str, ...]:
    toks = [x for x in re.split(r"[\s\-]+", text.strip()) if x]
    if len(toks) == 1 and len(toks[0]) > 2 and all(ch in DOREMI or ch == "#" for ch in toks[0]):
        toks = re.findall(r"[도레미파솔라시]#?", toks[0])         # "도미솔"
    notes = tuple(note_name(t) for t in toks)
    if not 2 <= len(notes) <= 5:
        raise ValueError("멜로디는 음 2~5개예요")
    return notes


@dataclass(frozen=True)
class When:
    kind: str
    arg: str = ""              # 정규화한 나머지 (note "C", melody "C E G", clap "2" …)
    pin: str = ""
    event: str = ""            # press·release·long·on_for·off_for
    secs: float = 0.0
    op: str = ""               # temp: > <
    num: float = 0.0           # temp·loud 기준
    hh: int = 0
    mm: int = 0
    days: tuple = ()           # 1=월 … 7=일, 빈 것 = 매일

    @property
    def key(self) -> str:
        """fire()에서 맞춰 보는 말."""
        if self.kind in WORD_KINDS:
            return self.kind
        return f"{self.kind}:{self.arg}"

    @property
    def is_sound(self) -> bool:
        return self.kind in SOUND_KINDS


def parse_when(text) -> When:
    """틀리면 ValueError(사람이 읽을 문장)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("when이 비어 있어요")
    t = text.strip()
    if t.lower() in WORD_KINDS:
        return When(t.lower())
    kind, _, arg = t.partition(":")
    kind = kind.strip().lower()
    arg = arg.strip()
    if kind == "note":
        n = note_name(arg)
        if n not in NOTE_NATURALS:
            raise ValueError("note: 뒤에는 도~시(C~B) 중 하나를 써요")
        return When("note", n)
    if kind == "melody":
        return When("melody", " ".join(parse_melody(arg)))
    if kind == "clap":
        if arg not in ("2", "3"):
            raise ValueError("clap: 뒤에는 2나 3을 써요")
        return When("clap", arg)
    if kind == "knock":
        if arg not in ("1", "2", "3"):
            raise ValueError("knock: 뒤에는 1~3을 써요")
        return When("knock", arg)
    if kind == "morse":
        w = arg.upper()
        if not _WORD_RE.match(w):
            raise ValueError("morse: 뒤에는 영문·숫자 16자까지 써요")
        return When("morse", w)
    if kind in LINK_EVENTS:
        if arg not in LINK_EVENTS[kind]:
            a, b = LINK_EVENTS[kind]
            raise ValueError(f"{kind}: 뒤에는 {a}이나 {b}를 써요")
        return When(kind, arg)
    if kind == "pin":
        parts = arg.split(":")
        if len(parts) < 2 or not _NAME_RE.match(parts[0]):
            raise ValueError("pin 연결은 pin:<이름>:press 모양이에요")
        name, ev = parts[0], parts[1]
        if ev in PIN_EVENTS and len(parts) == 2:
            return When("pin", f"{name}:{ev}", pin=name, event=ev)
        if ev in PIN_HOLDS and len(parts) == 3 and parts[2].isdigit() and 1 <= int(parts[2]) <= 86400:
            return When("pin", f"{name}:{ev}:{int(parts[2])}", pin=name, event=ev, secs=float(parts[2]))
        raise ValueError("pin: 뒤에는 press·release·long 또는 on_for:<초>·off_for:<초>를 써요")
    if kind == "time":
        m = re.match(r"^(\d{1,2}):(\d{2})(?::([1-7]{1,7}))?$", arg)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError("time: 뒤에는 HH:MM[:요일숫자]를 써요 (요일 1=월 … 7=일)")
        days = tuple(sorted({int(c) for c in m.group(3)})) if m.group(3) else ()
        hh, mm = int(m.group(1)), int(m.group(2))
        tail = f":{''.join(map(str, days))}" if days else ""
        return When("time", f"{hh:02d}:{mm:02d}{tail}", hh=hh, mm=mm, days=days)
    if kind == "temp":
        m = re.match(r"^([<>])\s*(\d{2,3})$", arg)
        if not m or not 20 <= int(m.group(2)) <= 100:
            raise ValueError("temp: 뒤에는 >75나 <50처럼 20~100을 써요")
        return When("temp", f"{m.group(1)}{int(m.group(2))}", op=m.group(1), num=float(m.group(2)))
    if kind == "loud":
        m = re.match(r"^(-?\d{1,2})$", arg)
        if not m or not -60 <= int(m.group(1)) <= 0:
            raise ValueError("loud: 뒤에는 -60~0(dBFS)을 써요")
        return When("loud", str(int(m.group(1))), num=float(m.group(1)))
    raise ValueError(f"모르는 when이에요: {kind}")


@dataclass
class Bind:
    when: When
    actions: tuple
    label: str = ""
    cooldown: float = 1.0
    enabled: bool = True
    origin: str = "lcd"          # lcd · config
    index: int = 0               # 그 목록에서 몇 번째
    revert: bool | None = None   # 끝나면 되돌리기 (None = 조건 종류의 기본)
    last_fired: float | None = None     # monotonic
    last_wall: float | None = None
    last_error: str = ""
    count: int = 0
    _armed: bool = True                 # temp·loud·on_for 다시 울릴 수 있는지
    _mark: float | None = None          # on_for: 이미 울린 켜짐의 시작 시각

    @property
    def do_text(self) -> str:
        return ", ".join(str(a) for a in self.actions)

    @property
    def uid(self) -> str:
        """다시 읽어도 같은 연결임을 알아보는 열쇠."""
        return f"{self.origin}|{self.when.key}|{self.do_text}"

    @property
    def reverts(self) -> bool:
        if not has_end(self.when):
            return False
        return default_revert(self.when) if self.revert is None else self.revert


def _parse_one(raw, origin: str, index: int, allow_run: bool, warns: list[str]) -> Bind | None:
    where = f"[[bind]] {index + 1}번째" if origin == "config" else f"LCD 연결 {index + 1}번째"
    if not isinstance(raw, dict):
        warns.append(f"{where}는 표여야 해서 빼요.")
        return None
    try:
        when = parse_when(raw.get("when"))
    except ValueError as e:
        warns.append(f"{where}: {e}. 이 연결을 빼요.")
        return None
    do = raw.get("do")
    items = do if isinstance(do, list) else [do]
    actions = []
    for d in items:
        try:
            actions.append(parse_action(d, allow_run=allow_run))
        except ValueError as e:
            warns.append(f"{where}: {e}. 이 연결을 빼요.")
            return None
    if not actions:
        warns.append(f"{where}: do가 비어 있어서 빼요.")
        return None
    label = raw.get("label", "")
    if not isinstance(label, str) or len(label) > 16:
        warns.append(f"{where}: label이 잘못돼서 비워요.")
        label = ""
    cd = raw.get("cooldown", 1.0)
    if isinstance(cd, bool) or not isinstance(cd, (int, float)) or not 0 <= cd <= 3600:
        warns.append(f"{where}: cooldown은 0~3600초라서 1.0을 써요.")
        cd = 1.0
    en = raw.get("enabled", True)
    if not isinstance(en, bool):
        warns.append(f"{where}: enabled는 true/false라서 true를 써요.")
        en = True
    rv = raw.get("revert")
    if rv is not None and not isinstance(rv, bool):
        warns.append(f"{where}: revert는 true/false라서 기본값을 써요.")
        rv = None
    for key in raw:
        if key not in ("when", "do", "label", "cooldown", "enabled", "revert"):
            warns.append(f"{where}에 모르는 항목 '{key}'가 있어서 무시해요.")
    return Bind(when, tuple(actions), label, float(cd), en, origin, index, rv)


def parse_binds(raw_list, origin: str, warns: list[str]) -> list[Bind]:
    """config는 run:을 받고, LCD 연결은 받지 않는다."""
    if raw_list is None:
        return []
    if not isinstance(raw_list, (list, tuple)):
        warns.append("[[bind]]는 표 목록이어야 해요. 연결 없이 시작해요.")
        return []
    allow_run = origin == "config"
    limit = len(raw_list) if origin == "config" else MAX_LCD_BINDS
    out = []
    for i, raw in enumerate(list(raw_list)[:limit]):
        b = _parse_one(raw, origin, i, allow_run, warns)
        if b is not None:
            out.append(b)
    return out


@dataclass
class _Held:
    since: float
    long_done: bool = False


@dataclass
class _PinHold:
    """연결들이 잡고 있는 핀 하나: 처음 잡기 전 값과, 잡은 연결들 (뒤가 마지막)."""
    base: str                    # 되돌릴 값 말 ("off", "30%", "45deg" …)
    base_text: str               # 그때 보이던 값 ("0", "30%" …)
    stack: list = field(default_factory=list)   # (uid, 바꾼 뒤 보이는 값, 바꾼 뒤 값 말)


class BindEngine:
    def __init__(self, runner, *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, gpio=None,
                 sound_blocked: Callable[[], bool] | None = None,
                 read_temp: Callable[[], float | None] | None = None,
                 on_fire: Callable[[Bind, str | None], None] | None = None,
                 long_s: float = LONG_S):
        self.runner = runner
        self.clock, self.wall = clock, wall
        self.gpio = gpio
        self.sound_blocked = sound_blocked or (lambda: False)
        self.read_temp = read_temp or (lambda: None)
        self.on_fire = on_fire or (lambda b, err: None)
        self.long_s = long_s
        self.binds: list[Bind] = []
        self.warnings: list[str] = []
        self._lock = threading.RLock()
        self._held: dict[str, _Held] = {}
        self._next_temp = 0.0
        self.temp: float | None = None
        self._active: dict[str, Bind] = {}         # 조건이 이어지는 중인 되돌릴 연결 (uid → 연결)
        self._holds: dict[str, _PinHold] = {}      # 핀 → 잡힌 상태
        self._loud_at: dict[str, float] = {}       # uid → 마지막 큰 소리

    # ── 목록 ──
    def set_binds(self, config_raw=(), lcd_raw=()) -> list[str]:
        warns: list[str] = []
        binds = parse_binds(list(config_raw or ()), "config", warns) + parse_binds(list(lcd_raw or ()), "lcd", warns)
        with self._lock:
            old = {b.uid: b for b in self.binds}
            for b in binds:                         # 다시 읽어도 마지막 실행 기록과 조건 상태는 남긴다
                prev = old.get(b.uid)
                if prev is not None:
                    b.last_fired, b.last_wall, b.count = prev.last_fired, prev.last_wall, prev.count
                    b._armed, b._mark = prev._armed, prev._mark
            self.binds = binds
            by_uid = {b.uid: b for b in binds}
            now = self.clock()
            for uid, ab in list(self._active.items()):
                nb = by_uid.get(uid)
                if nb is None or not nb.enabled:
                    self._end(ab, now)              # 지우거나 끈 연결이 잡고 있던 핀은 돌려놓는다
                elif not nb.reverts:
                    self._forget(uid)               # "그대로"로 바꿨으면 지금 값을 둔다
                else:
                    self._active[uid] = nb
        self.warnings = warns
        return warns

    def lcd_binds(self) -> list[Bind]:
        return [b for b in self.binds if b.origin == "lcd"]

    def active(self, b: Bind) -> bool:
        """조건이 이어지는 중이라 끝나면 되돌릴 연결인지 (목록 표시용)."""
        return b.uid in self._active

    # ── 실행 ──
    def _touched(self, b: Bind) -> list[str]:
        """되돌릴 수 있는 핀: gpio 동작(잠깐 켜기 빼고)과 장면의 핀."""
        if self.gpio is None:
            return []
        out: list[str] = []
        scenes = getattr(getattr(self.runner, "scenes", None), "scenes", {}) or {}
        for a in b.actions:
            if a.kind == "gpio":
                name, _, value = a.arg.partition(":")
                if not value.strip().lower().startswith("pulse"):
                    out.append(name)
            elif a.kind == "scene" and a.arg in scenes:
                out += [pin for pin, _ in scenes[a.arg].pins]
        return [n for n in dict.fromkeys(out) if n in getattr(self.gpio, "pins", {})]

    def _run(self, b: Bind, now: float, manual: bool = False, hold: bool = False) -> str | None:
        source = SOURCE_OF.get(b.when.kind, "bind") if not manual else "lcd"
        pins = self._touched(b) if (hold and b.reverts) else []
        for pin in pins:                            # 바꾸기 전 값을 적어 둔다
            cur = self.gpio.value(pin)
            h = self._holds.get(pin)
            if h is not None and h.stack and h.stack[-1][1] != cur:
                h = None                            # 그사이 누가 바꿨다 → 지금 값이 새 기준
            if h is None:
                self._holds[pin] = _PinHold(self.gpio.state_value(pin), cur)
        errs = []
        for a in b.actions:
            err = self.runner.run(a, source, now, allow_run=b.origin == "config")
            if err:
                errs.append(err)
        if pins:
            fades = getattr(getattr(self.runner, "scenes", None), "_fades", {}) or {}
            for pin in pins:
                if pin in fades:                    # 서서히 바뀌는 장면은 다 바뀐 뒤 값으로
                    after = f"{round(fades[pin][1] * 100)}%"
                    text = after
                else:
                    after, text = self.gpio.state_value(pin), self.gpio.value(pin)
                h = self._holds[pin]
                h.stack = [x for x in h.stack if x[0] != b.uid] + [(b.uid, text, after)]
            self._active[b.uid] = b
        b.last_fired, b.last_wall = now, self.wall()
        b.count += 1
        b.last_error = errs[0] if errs else ""
        try:
            self.on_fire(b, b.last_error or None)
        except Exception:
            pass
        return b.last_error or None

    def _forget(self, uid: str) -> None:
        self._active.pop(uid, None)
        self._loud_at.pop(uid, None)
        for pin, h in list(self._holds.items()):
            h.stack = [x for x in h.stack if x[0] != uid]
            if not h.stack:
                del self._holds[pin]

    def _end(self, b: Bind, now: float) -> None:
        """조건이 끝났다: 이 연결이 잡고 있던 핀을 돌려놓는다 (잠금 안에서)."""
        uid = b.uid
        if self._active.pop(uid, None) is None:
            return
        self._loud_at.pop(uid, None)
        source = SOURCE_OF.get(b.when.kind, "bind")
        for pin, h in list(self._holds.items()):
            if not any(x[0] == uid for x in h.stack):
                continue
            top = h.stack[-1][1]
            h.stack = [x for x in h.stack if x[0] != uid]
            try:
                cur = self.gpio.value(pin)
            except KeyError:
                del self._holds[pin]
                continue
            if cur != top:                          # 사람이나 다른 규칙이 바꿨다 → 그대로 둔다
                del self._holds[pin]
                continue
            if h.stack:
                want, want_text = h.stack[-1][2], h.stack[-1][1]
            else:
                want, want_text = h.base, h.base_text
                del self._holds[pin]
            if want_text != cur:
                self.gpio.set(pin, want, source, now)

    def _ready(self, b: Bind, now: float) -> bool:
        if not b.enabled:
            return False
        if b.when.is_sound and self.sound_blocked():
            return False
        return b.last_fired is None or now - b.last_fired >= b.cooldown

    def fire(self, trigger: str, now: float | None = None) -> int:
        """trigger와 맞는 연결을 실행한다. 실행한 수를 돌려준다.
        이 사건이 어떤 조건의 끝이면 (예: net:online은 net:offline의 끝) 그 연결을 먼저 되돌린다."""
        now = self.clock() if now is None else now
        n = 0
        with self._lock:
            for b in list(self._active.values()):
                if end_key(b.when) == trigger:
                    self._end(b, now)
            if trigger.startswith(END_PREFIX):
                return 0
            for b in self.binds:
                if b.when.key == trigger and self._ready(b, now):
                    self._run(b, now, hold=True)
                    n += 1
        return n

    def run_now(self, b: Bind, now: float | None = None) -> str | None:
        """연결 목록에서 시험으로 한 번 (쉬는 시간·켜짐 무시, 되돌리기 없음)."""
        with self._lock:
            return self._run(b, self.clock() if now is None else now, manual=True)

    # ── 핀 ──
    def on_pin_event(self, ev) -> None:
        """핀 사건(서비스 스레드). 입력 핀이 눌리고 놓일 때."""
        if ev.kind != "change" or self.gpio is None:
            return
        spec = self.gpio.spec(ev.name)
        if spec is None or spec.mode != "in" or ev.on_before == ev.on_after:
            return
        if ev.on_after:
            self._held[ev.name] = _Held(ev.mono)
            self.fire(f"pin:{ev.name}:press", ev.mono)
        else:
            self._held.pop(ev.name, None)
            self.fire(f"pin:{ev.name}:release", ev.mono)

    def tick(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        for name, h in list(self._held.items()):
            if not h.long_done and now - h.since >= self.long_s:
                h.long_done = True
                self.fire(f"pin:{name}:long", now)
        with self._lock:
            binds = list(self.binds)
        holds = [b for b in binds if b.when.kind == "pin" and b.when.event in PIN_HOLDS]
        if holds and self.gpio is not None:
            for b in holds:
                name = b.when.pin
                if name not in self.gpio.pins:
                    continue
                on = self.gpio.is_on(name)
                since = self.gpio.on_since(name)
                want_on = b.when.event == "on_for"
                if b.uid in self._active and (on != want_on or b._mark != since):
                    with self._lock:
                        self._end(b, now)           # 다시 꺼졌다(켜졌다) → 끝
                if on == want_on and now - since >= b.when.secs and b._mark != since:
                    b._mark = since
                    with self._lock:
                        if self._ready(b, now):
                            self._run(b, now, hold=True)
        with self._lock:
            for uid, b in list(self._active.items()):
                if b.when.kind == "loud" and now - self._loud_at.get(uid, now) >= LOUD_END_S:
                    self._end(b, now)
        temps = [b for b in binds if b.when.kind == "temp"]
        if temps and now >= self._next_temp:
            self._next_temp = now + TEMP_EVERY_S
            try:
                self.temp = self.read_temp()
            except Exception:
                self.temp = None
            if self.temp is not None:
                self.update_temp(self.temp, now)

    def update_temp(self, c: float, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        with self._lock:
            for b in self.binds:
                if b.when.kind != "temp":
                    continue
                over = c > b.when.num if b.when.op == ">" else c < b.when.num
                back = c < b.when.num - TEMP_HYST if b.when.op == ">" else c > b.when.num + TEMP_HYST
                if over and b._armed:
                    b._armed = False
                    if self._ready(b, now):
                        self._run(b, now, hold=True)
                elif back:
                    b._armed = True
                    if b.uid in self._active:
                        self._end(b, now)

    def update_loud(self, dbfs: float, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        with self._lock:
            for b in self.binds:
                if b.when.kind != "loud" or dbfs < b.when.num:
                    continue
                if b.uid in self._active:
                    self._loud_at[b.uid] = now      # 아직 시끄럽다 → 끝을 미룬다
                if b.last_fired is not None and now - b.last_fired < max(LOUD_REST_S, b.cooldown):
                    continue
                if self._ready(b, now):
                    self._run(b, now, hold=True)
                    if b.uid in self._active:
                        self._loud_at[b.uid] = now

    def on_minute(self, minute) -> None:
        """분이 바뀔 때 (datetime). 시각 연결과 매시 정각."""
        now = self.clock()
        with self._lock:
            for b in self.binds:
                w = b.when
                if w.kind == "time" and w.hh == minute.hour and w.mm == minute.minute \
                        and (not w.days or minute.isoweekday() in w.days) and self._ready(b, now):
                    self._run(b, now)
        if minute.minute == 0:
            self.fire("hour", now)


# ── 사람이 읽는 말 (연결 목록·편집기) ──────────────────────────────────

_KO = {"press": "누름", "release": "뗌", "long": "길게", "on_for": "켜져", "off_for": "꺼져",
       "alarm": "알람", "timer": "타이머 끝", "hour": "매시 정각", "start": "시작할 때",
       "online": "연결됨", "offline": "끊김"}
_ZH = {"press": "按下", "release": "松开", "long": "长按", "on_for": "开着", "off_for": "关着",
       "alarm": "闹钟", "timer": "计时结束", "hour": "整点", "start": "启动时",
       "online": "已连接", "offline": "断开"}
LINK_TEXT = {
    "ko": {"zero": {"online": "제로 연결됨", "offline": "제로 끊김"},
           "usb": {"added": "USB 꽂힘", "removed": "USB 뽑힘"},
           "lan": {"up": "랜선 연결됨", "down": "랜선 빠짐"},
           "wifi": {"up": "Wi-Fi 연결됨", "down": "Wi-Fi 끊김"},
           "net": {"online": "인터넷 연결됨", "offline": "인터넷 끊김"}},
    "zh": {"zero": {"online": "Zero 已连接", "offline": "Zero 断开"},
           "usb": {"added": "USB 插入", "removed": "USB 拔出"},
           "lan": {"up": "网线已连接", "down": "网线断开"},
           "wifi": {"up": "Wi-Fi 已连接", "down": "Wi-Fi 断开"},
           "net": {"online": "网络已连通", "offline": "网络断开"}},
}
for _n in (2, 3, 4):
    LINK_TEXT["ko"][f"zero{_n}"] = {"online": f"제로 {_n} 연결됨", "offline": f"제로 {_n} 끊김"}
    LINK_TEXT["zh"][f"zero{_n}"] = {"online": f"Zero {_n} 已连接", "offline": f"Zero {_n} 断开"}
SOLFEGE = {"ko": dict(zip(NOTE_NATURALS, ("도", "레", "미", "파", "솔", "라", "시"))),
           "zh": dict(zip(NOTE_NATURALS, ("Do", "Re", "Mi", "Fa", "Sol", "La", "Si")))}


def short_secs(s: float, lang: str) -> str:
    s = int(s)
    if s % 3600 == 0:
        return f"{s // 3600}{'小时' if lang == 'zh' else '시간'}"
    if s % 60 == 0:
        return f"{s // 60}{'分' if lang == 'zh' else '분'}"
    return f"{s}{'秒' if lang == 'zh' else '초'}"


def note_text(n: str, lang: str) -> str:
    sol = SOLFEGE.get(lang, SOLFEGE["ko"])
    return sol.get(n[0], n[0]) + ("#" if n.endswith("#") else "")


def when_text(w: When, lang: str, pin_title: Callable[[str], str] = lambda n: n) -> str:
    zh = lang == "zh"
    d = _ZH if zh else _KO
    k = w.kind
    if k in WORD_KINDS:
        return d[k]
    if k == "note":
        return ("音 " if zh else "음 ") + note_text(w.arg, lang)
    if k == "melody":
        return " ".join(note_text(n, lang) for n in w.arg.split())
    if k == "clap":
        return f"拍手 {w.arg} 次" if zh else f"박수 {w.arg}번"
    if k == "knock":
        return f"暗号 {w.arg}" if zh else f"비밀 박자 {w.arg}"
    if k == "morse":
        return ("摩尔斯 " if zh else "모스 ") + w.arg
    if k in LINK_EVENTS:
        return LINK_TEXT["zh" if zh else "ko"][k][w.arg]
    if k == "pin":
        t = pin_title(w.pin)
        if w.event in PIN_HOLDS:
            return f"{t} {d[w.event]} {short_secs(w.secs, lang)}"
        return f"{t} {d[w.event]}"
    if k == "time":
        return f"{w.hh:02d}:{w.mm:02d}" + (" " + days_text(w.days, lang) if w.days else "")
    if k == "temp":
        return f"CPU {w.op}{w.num:g}°C"
    if k == "loud":
        return (f"大声 >{w.num:g}dB" if zh else f"큰 소리 >{w.num:g}dB")
    return w.key


DAY_KO = "월화수목금토일"
DAY_ZH = "一二三四五六日"


def days_text(days: tuple, lang: str) -> str:
    zh = lang == "zh"
    if not days or len(days) == 7:
        return "每天" if zh else "매일"
    if tuple(days) == (1, 2, 3, 4, 5):
        return "工作日" if zh else "평일"
    if tuple(days) == (6, 7):
        return "周末" if zh else "주말"
    names = DAY_ZH if zh else DAY_KO
    return "".join(names[i - 1] for i in days)


@dataclass
class _Words:
    on: str
    off: str
    toggle: str
    pulse: str


_ACT_WORDS = {"ko": _Words("켜기", "끄기", "토글", "잠깐"), "zh": _Words("开", "关", "切换", "脉冲")}
_LCD_WORDS = {"ko": {"home": "홈", "menu": "메뉴", "back": "뒤로", "next": "다음 화면", "prev": "이전 화면"},
              "zh": {"home": "主页", "menu": "菜单", "back": "返回", "next": "下一页", "prev": "上一页"}}


def action_text(a: Action, lang: str, pin_title: Callable[[str], str] = lambda n: n,
                scene_title: Callable[[str], str] = lambda n: n) -> str:
    zh = lang == "zh"
    k, arg = a.kind, a.arg
    if k == "gpio":
        name, _, value = arg.partition(":")
        wd = _ACT_WORDS["zh" if zh else "ko"]
        v = {"on": wd.on, "off": wd.off, "toggle": wd.toggle}.get(value)
        if v is None:
            v = wd.pulse if value.startswith("pulse") else value
        return f"{pin_title(name)} {v}"
    if k == "scene":
        return ("场景 " if zh else "장면 ") + scene_title(arg)
    if k == "open":
        from . import appids
        return ("打开 " if zh else "열기 ") + appids.title(arg, lang)
    if k == "lcd":
        return _LCD_WORDS["zh" if zh else "ko"].get(arg, arg)
    if k == "theme":
        return ("主题 " if zh else "테마 ") + {"next": "▶", "prev": "◀"}.get(arg, arg)
    if k == "notify":
        return ("通知 " if zh else "알림 ") + arg.split("|")[0]
    if k == "key":
        return ("按键 " if zh else "키 ") + arg
    if k == "timer":
        return f"计时 {arg}分" if zh else f"타이머 {arg}분"
    if k == "stopwatch":
        words = {"toggle": ("시작/멈춤", "开始/停止"), "start": ("시작", "开始"), "stop": ("멈춤", "停止"),
                 "reset": ("처음으로", "重置")}.get(arg, (arg, arg))
        return ("秒表 " if zh else "스톱워치 ") + words[1 if zh else 0]
    if k == "alarm":
        return ("闹钟 " if zh else "알람 ") + {"stop": ("끄기", "关闭"), "snooze": ("다시 울림", "稍后")}.get(arg, (arg, arg))[1 if zh else 0]
    if k == "sound":
        return ("发声 " if zh else "소리 ") + {"beep": ("삐", "哔"), "chime": ("차임", "钟声"),
                                              "click": ("딸깍", "咔")}.get(arg, (arg, arg))[1 if zh else 0]
    if k == "morse":
        return ("摩尔斯 " if zh else "모스 ") + arg
    return str(a)
