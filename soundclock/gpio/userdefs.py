"""LCD에서 만든 GPIO 설정(상태 파일)을 config.toml 설정과 합친다.

- 상태 파일: gpio_pins(핀 목록), gpio_scenes(장면 목록), gpio_buttons(역할 → 핀), gpio_fan(팬),
  zero_pins(제로 핀 목록 — 이름 앞에 "zero."(제로 1)·"zero2."(제로 2)…가 붙고, 번호는 제로마다 따로 센다.
  항목의 "slot"이 제로 칸 번호다. 없으면 제로 1 (3.2까지 만든 핀).
- config.toml에서 온 것이 먼저다. 이름이나 핀 번호가 겹치는 LCD 쪽 항목은 빼고 경고한다.
- 검사 규칙은 config와 똑같다 (spec.py의 _parse_* 함수를 그대로 쓴다).
"""
from __future__ import annotations

from dataclasses import replace

from ..zero.backend import MAX_ZEROS, ZERO_LOCKED, is_zero, zero_prefix, zero_slot
from .spec import (BUTTON_ROLES, ButtonsConfig, FanConfig, GpioConfig, _parse_buttons, _parse_fan, _parse_pin,
                   _parse_scene, locked_pins)

MAX_USER_PINS = 20
MAX_USER_SCENES = 10

# 핀 종류 (LCD에서 고르는 이름표): 키, 한국어, 중국어, 기본 모드
PIN_KINDS = (
    ("lamp", "전등", "灯", "out"),
    ("led", "LED", "LED", "pwm"),
    ("fan", "팬", "风扇", "out"),
    ("relay", "릴레이", "继电器", "out"),
    ("pump", "펌프", "水泵", "out"),
    ("heater", "히터", "加热器", "out"),
    ("motor", "모터", "电机", "pwm"),
    ("buzzer", "부저", "蜂鸣器", "buzzer"),
    ("servo", "서보", "舵机", "servo"),
    ("button", "버튼", "按钮", "in"),
    ("door", "문", "门", "in"),
    ("motion", "움직임", "人体感应", "in"),
    ("sensor", "센서", "传感器", "in"),
    ("flow", "유량계", "流量计", "count"),
    ("counter", "카운터", "计数器", "count"),
    ("pin", "핀", "引脚", "out"),
)
KIND_KEYS = tuple(k[0] for k in PIN_KINDS)

SCENE_KINDS = (
    ("movie", "영화", "电影"), ("sleep", "잠", "睡觉"), ("morning", "아침", "早晨"), ("away", "외출", "外出"),
    ("back", "귀가", "回家"), ("study", "공부", "学习"), ("party", "파티", "派对"), ("rest", "휴식", "休息"),
    ("read", "독서", "阅读"), ("clean", "청소", "打扫"), ("scene", "장면", "场景"),
)
SCENE_KEYS = tuple(k[0] for k in SCENE_KINDS)


def kind_info(key: str) -> tuple:
    for k in PIN_KINDS:
        if k[0] == key:
            return k
    return PIN_KINDS[-1]


def scene_info(key: str) -> tuple:
    for k in SCENE_KINDS:
        if k[0] == key:
            return k
    return SCENE_KINDS[-1]


def kind_title(key: str, lang: str) -> str:
    k = kind_info(key)
    return k[2] if lang == "zh" else k[1]


def scene_title(key: str, lang: str) -> str:
    k = scene_info(key)
    return k[2] if lang == "zh" else k[1]


def next_name(base: str, taken) -> str:
    """base, base2, base3 … 중 비어 있는 첫 이름."""
    taken = set(taken)
    if base not in taken:
        return base
    n = 2
    while f"{base}{n}" in taken:
        n += 1
    return f"{base}{n}"


def numbered_label(title: str, name: str, base: str) -> str:
    """이름 끝 숫자를 이름표에도 붙인다: lamp2 → "전등 2"."""
    suffix = name[len(base):] if name.startswith(base) else ""
    return f"{title} {suffix}"[:12] if suffix.isdigit() else title[:12]


