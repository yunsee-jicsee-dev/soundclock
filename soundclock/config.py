"""설정 파일(config.toml)과 상태 파일(state.json).

설정은 사람이 고치는 값이라 읽기만 한다. 잘못된 값은 그 값만 기본값으로 돌리고
경고 문장을 돌려준다. 프로그램은 설정 때문에 절대 시작에 실패하지 않는다.
상태는 프로그램이 기억하는 값(테마, 페이지, 설정 화면 토글)이다.
"""
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from .appids import DEFAULT_FAVORITES, FAVORITE_IDS, OLD_DEFAULT_FAVORITES
from .gpio.spec import GpioConfig, parse_gpio, GPIO_SECTIONS

NOTE_LETTERS = ("C", "D", "E", "F", "G", "A", "B")
DEFAULT_KEYS = {"C": "F13", "D": "F14", "E": "F15", "F": "F16", "G": "F17", "A": "F18", "B": "F19"}
F_KEYS = tuple(f"F{n}" for n in range(13, 25))
XKB_TAKEN = ("F20", "F21", "F22", "F23")   # XKB에서 마이크 음소거·터치패드 키로 쓰임
KEY_NAME_RE = re.compile(r"^KEY_[A-Z0-9_]+$")


@dataclass(frozen=True)
class LcdConfig:
    spi_bus: int = 0
    spi_cs: int = 0
    spi_hz: int = 24_000_000
    pin_dc: int = 25          # 기본 배선은 GB CAM(gbcam_pi.py)과 같음
    pin_rst: int = 24
    pin_bl: int = -1          # -1 = 백라이트를 3.3V에 바로 연결(끌 수 없음)
    rotation: int = 0
    x_offset: int = 0
    y_offset: int = 0
    bgr: bool = False
    invert: bool = False
    fps: int = 30


@dataclass(frozen=True)
class AudioConfig:
    source: str = "mic"
    mic_match: str = ""
    a4_hz: float = 440.0
    gate_floor_db: float = -45.0
    gate_margin_db: float = 12.0


@dataclass(frozen=True)
class NotesConfig:
    enabled: bool = True
    hold_s: float = 0.5
    cents_tol: float = 35.0
    gap_s: float = 0.06
    rearm_s: float = 0.15
    cooldown_s: float = 1.0
    keys: dict = field(default_factory=lambda: dict(DEFAULT_KEYS))
    run: dict = field(default_factory=dict)


@dataclass(frozen=True)
class UiConfig:
    clock_24h: bool = True
    auto_page: bool = True
    toggle_keys: tuple = ("KEY_SCROLLLOCK", "KEY_PAUSE")
    lcd_mode_timeout_s: float = 60.0
    language: str = "ko"
    favorites: tuple = DEFAULT_FAVORITES
    idle_home_s: float = 30.0


