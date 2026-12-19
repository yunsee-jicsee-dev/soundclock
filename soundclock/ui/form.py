"""LCD 편집기 틀: 칸 목록을 ↑↓로 고르고 ←→로 값을 바꾼다. Enter 저장, 0 두 번 또는 Del 한 번 지우기,
Esc 그냥 나오기.

키보드 글자 입력 없이 모든 값을 고를 수 있게, 칸마다 고를 값 목록을 준다.
칸 목록은 다른 칸 값에 따라 바뀔 수 있다 (예: 모드에 따라 보이는 칸). 지금 값이 목록에
없으면 첫 값으로 맞춘다.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .base import ListView, Outcome, Row, Screen, tr
from .motion import QUICK, SNAPPY, Spring

DELETE_WINDOW_S = 3.0
KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


@dataclass
class Field:
    key: str
    label: str
    options: list = field(default_factory=list)     # [(값, 보이는 글자), …]
    locked: bool = False                             # 보기만 (config.toml에서 온 값 등)

    def text_of(self, value) -> str:
        for v, t in self.options:
            if v == value:
                return t
        return str(value)


ON_TEXTS, OFF_TEXTS = ("켜짐", "开"), ("꺼짐", "关")


def is_onoff(f: Field) -> bool:
    """켜짐/꺼짐 두 값뿐인 칸 (스위치로 그린다). "예/아니요"·"높음/낮음"처럼 다른 말이면 글자 그대로."""
    if len(f.options) != 2 or not all(type(o[0]) is bool for o in f.options):
        return False
    d = dict(f.options)
    return d.get(True) in ON_TEXTS and d.get(False) in OFF_TEXTS


def cannot_delete(lang: str) -> Outcome:
    return Outcome(toast=(KO_ZH(lang, "지우기", "删除"),
                          KO_ZH(lang, "config.toml에서 만든 거라 못 지워요", "config.toml 里的项目不能删除")))


def delete_via(editor, v, pop=False) -> Outcome:
    """목록 화면의 Del: 그 항목 편집기의 delete()를 화면에 올리지 않고 빌려 쓴다. 닫기만 pop으로 바꾼다."""
    if not getattr(editor, "can_delete", False):
        return cannot_delete(v.lang)
    out = editor.delete(v)
    return replace(out, pop=pop) if out is not None else cannot_delete(v.lang)


class FormScreen(Screen):
    """켜짐/꺼짐 칸은 알약 스위치(손잡이가 살짝 튕기며 미끄러짐), METERS에 적은 칸은 값 막대로 그린다."""
    uses = frozenset({"up", "down", "left", "right", "enter", "zero", "del"})
    repeat = True
    can_delete = False
    SWITCHES = True              # 켜짐/꺼짐 칸을 스위치로
    METERS: tuple = ()           # 값 막대로 보일 칸 (숫자가 차례로 늘어선 칸: 음량·감도·시간 등)

    def __init__(self, core, fonts, svc, values: dict):
        super().__init__(core, fonts, svc)
        self.values = dict(values)
        self.list = ListView()
        self.dirty = False
        self._delete_at: float | None = None
        self._springs: dict[str, Spring] = {}

    @property
    def moving(self) -> bool:
        return self.list.moving or not all(sp.settled for sp in self._springs.values())

    def _spring(self, key: str, want: float, omega: float, damping: float) -> float:
        sp = self._springs.get(key)
        if sp is None:
            sp = self._springs[key] = Spring(want, omega, damping)     # 처음 보일 때는 제자리
        else:
            sp.set(want)
        return sp.value

    @property
    def hub(self):
        return self.svc.hub if self.svc is not None else None

    # 바꿔 쓰는 곳
    def fields(self, lang: str) -> list[Field]:
        return []

    def changed(self, key: str, lang: str) -> None:
        """칸 하나가 바뀐 뒤 (다른 칸을 맞출 때)."""

    def save(self, v) -> Outcome | None:
        return Outcome(pop=True)

    def delete(self, v) -> Outcome | None:
        return Outcome(pop=True)

    # 공통
    def current_fields(self, lang: str) -> list[Field]:
        fs = self.fields(lang)
        for f in fs:                     # 지금 값이 목록에 없으면 첫 값으로
            if f.options and not any(v == self.values.get(f.key) for v, _ in f.options):
                self.values[f.key] = f.options[0][0]
        return fs

    def corner(self, v) -> str:
        n = len(self.current_fields(v.lang))
        return f"{self.list.sel + 1}/{n}" if n else ""

    def hints(self, lang):
        h = [("ud", tr(lang, "field")), ("lr", tr(lang, "value")), ("OK", tr(lang, "save"))]
        if self.can_delete:
            h.append(("Del", KO_ZH(lang, "지우기", "删除")))
        return h

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        fs = self.current_fields(v.lang)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(fs))
            self._delete_at = None
            return None
        if base in ("left", "right") and fs:
            self.list.clamp(len(fs))
            f = fs[self.list.sel]
            if f.locked or len(f.options) < 2:
                return None
            vals = [o[0] for o in f.options]
            cur = self.values.get(f.key)
            i = vals.index(cur) if cur in vals else 0
            step = (5 if rep and len(vals) > 20 else 1) * (1 if base == "right" else -1)
            self.values[f.key] = vals[(i + step) % len(vals)]
            self.dirty = True
            self.changed(f.key, v.lang)
            self.rows(v.lang)                # 스위치·값 막대 목표를 바로 (다음 프레임부터 움직이게)
            return None
        if base == "enter":
            return self.save(v)
        if base == "del" and self.can_delete:
            self._delete_at = None
            return self.delete(v)
        if base == "zero" and self.can_delete:
            if self._delete_at is not None and v.now - self._delete_at <= DELETE_WINDOW_S:
                self._delete_at = None
                return self.delete(v)
            self._delete_at = v.now
            return Outcome(toast=(KO_ZH(v.lang, "지우기", "删除"),
                                  KO_ZH(v.lang, "0을 한 번 더 누르면 지워요", "再按一次 0 删除")))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)
        for sp in self._springs.values():
            sp.step(dt)

    def rows(self, lang: str) -> list[Row]:
        out = []
        for i, f in enumerate(self.current_fields(lang)):
            val = self.values.get(f.key)
            if self.SWITCHES and is_onoff(f):
                amount = self._spring("sw:" + f.key, 1.0 if val else 0.0, SNAPPY, 0.72)
                out.append(Row(f.label, "", dim=f.locked, switch=amount))
                continue
            text = f.text_of(val)
            if f.key in self.METERS and len(f.options) > 1:
                vals = [o[0] for o in f.options]
                frac = vals.index(val) / (len(vals) - 1) if val in vals else 0.0
                out.append(Row(f.label, text, dim=f.locked, meter=self._spring("m:" + f.key, frac, QUICK, 1.0)))
                continue
            if i == self.list.sel and not f.locked and len(f.options) > 1:
                text = f"◀ {text} ▶"
            out.append(Row(f.label, text, dim=f.locked))
        return out

    def render(self, fb, v):
        self.list.draw(self.core, self.fonts, fb, self.rows(v.lang), v)
