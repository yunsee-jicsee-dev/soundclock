"""LCD에서 만드는 설정 (2단계): 핀 등록·고치기, 장면 만들기, GPIO 설정(버튼·팬), 동작 연결.

config.toml 없이 화면과 키만으로 다 할 수 있게 한다. 저장하면 상태 파일에 들어가고
GPIO 묶음이 바로 다시 맞춘다 (App.apply_setting → hub.rebuild / hub.reload_binds).
config.toml에서 온 항목은 보기만 한다.
"""
from __future__ import annotations

from dataclasses import replace

from .. import appids
from ..binds import (LINK_EVENTS, LINK_TEXT, MAX_LCD_BINDS, NOTE_NATURALS, Bind, action_text, days_text, note_text, parse_action,
                     parse_when, short_secs, when_text)
from ..gpio.pinmap import BCM_TO_PHYS
from ..gpio.spec import MODES, _parse_buttons, _parse_pin, _parse_scene, locked_pins
from ..gpio.userdefs import (MAX_USER_PINS, MAX_USER_SCENES, PIN_KINDS, SCENE_KINDS, button_dict, fan_dict,
                             free_pins, free_zero_pins, kind_info, kind_title, next_name, numbered_label,
                             pin_slot, scene_title)
from ..render.pages import W, _faces, _text
from ..zero.backend import ZERO_LOCKED, is_zero, short_name, zero_prefix, zero_slot
from ..zero.names import slotify, zero_name
from . import fmt
from .base import ListView, Outcome, Row, Screen, tr
from .form import Field, FormScreen, cannot_delete, delete_via

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731
# 새 제로 핀은 다른 일을 겸하지 않는 핀부터 (2·3 I2C, 7~11 SPI, 14·15 UART, 18~21 PCM은 뒤로)
ZERO_PLAIN_FIRST = (17, 27, 22, 23, 24, 25, 5, 6, 16, 26, 12, 13, 4)


def _setting(key, value):
    from ..render.screen import SettingsChange
    return SettingsChange(key, value)


def _yes_no(lang):
    return [(True, KO_ZH(lang, "예", "是")), (False, KO_ZH(lang, "아니요", "否"))]


def _pin_text(n: int) -> str:
    return f"GPIO{n} · #{BCM_TO_PHYS.get(n, '?')}"


def _mins(lang, values) -> list:
    return [(m, KO_ZH(lang, "안 함", "不用") if m == 0 else short_secs(m * 60, lang)) for m in values]


def _first_warning(warns: list[str]) -> str:
    return warns[0][:60] if warns else ""


# ── 핀 등록·고치기 ────────────────────────────────────────────────────

MODE_FIELDS = {
    "out": ("active_high", "initial", "follow", "watts", "auto_off_min", "warn_on_min"),
    "pwm": ("active_high", "follow", "watts", "auto_off_min", "warn_on_min"),
    "buzzer": ("passive", "active_high"),
    "servo": ("min_us", "max_us"),
    "in": ("pull", "bounce_ms"),
    "count": ("pull", "edge", "per_unit", "unit"),
}
DEFAULTS = {"active_high": True, "initial": False, "follow": "", "watts": 0.0, "auto_off_min": 0.0,
            "warn_on_min": 0.0, "passive": True, "min_us": 500, "max_us": 2500, "pull": "up", "bounce_ms": 30,
            "edge": "rising", "per_unit": 0.0, "unit": ""}


def dev_slot(dev: str) -> int:
    """PinEdit "기기" 값 → 제로 칸 ("pi" → 0, "zero" → 1, "zero2" → 2)."""
    if dev == "zero":
        return 1
    if dev.startswith("zero") and dev[4:].isdigit():
        return int(dev[4:])
    return 0


def slot_dev(slot: int) -> str:
    return "pi" if slot <= 0 else ("zero" if slot == 1 else f"zero{slot}")


