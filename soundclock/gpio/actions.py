"""동작(action) 말과 실행, 장면 실행.

동작 말 (1단계): gpio:<이름>:<값>, scene:<이름>, open:<앱 id>, lcd:home|menu|back|next|prev,
theme:next|prev|<0~6>, notify:<제목>[|본문]. 나머지(key·timer·media 등)는 다음 단계에서 붙는다.
터미널 `do`는 run:을 받지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..appids import APP_IDS
from .spec import NAME_RE, parse_value

ACTION_KINDS = ("gpio", "scene", "open", "lcd", "theme", "notify")
LATER_KINDS = ("key", "timer", "stopwatch", "metronome", "alarm", "counter", "sound", "media",
               "volume", "record", "morse")
LCD_CMDS = ("home", "menu", "back", "next", "prev")


@dataclass(frozen=True)
class Action:
    kind: str
    arg: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.arg}"


def parse_action(text, allow_run: bool = False) -> Action:
    """틀리면 ValueError(사람이 읽을 문장)."""
    if not isinstance(text, str) or ":" not in text:
        raise ValueError(f"동작은 '종류:내용' 모양이어야 해요: {text!r}")
    kind, arg = text.split(":", 1)
    kind = kind.strip().lower()
    arg = arg.strip()
    if kind == "run":
        if not allow_run:
            raise ValueError("run: 동작은 여기서 받지 않아요")
        return Action(kind, arg)
    if kind in LATER_KINDS:
        raise ValueError(f"'{kind}:' 동작은 다음 단계에서 돼요")
    if kind not in ACTION_KINDS:
        raise ValueError(f"모르는 동작이에요: {kind}:")
    if kind == "gpio":
        name, _, value = arg.partition(":")
        if not name or not value:
            raise ValueError("gpio 동작은 gpio:<이름>:<값> 모양이에요")
        if value == "blink":
            raise ValueError("blink는 깜빡이 앱과 함께 다음 단계에서 돼요")
        try:
            parse_value(value)
        except ValueError:
            raise ValueError(f"모르는 값이에요: {value}") from None
    elif kind == "scene":
        if not NAME_RE.match(arg):
            raise ValueError(f"장면 이름이 잘못됐어요: {arg!r}")
    elif kind == "open":
        if arg not in APP_IDS and arg != "home" and arg != "menu":
            raise ValueError(f"모르는 앱이에요: {arg!r}")
    elif kind == "lcd":
        if arg not in LCD_CMDS:
            raise ValueError(f"lcd: 뒤에는 {'·'.join(LCD_CMDS)} 중 하나를 써요")
    elif kind == "theme":
        if arg not in ("next", "prev") and not (arg.isdigit() and 0 <= int(arg) <= 6):
            raise ValueError("theme: 뒤에는 next·prev·0~6을 써요")
    elif kind == "notify":
        if not arg:
            raise ValueError("notify: 뒤에 제목을 써요")
    return Action(kind, arg)


class SceneRunner:
    """장면을 실행한다. fade_s가 있으면 pwm 핀을 서서히 바꾼다 (중간 단계는 사건 없이)."""

    def __init__(self, gpio, scenes: tuple = ()):
        self.gpio = gpio
        self.scenes = {s.name: s for s in scenes}
        self._fades: dict[str, tuple[float, float, float, float, str]] = {}   # 핀 → (a, b, t0, t1, 출처)
        self.last_run: tuple[str, float] | None = None

    def names(self) -> list[str]:
        return list(self.scenes)

    def run(self, name: str, source: str = "scene", now: float = 0.0) -> str | None:
        sc = self.scenes.get(name)
        if sc is None:
            return f"'{name}' 장면이 없어요"
        if self.gpio is None:
            return "GPIO가 없어요"
        problems = []
        for pin, value in sc.pins:
            spec = self.gpio.spec(pin)
            if spec is None:
                problems.append(pin)
                continue
            self._fades.pop(pin, None)
            if sc.fade_s > 0 and spec.mode == "pwm":
                kind, arg = parse_value(value)
                cur = self.gpio.level(pin)
                if kind == "pct":
                    target = arg
                elif kind == "on":
                    target = 1.0
                elif kind == "off":
                    target = 0.0
                else:
                    target = None
                if target is not None and abs(target - cur) > 1e-6:
                    self._fades[pin] = (cur, target, now, now + sc.fade_s, source)
                    continue
            err = self.gpio.set(pin, value, source, now)
            if err:
                problems.append(pin)
        self.last_run = (name, now)
        return f"못 바꾼 핀: {', '.join(problems)}" if problems else None

    @property
    def fading(self) -> bool:
        return bool(self._fades)

    def tick(self, now: float) -> None:
        for pin, (a, b, t0, t1, source) in list(self._fades.items()):
            k = 1.0 if now >= t1 else max(0.0, (now - t0) / (t1 - t0))
            pct = round((a + (b - a) * k) * 100)
            if k >= 1.0:
                del self._fades[pin]
                self.gpio.set(pin, f"{round(b * 100)}%", source, now)
            else:
                self.gpio.set(pin, f"{pct}%", source, now, quiet=True)


class ActionRunner:
    """동작 하나를 실행한다. ui(cmd)는 LCD 쪽 명령(open:·lcd:·theme:)을 App 대기열로 넘긴다."""

    def __init__(self, gpio=None, scenes: SceneRunner | None = None,
                 ui: Callable[[str], None] | None = None,
                 notify: Callable[[str, str], None] | None = None):
        self.gpio = gpio
        self.scenes = scenes
        self.ui = ui or (lambda cmd: None)
        self.notify = notify or (lambda title, body: None)

    def run(self, action, source: str, now: float = 0.0) -> str | None:
        if isinstance(action, str):
            try:
                action = parse_action(action)
            except ValueError as e:
                return str(e)
        k, arg = action.kind, action.arg
        if k == "gpio":
            if self.gpio is None:
                return "GPIO가 없어요"
            name, _, value = arg.partition(":")
            return self.gpio.set(name, value, source, now)
        if k == "scene":
            if self.scenes is None:
                return "장면이 없어요"
            return self.scenes.run(arg, source, now)
        if k in ("open", "lcd", "theme"):
            self.ui(f"{k}:{arg}")
            return None
        if k == "notify":
            title, _, body = arg.partition("|")
            self.notify(title, body)
            return None
        return f"여기서는 할 수 없는 동작이에요: {action}"
