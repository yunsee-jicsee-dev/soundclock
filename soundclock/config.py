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


@dataclass(frozen=True)
class Config:
    lcd: LcdConfig = field(default_factory=LcdConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    notes: NotesConfig = field(default_factory=NotesConfig)
    ui: UiConfig = field(default_factory=UiConfig)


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
        if name not in _SCHEMA:
            warns.append(f"모르는 설정 묶음 [{name}]이 있어서 무시해요.")
    parts = {name: _parse_section(name, data[name], warns) for name in _SCHEMA if name in data}
    return Config(**parts), warns


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "soundclock" / "config.toml"


def default_state_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "state.json"


@dataclass
class State:
    theme: int = 0
    page: int = 0
    source: str = "mic"
    notes_enabled: bool = True
    auto_page: bool = True
    backlight: bool = True
    language: str = "ko"

    @classmethod
    def from_config(cls, cfg: Config) -> "State":
        return cls(source=cfg.audio.source, notes_enabled=cfg.notes.enabled,
                   auto_page=cfg.ui.auto_page, language=cfg.ui.language)


_STATE_CHECKS = {
    "theme": lambda v: _is_int(v) and 0 <= v <= 2,
    "page": lambda v: _is_int(v) and 0 <= v <= 4,
    "source": lambda v: v in ("mic", "desktop"),
    "notes_enabled": lambda v: isinstance(v, bool),
    "auto_page": lambda v: isinstance(v, bool),
    "backlight": lambda v: isinstance(v, bool),
    "language": lambda v: v in ("ko", "zh"),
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
    return state


def save_state(state: State, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = {f.name: getattr(state, f.name) for f in fields(State)}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