class PinEdit(FormScreen):
    """새 핀 또는 LCD에서 만든 핀 고치기. Enter 저장, 0 두 번 지우기.

    "기기" 칸: Pi 4 핀인지 제로 핀인지 (제로 핀은 이름 앞에 "zero."가 붙고 번호를 따로 센다).
    제로가 여러 대면 "제로 1"·"제로 2"… 중에서 고른다 (제로 2 핀은 "zero2.이름").
    이미 있는 핀은 기기를 못 바꾼다 (지우고 새로 만든다).
    """
    app_id = "pinedit"

    def __init__(self, core, fonts, svc, name: str | None = None, lang: str = "ko", dev: str = "pi"):
        hub = svc.hub if svc is not None else None
        self.name = name
        self.index = None
        values = dict(DEFAULTS)
        if name is not None:
            slot = zero_slot(name) if is_zero(name) else 0
        else:
            slot = dev_slot(dev)
        values["dev"] = slot_dev(slot)
        if name is not None and hub is not None:
            lst = list(hub.state.zero_pins if slot else hub.state.gpio_pins)
            short = short_name(name)
            for i, d in enumerate(lst):
                if isinstance(d, dict) and d.get("name") == short and (not slot or pin_slot(d) == slot):
                    self.index = i
                    values.update(d)
                    break
        values.pop("slot", None)
        self.hub_ = hub
        zs = getattr(svc, "zeros", None) if svc is not None else None
        self.zcount = zs.count if zs is not None else 1
        links = zs.links() if zs is not None else [getattr(svc, "zero", None) if svc is not None else None]
        paired = any(z is not None and z.paired for z in links)
        # 제로를 안 쓰면 "기기" 칸은 숨긴다 (짝을 맺었거나 제로 핀이 있을 때만)
        self.show_dev = bool(slot) or paired or bool(hub is not None and hub.state.zero_pins)
        if self.index is None:                       # 새 핀
            values.update(self._new_values(values["dev"], "lamp", lang))
        values.setdefault("kind", "pin")
        self.can_delete = self.index is not None
        super().__init__(core, fonts, svc, values)

    @property
    def zero(self) -> bool:
        return dev_slot(self.values.get("dev", "pi")) > 0

    @property
    def slot(self) -> int:
        """제로 칸 (Pi 4 핀이면 0)."""
        return dev_slot(self.values.get("dev", "pi"))

    def _link(self):
        """이 핀의 제로 연결."""
        zs = getattr(self.svc, "zeros", None) if self.svc is not None else None
        if zs is not None:
            return zs.link(self.slot)
        return getattr(self.svc, "zero", None) if self.svc is not None and self.slot == 1 else None

    def _zword(self, lang: str) -> str:
        """"제로" / 여러 대면 "제로 2"."""
        return zero_name(self.slot, lang, self.zcount > 1 or self.slot > 1)

    def _taken(self, dev: str) -> list[str]:
        hub = self.hub_
        if hub is None:
            return []
        slot = dev_slot(dev)
        if slot:
            return [short_name(p.name) for p in hub.cfg.pins if is_zero(p.name) and zero_slot(p.name) == slot]
        return [p.name for p in hub.cfg.pins if not is_zero(p.name)]

    def _free_for(self, dev: str, keep: int | None = None) -> list[int]:
        hub = self.hub_
        slot = dev_slot(dev)
        if hub is None:
            return [n for n in range(2, 28) if not slot or n not in ZERO_LOCKED]
        if slot:
            return free_zero_pins(hub.cfg, keep=keep, slot=slot)
        return free_pins(hub.cfg, hub.lcd, keep=keep)

    def _new_values(self, dev: str, kind: str, lang: str) -> dict:
        k = kind_info(kind)
        name = next_name(k[0], self._taken(dev))
        free = self._free_for(dev)
        if dev_slot(dev):            # 제로는 센서 상자이기도 해서 I2C(2·3)·SPI·UART 핀은 뒤로 미룬다
            plain = [p for p in ZERO_PLAIN_FIRST if p in free]
            free = plain + [p for p in free if p not in plain]
        return {"kind": k[0], "name": name, "pin": free[0] if free else 17, "mode": k[3],
                "label": numbered_label(kind_title(k[0], lang), name, k[0])}

    def title(self, lang):
        if self.zero:
            z = self._zword(lang)
            if self.index is not None:
                return KO_ZH(lang, f"{z} 핀 고치기", f"编辑 {z} 引脚")
            return KO_ZH(lang, f"새 {z} 핀", f"新 {z} 引脚")
        return KO_ZH(lang, "핀 고치기", "编辑引脚") if self.index is not None else KO_ZH(lang, "새 핀", "新引脚")

    def _dev_options(self, lang) -> list:
        """"기기" 칸 값: Pi 4 + 제로 (여러 대면 제로 1~N, 지금 핀의 칸은 늘 넣는다)."""
        n = max(self.zcount, self.slot)
        if n <= 1:
            return [("pi", "Pi 4"), ("zero", KO_ZH(lang, "제로", "Zero"))]
        return [("pi", "Pi 4")] + [(slot_dev(s), zero_name(s, lang)) for s in range(1, n + 1)]

    def _free(self) -> list[int]:
        hub = self.hub_
        dev = self.values.get("dev", "pi")
        keep = self.values.get("pin") if self.index is not None else None
        # 고치는 중인 핀은 자기 번호를 그대로 쓸 수 있다
        cur = hub.gpio.spec(self.name) if (hub is not None and self.name) else None
        return self._free_for(dev, keep=cur.pin if cur else keep)

    def fields(self, lang):
        v = self.values
        mode = v.get("mode", "out")
        fs = [Field("dev", KO_ZH(lang, "기기", "设备"), self._dev_options(lang),
                    locked=self.index is not None)] if self.show_dev else []
        fs += [
            Field("kind", KO_ZH(lang, "종류", "类型"), [(k[0], kind_title(k[0], lang)) for k in PIN_KINDS]),
            Field("pin", KO_ZH(lang, "핀", "引脚"), [(n, _pin_text(n)) for n in self._free()]),
            Field("mode", KO_ZH(lang, "모드", "模式"), [(m, fmt.mode_name(m, lang)) for m in MODES]),
        ]
        for key in MODE_FIELDS.get(mode, ()):
            fs.append(self._mode_field(key, lang))
        return fs

    def _mode_field(self, key, lang) -> Field:
        if key == "active_high":
            return Field(key, KO_ZH(lang, "켜짐 신호", "有效电平"), [(True, KO_ZH(lang, "높음", "高")),
                                                                 (False, KO_ZH(lang, "낮음", "低"))])
        if key == "initial":
            return Field(key, KO_ZH(lang, "처음 상태", "初始"), [(False, KO_ZH(lang, "꺼짐", "关")),
                                                             (True, KO_ZH(lang, "켜짐", "开"))])
        if key == "follow":
            return Field(key, KO_ZH(lang, "소리 따라", "跟随声音"), [("", KO_ZH(lang, "안 함", "不用")),
                                                                ("level", KO_ZH(lang, "소리 크기", "音量")),
                                                                ("voiced", KO_ZH(lang, "휘파람", "口哨"))])
        if key == "watts":
            return Field(key, KO_ZH(lang, "전력", "功率"),
                         [(float(w), "-" if w == 0 else f"{w}W") for w in (0, 1, 3, 5, 10, 15, 20, 40, 60, 100,
                                                                         200, 500, 1000, 2000)])
        if key == "auto_off_min":
            return Field(key, KO_ZH(lang, "자동 끄기", "自动关闭"),
                         _mins(lang, (0.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 240.0, 480.0)))
        if key == "warn_on_min":
            return Field(key, KO_ZH(lang, "켜짐 경고", "长开提醒"),
                         _mins(lang, (0.0, 10.0, 30.0, 60.0, 120.0, 240.0)))
        if key == "passive":
            return Field(key, KO_ZH(lang, "부저", "蜂鸣器"), [(True, KO_ZH(lang, "수동(음높이)", "无源")),
                                                            (False, KO_ZH(lang, "능동", "有源"))])
        if key in ("min_us", "max_us"):
            rng = range(300, 1550, 50) if key == "min_us" else range(1500, 3050, 50)
            return Field(key, KO_ZH(lang, "최소 펄스" if key == "min_us" else "최대 펄스",
                                    "最小脉宽" if key == "min_us" else "最大脉宽"), [(n, f"{n}µs") for n in rng])
        if key == "pull":
            return Field(key, KO_ZH(lang, "풀", "上下拉"), [("up", KO_ZH(lang, "풀업", "上拉")),
                                                         ("down", KO_ZH(lang, "풀다운", "下拉")),
                                                         ("none", KO_ZH(lang, "없음", "无"))])
        if key == "bounce_ms":
            return Field(key, KO_ZH(lang, "떨림 무시", "去抖"), [(n, f"{n}ms") for n in (0, 10, 20, 30, 50, 100, 200)])
        if key == "edge":
            return Field(key, KO_ZH(lang, "셀 때", "计数沿"), [("rising", KO_ZH(lang, "올라갈 때", "上升沿")),
                                                             ("falling", KO_ZH(lang, "내려갈 때", "下降沿")),
                                                             ("both", KO_ZH(lang, "둘 다", "双沿"))])
        if key == "per_unit":
            return Field(key, KO_ZH(lang, "단위당 펄스", "每单位脉冲"),
                         [(float(n), "-" if n == 0 else f"{n:g}") for n in (0, 1, 2, 4, 10, 20, 100, 450, 1000)])
        if key == "unit":
            return Field(key, KO_ZH(lang, "단위", "单位"), [("", "-"), ("L", "L"), ("m", "m"),
                                                         ("rev", KO_ZH(lang, "바퀴", "圈")), ("회", "회")])
        return Field(key, key, [])

    def changed(self, key, lang):
        v = self.values
        if key == "dev" and self.index is None:      # 새 핀: 기기를 바꾸면 이름·번호를 그 기기에서 다시 고른다
            v.update(self._new_values(v["dev"], v.get("kind", "lamp"), lang))
            return
        if key == "kind":
            k = kind_info(v["kind"])
            if self.index is None:                   # 새 핀: 이름과 기본 모드도 종류를 따른다
                v["name"] = next_name(k[0], self._taken(v.get("dev", "pi")))
                v["mode"] = k[3]
            v["label"] = numbered_label(kind_title(k[0], lang), v["name"], k[0])

    def _dict(self) -> dict:
        v = self.values
        mode = v.get("mode", "out")
        d = {"name": v["name"], "kind": v.get("kind", "pin"), "pin": int(v["pin"]), "mode": mode,
             "label": v.get("label", "")[:12]}
        for key in MODE_FIELDS.get(mode, ()):
            if v.get(key, DEFAULTS[key]) != DEFAULTS[key]:
                d[key] = v[key]
        return d

    def save(self, v):
        hub = self.hub
        if hub is None:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "GPIO가 꺼져 있어요", "GPIO 已关闭")))
        zero = self.zero
        key = "zero_pins" if zero else "gpio_pins"
        lst = [dict(x) for x in getattr(hub.state, key)]
        if self.index is None and len(lst) >= MAX_USER_PINS:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, f"핀은 {MAX_USER_PINS}개까지예요",
                                                                 f"最多 {MAX_USER_PINS} 个引脚")))
        d = self._dict()
        warns: list[str] = []
        slot = self.slot
        if zero:                                     # 제로 핀은 그 제로 안에서만 겹치지 않으면 된다
            full = zero_prefix(slot) + d["name"]
            used = {p.pin: p.name for p in hub.cfg.pins
                    if is_zero(p.name) and zero_slot(p.name) == slot and p.name != full}
            locked = ZERO_LOCKED
        else:
            used = {p.pin: p.name for p in hub.cfg.pins if p.name != d["name"] and not is_zero(p.name)}
            used.update({pin: f"버튼 {r}" for r, pin in hub.cfg.buttons.pins().items()})
            locked = locked_pins(hub.lcd)
        table = {k: x for k, x in d.items() if k not in ("name", "kind")}
        if _parse_pin(d["name"], table, locked, used, warns) is None:
            return Outcome(toast=(self.title(v.lang), _first_warning(warns)))
        if zero and slot >= 2:
            d["slot"] = slot                         # 제로 1 핀은 예전처럼 "slot" 없이
        if self.index is None:
            lst.append(d)
        else:
            lst[self.index] = d
        where = f"{self._zword(v.lang)} " if zero else ""
        out = Outcome(pop=True, setting=_setting(key, lst),
                      toast=(KO_ZH(v.lang, "핀 저장", "已保存引脚"), f"{d['label'] or d['name']} · {where}GPIO{d['pin']}"))
        z = self._link() if zero else None
        if zero and (z is None or not z.online):
            later = KO_ZH(v.lang, "제로가 붙으면 맞춰요", "Zero 连上后同步")
            if self.zcount > 1 or slot > 1:
                later = slotify(later, slot, v.lang)  # "제로 2가 붙으면 맞춰요"
            out = replace(out, toast=(out.toast[0], f"{out.toast[1]} · {later}"))
        return out

    def delete(self, v):
        key = "zero_pins" if self.zero else "gpio_pins"
        lst = [dict(x) for x in getattr(self.hub.state, key)]
        del lst[self.index]
        return Outcome(pop=2, setting=_setting(key, lst),
                       toast=(KO_ZH(v.lang, "핀 지움", "已删除引脚"), self.values.get("label") or self.name))


