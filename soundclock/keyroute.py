"""키 라우팅 상태기계 (순수 로직, 하드웨어 없음).

비조작 모드: 모든 키를 그대로 둔다(PASS). 토글 키 누름만 "toggle" 명령.
LCD 조작 모드: 키보드를 독점(grab)한 상태라, 방향키·Enter·Esc·토글 키는 LCD가 먹고(CONSUME),
나머지는 가상 키보드로 다시 내보낸다(FORWARD).
글자 입력(text_mode, Wi-Fi 비밀번호 칸 등): 글자·숫자·기호는 "char:<글자>", Backspace는 "bksp"가 되고,
아무 키도 바탕 화면으로 나가지 않는다 (비밀번호가 다른 창에 찍히지 않게). 영문 US 배열 기준.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

ARROWS = {"KEY_LEFT": "left", "KEY_RIGHT": "right", "KEY_UP": "up", "KEY_DOWN": "down"}
ENTER_KEYS = ("KEY_ENTER", "KEY_KPENTER")
BACK_KEY = "KEY_ESC"            # 2차: "뒤로" (홈에서는 조작 모드 끝 — 앱이 판단)
EXIT_KEY = BACK_KEY
NUMBER_PAGES = {**{f"KEY_{i}": i - 1 for i in range(1, 10)}, **{f"KEY_KP{i}": i - 1 for i in range(1, 10)}}
ZERO_KEYS = ("KEY_0", "KEY_KP0")
DEL_KEYS = ("KEY_DELETE", "KEY_KPDOT")   # 숫자패드 Del(.)도 같이

# 글자 입력 (US 배열)
LETTERS = {f"KEY_{c}": c.lower() for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
TOP_DIGITS = {f"KEY_{i}": i for i in range(10)}
DIGIT_SHIFT = "!@#$%^&*()"                # 1~9, 0
PUNCT = {"KEY_MINUS": ("-", "_"), "KEY_EQUAL": ("=", "+"), "KEY_LEFTBRACE": ("[", "{"),
         "KEY_RIGHTBRACE": ("]", "}"), "KEY_SEMICOLON": (";", ":"), "KEY_APOSTROPHE": ("'", '"'),
         "KEY_GRAVE": ("`", "~"), "KEY_BACKSLASH": ("\\", "|"), "KEY_COMMA": (",", "<"), "KEY_DOT": (".", ">"),
         "KEY_SLASH": ("/", "?"), "KEY_SPACE": (" ", " ")}
KEYPAD = {**{f"KEY_KP{i}": str(i) for i in range(10)}, "KEY_KPDOT": ".", "KEY_KPMINUS": "-", "KEY_KPPLUS": "+",
          "KEY_KPASTERISK": "*", "KEY_KPSLASH": "/"}
SHIFT_KEYS = ("KEY_LEFTSHIFT", "KEY_RIGHTSHIFT")


@dataclass(frozen=True)
class KeyEvent:
    code: str
    value: int          # 0 뗌, 1 누름, 2 반복
    t: float


class Act(Enum):
    PASS = "pass"
    CONSUME = "consume"
    FORWARD = "forward"


@dataclass(frozen=True)
class Route:
    act: Act
    command: str | None = None     # "toggle", "left", "right", "up", "down", "enter", "back", "zero", "del",
                                   # "page0"~"page8", 방향키 반복은 "up:rep"처럼, 시간 초과는 "exit",
                                   # 글자 입력 중에는 "char:a"·"bksp"


class KeyRouter:
    def __init__(self, toggle_keys: tuple[str, ...], timeout_s: float = 60.0):
        self.toggle_keys = tuple(toggle_keys)
        self.timeout_s = timeout_s
        self.lcd_mode = False
        self.text_mode = False                # 글자 입력 칸이 열려 있음 (앱이 화면마다 정한다)
        self._caps = False
        self._pressed: set[str] = set()       # 지금 눌려 있는 키 (모든 모드)
        self._held_before: set[str] = set()   # 모드에 들어올 때 이미 눌려 있던 키
        self._forwarded: set[str] = set()     # 모드 중 가상 키보드로 누른 키
        self._last_activity = 0.0

    def handle(self, ev: KeyEvent) -> Route:
        if ev.value == 1:
            self._pressed.add(ev.code)
        elif ev.value == 0:
            self._pressed.discard(ev.code)
        if not self.lcd_mode:
            return Route(Act.PASS, "toggle" if ev.code in self.toggle_keys and ev.value == 1 else None)
        if ev.value == 0 and ev.code in self._held_before:
            self._held_before.discard(ev.code)
            return Route(Act.FORWARD)          # 누름은 모드 전에 OS로 갔으니 뗌도 OS로
        if self.text_mode:
            command = self._text_command(ev)
            if command is not None:
                self._last_activity = ev.t
            return Route(Act.CONSUME, command)
        command = self._lcd_command(ev)
        if command is not None or self._is_lcd_key(ev.code):
            if command is not None:
                self._last_activity = ev.t
            return Route(Act.CONSUME, command)
        if ev.value == 1:
            self._forwarded.add(ev.code)
        elif ev.value == 0:
            self._forwarded.discard(ev.code)
        return Route(Act.FORWARD)

    def _is_lcd_key(self, code: str) -> bool:
        return (code in self.toggle_keys or code in ARROWS or code in ENTER_KEYS or code == BACK_KEY
                or code in NUMBER_PAGES or code in ZERO_KEYS or code in DEL_KEYS)

    def _lcd_command(self, ev: KeyEvent) -> str | None:
        if ev.value == 2 and ev.code in ARROWS:
            return f"{ARROWS[ev.code]}:rep"      # 받을지는 화면이 정한다
        if ev.value != 1:
            return None
        if ev.code in self.toggle_keys:
            return "toggle"
        if ev.code in ARROWS:
            return ARROWS[ev.code]
        if ev.code in ENTER_KEYS:
            return "enter"
        if ev.code == BACK_KEY:
            return "back"
        if ev.code in NUMBER_PAGES:
            return f"page{NUMBER_PAGES[ev.code]}"
        if ev.code in ZERO_KEYS:
            return "zero"
        if ev.code in DEL_KEYS:
            return "del"
        return None

    def _text_command(self, ev: KeyEvent) -> str | None:
        """글자 입력 중: 모든 키를 먹는다. 누름(1)·반복(2)만 명령이 된다."""
        if ev.code == "KEY_CAPSLOCK" and ev.value == 1:
            self._caps = not self._caps
            return None
        if ev.value not in (1, 2):
            return None
        if ev.code in ARROWS:
            return ARROWS[ev.code] + (":rep" if ev.value == 2 else "")
        if ev.value == 1:
            if ev.code in self.toggle_keys:
                return "toggle"
            if ev.code in ENTER_KEYS:
                return "enter"
            if ev.code == BACK_KEY:
                return "back"
            if ev.code == "KEY_DELETE":
                return "del"
        if ev.code == "KEY_BACKSPACE":
            return "bksp"
        c = self.text_char(ev.code)
        return None if c is None else "char:" + c

    def text_char(self, code: str) -> str | None:
        shift = any(k in self._pressed for k in SHIFT_KEYS)
        if code in LETTERS:
            c = LETTERS[code]
            return c.upper() if shift != self._caps else c
        if code in TOP_DIGITS:
            i = TOP_DIGITS[code]
            return DIGIT_SHIFT[(i - 1) % 10] if shift else str(i)
        if code in PUNCT:
            return PUNCT[code][1 if shift else 0]
        return KEYPAD.get(code)

    def tick(self, now: float) -> str | None:
        if self.lcd_mode and now - self._last_activity >= self.timeout_s:
            return "exit"
        return None

    def set_mode(self, on: bool, now: float) -> list[str]:
        """모드 전환. 끌 때는 가상 키보드에서 떼야 할 키 목록을 돌려준다."""
        if on and not self.lcd_mode:
            self.lcd_mode = True
            self._caps = False
            self._held_before = set(self._pressed)
            self._forwarded = set()
            self._last_activity = now
            return []
        if not on and self.lcd_mode:
            self.lcd_mode = False
            release = sorted(self._forwarded)
            self._forwarded.clear()
            self._held_before.clear()
            return release
        return []