@dataclass(frozen=True)
class Config:
    lcd: LcdConfig = field(default_factory=LcdConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    notes: NotesConfig = field(default_factory=NotesConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    gpio: GpioConfig = field(default_factory=GpioConfig)
    binds: tuple = ()            # [[bind]] 표들 그대로 (검사는 binds.parse_binds가 경고와 함께)


DEFAULT_CONFIG_TOML = """\
# SOUND CLOCK 설정 파일
# 값을 잘못 쓰면 그 값만 기본값으로 돌아가고, 터미널에 경고가 나와요.

[lcd]
spi_bus = 0          # SPI 버스 번호
spi_cs = 0           # CS 번호 (CE0 = 0)
spi_hz = 24000000    # 화면이 깨지면 16000000으로 낮추기
pin_dc = 25          # GPIO 번호 (BCM) — GB CAM(gbcam_pi.py)과 같은 배선
pin_rst = 24
pin_bl = -1          # 백라이트를 3.3V에 바로 꽂았으면 -1, GPIO에 꽂았으면 그 번호 (예: 18)
rotation = 0         # 0 또는 180
x_offset = 0         # --test-pattern 화면을 보며 맞추기 (0~32)
y_offset = 0
bgr = false          # 빨강과 파랑이 바뀌어 보이면 true
invert = false       # 색이 반전돼 보이면 true
fps = 30             # 10~60

[audio]
source = "mic"       # "mic" = 마이크, "desktop" = Pi에서 나는 소리
mic_match = ""       # 마이크 이름의 일부 (비우면 웹캠을 자동으로 찾음)
a4_hz = 440.0        # 기준음 라(A4) 주파수 (400~480)
gate_floor_db = -45.0
gate_margin_db = 12.0

[notes]
enabled = true       # 소리 명령 켜기
hold_s = 0.5         # 음을 이만큼(초) 유지하면 키가 눌려요
cents_tol = 35.0     # 음정 허용 오차 (cent)
gap_s = 0.06
rearm_s = 0.15
cooldown_s = 1.0

[notes.keys]         # 계이름 → 가상 함수키 (F20~F23은 마이크 음소거·터치패드 키라 피하기)
C = "F13"            # 도
D = "F14"            # 레
E = "F15"            # 미
F = "F16"            # 파
G = "F17"            # 솔
A = "F18"            # 라
B = "F19"            # 시

[notes.run]          # 키와 함께 바로 실행할 명령 (선택)
# C = ["chromium"]

[ui]
clock_24h = true     # false면 "오후 3:05" 형식
auto_page = true     # 소리가 나면 주파수 화면으로 자동 전환
toggle_keys = ["KEY_SCROLLLOCK", "KEY_PAUSE"]
lcd_mode_timeout_s = 60.0
language = "ko"      # "ko" = 한국어, "zh" = 中文(简体) — LCD 설정 화면에서도 바꿀 수 있어요
# favorites = ["home", "freq", "spectrum", "eye", "settings", "alarm", "timer", "pins", "binds"]
#   ←→로 넘기는 즐겨찾기 9칸 (숫자키 1~9). LCD 설정 → 즐겨찾기 고르기에서 바꾸면 그게 먼저예요.
idle_home_s = 30.0   # 메뉴를 이만큼(초) 그냥 두면 홈으로

# ── GPIO (아래는 전부 예시 주석이라, 그대로 두면 아무 핀도 건드리지 않아요) ──
[gpio]
enabled = true       # false면 GPIO를 전혀 건드리지 않음

# [gpio.pins.lamp]   # 이름: 영문 소문자·숫자·_ (터미널 명령에 씀)
# pin = 17           # BCM 번호 (2~27). LCD 핀(7~11, 24, 25)과 23번은 잠겨 있어요
# mode = "out"       # out · pwm · in · count · servo · buzzer
# label = "전등"
# active_high = true # false = 0V일 때 켜짐 (릴레이 보드에 많음)
# initial = false
# follow = "level"   # 소리 따라가기: level · voiced
# watts = 9.0        # 켜졌을 때 전력(W) → 전력 추정
# auto_off_min = 30  # 이 시간(분) 넘게 켜져 있으면 저절로 끔
# warn_on_min = 120  # 이 시간(분) 넘게 켜져 있으면 알림만

# [gpio.pins.door]
# pin = 27
# mode = "in"
# pull = "up"        # up · down · none
# bounce_ms = 30

# [gpio.pins.flow]
# pin = 22
# mode = "count"     # 펄스 세기
# edge = "rising"    # rising · falling · both
# per_unit = 450     # 펄스 450개 = 1 unit
# unit = "L"
# per_rev = 2        # 팬 회전계면 한 바퀴 펄스 수 → RPM

[buttons]            # LCD 조작 버튼 (GPIO 번호, -1 = 없음)
up = -1
down = -1
left = -1
right = -1
ok = -1
back = -1
pull = "up"          # 버튼을 GND에 연결했으면 up
long_s = 1.0

# [fan]
# pin = "fan"        # [gpio.pins]의 이름 (out 또는 pwm)
# on_c = 60.0
# off_c = 50.0

[stats]
pinlog = true        # 날짜별 핀 기록 파일(CSV)
keep_days = 7

# [scene.movie]
# label = "영화"
# pins = { lamp = "off", led = "20%" }
# fade_s = 2.0
"""


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _int_range(lo: int, hi: int):
    return lambda v: (_is_int(v) and lo <= v <= hi, v)


def _num_range(lo: float, hi: float):
    return lambda v: (_is_num(v) and lo <= v <= hi, float(v) if _is_num(v) else v)


def _positive(v):
    return (_is_num(v) and v > 0, float(v) if _is_num(v) else v)


def _bool(v):
    return (isinstance(v, bool), v)


def _choice(*opts):
    return lambda v: (v in opts, v)


def _string(v):
    return (isinstance(v, str), v)


def _favorites(v):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        return (False, v)
    out: list[str] = []
    for x in v:
        if x in FAVORITE_IDS and x not in out:
            out.append(x)
    if not out or len(out) != len(v):
        return (False, v)
    if "home" not in out:
        out.insert(0, "home")
    if tuple(out) == OLD_DEFAULT_FAVORITES:          # 예전 기본 파일이 적어 둔 5칸 → 지금 기본 9칸
        return (True, DEFAULT_FAVORITES)
    return (True, tuple(out[:9]))


def clean_favorites(lst) -> list:
    """상태의 즐겨찾기: 아는 화면만, 겹치지 않게, 첫 칸은 시계(home). 비면 []."""
    out: list[str] = []
    for x in lst or []:
        if isinstance(x, str) and x in FAVORITE_IDS and x not in out:
            out.append(x)
    if not out:
        return []
    if out[0] != "home":
        out = ["home"] + [x for x in out if x != "home"]
    return out[:9]


def _toggle_keys(v):
    ok = (isinstance(v, list) and len(v) > 0
          and all(isinstance(k, str) and KEY_NAME_RE.match(k) for k in v))
    return (ok, tuple(v) if ok else v)


_PIN = _int_range(0, 27)
_BL_PIN = _int_range(-1, 27)          # -1 = 연결 안 함
_OFFSET = _int_range(0, 32)

_SCHEMA = {
    "lcd": (LcdConfig, {
        "spi_bus": _int_range(0, 6), "spi_cs": _int_range(0, 2),
        "spi_hz": _int_range(1_000_000, 62_500_000),
        "pin_dc": _PIN, "pin_rst": _PIN, "pin_bl": _BL_PIN,
        "rotation": _choice(0, 180), "x_offset": _OFFSET, "y_offset": _OFFSET,
        "bgr": _bool, "invert": _bool, "fps": _int_range(10, 60),
    }),
    "audio": (AudioConfig, {
        "source": _choice("mic", "desktop"), "mic_match": _string,
        "a4_hz": _num_range(400.0, 480.0), "gate_floor_db": _num_range(-90.0, 0.0),
        "gate_margin_db": _num_range(0.0, 40.0),
    }),
    "notes": (NotesConfig, {
        "enabled": _bool, "hold_s": _positive, "cents_tol": _positive, "gap_s": _positive,
        "rearm_s": _positive, "cooldown_s": _positive,
    }),
    "ui": (UiConfig, {
        "clock_24h": _bool, "auto_page": _bool, "toggle_keys": _toggle_keys,
        "lcd_mode_timeout_s": _positive, "language": _choice("ko", "zh"),
        "favorites": _favorites, "idle_home_s": _num_range(5.0, 3600.0),
    }),
}


def _parse_keys(table, warns: list[str]) -> dict:
    keys = dict(DEFAULT_KEYS)
    if not isinstance(table, dict):
        warns.append("[notes.keys]는 표여야 해요. 기본 키표를 써요.")
        return keys
    for letter, key in table.items():
        if letter not in NOTE_LETTERS:
            warns.append(f"[notes.keys]의 '{letter}'는 계이름(C D E F G A B)이 아니라서 무시해요.")
        elif key not in F_KEYS:
            warns.append(f"notes.keys.{letter} = {key!r}는 F13~F24가 아니라서 기본값을 써요.")
        else:
            if key in XKB_TAKEN:
                warns.append(f"notes.keys.{letter} = {key}: F20~F23은 마이크 음소거·터치패드 키로 쓰일 수 있어요.")
            keys[letter] = key
    return keys


def _parse_run(table, warns: list[str]) -> dict:
    run: dict[str, list[str]] = {}
    if not isinstance(table, dict):
        warns.append("[notes.run]은 표여야 해요. 실행 명령 없이 시작해요.")
        return run
    for letter, argv in table.items():
        ok_argv = (isinstance(argv, list) and len(argv) > 0
                   and all(isinstance(a, str) and a for a in argv))
        if letter not in NOTE_LETTERS:
            warns.append(f"[notes.run]의 '{letter}'는 계이름이 아니라서 무시해요.")
        elif not ok_argv:
            warns.append(f"notes.run.{letter}는 [\"프로그램\", \"인자\"] 같은 목록이어야 해서 무시해요.")
        else:
            run[letter] = list(argv)
    return run


def _parse_section(name: str, table, warns: list[str]):
    cls, schema = _SCHEMA[name]
    if not isinstance(table, dict):
        warns.append(f"[{name}]는 표여야 해요. 기본값을 써요.")
        return cls()
    values = {}
    for key, raw in table.items():
        if name == "notes" and key in ("keys", "run"):
            continue
        check = schema.get(key)
        if check is None:
            warns.append(f"[{name}]에 모르는 항목 '{key}'가 있어서 무시해요.")
            continue
        ok, value = check(raw)
        if ok:
            values[key] = value
        else:
            warns.append(f"{name}.{key} = {raw!r} 값이 잘못돼서 기본값을 써요.")
    if name == "notes":
        values["keys"] = _parse_keys(table.get("keys", {}), warns)
        values["run"] = _parse_run(table.get("run", {}), warns)
    return cls(**values)


def load_config(path: Path) -> tuple[Config, list[str]]:
    path = Path(path)
    if not path.exists():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
        except OSError as e:
            return Config(), [f"기본 설정 파일을 만들 수 없어요: {e}"]
        return Config(), []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as e:
        return Config(), [f"설정 파일을 읽을 수 없어서 기본값을 써요: {e}"]
    warns: list[str] = []
    for name in data:
        if name not in _SCHEMA and name not in GPIO_SECTIONS and name != "bind":
            warns.append(f"모르는 설정 묶음 [{name}]이 있어서 무시해요.")
    parts = {name: _parse_section(name, data[name], warns) for name in _SCHEMA if name in data}
    lcd = parts.get("lcd", LcdConfig())
    parts["gpio"] = parse_gpio(data, lcd, warns)
    raw_binds = data.get("bind", [])
    if not isinstance(raw_binds, list):
        warns.append("[[bind]]는 표 목록이어야 해서 무시해요.")
        raw_binds = []
    from .binds import parse_binds
    parse_binds(raw_binds, "config", warns)        # 시작할 때 경고를 한 번 보이려고
    parts["binds"] = tuple(raw_binds)
    return Config(**parts), warns


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "soundclock" / "config.toml"


def default_state_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "state.json"


LOOK_VER = 2           # 상태 파일의 화면 모양 판: 2 = 아이콘 메뉴 (3.2)


@dataclass
class State:
    theme: int = 0
    page: int = 0
    source: str = "mic"
    notes_enabled: bool = True
    auto_page: bool = True
    backlight: bool = True
    language: str = "ko"
    fan_mode: str = "auto"
    schedules: list = field(default_factory=list)
    pinlog_on: bool = True
    # LCD에서 만든 것 (2단계): config.toml 없이 화면과 키로만 쓰도록
    gpio_pins: list = field(default_factory=list)
    gpio_scenes: list = field(default_factory=list)
    gpio_buttons: dict = field(default_factory=dict)
    gpio_fan: dict = field(default_factory=dict)
    binds: list = field(default_factory=list)
    # 소리 (2단계 B)
    volume: float = 0.6
    clap_on: bool = True
    clap_db: float = 15.0
    knock_db: float = 12.0
    knocks: list = field(default_factory=list)          # 비밀 박자 3칸: {"n": 두드림 수, "ratios": [...]} 또는 None
    morse_out: str = "speaker"                          # speaker 또는 핀 이름
    morse_wpm: int = 12
    morse_type: bool = False
    # 시계 (2단계 C)
    alarms: list = field(default_factory=list)          # {"hh","mm","days":[월..일],"on","sunrise"} 5개까지
    home_face: str = "nixie"
    chime: bool = False                                  # 정각 알림
    alarm_sound: str = "speaker"                         # speaker · screen
    alarm_pin: str = ""                                  # 울리는 동안 깜빡일 핀 (부저·LED)
    snooze_min: int = 5
    sunrise_pin: str = ""                                # 해 뜨기 pwm 핀
    sunrise_min: int = 15
    timer_s: int = 300
    pomo: list = field(default_factory=lambda: [25, 5, 15, 4])   # 집중, 쉬기, 긴 쉬기(분), 긴 쉬기 간격
    world: list = field(default_factory=lambda: ["Asia/Seoul", "Asia/Shanghai", "Europe/London",
                                                 "America/New_York", "UTC"])
    favorites: list = field(default_factory=list)       # LCD에서 고른 즐겨찾기 (비어 있으면 config 값)
    # 제로·네트워크 (4단계)
    zero_on: bool = True                                 # 짝 맺은 제로에 붙기
    zero_off_mode: str = "keep"                          # 제로가 Pi 4와 끊기면: keep(그대로) · off(출력 끄기)
    zero_pins: list = field(default_factory=list)       # 제로 핀 (gpio_pins와 같은 모양, 이름 앞 zero. 없이, slot=제로 칸)
    zero_count: int = 1                                  # 제로 몇 대 (1~4, 3.3): 2대부터 제로 1·제로 2… 칸이 생긴다
    net_notify: bool = True                              # USB·랜선·Wi-Fi가 바뀌면 화면에 알리기
    # 멀티툴 (6단계)
    menu_style: str = "icons"                            # icons(아이콘 격자) · card(큰 카드) · list(목록)
    status_bar: bool = True                              # 메뉴 아래 상태 줄 (시각·제로·온도·켜진 핀)
    counter: int = 0                                     # 도구 → 카운터
    smooth_motion: bool = True                           # 움직이는 동안 LCD를 60fps로 (C 코어일 때)
    look_ver: int = LOOK_VER                             # 화면 모양 판 (예전 판이면 처음 한 번 아이콘 메뉴로)

    @classmethod
    def from_config(cls, cfg: Config) -> "State":
        return cls(source=cfg.audio.source, notes_enabled=cfg.notes.enabled,
                   auto_page=cfg.ui.auto_page, language=cfg.ui.language)


def valid_schedule(d) -> bool:
    """핀 예약 하나(dict)가 올바른지. 상태 파일과 LCD 편집기가 같이 쓴다."""
    return (isinstance(d, dict)
            and _is_int(d.get("hh")) and 0 <= d["hh"] <= 23
            and _is_int(d.get("mm")) and 0 <= d["mm"] <= 59
            and isinstance(d.get("days"), list) and len(d["days"]) == 7
            and all(isinstance(x, bool) for x in d["days"])
            and isinstance(d.get("target"), str) and 0 < len(d["target"]) <= 40
            and isinstance(d.get("action"), str) and 0 < len(d["action"]) <= 20
            and isinstance(d.get("enabled"), bool))


MAX_SCHEDULES = 10
MAX_ALARMS = 5
HOME_FACES = ("nixie", "analog", "segment", "binary", "words", "buddy")


def valid_alarm(d) -> bool:
    return (isinstance(d, dict)
            and _is_int(d.get("hh")) and 0 <= d["hh"] <= 23
            and _is_int(d.get("mm")) and 0 <= d["mm"] <= 59
            and isinstance(d.get("days"), list) and len(d["days"]) == 7
            and all(isinstance(x, bool) for x in d["days"])
            and isinstance(d.get("on"), bool) and isinstance(d.get("sunrise", False), bool))

_STATE_CHECKS = {
    "theme": lambda v: _is_int(v) and 0 <= v <= 6,
    "page": lambda v: _is_int(v) and 0 <= v <= 8,
    "source": lambda v: v in ("mic", "desktop"),
    "notes_enabled": lambda v: isinstance(v, bool),
    "auto_page": lambda v: isinstance(v, bool),
    "backlight": lambda v: isinstance(v, bool),
    "language": lambda v: v in ("ko", "zh"),
    "fan_mode": lambda v: v in ("auto", "on", "off"),
    "schedules": lambda v: isinstance(v, list),
    "pinlog_on": lambda v: isinstance(v, bool),
    "gpio_pins": lambda v: isinstance(v, list),
    "gpio_scenes": lambda v: isinstance(v, list),
    "gpio_buttons": lambda v: isinstance(v, dict),
    "gpio_fan": lambda v: isinstance(v, dict),
    "binds": lambda v: isinstance(v, list),
    "volume": lambda v: _is_num(v) and 0.0 <= v <= 1.0,
    "clap_on": lambda v: isinstance(v, bool),
    "clap_db": lambda v: _is_num(v) and 6 <= v <= 30,
    "knock_db": lambda v: _is_num(v) and 6 <= v <= 30,
    "knocks": lambda v: isinstance(v, list) and len(v) <= 3,
    "morse_out": lambda v: isinstance(v, str) and 0 < len(v) <= 22,
    "morse_wpm": lambda v: _is_int(v) and 5 <= v <= 25,
    "morse_type": lambda v: isinstance(v, bool),
    "alarms": lambda v: isinstance(v, list),
    "home_face": lambda v: v in HOME_FACES,
    "chime": lambda v: isinstance(v, bool),
    "alarm_sound": lambda v: v in ("speaker", "screen"),
    "alarm_pin": lambda v: isinstance(v, str) and len(v) <= 22,
    "snooze_min": lambda v: _is_int(v) and 1 <= v <= 30,
    "sunrise_pin": lambda v: isinstance(v, str) and len(v) <= 22,
    "sunrise_min": lambda v: _is_int(v) and 5 <= v <= 60,
    "timer_s": lambda v: _is_int(v) and 1 <= v <= 24 * 3600,
    "pomo": lambda v: (isinstance(v, list) and len(v) == 4 and all(_is_int(x) for x in v)
                       and 5 <= v[0] <= 90 and 1 <= v[1] <= 30 and 5 <= v[2] <= 60 and 2 <= v[3] <= 8),
    "favorites": lambda v: isinstance(v, list) and len(v) <= 9 and all(isinstance(x, str) for x in v),
    "zero_on": lambda v: isinstance(v, bool),
    "zero_off_mode": lambda v: v in ("keep", "off"),
    "zero_pins": lambda v: isinstance(v, list),
    "zero_count": lambda v: _is_int(v) and 1 <= v <= 4,
    "net_notify": lambda v: isinstance(v, bool),
    "menu_style": lambda v: v in ("icons", "card", "list"),
    "smooth_motion": lambda v: isinstance(v, bool),
    "look_ver": lambda v: _is_int(v) and 0 <= v <= 99,
    "status_bar": lambda v: isinstance(v, bool),
    "counter": lambda v: _is_int(v) and -99999 <= v <= 999999,
    "world": lambda v: isinstance(v, list) and 1 <= len(v) <= 5 and all(isinstance(x, str) and 0 < len(x) <= 40
                                                                       for x in v),
}


def load_state(path: Path, cfg: Config) -> State:
    state = State.from_config(cfg)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if not isinstance(data, dict):
        return state
    for f in fields(State):
        if f.name in data and _STATE_CHECKS[f.name](data[f.name]):
            setattr(state, f.name, data[f.name])
    if "look_ver" not in data or not _STATE_CHECKS["look_ver"](data["look_ver"]):
        state.look_ver = 0
    state.schedules = [d for d in state.schedules if valid_schedule(d)][:MAX_SCHEDULES]
    # 자세한 검사는 GPIO·연결을 만들 때(경고와 함께) 한다. 여기서는 모양만 본다.
    state.gpio_pins = [d for d in state.gpio_pins if isinstance(d, dict)]
    state.zero_pins = [d for d in state.zero_pins if isinstance(d, dict)]
    state.gpio_scenes = [d for d in state.gpio_scenes if isinstance(d, dict)]
    state.binds = [d for d in state.binds if isinstance(d, dict)]
    state.alarms = [dict(d, sunrise=bool(d.get("sunrise", False))) for d in state.alarms
                    if valid_alarm(d)][:MAX_ALARMS]
    state.favorites = clean_favorites(state.favorites)
    if state.look_ver < LOOK_VER:              # 아이콘 메뉴가 생기기 전 상태: 처음 한 번은 아이콘으로 보여 준다
        state.menu_style, state.look_ver = "icons", LOOK_VER
    state.knocks = [k if (isinstance(k, dict) and _is_int(k.get("n")) and isinstance(k.get("ratios"), list)
                          and all(_is_num(r) for r in k["ratios"])) else None for k in state.knocks]
    return state


def save_state(state: State, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = {f.name: getattr(state, f.name) for f in fields(State)}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