# ── 장면 만들기 ───────────────────────────────────────────────────────

def _value_options(mode: str, lang: str) -> list:
    keep = [("", KO_ZH(lang, "그대로", "不变"))]
    base = [("on", KO_ZH(lang, "켜기", "开")), ("off", KO_ZH(lang, "끄기", "关")),
            ("toggle", KO_ZH(lang, "토글", "切换"))]
    if mode == "pwm":
        return keep + base + [(f"{n}%", f"{n}%") for n in range(10, 100, 10)]
    if mode == "servo":
        return keep + [("off", KO_ZH(lang, "끄기", "关"))] + [(f"{a}deg", f"{a}°") for a in range(-90, 91, 15)]
    return keep + base


class SceneEdit(FormScreen):
    app_id = "sceneedit"

    def __init__(self, core, fonts, svc, name: str | None = None, lang: str = "ko"):
        hub = svc.hub if svc is not None else None
        self.name = name
        self.index = None
        values = {"kind": "movie", "fade_s": 0.0}
        lst = list(hub.state.gpio_scenes) if hub else []
        if name is not None:
            for i, d in enumerate(lst):
                if d.get("name") == name:
                    self.index = i
                    values.update(name=name, kind=d.get("kind", "scene"), fade_s=float(d.get("fade_s", 0.0)),
                                  label=d.get("label", ""))
                    for pin, val in (d.get("pins") or {}).items():
                        values[f"p:{pin}"] = val
                    break
        if self.index is None:
            taken = hub.scenes.names() if hub else []
            values["name"] = next_name("movie", taken)
            values["label"] = numbered_label(scene_title("movie", lang), values["name"], "movie")
        self.can_delete = self.index is not None
        super().__init__(core, fonts, svc, values)

    def title(self, lang):
        return KO_ZH(lang, "장면 고치기", "编辑场景") if self.index is not None else KO_ZH(lang, "새 장면", "新场景")

    def _outputs(self):
        hub = self.hub
        if hub is None:
            return []
        return [hub.gpio.spec(n) for n in hub.gpio.names if hub.gpio.spec(n).is_output]

    def fields(self, lang):
        fs = [Field("kind", KO_ZH(lang, "이름", "名称"), [(k[0], k[2] if lang == "zh" else k[1]) for k in SCENE_KINDS]),
              Field("fade_s", KO_ZH(lang, "서서히", "渐变"),
                    [(float(s), KO_ZH(lang, "바로", "立即") if s == 0 else f"{s:g}s")
                     for s in (0, 0.5, 1, 2, 3, 5, 10, 30)])]
        for spec in self._outputs():
            fs.append(Field(f"p:{spec.name}", spec.title, _value_options(spec.mode, lang)))
        return fs

    def changed(self, key, lang):
        if key == "kind":
            v = self.values
            if self.index is None:
                taken = self.hub.scenes.names() if self.hub else []
                v["name"] = next_name(v["kind"], taken)
            v["label"] = numbered_label(scene_title(v["kind"], lang), v["name"], v["kind"])

    def _dict(self) -> dict:
        v = self.values
        pins = {k[2:]: x for k, x in v.items() if k.startswith("p:") and x}
        return {"name": v["name"], "kind": v["kind"], "label": v.get("label", "")[:12],
                "fade_s": float(v.get("fade_s", 0.0)), "pins": pins}

    def save(self, v):
        hub = self.hub
        if hub is None:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "GPIO가 꺼져 있어요", "GPIO 已关闭")))
        d = self._dict()
        if not d["pins"]:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "바꿀 핀을 하나 이상 골라요", "请至少选一个引脚")))
        lst = [dict(x) for x in hub.state.gpio_scenes]
        if self.index is None and len(lst) >= MAX_USER_SCENES:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, f"장면은 {MAX_USER_SCENES}개까지예요",
                                                                 f"最多 {MAX_USER_SCENES} 个场景")))
        warns: list[str] = []
        pins = {p.name: p for p in hub.cfg.pins}
        if _parse_scene(d["name"], {k: d[k] for k in ("label", "fade_s", "pins")}, pins, warns) is None or warns:
            return Outcome(toast=(self.title(v.lang), _first_warning(warns)))
        if self.index is None:
            lst.append(d)
        else:
            lst[self.index] = d
        return Outcome(pop=True, setting=_setting("gpio_scenes", lst),
                       toast=(KO_ZH(v.lang, "장면 저장", "已保存场景"),
                              KO_ZH(v.lang, f"{d['label']} · 핀 {len(d['pins'])}개", f"{d['label']} · {len(d['pins'])} 个引脚")))

    def delete(self, v):
        lst = [dict(x) for x in self.hub.state.gpio_scenes]
        del lst[self.index]
        return Outcome(pop=True, setting=_setting("gpio_scenes", lst),
                       toast=(KO_ZH(v.lang, "장면 지움", "已删除场景"), self.values.get("label") or self.name))


