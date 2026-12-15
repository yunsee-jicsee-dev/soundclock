"""화면(Screen) 틀과 공통 그리기: 머리줄 제목, 키 안내 줄, 미끄러지는 목록, 메뉴, "준비 중".

화면은 LCD 스레드에서만 만진다. render(fb, v)의 v는 render.pages.View (테마·언어·시각·분석·
상태에 더해 now(monotonic)와 svc(GPIO 묶음 등)).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .. import appids
from ..render.pages import H, W, _faces, _text
from .icons import CATEGORY_ICONS, icon_mask

BODY_Y0, BODY_Y1 = 14, 116
HINT_Y = 117
ROW_H, LIST_Y0, VISIBLE = 17, 14, 6
GLIDE_S = 0.15


@dataclass
class Outcome:
    push: object = None          # 화면 id 또는 Screen
    pop: bool = False
    toast: tuple | None = None   # (제목, 본문)
    setting: object = None       # render.screen.SettingsChange
    ui: str | None = None        # "theme:next" 같은 화면 명령


T = {
    "ko": {"back": "뒤로", "open": "열기", "pick": "고르기", "run": "실행", "toggle": "켜고 끄기",
           "page": "쪽", "soon": "준비 중", "soon_body": "{n}단계에서 만들어요", "error": "오류가 났어요",
           "none": "없음", "zoom": "확대", "mode": "모드", "view": "보기", "value": "값", "field": "칸",
           "save": "저장", "off": "끄기", "filter": "거르기", "metric": "기준", "file": "파일"},
    "zh": {"back": "返回", "open": "打开", "pick": "选择", "run": "执行", "toggle": "开关",
           "page": "页", "soon": "即将推出", "soon_body": "第 {n} 阶段制作", "error": "出错了",
           "none": "无", "zoom": "缩放", "mode": "模式", "view": "视图", "value": "值", "field": "栏",
           "save": "保存", "off": "关闭", "filter": "筛选", "metric": "指标", "file": "文件"},
}


def tr(lang: str, key: str) -> str:
    return T.get(lang, T["ko"]).get(key, T["ko"].get(key, key))


def ease_out(p: float) -> float:
    p = 0.0 if p < 0 else (1.0 if p > 1 else p)
    return 1.0 - (1.0 - p) ** 3


class Screen:
    app_id = ""
    kind = "app"                  # app · menu
    uses: frozenset = frozenset()
    repeat = False                # 누르고 있기(반복)를 받을지
    wants_pinctrl = False         # 그려질 때 pinctrl 읽기가 필요한지
    pending: "Outcome | None" = None   # tick에서 화면을 옮길 때 (컨트롤러가 가져간다)

    def __init__(self, core, fonts, svc=None):
        self.core, self.fonts, self.svc = core, fonts, svc

    def title(self, lang: str) -> str:
        return appids.title(self.app_id, lang)

    def corner(self, v) -> str:
        """머리줄 오른쪽 작은 글자 (예: "3/10")."""
        return ""

    def hints(self, lang: str) -> list[tuple[str, str]]:
        return [("left", tr(lang, "back"))]

    def on_show(self, v) -> None:
        pass

    def key(self, cmd: str, v) -> Outcome | None:
        return None

    def tick(self, dt: float, v) -> None:
        pass

    def render(self, fb: np.ndarray, v) -> None:
        pass

    # 그리기 도우미
    def text(self, fb, s, x, y, color, align="left", small=False, clip=None):
        ui, sm = _faces(self._lang)
        return _text(self.core, self.fonts, fb, s, x, y, sm if small else ui, color, align, clip=clip)

    def measure(self, s: str, small=False) -> int:
        ui, sm = _faces(self._lang)
        face, size = sm if small else ui
        return self.fonts.measure(s, face, size)[0]

    def icon(self, fb, name: str, x: int, y: int, color: int, scale: int = 1) -> None:
        self.core.blit_mask(fb, x, y, icon_mask(name, scale), color)

    _lang = "ko"


# ── 머리줄 · 키 안내 ───────────────────────────────────────────────────

def _triangle(core, fb, x, y, direction, color):
    """5px 작은 삼각형. direction: left · right · up · down."""
    for i in range(3):
        if direction == "left":
            core.fill_rect(fb, x + i, y + 2 - i, 1, 1 + 2 * i, color)
        elif direction == "right":
            core.fill_rect(fb, x + 2 - i, y + 2 - i, 1, 1 + 2 * i, color)
        elif direction == "up":
            core.fill_rect(fb, x + 2 - i, y + i, 1 + 2 * i, 1, color)
        else:
            core.fill_rect(fb, x + 2 - i, y + 2 - i, 1 + 2 * i, 1, color)


def draw_title(core, fonts, fb, title: str, corner: str, v) -> None:
    ui, small = _faces(v.lang)
    room = 134                                    # 6 ~ 140 (그 오른쪽은 상태 점)
    if corner:
        room -= fonts.width(corner, *small) + 4   # 모서리 글자(23s · 1/9 …)와 겹치지 않게
    _text(core, fonts, fb, fonts.fit(title, *ui, max(0, room)), 6, 3, ui, v.theme.fg)
    if corner:
        _text(core, fonts, fb, corner, 140, 4, small, v.theme.dim, "right")


def draw_hints(core, fonts, fb, hints: list[tuple[str, str]], v) -> None:
    """맨 아래 줄: 작은 키 상자 + 짧은 말. 넘치면 거기서 멈춘다."""
    t = v.theme
    _, small = _faces(v.lang)
    core.fill_rect(fb, 0, HINT_Y, W, H - HINT_Y, t.bg)
    core.fill_rect(fb, 0, HINT_Y, W, 1, t.dim)
    x = 2
    for key, label in hints:
        glyphs = {"left": ["left"], "right": ["right"], "lr": ["left", "right"], "ud": ["up", "down"],
                  "up": ["up"], "down": ["down"]}.get(key)
        if glyphs:
            bw = 4 + 4 * len(glyphs)
        else:
            bw = fonts.measure(key, *small)[0] + 4
        lw = fonts.measure(label, *small)[0]
        if x + bw + 1 + lw > W - 1:
            break
        core.fill_rect(fb, x, HINT_Y + 2, bw, 9, t.fg)
        if glyphs:
            for i, g in enumerate(glyphs):
                _triangle(core, fb, x + 2 + 4 * i, HINT_Y + 4, g, t.bg)
        else:
            _text(core, fonts, fb, key, x + 2, HINT_Y + 1, small, t.bg)
        x += bw + 1
        _text(core, fonts, fb, label, x, HINT_Y + 1, small, t.dim)
        x += lw + 5


def draw_error(core, fonts, fb, v) -> None:
    ui, _ = _faces(v.lang)
    _text(core, fonts, fb, tr(v.lang, "error"), W // 2, 56, ui, v.theme.accent, "center")


# ── 목록 ──────────────────────────────────────────────────────────────

@dataclass
class Row:
    label: str
    right: str = ""
    icon: str | None = None
    more: bool = False
    dim: bool = False


ROW_GAP = 5


def fit_row(fonts, label: str, right: str, room: int, ui, small) -> tuple[str, str]:
    """한 줄의 이름(왼쪽)과 값(오른쪽)이 겹치지 않게 줄인다. 짧은 쪽은 지키고 긴 쪽 끝을 …로."""
    if not hasattr(fonts, "fit"):
        return label, right
    lw = fonts.width(label, *ui) if label else 0
    rw = fonts.width(right, *small) if right else 0
    gap = ROW_GAP if (label and right) else 0
    if lw + rw + gap <= room:
        return label, right
    avail = room - gap
    keep = min(lw, max(avail - rw, avail * 45 // 100))      # 이름은 적어도 45%
    return (fonts.fit(label, *ui, keep) if label else label,
            fonts.fit(right, *small, avail - keep) if right else right)


class ListView:
    """한 줄 17px, 6줄 보임. 고른 줄 막대가 미끄러진다. 오른쪽 3px 스크롤 막대."""

    def __init__(self, visible: int = VISIBLE, y0: int = LIST_Y0, row_h: int = ROW_H):
        self.sel = 0
        self.top = 0
        self.visible, self.y0, self.row_h = visible, y0, row_h
        self._from = self._to = 0.0
        self._elapsed = GLIDE_S

    @property
    def pos(self) -> float:
        p = ease_out(self._elapsed / GLIDE_S)
        return self._to if p >= 1 else self._from + (self._to - self._from) * p

    def move(self, delta: int, n: int, wrap: bool = True) -> None:
        if n <= 0:
            self.sel = 0
            return
        old_pos = self.pos - self.top
        new = self.sel + delta
        new = new % n if wrap else max(0, min(n - 1, new))
        self.sel = new
        self.clamp(n)
        self._from = old_pos + 0.0
        self._to = float(self.sel - self.top)
        self._from_abs = True
        self._elapsed = 0.0

    def clamp(self, n: int) -> None:
        self.sel = max(0, min(self.sel, n - 1)) if n else 0
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + self.visible:
            self.top = self.sel - self.visible + 1
        self.top = max(0, min(self.top, max(0, n - self.visible)))

    def tick(self, dt: float) -> None:
        self._elapsed += dt

    def draw(self, core, fonts, fb, rows: list[Row], v) -> None:
        t = v.theme
        ui, small = _faces(v.lang)
        n = len(rows)
        self.clamp(n)
        if n == 0:
            _text(core, fonts, fb, tr(v.lang, "none"), W // 2, 56, ui, t.dim, "center")
            return
        rel = self.pos if self._elapsed < GLIDE_S else float(self.sel - self.top)
        rel = max(-0.5, min(self.visible - 0.5, rel))
        bar_y = int(round(self.y0 + rel * self.row_h))
        bw = 152 if n > self.visible else 156
        core.fill_rect(fb, 2, bar_y + 1, bw, self.row_h - 1, t.fg)
        for cx, cy in ((2, bar_y + 1), (2 + bw - 1, bar_y + 1), (2, bar_y + self.row_h - 1),
                       (2 + bw - 1, bar_y + self.row_h - 1)):
            core.fill_rect(fb, cx, cy, 1, 1, t.bg)          # 둥근 모서리
        for i in range(self.top, min(n, self.top + self.visible)):
            r = rows[i]
            y = self.y0 + (i - self.top) * self.row_h
            on_bar = abs((y + self.row_h // 2) - (bar_y + self.row_h // 2)) < self.row_h // 2
            color = t.bg if on_bar else (t.dim if r.dim else t.fg)
            x = 6
            if r.icon:
                core.blit_mask(fb, x, y + 3, icon_mask(r.icon), color)
                x += 16
            rx = bw - 2
            if r.more:
                _triangle(core, fb, rx - 3, y + 7, "right", color)
                rx -= 8
            label, right = fit_row(fonts, r.label, r.right, rx - x, ui, small)
            _text(core, fonts, fb, label, x, y + 3, ui, color, clip=(y + 1, y + self.row_h))
            if right:
                _text(core, fonts, fb, right, rx, y + 4, small, t.bg if on_bar else t.accent, "right",
                      clip=(y + 1, y + self.row_h))
        if n > self.visible:
            track = self.visible * self.row_h
            core.fill_rect(fb, 156, self.y0 + 1, 3, track - 1, t.dim)
            h = max(6, track * self.visible // n)
            y = self.y0 + 1 + (track - h) * self.top // max(1, n - self.visible)
            core.fill_rect(fb, 156, y, 3, h, t.fg)


# ── 메뉴 ──────────────────────────────────────────────────────────────

class MenuScreen(Screen):
    kind = "menu"
    uses = frozenset({"up", "down", "enter", "right"})
    repeat = True

    def __init__(self, core, fonts, svc, app_id: str, items: list[str], ready=None):
        super().__init__(core, fonts, svc)
        self.app_id = app_id
        self.items = list(items)
        self.list = ListView()
        # 만든 앱인지 (registry가 알려 준다). 없으면 단계 번호로 본다.
        self.ready = ready or (lambda sid: not (appids.app(sid) and appids.app(sid).stage > 1))

    def corner(self, v) -> str:
        return f"{self.list.sel + 1}/{len(self.items)}"

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "open")), ("ud", tr(lang, "pick"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(self.items))
            return None
        if base in ("enter", "right") and self.items:
            item = self.items[self.list.sel]
            if not self.ready(item):
                return Outcome(push=ComingSoon(self.core, self.fonts, self.svc, item))
            return Outcome(push=item)
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def rows(self, lang: str) -> list[Row]:
        out = []
        for item in self.items:
            if item.startswith("cat:"):
                out.append(Row(appids.title(item, lang), icon=CATEGORY_ICONS.get(item[4:], "list"), more=True))
            else:
                a = appids.app(item)
                out.append(Row(appids.title(item, lang), icon=a.icon if a else "list",
                               dim=not self.ready(item)))
        return out

    def render(self, fb, v):
        self.list.draw(self.core, self.fonts, fb, self.rows(v.lang), v)


class ComingSoon(Screen):
    """아직 만들지 않은 앱: 큰 아이콘 + "준비 중" + 몇 단계에서 만드는지."""

    def __init__(self, core, fonts, svc, app_id: str):
        super().__init__(core, fonts, svc)
        self.app_id = app_id

    def render(self, fb, v):
        t = v.theme
        a = appids.app(self.app_id)
        self.core.blit_mask(fb, W // 2 - 18, 24, icon_mask(a.icon if a else "soon", 3), t.dim)
        ui, small = _faces(v.lang)
        _text(self.core, self.fonts, fb, tr(v.lang, "soon"), W // 2, 66, ui, t.accent, "center")
        if a is not None:
            _text(self.core, self.fonts, fb, tr(v.lang, "soon_body").format(n=a.stage), W // 2, 84, small,
                  t.fg, "center")


def main_menu_items() -> list[str]:
    return [f"cat:{c}" for c in appids.CATEGORIES]


def category_items(cat: str) -> list[str]:
    return [a.app_id for a in appids.apps_in(cat)]
