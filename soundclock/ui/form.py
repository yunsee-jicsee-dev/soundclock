"""LCD 편집기 틀: 칸 목록을 ↑↓로 고르고 ←→로 값을 바꾼다. Enter 저장, 0 두 번 또는 Del 한 번 지우기,
Esc 그냥 나오기.

키보드 글자 입력 없이 모든 값을 고를 수 있게, 칸마다 고를 값 목록을 준다.
칸 목록은 다른 칸 값에 따라 바뀔 수 있다 (예: 모드에 따라 보이는 칸). 지금 값이 목록에
없으면 첫 값으로 맞춘다.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .base import ListView, Outcome, Row, Screen, tr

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
    uses = frozenset({"up", "down", "left", "right", "enter", "zero", "del"})
    repeat = True
    can_delete = False

    def __init__(self, core, fonts, svc, values: dict):
        super().__init__(core, fonts, svc)
        self.values = dict(values)
        self.list = ListView()
        self.dirty = False
        self._delete_at: float | None = None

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
            self.current_fields(v.lang)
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

    def render(self, fb, v):
        fs = self.current_fields(v.lang)
        rows = []
        for i, f in enumerate(fs):
            text = f.text_of(self.values.get(f.key))
            if i == self.list.sel and not f.locked and len(f.options) > 1:
                text = f"◀ {text} ▶"
            rows.append(Row(f.label, text, dim=f.locked))
        self.list.draw(self.core, self.fonts, fb, rows, v)