# ── GPIO 설정: 버튼 · 팬 · 기록 ──────────────────────────────────────

ROLE_NAMES = {"ko": {"up": "버튼 위", "down": "버튼 아래", "left": "버튼 왼쪽", "right": "버튼 오른쪽",
                     "ok": "버튼 확인", "back": "버튼 뒤로"},
              "zh": {"up": "按键 上", "down": "按键 下", "left": "按键 左", "right": "按键 右",
                     "ok": "按键 确认", "back": "按键 返回"}}
ROLES = ("up", "down", "left", "right", "ok", "back")


class GpioSettingsApp(FormScreen):
    """GPIO 설정 (메뉴 GPIO → GPIO 설정). LCD 조작용 버튼 6개, 팬, 핀 기록."""
    app_id = "gpioset"
    METERS = ("long_s", "on_c", "off_c")

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {})
        self._loaded = False

    def on_show(self, v):
        self._load(v)

    def key(self, cmd, v):
        if not self._loaded:
            self._load(v)
        return super().key(cmd, v)

    def render(self, fb, v):
        if not self._loaded:
            self._load(v)
        super().render(fb, v)

    def _load(self, v):
        hub = self.hub
        vals = {}
        if hub is not None:
            b = button_dict(hub.cfg.buttons)
            for r in ROLES:
                vals[f"b:{r}"] = b[r]
            vals.update(pull=b["pull"], long_s=b["long_s"], fan=hub.cfg.fan.pin, on_c=hub.cfg.fan.on_c,
                        off_c=hub.cfg.fan.off_c)
        vals["pinlog"] = v.state.pinlog_on
        self.values = vals
        self.dirty = False
        self._loaded = True

    def fields(self, lang):
        hub = self.hub
        fs = []
        if hub is not None:
            locked_b = not hub.cfg.editable("buttons")
            locked_f = not hub.cfg.editable("fan")
            mine = set(hub.cfg.buttons.pins().values())
            free = [n for n in free_pins(hub.cfg, hub.lcd)] + sorted(mine)
            for r in ROLES:
                opts = [(-1, KO_ZH(lang, "없음", "无"))] + [(n, _pin_text(n)) for n in sorted(set(free))]
                fs.append(Field(f"b:{r}", ROLE_NAMES["zh" if lang == "zh" else "ko"][r], opts, locked=locked_b))
            fs.append(Field("pull", KO_ZH(lang, "버튼 풀", "按键上下拉"),
                            [("up", KO_ZH(lang, "풀업", "上拉")), ("down", KO_ZH(lang, "풀다운", "下拉"))],
                            locked=locked_b))
            fs.append(Field("long_s", KO_ZH(lang, "길게 누르기", "长按"),
                            [(s, f"{s:g}s") for s in (0.5, 1.0, 1.5, 2.0, 3.0)], locked=locked_b))
            outs = [(n, hub.gpio.spec(n).title) for n in hub.gpio.names
                    if hub.gpio.spec(n).mode in ("out", "pwm") and not is_zero(n)]       # 팬은 Pi 4 핀만
            fs.append(Field("fan", KO_ZH(lang, "팬 핀", "风扇引脚"), [("", KO_ZH(lang, "없음", "无"))] + outs,
                            locked=locked_f))
            fs.append(Field("on_c", KO_ZH(lang, "팬 켜짐", "风扇开"),
                            [(float(c), f"{c}°C") for c in range(45, 85, 5)], locked=locked_f))
            fs.append(Field("off_c", KO_ZH(lang, "팬 꺼짐", "风扇关"),
                            [(float(c), f"{c}°C") for c in range(35, 80, 5)], locked=locked_f))
        fs.append(Field("pinlog", KO_ZH(lang, "핀 기록 파일", "引脚记录文件"), [(True, KO_ZH(lang, "켜짐", "开")),
                                                                         (False, KO_ZH(lang, "꺼짐", "关"))]))
        return fs

    def save(self, v):
        hub = self.hub
        out = []
        if v.state.pinlog_on != self.values.get("pinlog"):
            out.append(_setting("pinlog_on", bool(self.values.get("pinlog"))))
        if hub is not None:
            vals = self.values
            if hub.cfg.editable("buttons"):
                b = {r: vals[f"b:{r}"] for r in ROLES}
                b.update(pull=vals["pull"], long_s=vals["long_s"])
                pins = [p for p in (b[r] for r in ROLES) if p >= 0]
                if len(pins) != len(set(pins)):
                    return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "버튼 둘이 같은 핀이에요", "两个按键用了同一引脚")))
                warns: list[str] = []
                used = {p.pin: p.name for p in hub.cfg.pins if not is_zero(p.name)}
                _parse_buttons(dict(b), locked_pins(hub.lcd), used, warns)
                if warns:
                    return Outcome(toast=(self.title(v.lang), _first_warning(warns)))
                if b != button_dict(hub.cfg.buttons):
                    out.append(_setting("gpio_buttons", b))
            if hub.cfg.editable("fan"):
                if vals["off_c"] >= vals["on_c"]:
                    return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "팬 꺼짐 온도가 켜짐보다 낮아야 해요",
                                                                         "关闭温度要低于开启温度")))
                f = {"pin": vals["fan"], "on_c": vals["on_c"], "off_c": vals["off_c"]} if vals["fan"] else \
                    {"on_c": vals["on_c"], "off_c": vals["off_c"]}
                if f != fan_dict(hub.cfg.fan):
                    out.append(_setting("gpio_fan", f))
        return Outcome(pop=True, setting=out or None,
                       toast=(self.title(v.lang), KO_ZH(v.lang, "저장했어요", "已保存") if out else
                              KO_ZH(v.lang, "바뀐 것이 없어요", "没有变化")))


