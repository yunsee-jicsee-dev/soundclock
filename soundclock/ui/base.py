"""화면(Screen) 틀과 공통 그리기: 머리줄 제목, 키 안내 줄, 미끄러지는 목록, 메뉴, "준비 중".

화면은 LCD 스레드에서만 만진다. render(fb, v)의 v는 render.pages.View (테마·언어·시각·분석·
상태에 더해 now(monotonic)와 svc(GPIO 묶음 등)).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .. import appids
from ..render.pages import H, W, _faces, _text
from . import gfx
from .grid import IconGrid, grid_step
from .icons import CATEGORY_ICONS, icon_mask
from .motion import QUICK, Spring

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
    fullscreen = False            # True면 머리줄·안내 줄 없이 160×128 전체를 쓴다
    pending: "Outcome | None" = None   # tick에서 화면을 옮길 때 (컨트롤러가 가져간다)

    def __init__(self, core, fonts, svc=None):
        self.core, self.fonts, self.svc = core, fonts, svc

    def title(self, lang: str) -> str:
        t = appids.title(self.app_id, lang)
        slot = zero_slot_of(self.svc)
        if slot and "@" not in self.app_id and not self.app_id.startswith(("zdev:", "cat:")):
            zs = getattr(self.svc, "zeros", None)
            if zs is not None and zs.multi and ("제로" in t or "Zero" in t):
                t = appids.slot_title(t, slot, lang)        # 제로 2의 화면: "제로 2 상태"
        return t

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
        cw = fonts.width(corner, *small) if hasattr(fonts, "width") else fonts.measure(corner, *small)[0]
        room -= cw + 4                            # 모서리 글자(23s · 1/9 …)와 겹치지 않게
    shown = fonts.fit(title, *ui, max(0, room)) if hasattr(fonts, "fit") else title
    _text(core, fonts, fb, shown, 6, 3, ui, v.theme.fg)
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
                  "up": ["up"], "down": ["down"], "dpad": ["left", "up", "down", "right"]}.get(key)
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
    switch: float | None = None      # 켜고 끄기 스위치 (손잡이 위치 0~1, 스프링 값). None이면 없음
    meter: float | None = None       # 값 막대 (0~1, 스프링 값). None이면 없음


ROW_GAP = 5
METER_W = 40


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
    """한 줄 17px, 6줄 보임. 오른쪽 3px 스크롤 막대.

    고른 줄 막대와 목록 굴리기는 같은 빠르기의 스프링이라, 끝에서 한 칸 넘어가면 막대는 제자리에
    있고 목록만 밑에서 부드럽게 올라온다. 막대는 1/8칸까지 미끄러지고, 막대 밑 글자·아이콘은 덮인
    만큼만 뒤집힌 색이 된다. 멈춰 있을 때 그림은 예전(정수 칸) 그림과 같다."""

    def __init__(self, visible: int = VISIBLE, y0: int = LIST_Y0, row_h: int = ROW_H):
        self.sel = 0
        self.top = 0
        self.visible, self.y0, self.row_h = visible, y0, row_h
        self.bar = Spring(0.0, QUICK)        # 고른 줄 (목록 전체에서 몇째 줄, 소수면 미끄러지는 중)
        self.scroll = Spring(0.0, QUICK)     # 맨 위에 보이는 줄
        self._synced = False

    @property
    def pos(self) -> float:
        """막대 위치 (보이는 첫 줄에서 몇째 줄)."""
        return self.bar.value - self.scroll.value

    @property
    def moving(self) -> bool:
        return not (self.bar.settled and self.scroll.settled)

    def move(self, delta: int, n: int, wrap: bool = True) -> None:
        if n <= 0:
            self.sel = 0
            return
        new = self.sel + delta
        new = new % n if wrap else max(0, min(n - 1, new))
        self.sel = new
        self.clamp(n)
        self._aim()

    def _aim(self) -> None:
        if not self._synced:
            self._synced = True
            self.bar.jump(self.sel)
            self.scroll.jump(self.top)
            return
        if abs(self.top - self.scroll.value) > self.visible:
            # 끝 ↔ 처음으로 돌 때: 목록은 바로 그 자리로, 막대는 보이던 자리에서 미끄러져 간다
            rel = self.bar.value - self.scroll.value
            self.scroll.jump(self.top)
            self.bar.x = self.top + rel
        self.scroll.set(self.top)
        self.bar.set(self.sel)

    def clamp(self, n: int) -> None:
        self.sel = max(0, min(self.sel, n - 1)) if n else 0
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + self.visible:
            self.top = self.sel - self.visible + 1
        self.top = max(0, min(self.top, max(0, n - self.visible)))

    def tick(self, dt: float) -> None:
        self.bar.step(dt)
        self.scroll.step(dt)

    def draw(self, core, fonts, fb, rows: list[Row], v) -> None:
        t = v.theme
        ui, small = _faces(v.lang)
        n = len(rows)
        self.clamp(n)
        if n == 0:
            _text(core, fonts, fb, tr(v.lang, "none"), W // 2, 56, ui, t.dim, "center")
            return
        if not self._synced or self.bar.target != self.sel or self.scroll.target != self.top:
            self._synced = True                     # 화면이 sel·top을 직접 바꿨으면 그 자리로 (움직임 없이)
            self.bar.jump(self.sel)
            self.scroll.jump(self.top)
        rh, vis = self.row_h, self.visible
        scroll = self.scroll.value
        band = (self.y0 + 1, self.y0 + vis * rh)
        rel = max(0.0, min(vis - 1.0, self.bar.value - scroll))
        by, bh = self.y0 + rel * rh + 1.0, rh - 1
        bw = 152 if n > vis else 156
        first = max(0, math.floor(scroll))
        last = min(n, math.ceil(scroll) + vis)
        placed = []
        for i in range(first, last):                       # 1) 평소 색
            r = rows[i]
            y = self.y0 + int(round((i - scroll) * rh))
            clip = (max(y + 1, band[0]), min(y + rh, band[1]))
            if clip[0] >= clip[1]:
                continue
            color = t.dim if r.dim else t.fg
            x = 6
            icon = icon_mask(r.icon) if r.icon else None
            if icon is not None:
                _blit_clip(core, fb, icon, x, y + 3, color, clip)
                x += 16
            rx = bw - 2
            if r.more:
                _blit_clip(core, fb, gfx.tri_mask("right"), rx - 3, y + 7, color, clip)
                rx -= 8
            wid = (gfx.SWITCH_W + 2) if r.switch is not None else ((METER_W + 4) if r.meter is not None else 0)
            label, right = fit_row(fonts, r.label, r.right, rx - wid - x, ui, small)
            _text(core, fonts, fb, label, x, y + 3, ui, color, clip=clip)
            if right:
                _text(core, fonts, fb, right, rx - wid, y + 4, small, t.accent, "right", clip=clip)
            placed.append((r, y, clip, x, label, right, rx, wid, icon))
        gfx.slide_bar(core, fb, 2, by, bw, bh, t.fg, clip=band)      # 2) 미끄러지는 막대
        for r, y, clip, x, label, right, rx, wid, icon in placed:   # 3) 막대가 덮은 만큼만 뒤집힌 색
            if clip[1] <= by or clip[0] >= by + bh:
                continue
            if icon is not None:
                gfx.blit_cover(core, fb, icon, 6, y + 3, t.bg, by, bh, clip)
            if r.more:
                gfx.blit_cover(core, fb, gfx.tri_mask("right"), rx + 5, y + 7, t.bg, by, bh, clip)
            gfx.text_cover(core, fonts, fb, label, x, y + 3, ui, t.bg, by, bh, clip=clip)
            if right:
                gfx.text_cover(core, fonts, fb, right, rx - wid, y + 4, small, t.bg, by, bh, "right", clip)
        for r, y, clip, x, label, right, rx, wid, icon in placed:   # 4) 스위치·값 막대 (다 보이는 줄만)
            if not wid or clip != (y + 1, y + rh):
                continue
            on_bar = abs((y + rh / 2.0) - (by + bh / 2.0)) < rh / 2.0
            if r.switch is not None:
                gfx.switch(core, fb, rx - gfx.SWITCH_W, y + 3, r.switch, t, on_bar)
            else:
                gfx.meter(core, fb, rx - METER_W, y + 4, METER_W, r.meter, t, on_bar)
        if n > vis:
            track = vis * rh
            core.fill_rect(fb, 156, self.y0 + 1, 3, track - 1, t.dim)
            h = max(6, track * vis // n)
            y = self.y0 + 1 + int(round((track - h) * scroll / max(1, n - vis)))
            core.fill_rect(fb, 156, y, 3, h, t.fg)


def _blit_clip(core, fb, mask, x: int, y: int, color: int, clip: tuple[int, int]) -> None:
    """마스크를 줄 범위 clip=(y0, y1) 안만 그린다."""
    top, bot = max(0, clip[0] - y), min(mask.shape[0], clip[1] - y)
    if top < bot:
        core.blit_mask(fb, x, y + top, np.ascontiguousarray(mask[top:bot]), color)


# ── 메뉴 ──────────────────────────────────────────────────────────────

MENU_STYLES = ("icons", "card", "list")          # 아이콘 격자 · 큰 카드 · 목록


def menu_style(v) -> str:
    st = getattr(getattr(v, "state", None), "menu_style", "list")
    return st if st in MENU_STYLES else "list"


class MenuScreen(Screen):
    """메뉴 하나. 모양은 state.menu_style: icons(4칸 아이콘 격자, 기본) · card · list.

    목록·카드: ↑↓ 고르기, Enter·→ 열기, ← 뒤로. 아이콘: ↑↓←→ 칸 옮기기, Enter 열기,
    맨 왼쪽 칸에서 ← 뒤로. 어느 모양이든 ←를 꾹 누르는 반복으로는 메뉴를 나가지 않는다."""
    kind = "menu"
    uses = frozenset({"up", "down", "left", "right", "enter"})
    repeat = True

    def __init__(self, core, fonts, svc, app_id: str, items: list[str], ready=None):
        super().__init__(core, fonts, svc)
        self.app_id = app_id
        self.items = list(items)
        self.list = ListView()
        self.grid = IconGrid()
        self._style = "icons"
        self._glide, self._glide_el = 0.0, GLIDE_S       # 카드 모양: 미끄러지기 시작 위치(줄)와 지난 시간
        # 만든 앱인지 (registry가 알려 준다). 없으면 단계 번호로 본다.
        self.ready = ready or (lambda sid: not (appids.app(sid) and appids.app(sid).stage > 1))

    def corner(self, v) -> str:
        return f"{self.list.sel + 1}/{len(self.items)}"

    def hints(self, lang):
        if self._style == "icons":
            return [("OK", tr(lang, "open")), ("dpad", tr(lang, "pick")), ("left", tr(lang, "back"))]
        return [("left", tr(lang, "back")), ("OK", tr(lang, "open")), ("ud", tr(lang, "pick"))]

    @property
    def moving(self) -> bool:
        """아직 움직이는 중인지 (LCD를 잠깐 더 빠르게 그린다)."""
        if self._style == "icons":
            return self.grid.moving
        return self.list.moving or self._glide_el < GLIDE_S

    def _open(self) -> Outcome | None:
        if not self.items:
            return None
        item = self.items[self.list.sel]
        if not self.ready(item):
            return Outcome(push=ComingSoon(self.core, self.fonts, self.svc, item))
        return Outcome(push=item)

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        self._style = style = menu_style(v)
        n = len(self.items)
        if style == "icons":
            if base in ("up", "down", "left", "right"):
                new = grid_step(self.list.sel, n, base)
                if new is None:                              # 맨 왼쪽 칸에서 ← = 뒤로 (반복은 무시)
                    return None if rep else Outcome(pop=True)
                if new != self.list.sel:
                    self.grid.moved(self.list.sel, new)
                    self.list.sel = new
                return None
            return self._open() if base == "enter" and not rep else None
        if base == "left":
            return None if rep else Outcome(pop=True)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, n)
            self._glide, self._glide_el = (1.0 if base == "down" else -1.0), 0.0
            return None
        if base in ("enter", "right"):
            return self._open()
        return None

    def tick(self, dt, v):
        self._style = menu_style(v)
        self.list.tick(dt)
        self._glide_el += dt
        if self._style == "icons":
            self.grid.aim(self.list.sel, len(self.items))
        self.grid.tick(dt)

    def item_title(self, item: str, lang: str) -> str:
        """칸 이름. "제로 N" 칸 안의 앱은 칸 번호 없이 (위 머리줄에 이미 "제로 2")."""
        base, slot = appids.split_slot(item)
        return appids.title(base if slot and self.app_id.startswith("zdev:") else item, lang)

    def rows(self, lang: str) -> list[Row]:
        out = []
        for item in self.items:
            if item.startswith("cat:"):
                out.append(Row(appids.title(item, lang), icon=CATEGORY_ICONS.get(item[4:], "list"), more=True))
            elif item.startswith("zdev:"):
                z = _zero_of(self.svc, appids.zdev_slot(item))
                out.append(Row(appids.title(item, lang), self._sub(item, lang), icon="zero", more=True,
                               dim=z is None or not z.paired))
            else:
                a = appids.app(appids.split_slot(item)[0])
                out.append(Row(self.item_title(item, lang), icon=a.icon if a else "list",
                               dim=not self.ready(item)))
        return out

    def render(self, fb, v):
        bar = bool(getattr(v.state, "status_bar", False))
        style = menu_style(v)
        if style == "icons":
            self.grid.draw(self.core, self.fonts, fb, self.rows(v.lang), self.list.sel, v, bar,
                           lambda i: self._caption(i, v.lang))
        elif style == "card":
            self.render_cards(fb, v)
        else:
            self.list.visible = VISIBLE - 1 if bar else VISIBLE
            self.list.draw(self.core, self.fonts, fb, self.rows(v.lang), v)
        if bar:
            draw_status(self.core, self.fonts, fb, v)

    def _caption(self, i: int, lang: str) -> tuple[str, str]:
        """아이콘 메뉴 아래 이름 줄: (이름, 작은 글). 묶음은 앱 수, 아직 없는 앱은 "준비 중"."""
        item = self.items[i]
        name = self.item_title(item, lang)
        if item.startswith(("cat:", "zdev:")) or not self.ready(item):
            return name, self._sub(item, lang)
        return name, ""

    def _sub(self, item: str, lang: str) -> str:
        """카드 아래 작은 글: 묶음은 앱 수, 앱은 묶음 이름 (만들 앱이면 "준비 중")."""
        zh = lang == "zh"
        if item == "cat:zero":
            zs = getattr(self.svc, "zeros", None)
            if zs is not None and zs.multi:                  # 제로 여러 대: "제로 2대 · 1대 연결"
                return (f"{zs.count} 台 · {zs.online_count} 台在线" if zh
                        else f"제로 {zs.count}대 · {zs.online_count}대 연결")
        if item.startswith("cat:"):
            apps = appids.apps_in(item[4:])
            ready = sum(1 for a in apps if self.ready(a.app_id))
            return f"{ready} 个应用" if zh else f"앱 {ready}개"
        if item.startswith("zdev:"):
            z = _zero_of(self.svc, appids.zdev_slot(item))
            if z is None:
                return ""
            host = z.store.hostname if z.paired else ""
            return (f"{host} · " if host else "") + z.state_text(lang)
        if not self.ready(item):
            return tr(lang, "soon")
        a = appids.app(appids.split_slot(item)[0])
        return appids.title(f"cat:{a.category}", lang) if a else ""

    def render_cards(self, fb, v):
        """멀티툴 모양: 가운데 큰 카드 (3배 아이콘 + 이름), 위아래로 앞뒤 항목이 흐리게. 고르면 미끄러진다."""
        t = v.theme
        ui, small = _faces(v.lang)
        n = len(self.items)
        if n == 0:
            _text(self.core, self.fonts, fb, tr(v.lang, "none"), W // 2, 56, ui, t.dim, "center")
            return
        lv = self.list
        lv.clamp(n)
        shift = int(round(30 * self._glide * (1.0 - ease_out(self._glide_el / GLIDE_S))))
        rows = self.rows(v.lang)
        cy = 36 + shift
        bar = bool(getattr(v.state, "status_bar", False))
        for k, y in ((-1, cy - 20), (1, cy + 46), (-2, cy - 34), (2, cy + 58)):
            i = lv.sel + k
            if not 0 <= i < n or y < 14 or y > (92 if bar else 103):
                continue
            r = rows[i]
            if r.icon:
                self.core.blit_mask(fb, 16, y + 1, icon_mask(r.icon), t.dim)
            _text(self.core, self.fonts, fb, r.label, 34, y, small, t.dim, clip=(14, 104 if bar else 116))
        # 가운데 카드
        r = rows[lv.sel]
        bx, by, bw, bh = 4, cy - 4, 148, 46
        self.core.fill_rect(fb, bx, by, bw, bh, t.fg)
        self.core.fill_rect(fb, bx + 2, by + 2, bw - 4, bh - 4, t.bg)
        for (x, y) in ((bx, by), (bx + bw - 1, by), (bx, by + bh - 1), (bx + bw - 1, by + bh - 1)):
            self.core.fill_rect(fb, x, y, 1, 1, t.bg)
        self.core.fill_rect(fb, bx + 4, by + 4, 40, bh - 8, t.dim)
        self.core.blit_mask(fb, bx + 6, by + 4, icon_mask(r.icon or "list", 3), t.bg if r.dim else t.accent)
        label = r.label
        if hasattr(self.fonts, "fit"):
            label = self.fonts.fit(label, *ui, bw - 56)
        _text(self.core, self.fonts, fb, label, bx + 50, by + 9, ui, t.dim if r.dim else t.fg)
        _text(self.core, self.fonts, fb, self._sub(self.items[lv.sel], v.lang), bx + 50, by + 25, small, t.dim)
        if r.more:
            _triangle(self.core, fb, bx + bw - 10, by + bh // 2 - 2, "right", t.accent)
        # 오른쪽 위치 막대
        track_y, track_h = 16, 86 if bar else 98
        self.core.fill_rect(fb, 156, track_y, 2, track_h, t.dim)
        h = max(5, track_h // n)
        y = track_y + (track_h - h) * lv.sel // max(1, n - 1)
        self.core.fill_rect(fb, 156, y, 2, h, t.accent)


_TEMP = {"at": None, "value": None}
TEMP_EVERY_S = 2.0


def _cpu_temp(now: float):
    """CPU 온도 (2초마다 한 번만 읽는다: 움직이는 동안 1초에 60번 그리므로)."""
    at = _TEMP["at"]
    if at is None or now - at >= TEMP_EVERY_S or now < at:
        try:
            from ..gpio.fan import read_cpu_temp
            _TEMP["value"] = read_cpu_temp()
        except Exception:
            _TEMP["value"] = None
        _TEMP["at"] = now
    return _TEMP["value"]


def draw_status(core, fonts, fb, v) -> None:
    """메뉴 아래 상태 줄: 시각 · 제로 · Wi-Fi/인터넷 · CPU 온도 · 켜진 핀 수."""
    from datetime import datetime
    t = v.theme
    _, small = _faces(v.lang)
    y = 105
    core.fill_rect(fb, 0, y - 1, W, 12, t.bg)
    core.fill_rect(fb, 2, y - 1, W - 4, 1, t.dim)
    wall = v.wall if isinstance(v.wall, datetime) else datetime.fromtimestamp(float(v.wall))
    _text(core, fonts, fb, wall.strftime("%H:%M"), 3, y, small, t.fg)
    x = 34
    svc = v.svc
    zs = getattr(svc, "zeros", None) if svc is not None else None
    z = getattr(svc, "zero", None) if svc is not None else None
    if zs is not None and zs.multi:                         # 제로 여러 대: 아이콘 + 연결된 수
        if zs.paired_count:
            n_on = zs.online_count
            core.blit_mask(fb, x, y, icon_mask("zero"), t.accent if n_on else t.dim)
            _text(core, fonts, fb, str(n_on), x + 13, y, small, t.fg if n_on else t.dim)
            x += 22
    elif z is not None and getattr(z, "paired", False):
        on = bool(getattr(z, "online", False))
        core.blit_mask(fb, x, y, icon_mask("zero"), t.accent if on else t.dim)
        x += 14
    net = getattr(svc, "net", None) if svc is not None else None
    online = getattr(net, "online", None) if net is not None else None
    if online is not None:
        core.blit_mask(fb, x, y, icon_mask("wifi"), t.fg if online else t.dim)
        x += 14
    hub = getattr(svc, "hub", None) if svc is not None else None
    if hub is not None:
        g = hub.gpio
        n_on = sum(1 for n in g.names if g.is_on(n))
        core.blit_mask(fb, x, y, icon_mask("pin"), t.accent if n_on else t.dim)
        _text(core, fonts, fb, str(n_on), x + 13, y, small, t.fg)
        x += 22
    mqtt = getattr(svc, "mqtt", None) if svc is not None else None
    mst = getattr(mqtt, "state", "off") if mqtt is not None else "off"
    if mst != "off" and x + 14 < W - 28:
        mc = t.accent if mst == "connected" else (t.fg if mst in ("connecting", "waiting") else t.dim)
        core.blit_mask(fb, x, y, icon_mask("home"), mc)
        x += 14
    temp = _cpu_temp(float(getattr(v, "now", 0.0) or 0.0))
    if temp is not None:
        _text(core, fonts, fb, f"{temp:.0f}°C", W - 4, y, small, t.accent if temp >= 70 else t.dim, "right")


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


def zero_slot_of(svc) -> int:
    """화면이 맡은 제로 칸 (0: 정하지 않음)."""
    return int(getattr(svc, "zslot", 0) or 0) if svc is not None else 0


def _zero_of(svc, slot: int):
    zs = getattr(svc, "zeros", None) if svc is not None else None
    if zs is not None:
        return zs.link(slot)
    return getattr(svc, "zero", None) if slot == 1 and svc is not None else None


class ZeroMenu(MenuScreen):
    """제로 묶음 메뉴. 제로 개수에 따라 칸이 바뀐다 (한 대: 앱들 · 여러 대: 제로 1·제로 2 칸)."""

    def __init__(self, core, fonts, svc, app_id: str = "cat:zero", ready=None):
        super().__init__(core, fonts, svc, app_id, self._want(svc), ready=ready)

    @staticmethod
    def _want(svc) -> list[str]:
        zs = getattr(svc, "zeros", None) if svc is not None else None
        return appids.zero_menu_items(zs.count if zs is not None else 1)

    def refresh(self) -> None:
        want = self._want(self.svc)
        if want != self.items:
            old = self.items[self.list.sel] if self.items else ""
            self.items = want
            self.list.sel = want.index(old) if old in want else min(self.list.sel, len(want) - 1)
            self.grid = IconGrid()

    def key(self, cmd, v):
        self.refresh()
        return super().key(cmd, v)

    def tick(self, dt, v):
        self.refresh()
        super().tick(dt, v)


def main_menu_items() -> list[str]:
    return [f"cat:{c}" for c in appids.CATEGORIES]


def category_items(cat: str) -> list[str]:
    return [a.app_id for a in appids.apps_in(cat)]
