"""GPIO 설정 읽기: [gpio], [gpio.pins.*], [buttons], [fan], [stats], [scene.*].

1차 config와 같은 규칙: 잘못된 값은 그 값(또는 그 핀)만 빼고 경고하며, 시작은 절대
실패하지 않는다. 잠긴 핀(LCD·GB CAM·ID EEPROM)은 등록할 수 없다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,15}$")
MODES = ("out", "pwm", "in", "count", "servo", "buzzer")
OUTPUT_MODES = ("out", "pwm", "servo", "buzzer")
INPUT_MODES = ("in", "count")
FOLLOW = ("level", "voiced")          # beat · music · alarm 은 2단계 이후
EDGES = ("rising", "falling", "both")
PULLS = ("up", "down", "none")
BUTTON_ROLES = ("up", "down", "left", "right", "ok", "back")
GPIO_SECTIONS = ("gpio", "buttons", "fan", "stats", "scene")
MAX_SCENE_PINS = 16
SHUTTER_PIN = 23                       # GB CAM 셔터 버튼 (gbcam_pi.py)

# 쓸 수는 있지만 그 기능이 켜져 있으면 겹치는 핀
SHARED_FUNCS = {2: "I2C SDA", 3: "I2C SCL", 4: "1-Wire", 14: "UART TXD", 15: "UART RXD"}


@dataclass(frozen=True)
class PinSpec:
    name: str
    pin: int
    mode: str = "out"
    label: str = ""
    active_high: bool = True
    initial: bool = False
    pull: str = "up"
    bounce_ms: int = 30
    passive: bool = True
    min_us: int = 500
    max_us: int = 2500
    follow: str = ""
    watts: float = 0.0
    auto_off_min: float = 0.0
    warn_on_min: float = 0.0
    edge: str = "rising"
    per_rev: int = 0
    per_unit: float = 0.0
    unit: str = ""

    @property
    def title(self) -> str:
        return self.label or self.name

    @property
    def is_output(self) -> bool:
        return self.mode in OUTPUT_MODES


@dataclass(frozen=True)
class ButtonsConfig:
    up: int = -1
    down: int = -1
    left: int = -1
    right: int = -1
    ok: int = -1
    back: int = -1
    pull: str = "up"
    long_s: float = 1.0

    def pins(self) -> dict[str, int]:
        """역할 → 핀 (연결된 것만)."""
        return {r: getattr(self, r) for r in BUTTON_ROLES if getattr(self, r) >= 0}


@dataclass(frozen=True)
class FanConfig:
    pin: str = ""
    on_c: float = 60.0
    off_c: float = 50.0


@dataclass(frozen=True)
class StatsConfig:
    pinlog: bool = True
    keep_days: int = 7


@dataclass(frozen=True)
class SceneSpec:
    name: str
    label: str
    pins: tuple            # ((핀 이름, 값), ...)
    fade_s: float = 0.0

    @property
    def title(self) -> str:
        return self.label or self.name


@dataclass(frozen=True)
class GpioConfig:
    enabled: bool = True
    pins: tuple = ()
    buttons: ButtonsConfig = field(default_factory=ButtonsConfig)
    fan: FanConfig = field(default_factory=FanConfig)
    stats: StatsConfig = field(default_factory=StatsConfig)
    scenes: tuple = ()
    from_config: frozenset = frozenset()   # config.toml에서 온 것: "pin:<이름>", "scene:<이름>", "buttons", "fan"

    def editable(self, tag: str) -> bool:
        """LCD에서 고칠 수 있는지 (config.toml에서 온 것은 보기만)."""
        return tag not in self.from_config

    def pin(self, name: str) -> PinSpec | None:
        for p in self.pins:
            if p.name == name:
                return p
        return None

    def scene(self, name: str) -> SceneSpec | None:
        for s in self.scenes:
            if s.name == name:
                return s
        return None


# ── 잠긴 핀 ───────────────────────────────────────────────────────────

def locked_pins(lcd) -> dict[int, str]:
    """BCM 번호 → 잠긴 까닭. lcd는 LcdConfig(spi_bus, pin_dc, pin_rst, pin_bl)."""
    locked = {0: "ID EEPROM", 1: "ID EEPROM", SHUTTER_PIN: "GB CAM 셔터"}
    if getattr(lcd, "spi_bus", 0) == 1:
        for p, n in ((16, "SPI1 CE2"), (17, "SPI1 CE1"), (18, "SPI1 CE0"),
                     (19, "SPI1 MISO"), (20, "SPI1 MOSI"), (21, "SPI1 SCLK")):
            locked[p] = n
    else:
        for p, n in ((7, "SPI0 CE1"), (8, "SPI0 CE0"), (9, "SPI0 MISO"),
                     (10, "SPI0 MOSI"), (11, "SPI0 SCLK")):
            locked[p] = n
    locked[lcd.pin_dc] = "LCD DC"
    locked[lcd.pin_rst] = "LCD RST"
    if lcd.pin_bl >= 0:
        locked[lcd.pin_bl] = "LCD 백라이트"
    return locked


# ── 값 말 (on · off · toggle · N% · Ndeg · pulse[:ms]) ───────────────────

_PCT_RE = re.compile(r"^(\d{1,3})%$")
_DEG_RE = re.compile(r"^(-?\d{1,3})(?:deg|°)$")
_PULSE_RE = re.compile(r"^pulse(?::(\d{1,5}))?$")


def parse_value(text) -> tuple[str, float]:
    """값 말을 (종류, 숫자)로. 종류는 on·off·toggle·pct·deg·pulse. 틀리면 ValueError."""
    if not isinstance(text, str):
        raise ValueError(f"{text!r}")
    t = text.strip().lower()
    if t in ("on", "켜기", "1", "true"):
        return ("on", 1.0)
    if t in ("off", "끄기", "0", "false"):
        return ("off", 0.0)
    if t in ("toggle", "토글"):
        return ("toggle", 0.0)
    m = _PCT_RE.match(t)
    if m and int(m.group(1)) <= 100:
        return ("pct", int(m.group(1)) / 100.0)
    m = _DEG_RE.match(t)
    if m and -90 <= int(m.group(1)) <= 90:
        return ("deg", float(m.group(1)))
    m = _PULSE_RE.match(t)
    if m:
        ms = int(m.group(1)) if m.group(1) else 200
        if 10 <= ms <= 10000:
            return ("pulse", float(ms))
    raise ValueError(f"{text!r}")


_ALLOWED = {
    "out": ("on", "off", "toggle", "pulse"),
    "pwm": ("on", "off", "toggle", "pct", "pulse"),
    "servo": ("off", "deg", "pct"),
    "buzzer": ("on", "off", "toggle", "pulse"),
}


def value_ok(mode: str, kind: str) -> bool:
    return kind in _ALLOWED.get(mode, ())


# ── 읽기 ───────────────────────────────────────────────────────────────

def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


_PIN_FIELDS = {
    "pin": lambda v: _is_int(v),
    "mode": lambda v: v in MODES,
    "label": lambda v: isinstance(v, str) and len(v) <= 12,
    "active_high": lambda v: isinstance(v, bool),
    "initial": lambda v: isinstance(v, bool),
    "pull": lambda v: v in PULLS,
    "bounce_ms": lambda v: _is_int(v) and 0 <= v <= 1000,
    "passive": lambda v: isinstance(v, bool),
    "min_us": lambda v: _is_int(v) and 300 <= v <= 3000,
    "max_us": lambda v: _is_int(v) and 300 <= v <= 3000,
    "follow": lambda v: v in FOLLOW,
    "watts": lambda v: _is_num(v) and 0 <= v <= 3000,
    "auto_off_min": lambda v: _is_num(v) and 0 <= v <= 24 * 60,
    "warn_on_min": lambda v: _is_num(v) and 0 <= v <= 24 * 60,
    "edge": lambda v: v in EDGES,
    "per_rev": lambda v: _is_int(v) and 0 <= v <= 100,
    "per_unit": lambda v: _is_num(v) and 0 <= v <= 1_000_000,
    "unit": lambda v: isinstance(v, str) and len(v) <= 4,
}
_FLOAT_FIELDS = ("watts", "auto_off_min", "warn_on_min", "per_unit")


def _parse_pin(name: str, table, locked: dict[int, str], used: dict[int, str],
               warns: list[str]) -> PinSpec | None:
    where = f"[gpio.pins.{name}]"
    if not NAME_RE.match(name):
        warns.append(f"{where}: 이름은 영문 소문자로 시작하고 소문자·숫자·_ 16자까지라서 이 핀을 빼요.")
        return None
    if not isinstance(table, dict):
        warns.append(f"{where}는 표여야 해서 이 핀을 빼요.")
        return None
    values = {}
    for key, raw in table.items():
        check = _PIN_FIELDS.get(key)
        if check is None:
            warns.append(f"{where}에 모르는 항목 '{key}'가 있어서 무시해요.")
        elif not check(raw):
            warns.append(f"gpio.pins.{name}.{key} = {raw!r} 값이 잘못돼서 기본값을 써요.")
        else:
            values[key] = float(raw) if key in _FLOAT_FIELDS else raw
    pin = values.get("pin")
    if pin is None:
        warns.append(f"{where}에 pin(BCM 번호)이 없어서 이 핀을 빼요.")
        return None
    if not 2 <= pin <= 27:
        warns.append(f"{where}: {pin}번은 2~27 밖이라서 이 핀을 빼요.")
        return None
    if pin in locked:
        warns.append(f"{where}: {pin}번은 {locked[pin]}에 쓰여서 잠겨 있어요. 이 핀을 빼요.")
        return None
    if pin in used:
        warns.append(f"{where}: {pin}번은 이미 '{used[pin]}'가 써서 이 핀을 빼요.")
        return None
    spec = PinSpec(name=name, **values)
    if spec.mode == "servo" and spec.min_us >= spec.max_us:
        warns.append(f"{where}: min_us가 max_us보다 작아야 해서 500~2500을 써요.")
        spec = replace(spec, min_us=500, max_us=2500)
    if spec.follow and spec.mode not in ("out", "pwm"):
        warns.append(f"{where}: follow는 out·pwm 핀만 돼서 무시해요.")
        spec = replace(spec, follow="")
    if pin in SHARED_FUNCS:
        warns.append(f"{where}: {pin}번은 {SHARED_FUNCS[pin]}과 같은 핀이에요. 그 기능을 켰다면 겹쳐요.")
    used[pin] = name
    return spec


def _parse_buttons(table, locked: dict[int, str], used: dict[int, str],
                   warns: list[str]) -> ButtonsConfig:
    if not isinstance(table, dict):
        warns.append("[buttons]는 표여야 해요. 버튼 없이 시작해요.")
        return ButtonsConfig()
    values = {}
    for key, raw in table.items():
        if key in BUTTON_ROLES:
            if not _is_int(raw) or not (raw == -1 or 2 <= raw <= 27):
                warns.append(f"buttons.{key} = {raw!r}는 -1 또는 2~27이어야 해서 빼요.")
            elif raw >= 0 and raw in locked:
                warns.append(f"buttons.{key}: {raw}번은 {locked[raw]}에 쓰여서 빼요.")
            elif raw >= 0 and raw in used:
                warns.append(f"buttons.{key}: {raw}번은 이미 '{used[raw]}'가 써서 빼요.")
            else:
                values[key] = raw
                if raw >= 0:
                    used[raw] = f"버튼 {key}"
        elif key == "pull":
            if raw in PULLS:
                values[key] = raw
            else:
                warns.append(f"buttons.pull = {raw!r} 값이 잘못돼서 up을 써요.")
        elif key == "long_s":
            if _is_num(raw) and 0.3 <= raw <= 5:
                values[key] = float(raw)
            else:
                warns.append(f"buttons.long_s = {raw!r} 값이 잘못돼서 1.0을 써요.")
        else:
            warns.append(f"[buttons]에 모르는 항목 '{key}'가 있어서 무시해요.")
    return ButtonsConfig(**values)


def _parse_fan(table, pins: dict[str, PinSpec], warns: list[str]) -> FanConfig:
    if not isinstance(table, dict):
        warns.append("[fan]은 표여야 해요. 팬 없이 시작해요.")
        return FanConfig()
    values = {}
    for key, raw in table.items():
        if key == "pin":
            spec = pins.get(raw) if isinstance(raw, str) else None
            if spec is None:
                warns.append(f"fan.pin = {raw!r}: [gpio.pins]에 그 이름이 없어서 팬 없이 시작해요.")
            elif spec.mode not in ("out", "pwm"):
                warns.append(f"fan.pin = {raw!r}: out·pwm 핀이어야 해서 팬 없이 시작해요.")
            else:
                values["pin"] = raw
        elif key in ("on_c", "off_c"):
            if _is_num(raw) and 30 <= raw <= 90:
                values[key] = float(raw)
            else:
                warns.append(f"fan.{key} = {raw!r}는 30~90이어야 해서 기본값을 써요.")
        else:
            warns.append(f"[fan]에 모르는 항목 '{key}'가 있어서 무시해요.")
    fan = FanConfig(**values)
    if fan.off_c >= fan.on_c:
        warns.append("fan.off_c는 on_c보다 낮아야 해서 60/50을 써요.")
        fan = FanConfig(pin=fan.pin)
    return fan


def _parse_stats(table, warns: list[str]) -> StatsConfig:
    if not isinstance(table, dict):
        warns.append("[stats]는 표여야 해요. 기본값을 써요.")
        return StatsConfig()
    values = {}
    for key, raw in table.items():
        if key == "pinlog" and isinstance(raw, bool):
            values[key] = raw
        elif key == "keep_days" and _is_int(raw) and 1 <= raw <= 90:
            values[key] = raw
        elif key in ("pinlog", "keep_days"):
            warns.append(f"stats.{key} = {raw!r} 값이 잘못돼서 기본값을 써요.")
        else:
            warns.append(f"[stats]에 모르는 항목 '{key}'가 있어서 무시해요.")
    return StatsConfig(**values)


def _parse_scene(name: str, table, pins: dict[str, PinSpec], warns: list[str]) -> SceneSpec | None:
    where = f"[scene.{name}]"
    if not NAME_RE.match(name):
        warns.append(f"{where}: 이름 규칙(영문 소문자·숫자·_)에 맞지 않아서 빼요.")
        return None
    if not isinstance(table, dict):
        warns.append(f"{where}는 표여야 해서 빼요.")
        return None
    label = table.get("label", "")
    if not isinstance(label, str) or len(label) > 12:
        warns.append(f"scene.{name}.label이 잘못돼서 이름을 써요.")
        label = ""
    fade = table.get("fade_s", 0.0)
    if not _is_num(fade) or not 0 <= fade <= 60:
        warns.append(f"scene.{name}.fade_s = {fade!r}는 0~60이어야 해서 0을 써요.")
        fade = 0.0
    raw_pins = table.get("pins", {})
    if not isinstance(raw_pins, dict):
        warns.append(f"scene.{name}.pins는 표여야 해서 빼요.")
        return None
    items = []
    for pin_name, value in raw_pins.items():
        spec = pins.get(pin_name)
        if spec is None:
            if re.match(r"^zero[2-4]?\.", str(pin_name)):
                warns.append(f"scene.{name}: 제로 핀 '{pin_name}'은 config.toml 장면에 못 써요. LCD 장면에서 쓰세요.")
            else:
                warns.append(f"scene.{name}: '{pin_name}'은 등록된 핀이 아니라서 빼요.")
            continue
        try:
            kind, _ = parse_value(value)
        except ValueError:
            warns.append(f"scene.{name}.{pin_name} = {value!r}는 모르는 값이라서 빼요.")
            continue
        if not value_ok(spec.mode, kind):
            warns.append(f"scene.{name}.{pin_name} = {value!r}는 {spec.mode} 핀에 쓸 수 없어서 빼요.")
            continue
        items.append((pin_name, value))
    for key in table:
        if key not in ("label", "fade_s", "pins"):
            warns.append(f"{where}에 모르는 항목 '{key}'가 있어서 무시해요.")
    if len(items) > MAX_SCENE_PINS:
        warns.append(f"{where}: 핀은 {MAX_SCENE_PINS}개까지라서 뒤는 빼요.")
        items = items[:MAX_SCENE_PINS]
    return SceneSpec(name=name, label=label, pins=tuple(items), fade_s=float(fade))


def parse_gpio(data: dict, lcd, warns: list[str]) -> GpioConfig:
    """config.toml 전체(dict)에서 GPIO 묶음들을 읽는다."""
    gpio = data.get("gpio", {})
    if not isinstance(gpio, dict):
        warns.append("[gpio]는 표여야 해요. GPIO 없이 시작해요.")
        gpio = {}
    enabled = gpio.get("enabled", True)
    if not isinstance(enabled, bool):
        warns.append(f"gpio.enabled = {enabled!r} 값이 잘못돼서 true를 써요.")
        enabled = True
    for key in gpio:
        if key not in ("enabled", "pins"):
            warns.append(f"[gpio]에 모르는 항목 '{key}'가 있어서 무시해요.")
    locked = locked_pins(lcd)
    used: dict[int, str] = {}
    pins: dict[str, PinSpec] = {}
    raw_pins = gpio.get("pins", {})
    if not isinstance(raw_pins, dict):
        warns.append("[gpio.pins]는 표여야 해요. 핀 없이 시작해요.")
        raw_pins = {}
    # 버튼을 먼저 읽어서 버튼 핀과 겹치는 등록 핀을 뺀다
    buttons = _parse_buttons(data["buttons"], locked, used, warns) if "buttons" in data else ButtonsConfig()
    for name, table in raw_pins.items():
        spec = _parse_pin(str(name), table, locked, used, warns)
        if spec is not None:
            pins[spec.name] = spec
    fan = _parse_fan(data["fan"], pins, warns) if "fan" in data else FanConfig()
    stats = _parse_stats(data["stats"], warns) if "stats" in data else StatsConfig()
    scenes = []
    raw_scenes = data.get("scene", {})
    if not isinstance(raw_scenes, dict):
        warns.append("[scene.*]는 표여야 해요. 장면 없이 시작해요.")
        raw_scenes = {}
    for name, table in raw_scenes.items():
        sc = _parse_scene(str(name), table, pins, warns)
        if sc is not None:
            scenes.append(sc)
    tags = {f"pin:{n}" for n in pins} | {f"scene:{sc.name}" for sc in scenes}
    if buttons.pins():                     # 버튼 핀을 하나라도 적었으면 config가 정한다
        tags.add("buttons")
    if fan.pin:
        tags.add("fan")
    return GpioConfig(enabled=enabled, pins=tuple(pins.values()), buttons=buttons,
                      fan=fan, stats=stats, scenes=tuple(scenes), from_config=frozenset(tags))