# ── 동작 연결 ─────────────────────────────────────────────────────────

WHEN_KINDS = ("note", "melody", "clap", "knock", "morse", "pin", "hold", "time", "temp", "loud", "hour", "alarm",
              "timer", "start", "usb", "lan", "wifi", "net", "zero", "zero2", "zero3", "zero4")
DO_KINDS = ("pin", "scene", "open", "lcd", "theme", "notify", "sound", "morse", "timer", "stopwatch", "alarm", "key")
TIMER_MINUTES = (1, 3, 5, 10, 15, 20, 25, 30, 45, 60, 90, 120)
MORSE_WORDS = ("SOS", "OK", "HI", "ON", "OFF", "GO", "YES", "NO", "A", "B", "C")
SOUND_KINDS = ("beep", "chime", "click")
NOTIFY_PRESETS = {
    "ko": ("알림", "확인하세요", "문이 열렸어요", "물 주세요", "쉬는 시간", "다 됐어요", "일어나세요", "누가 왔어요"),
    "zh": ("提醒", "请查看", "门开了", "该浇水了", "休息一下", "完成了", "起床了", "有人来了"),
}
DAY_PRESETS = ((), (1, 2, 3, 4, 5), (6, 7), (1,), (2,), (3,), (4,), (5,), (6,), (7,))


def _when_kinds_text(lang, multi: bool = False):
    """조건 이름. 제로가 여러 대면 "제로 1 연결"·"제로 2 연결"…"""
    d = _when_kinds_base(lang)
    zh = lang == "zh"
    for n in range(2, 5):
        d[f"zero{n}"] = f"Zero {n} 连接" if zh else f"제로 {n} 연결"
    if multi:
        d["zero"] = "Zero 1 连接" if zh else "제로 1 연결"
    return d


def _when_kinds_base(lang):
    ko = {"note": "음(휘파람)", "melody": "멜로디", "clap": "박수", "knock": "비밀 박자", "morse": "모스 단어",
          "pin": "핀 입력", "hold": "오래 켜짐/꺼짐", "time": "시각", "temp": "CPU 온도", "loud": "큰 소리",
          "hour": "매시 정각", "alarm": "알람이 울릴 때", "timer": "타이머가 끝날 때", "start": "시작할 때",
          "usb": "USB 꽂기·뽑기", "lan": "랜선", "wifi": "Wi-Fi", "net": "인터넷", "zero": "제로 연결"}
    zh = {"note": "音(口哨)", "melody": "旋律", "clap": "拍手", "knock": "暗号节奏", "morse": "摩尔斯单词",
          "pin": "引脚输入", "hold": "长时间开/关", "time": "时间", "temp": "CPU 温度", "loud": "大声",
          "hour": "整点", "alarm": "闹钟响时", "timer": "计时结束时", "start": "启动时",
          "usb": "USB 插拔", "lan": "网线", "wifi": "Wi-Fi", "net": "网络", "zero": "Zero 连接"}
    return zh if lang == "zh" else ko


def _do_kinds_text(lang):
    ko = {"pin": "핀", "scene": "장면", "open": "앱 열기", "lcd": "화면 이동", "theme": "테마", "notify": "알림",
          "sound": "소리 내기", "morse": "모스 보내기", "timer": "타이머 시작", "stopwatch": "스톱워치",
          "alarm": "알람 끄기", "key": "키 누르기"}
    zh = {"pin": "引脚", "scene": "场景", "open": "打开应用", "lcd": "切换画面", "theme": "主题", "notify": "通知",
          "sound": "发声", "morse": "发送摩尔斯", "timer": "开始计时", "stopwatch": "秒表",
          "alarm": "关闭闹钟", "key": "按键"}
    return zh if lang == "zh" else ko


def revert_info(v: dict) -> bool | None:
    """편집기 값으로 본 '끝나면' 칸: 끝이 있는 조건 + 되돌릴 수 있는 동작이면 기본값, 아니면 None."""
    wk, dk = v.get("wk"), v.get("dk")
    if dk not in ("pin", "scene") or (dk == "pin" and v.get("dval") == "pulse"):
        return None
    if wk == "pin":
        return False if v.get("pev") in ("press", "long") else None
    if wk in ("hold", "temp", "loud", "alarm", "timer") or wk in LINK_EVENTS:
        return True
    return None


def bind_to_form(d: dict) -> dict:
    """저장한 연결(dict) → 편집기 값."""
    vals = {"cooldown": float(d.get("cooldown", 1.0)), "enabled": bool(d.get("enabled", True))}
    if isinstance(d.get("revert"), bool):
        vals["revert"] = d["revert"]
    try:
        w = parse_when(d.get("when"))
    except ValueError:
        w = None
    if w is not None:
        if w.kind == "pin" and w.event in ("on_for", "off_for"):
            vals.update(wk="hold", hpin=w.pin, hev=w.event, secs=int(w.secs))
        elif w.kind == "pin":
            vals.update(wk="pin", pin=w.pin, pev=w.event)
        elif w.kind == "note":
            vals.update(wk="note", note=w.arg)
        elif w.kind == "clap":
            vals.update(wk="clap", clap=w.arg)
        elif w.kind == "melody":
            vals.update(wk="melody", melody=w.arg)
        elif w.kind == "knock":
            vals.update(wk="knock", knock=w.arg)
        elif w.kind == "morse":
            vals.update(wk="morse", word=w.arg)
        elif w.kind == "time":
            vals.update(wk="time", hh=w.hh, mm=w.mm, days=tuple(w.days))
        elif w.kind == "temp":
            vals.update(wk="temp", op=w.op, tnum=int(w.num))
        elif w.kind == "loud":
            vals.update(wk="loud", lnum=int(w.num))
        elif w.kind in LINK_EVENTS:
            vals.update(wk=w.kind, nev=w.arg)
        else:
            vals["wk"] = w.kind
    try:
        a = parse_action(d.get("do"))
    except (ValueError, TypeError):
        a = None
    if a is not None:
        if a.kind == "gpio":
            name, _, value = a.arg.partition(":")
            vals.update(dk="pin", dpin=name, dval=value)
        elif a.kind == "scene":
            vals.update(dk="scene", scene=a.arg)
        elif a.kind == "open":
            vals.update(dk="open", app=a.arg)
        elif a.kind == "lcd":
            vals.update(dk="lcd", lcd=a.arg)
        elif a.kind == "theme":
            vals.update(dk="theme", theme=a.arg)
        elif a.kind == "notify":
            vals.update(dk="notify", msg=a.arg.split("|")[0])
        elif a.kind == "key":
            vals.update(dk="key", key=a.arg)
        elif a.kind == "sound":
            vals.update(dk="sound", snd=a.arg)
        elif a.kind == "morse":
            vals.update(dk="morse", mword=a.arg)
        elif a.kind == "timer":
            vals.update(dk="timer", tmin=int(a.arg))
        elif a.kind == "stopwatch":
            vals.update(dk="stopwatch", sw=a.arg)
        elif a.kind == "alarm":
            vals.update(dk="alarm", alm=a.arg)
    return vals