def build_gpio(base: GpioConfig, state, lcd, warns: list[str]) -> GpioConfig:
    """config.toml의 GPIO 설정(base)에 상태 파일의 LCD 설정을 더한다."""
    locked = locked_pins(lcd)
    used: dict[int, str] = {}
    for role, pin in base.buttons.pins().items():
        used[pin] = f"버튼 {role}"
    for p in base.pins:
        used[p.pin] = p.name
    # 버튼 (config에 [buttons]가 없을 때만)
    buttons = base.buttons
    raw_buttons = getattr(state, "gpio_buttons", {}) or {}
    if base.editable("buttons") and raw_buttons:
        buttons = _parse_buttons(dict(raw_buttons), locked, used, warns)
    # 핀
    pins = {p.name: p for p in base.pins}
    for d in list(getattr(state, "gpio_pins", []) or [])[:MAX_USER_PINS]:
        if not isinstance(d, dict) or not isinstance(d.get("name"), str):
            warns.append("LCD 핀 하나가 잘못돼서 빼요.")
            continue
        name = d["name"]
        if name in pins:
            warns.append(f"LCD 핀 '{name}'은 config.toml에 같은 이름이 있어서 빼요.")
            continue
        table = {k: v for k, v in d.items() if k not in ("name", "kind")}
        spec = _parse_pin(name, table, locked, used, warns)
        if spec is not None:
            pins[name] = spec
    # 제로 핀 (제로마다 번호를 따로 센다)
    zused: dict[int, dict[int, str]] = {}
    for d in list(getattr(state, "zero_pins", []) or [])[:MAX_USER_PINS]:
        if not isinstance(d, dict) or not isinstance(d.get("name"), str):
            warns.append("제로 핀 하나가 잘못돼서 빼요.")
            continue
        slot = pin_slot(d)
        table = {k: v for k, v in d.items() if k not in ("name", "kind", "slot")}
        spec = _parse_pin(d["name"], table, ZERO_LOCKED, zused.setdefault(slot, {}), warns)
        if spec is not None:
            full = zero_prefix(slot) + spec.name
            if full in pins:
                warns.append(f"제로 핀 '{full}'이 두 번 있어서 하나만 써요.")
                continue
            pins[full] = replace(spec, name=full)
    # 팬 (config에 [fan]이 없을 때만)
    fan = base.fan
    raw_fan = getattr(state, "gpio_fan", {}) or {}
    if base.editable("fan") and raw_fan:
        fan = _parse_fan(dict(raw_fan), pins, warns)
    # 장면
    scenes = list(base.scenes)
    names = {s.name for s in scenes}
    for d in list(getattr(state, "gpio_scenes", []) or [])[:MAX_USER_SCENES]:
        if not isinstance(d, dict) or not isinstance(d.get("name"), str):
            warns.append("LCD 장면 하나가 잘못돼서 빼요.")
            continue
        if d["name"] in names:
            warns.append(f"LCD 장면 '{d['name']}'은 config.toml에 같은 이름이 있어서 빼요.")
            continue
        table = {k: v for k, v in d.items() if k in ("label", "fade_s", "pins")}
        sc = _parse_scene(d["name"], table, pins, warns)
        if sc is not None:
            scenes.append(sc)
            names.add(sc.name)
    return replace(base, pins=tuple(pins.values()), buttons=buttons, fan=fan, scenes=tuple(scenes))


def pin_slot(d: dict) -> int:
    """zero_pins 항목의 제로 칸 (없거나 이상하면 1)."""
    s = d.get("slot", 1)
    return s if isinstance(s, int) and not isinstance(s, bool) and 1 <= s <= MAX_ZEROS else 1


def free_pins(cfg: GpioConfig, lcd, keep: int | None = None) -> list[int]:
    """새로 쓸 수 있는 BCM 번호 (2~27, 잠기지 않고 아무도 안 쓰는 것). keep은 지금 고치는 핀의 번호."""
    locked = locked_pins(lcd)
    taken = {p.pin for p in cfg.pins if not is_zero(p.name)} | set(cfg.buttons.pins().values())
    return [n for n in range(2, 28) if n not in locked and (n not in taken or n == keep)]


def free_zero_pins(cfg: GpioConfig, keep: int | None = None, slot: int = 1) -> list[int]:
    """slot번 제로에서 새로 쓸 수 있는 BCM 번호."""
    taken = {p.pin for p in cfg.pins if zero_slot(p.name) == slot}
    return [n for n in range(2, 28) if n not in ZERO_LOCKED and (n not in taken or n == keep)]


def button_dict(b: ButtonsConfig) -> dict:
    d = {r: getattr(b, r) for r in BUTTON_ROLES}
    d.update(pull=b.pull, long_s=b.long_s)
    return d


def fan_dict(f: FanConfig) -> dict:
    return {"pin": f.pin, "on_c": f.on_c, "off_c": f.off_c} if f.pin else {"on_c": f.on_c, "off_c": f.off_c}