class BindEdit(FormScreen):
    app_id = "bindedit"

    def __init__(self, core, fonts, svc, index: int | None = None, pop_n: int = 1):
        hub = svc.hub if svc is not None else None
        self.index = index
        self.pop_n = pop_n
        vals = {"wk": "note", "dk": "pin", "cooldown": 1.0, "enabled": True, "hh": 7, "mm": 0, "days": (),
                "secs": 60, "op": ">", "tnum": 75, "lnum": -20}
        if index is not None and hub is not None:
            vals.update(bind_to_form(hub.state.binds[index]))
        self.can_delete = index is not None
        super().__init__(core, fonts, svc, vals)

    def title(self, lang):
        return KO_ZH(lang, "연결 고치기", "编辑绑定") if self.index is not None else KO_ZH(lang, "새 연결", "新绑定")

    def _pins(self, pred):
        hub = self.hub
        if hub is None:
            return []
        return [(n, hub.gpio.spec(n).title) for n in hub.gpio.names if pred(hub.gpio.spec(n))]

    def fields(self, lang):
        v = self.values
        zs = getattr(self.svc, "zeros", None) if self.svc is not None else None
        zcount = zs.count if zs is not None else 1
        wk_text = _when_kinds_text(lang, zcount > 1)
        inputs = self._pins(lambda s: s.mode == "in")
        anyp = self._pins(lambda s: True)
        melody = v.get("melody")
        kinds = [k for k in WHEN_KINDS if (k != "pin" or inputs) and (k != "hold" or anyp)
                 and (k != "melody" or melody)
                 and (dev_slot(k) <= max(1, zcount) or v.get("wk") == k)]   # 제로 2~4 연결: 개수만큼
        fs = [Field("wk", KO_ZH(lang, "언제", "何时"), [(k, wk_text[k]) for k in kinds])]
        wk = v.get("wk")
        if wk == "note":
            fs.append(Field("note", KO_ZH(lang, "음", "音"), [(n, note_text(n, lang)) for n in NOTE_NATURALS]))
        elif wk == "clap":
            fs.append(Field("clap", KO_ZH(lang, "횟수", "次数"), [("2", "2"), ("3", "3")]))
        elif wk == "melody":
            fs.append(Field("melody", KO_ZH(lang, "음", "音"),
                            [(melody, " ".join(note_text(n, lang) for n in melody.split()))], locked=True))
        elif wk == "knock":
            fs.append(Field("knock", KO_ZH(lang, "칸", "格"), [(str(i), str(i)) for i in (1, 2, 3)]))
        elif wk == "morse":
            fs.append(Field("word", KO_ZH(lang, "단어", "单词"), [(w, w) for w in MORSE_WORDS]))
        elif wk == "pin":
            fs.append(Field("pin", KO_ZH(lang, "핀", "引脚"), inputs))
            fs.append(Field("pev", KO_ZH(lang, "때", "时机"), [("press", KO_ZH(lang, "누름", "按下")),
                                                            ("release", KO_ZH(lang, "뗌", "松开")),
                                                            ("long", KO_ZH(lang, "길게", "长按"))]))
        elif wk == "hold":
            fs.append(Field("hpin", KO_ZH(lang, "핀", "引脚"), anyp))
            fs.append(Field("hev", KO_ZH(lang, "상태", "状态"), [("on_for", KO_ZH(lang, "켜져 있음", "开着")),
                                                              ("off_for", KO_ZH(lang, "꺼져 있음", "关着"))]))
            fs.append(Field("secs", KO_ZH(lang, "얼마나", "多久"),
                            [(s, short_secs(s, lang)) for s in (10, 30, 60, 300, 600, 1800, 3600, 7200)]))
        elif wk == "time":
            fs.append(Field("hh", KO_ZH(lang, "시", "时"), [(h, f"{h:02d}") for h in range(24)]))
            fs.append(Field("mm", KO_ZH(lang, "분", "分"), [(m, f"{m:02d}") for m in range(60)]))
            fs.append(Field("days", KO_ZH(lang, "요일", "星期"), [(d, days_text(d, lang)) for d in DAY_PRESETS]))
        elif wk == "temp":
            fs.append(Field("op", KO_ZH(lang, "조건", "条件"), [(">", KO_ZH(lang, "넘으면", "高于")),
                                                             ("<", KO_ZH(lang, "내려가면", "低于"))]))
            fs.append(Field("tnum", KO_ZH(lang, "온도", "温度"), [(c, f"{c}°C") for c in range(40, 95, 5)]))
        elif wk == "loud":
            fs.append(Field("lnum", KO_ZH(lang, "기준", "阈值"), [(d, f"{d}dB") for d in range(-40, 0, 5)]))
        elif wk in LINK_EVENTS:
            fs.append(Field("nev", KO_ZH(lang, "때", "时机"),
                            [(e, LINK_TEXT["zh" if lang == "zh" else "ko"][wk][e]) for e in LINK_EVENTS[wk]]))
        dk_text = _do_kinds_text(lang)
        outs = self._pins(lambda s: s.is_output)
        scenes = [(s.name, s.title) for s in self.hub.scenes.scenes.values()] if self.hub else []
        dkinds = [k for k in DO_KINDS if (k != "pin" or outs) and (k != "scene" or scenes)]
        fs.append(Field("dk", KO_ZH(lang, "무엇을", "做什么"), [(k, dk_text[k]) for k in dkinds]))
        dk = v.get("dk")
        if dk == "pin":
            fs.append(Field("dpin", KO_ZH(lang, "핀", "引脚"), outs))
            spec = self.hub.gpio.spec(v.get("dpin")) if self.hub and v.get("dpin") else None
            if spec is None and outs:
                spec = self.hub.gpio.spec(outs[0][0])
            opts = _value_options(spec.mode if spec else "out", lang)[1:]
            if spec is not None and spec.mode in ("out", "pwm", "buzzer"):
                opts.append(("pulse", KO_ZH(lang, "잠깐(0.2초)", "脉冲 0.2s")))
            fs.append(Field("dval", KO_ZH(lang, "값", "值"), opts))
        elif dk == "scene":
            fs.append(Field("scene", KO_ZH(lang, "장면", "场景"), scenes))
        elif dk == "open":
            ready = [a.app_id for a in appids.APPS if a.app_id in _ready_ids()]
            fs.append(Field("app", KO_ZH(lang, "앱", "应用"), [(a, appids.title(a, lang)) for a in ready]))
        elif dk == "lcd":
            fs.append(Field("lcd", KO_ZH(lang, "어디로", "去哪"),
                            [(c, action_text(parse_action(f"lcd:{c}"), lang)) for c in ("home", "menu", "back", "next",
                                                                                       "prev")]))
        elif dk == "theme":
            fs.append(Field("theme", KO_ZH(lang, "방향", "方向"), [("next", KO_ZH(lang, "다음", "下一个")),
                                                                ("prev", KO_ZH(lang, "이전", "上一个"))]))
        elif dk == "notify":
            msgs = NOTIFY_PRESETS["zh" if lang == "zh" else "ko"]
            cur = v.get("msg")
            opts = [(m, m) for m in msgs] + ([(cur, cur)] if cur and cur not in msgs else [])
            fs.append(Field("msg", KO_ZH(lang, "문구", "文字"), opts))
        elif dk == "key":
            fs.append(Field("key", KO_ZH(lang, "키", "按键"), [(f"F{n}", f"F{n}") for n in range(13, 25)]))
        elif dk == "sound":
            names = {"beep": KO_ZH(lang, "삐", "哔"), "chime": KO_ZH(lang, "차임", "钟声"), "click": KO_ZH(lang, "딸깍", "咔")}
            fs.append(Field("snd", KO_ZH(lang, "소리", "声音"), [(k, names[k]) for k in SOUND_KINDS]))
        elif dk == "morse":
            fs.append(Field("mword", KO_ZH(lang, "글자", "内容"), [(w, w) for w in MORSE_WORDS]))
        elif dk == "timer":
            fs.append(Field("tmin", KO_ZH(lang, "시간", "时长"), [(m, KO_ZH(lang, f"{m}분", f"{m} 分")) for m in TIMER_MINUTES]))
        elif dk == "stopwatch":
            fs.append(Field("sw", KO_ZH(lang, "동작", "动作"),
                            [("toggle", KO_ZH(lang, "시작/멈춤", "开始/停止")), ("start", KO_ZH(lang, "시작", "开始")),
                             ("stop", KO_ZH(lang, "멈춤", "停止")), ("reset", KO_ZH(lang, "처음으로", "重置"))]))
        elif dk == "alarm":
            fs.append(Field("alm", KO_ZH(lang, "동작", "动作"),
                            [("stop", KO_ZH(lang, "끄기", "关闭")), ("snooze", KO_ZH(lang, "다시 울림", "稍后再响"))]))
        dflt = revert_info(v)
        if dflt is not None:
            back = (True, KO_ZH(lang, "원래대로", "恢复原状"))
            keep = (False, KO_ZH(lang, "그대로", "保持不变"))
            label = KO_ZH(lang, "뗄 때", "松开时") if wk == "pin" else KO_ZH(lang, "끝나면", "结束后")
            fs.append(Field("revert", label, [back, keep] if dflt else [keep, back]))
        fs.append(Field("cooldown", KO_ZH(lang, "쉬는 시간", "冷却"),
                        [(c, f"{c:g}s") for c in (0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 300.0)]))
        fs.append(Field("enabled", KO_ZH(lang, "켜짐", "启用"), _yes_no(lang)))
        return fs

    def changed(self, key, lang):
        if key in ("wk", "pev"):
            self.values.pop("revert", None)         # 조건이 바뀌면 그 조건의 기본값으로

    def when_str(self) -> str:
        v = self.values
        wk = v.get("wk")
        if wk == "note":
            return f"note:{v['note']}"
        if wk == "clap":
            return f"clap:{v['clap']}"
        if wk == "melody":
            return f"melody:{v['melody']}"
        if wk == "knock":
            return f"knock:{v['knock']}"
        if wk == "morse":
            return f"morse:{v['word']}"
        if wk == "pin":
            return f"pin:{v['pin']}:{v['pev']}"
        if wk == "hold":
            return f"pin:{v['hpin']}:{v['hev']}:{int(v['secs'])}"
        if wk == "time":
            days = "".join(str(d) for d in v.get("days", ()))
            return f"time:{v['hh']:02d}:{v['mm']:02d}" + (f":{days}" if days else "")
        if wk == "temp":
            return f"temp:{v['op']}{v['tnum']}"
        if wk == "loud":
            return f"loud:{v['lnum']}"
        if wk in LINK_EVENTS:
            return f"{wk}:{v['nev']}"
        return str(wk)

    def do_str(self, lang: str) -> str:
        v = self.values
        dk = v.get("dk")
        if dk == "pin":
            return f"gpio:{v['dpin']}:{v['dval']}"
        if dk == "scene":
            return f"scene:{v['scene']}"
        if dk == "open":
            return f"open:{v['app']}"
        if dk == "lcd":
            return f"lcd:{v['lcd']}"
        if dk == "theme":
            return f"theme:{v['theme']}"
        if dk == "notify":
            w = parse_when(self.when_str())
            return f"notify:{v['msg']}|{when_text(w, lang, self._pin_title)}"
        if dk == "key":
            return f"key:{v['key']}"
        if dk == "sound":
            return f"sound:{v['snd']}"
        if dk == "morse":
            return f"morse:{v['mword']}"
        if dk == "timer":
            return f"timer:{v['tmin']}"
        if dk == "stopwatch":
            return f"stopwatch:{v['sw']}"
        if dk == "alarm":
            return f"alarm:{v['alm']}"
        return ""

    def _pin_title(self, name: str) -> str:
        spec = self.hub.gpio.spec(name) if self.hub else None
        return spec.title if spec else name

    def save(self, v):
        hub = self.hub
        if hub is None:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "연결은 GPIO 묶음과 같이 돌아요", "绑定需要 GPIO 服务")))
        self.current_fields(v.lang)
        try:
            when = self.when_str()
            parse_when(when)
            do = self.do_str(v.lang)
            parse_action(do)
        except (ValueError, KeyError) as e:
            return Outcome(toast=(self.title(v.lang), str(e)[:60] or KO_ZH(v.lang, "빈 칸이 있어요", "有空栏")))
        d = {"when": when, "do": do, "cooldown": float(self.values["cooldown"]),
             "enabled": bool(self.values["enabled"])}
        if revert_info(self.values) is not None:
            d["revert"] = bool(self.values.get("revert"))
        lst = [dict(x) for x in hub.state.binds]
        if self.index is None:
            if len(lst) >= MAX_LCD_BINDS:
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, f"연결은 {MAX_LCD_BINDS}개까지예요",
                                                                     f"最多 {MAX_LCD_BINDS} 个绑定")))
            lst.append(d)
        else:
            lst[self.index] = d
        return Outcome(pop=self.pop_n, setting=_setting("binds", lst),
                       toast=(KO_ZH(v.lang, "연결 저장", "已保存绑定"),
                              when_text(parse_when(when), v.lang, self._pin_title)))

    def delete(self, v):
        lst = [dict(x) for x in self.hub.state.binds]
        del lst[self.index]
        return Outcome(pop=True, setting=_setting("binds", lst),
                       toast=(KO_ZH(v.lang, "연결 지움", "已删除绑定"), ""))


def _ready_ids() -> set:
    """'앱 열기'에 고를 수 있는 만든 앱 (메뉴의 모든 묶음)."""
    from .clock_apps import FACTORIES as C
    from .gpio_apps import FACTORIES as G
    from .net_apps import FACTORIES as N
    from .registry import CLASSIC
    from .sound_apps import FACTORIES as S
    from .zero_apps import FACTORIES as Z
    return set(G) | set(FACTORIES) | set(CLASSIC) | set(C) | set(S) | set(Z) | set(N)


def bind_row(hub, b: Bind, lang: str) -> Row:
    def pin_title(n):
        s = hub.gpio.spec(n) if hub else None
        return s.title if s else n

    def scene_t(n):
        s = hub.scenes.scenes.get(n) if hub else None
        return s.title if s else n
    left = b.label or when_text(b.when, lang, pin_title)
    a = b.actions[0] if b.actions else None
    if a is not None and a.kind == "notify":
        right = KO_ZH(lang, "알림", "通知")
    else:
        right = action_text(a, lang, pin_title, scene_t) if a is not None else ""
    if len(b.actions) > 1:
        right += f" +{len(b.actions) - 1}"
    if hub is not None and hub.binds.active(b):
        right = "● " + right                        # 조건이 이어지는 중 (끝나면 되돌림)
    if b.last_error:
        right = "! " + right
    return Row(left, right, icon="link" if b.origin == "lcd" else "list", dim=not b.enabled)


class BindsApp(Screen):
    """연결 목록. ↑↓ 고르기, Enter 고치기(LCD 연결) / 새 연결, → 지금 한 번 실행(시험)."""
    app_id = "binds"
    uses = frozenset({"up", "down", "enter", "right", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView()

    @property
    def hub(self):
        return self.svc.hub if self.svc is not None else None

    def _binds(self) -> list[Bind]:
        return list(self.hub.binds.binds) if self.hub else []

    def corner(self, v):
        return f"{len(self.hub.binds.lcd_binds())}/{MAX_LCD_BINDS}" if self.hub else ""

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "고치기", "编辑")),
                ("right", KO_ZH(lang, "시험", "测试"))]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        bs = self._binds()
        n = len(bs) + 1
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, n)
            return None
        sel = self.list.sel
        if base == "del" and sel < len(bs):
            b = bs[sel]
            if b.origin != "lcd":
                return cannot_delete(v.lang)
            return delete_via(BindEdit(self.core, self.fonts, self.svc, b.index), v)
        if base == "enter":
            if sel >= len(bs):
                return Outcome(push=BindEdit(self.core, self.fonts, self.svc, None))
            b = bs[sel]
            if b.origin != "lcd":
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "config.toml 연결이라 보기만 해요",
                                                                     "config.toml 的绑定只能查看")))
            return Outcome(push=BindEdit(self.core, self.fonts, self.svc, b.index))
        if base == "right" and sel < len(bs):
            b = bs[sel]
            err = self.hub.binds.run_now(b, v.now)
            return Outcome(toast=(KO_ZH(v.lang, "시험 실행", "测试执行"), err or bind_row(self.hub, b, v.lang).right))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.hub is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "GPIO가 꺼져 있어요", "GPIO 已关闭"), W // 2, 50, ui,
                  t.accent, "center")
            return
        rows = [bind_row(self.hub, b, v.lang) for b in self._binds()]
        rows.append(Row(KO_ZH(v.lang, "+ 새 연결", "+ 新建绑定"), icon="link"))
        self.list.draw(self.core, self.fonts, fb, rows, v)


class FavoritesApp(FormScreen):
    """설정 → 즐겨찾기 고르기: 홈에서 ←→·숫자 1~9로 가는 9칸. 1칸은 시계. 0 두 번 = 기본으로."""
    app_id = "favset"
    can_delete = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {})
        self._loaded = False

    def _load(self, v):
        favs = list(v.favorites) if getattr(v, "favorites", None) else list(v.state.favorites or appids.DEFAULT_FAVORITES)
        self.values = {f"f{i}": (favs[i] if i < len(favs) else "") for i in range(9)}
        self._loaded = True

    def on_show(self, v):
        self._load(v)

    def key(self, cmd, v):
        if not self._loaded:
            self._load(v)
        return super().key(cmd, v)

    def render(self, fb, v):
        if not self._loaded:
            self._load(v)
        super().render(fb, v)

    def hints(self, lang):
        return [("ud", tr(lang, "field")), ("lr", tr(lang, "value")), ("OK", tr(lang, "save")),
                ("0", KO_ZH(lang, "기본", "默认"))]

    def fields(self, lang):
        apps = [(a, appids.title(a, lang)) for a in appids.FAVORITE_IDS if a != "home"]
        fs = [Field("f0", "1", [("home", appids.title("home", lang))], locked=True)]
        for i in range(1, 9):
            fs.append(Field(f"f{i}", str(i + 1), [("", KO_ZH(lang, "— 비움", "— 空"))] + apps))
        return fs

    def save(self, v):
        from ..config import clean_favorites
        favs = clean_favorites([self.values[f"f{i}"] for i in range(9) if self.values.get(f"f{i}")])
        return Outcome(pop=True, setting=_setting("favorites", favs),
                       toast=(self.title(v.lang), KO_ZH(v.lang, f"즐겨찾기 {len(favs)}칸", f"收藏 {len(favs)} 项")))

    def delete(self, v):
        return Outcome(pop=True, setting=_setting("favorites", []),
                       toast=(self.title(v.lang), KO_ZH(v.lang, "기본 9칸으로 돌렸어요", "已恢复默认 9 项")))


FACTORIES = {
    "gpioset": GpioSettingsApp,
    "binds": BindsApp,
    "favset": FavoritesApp,
}
