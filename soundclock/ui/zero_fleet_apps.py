"""제로 여러 대 (3.3): 제로 개수 앱, 제로 성능 창 (작업 관리자의 "성능" 탭처럼).

제로 개수: ←→(↑↓)로 1~4, 숫자 키 1~4로 바로, Enter 저장. 저장하면 제로 묶음 메뉴가
[개수 · 제로 1 · 제로 2 … · 성능]으로 바뀐다.

성능 창: 왼쪽은 항목 목록 (CPU·메모리·디스크·네트워크·온도, 작은 그래프와 지금 값), 오른쪽은 고른 항목의
큰 그래프와 자세한 숫자. CPU에서 Enter(→)를 누르면 코어 4개의 그래프로 바뀐다.
제로 묶음 메뉴에서 열면 제로 전부를 한 목록에 (숫자 키 1~4로 그 제로로), "제로 N" 칸에서 열면 그 제로만.
에이전트 2.0 이하는 코어별·디스크·네트워크 값을 안 보내서, 전체 CPU·메모리·온도만 그린다.
"""
from __future__ import annotations

from .. import appids
from ..net.text import throttle_text
from ..render.aa import mix, round_rect
from ..render.pages import W, _faces, _text
from ..zero import perf as zperf
from ..zero.backend import MAX_ZEROS
from ..zero.discover import path_text
from ..zero.fleet import clamp_count
from .base import ListView, Outcome, Row, Screen, tr
from .gfx import big, frame_box
from .gpio_apps import _setting
from .motion import QUICK, Spring
from .widgets import wrap
from .zero_apps import KO_ZH, ZeroBits

BODY_TOP, BODY_BOT = 15, 116


def _dy(lang: str) -> int:
    """중국어 글꼴은 글자가 2칸 아래에 앉는다 → 같은 줄에 맞추려고 올린다."""
    return -2 if lang == "zh" else 0


def _peek(scr, slot: int):
    """칸 slot의 제로 연결 (보기만: 없으면 만들지 않는다)."""
    zs = scr.zeros
    if zs is not None:
        return zs.peek(slot) if hasattr(zs, "peek") else zs.link(slot)
    return scr.zero if slot == 1 else None


def _tri(core, fb, x: int, y: int, left: bool, color) -> None:
    """작은 세모 (◀ ▶), 높이 9. (x, y)는 왼쪽 위."""
    for i in range(5):
        col = x + i if left else x + 4 - i
        core.fill_rect(fb, col, y + 4 - i, 1, 2 * i + 1, color)


# ── 제로 개수 ─────────────────────────────────────────────────────────

class ZCountApp(ZeroBits, Screen):
    """제로 개수. 아래에 제로 보드 네 개: 쓰는 칸은 밝게 차오르고, 칸마다 지금 상태."""
    app_id = "zcount"
    uses = frozenset({"up", "down", "left", "right", "enter", "digits"})
    repeat = True
    BW, BH, GAP, BY = 30, 19, 7, 62

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.n = 0                                  # 고르는 중인 개수 (처음 그릴 때 설정값으로)
        self.num = Spring(0.0, QUICK)              # 큰 숫자가 옆으로 미끄러진다
        self.fill = Spring(0.0, QUICK, 0.72)       # 보드가 차오른다 (살짝 튕김)

    @staticmethod
    def saved(v) -> int:
        return clamp_count(getattr(v.state, "zero_count", 1))

    def _ready(self, v) -> None:
        if not self.n:
            self.n = self.saved(v)
            self.num.jump(self.n)
            self.fill.jump(self.n)

    def on_show(self, v):
        self._ready(v)

    @property
    def moving(self) -> bool:
        return not (self.num.settled and self.fill.settled)

    def _set(self, n: int) -> None:
        n = max(1, min(MAX_ZEROS, int(n)))
        if n != self.n:
            self.n = n
            self.num.set(n)
            self.fill.set(n)

    def hints(self, lang):
        return [("lr", KO_ZH(lang, "개수", "数量")), ("OK", KO_ZH(lang, "저장", "保存"))]

    def key(self, cmd, v):
        self._ready(v)
        base, _, rep = cmd.partition(":")
        if base in ("left", "down"):
            self._set(self.n - 1)
        elif base in ("right", "up"):
            self._set(self.n + 1)
        elif base.startswith("page") and base[4:].isdigit():      # 숫자 키 1~4 = page0~page3
            k = int(base[4:]) + 1
            if k <= MAX_ZEROS:
                self._set(k)
        elif base == "enter" and not rep:
            if self.n == self.saved(v):
                return Outcome(pop=True)
            return Outcome(pop=True, setting=_setting("zero_count", self.n),
                           toast=(KO_ZH(v.lang, "제로 개수", "Zero 数量"),
                                  KO_ZH(v.lang, f"{self.n}대로 바꿨어요", f"已改为 {self.n} 台")))
        return None

    def tick(self, dt, v):
        self._ready(v)
        self.num.step(dt)
        self.fill.step(dt)

    def _state(self, s: int, saved: int, lang: str) -> tuple[str, str]:
        """(글, 색 이름) — 칸 s 제로의 상태."""
        if s > self.n:
            return KO_ZH(lang, "안 씀", "不用"), "dim"
        z = _peek(self, s)
        if z is None or not z.paired:
            return KO_ZH(lang, "짝 없음", "未配对"), "dim"
        if s > saved:                                # 저장하면 다시 붙는 칸
            return KO_ZH(lang, "쉬는 중", "停用中"), "fg"
        if z.online:
            return KO_ZH(lang, "연결", "已连接"), "accent"
        if not z.enabled:
            return KO_ZH(lang, "꺼 둠", "已关闭"), "dim"
        return KO_ZH(lang, "끊김", "断开"), "fg"

    def render(self, fb, v):
        self._ready(v)
        t = v.theme
        lang = v.lang
        ui, small = _faces(lang)
        dy = _dy(lang)
        core = self.core
        _text(core, self.fonts, fb, KO_ZH(lang, "제로가 몇 대예요?", "有几台 Zero?"), W // 2, 17 + dy, ui, t.fg,
              "center")
        # 큰 숫자: 바뀌면 옆으로 미끄러지며 바뀐다
        cx, ny = W // 2, 30
        for k in (self.n - 1, self.n, self.n + 1):
            if not 1 <= k <= MAX_ZEROS:
                continue
            off = (k - self.num.x) * 28.0
            a = 1.0 - min(1.0, abs(off) / 28.0)
            if a > 0.03:
                big(self, fb, v, str(k), cx + int(round(off)), ny, mix(t.bg, t.accent, a), "center", size=26)
        _text(core, self.fonts, fb, KO_ZH(lang, "대", "台"), cx + 12, ny + 15 + dy, small, t.dim)
        _tri(core, fb, cx - 34, ny + 9, True, t.fg if self.n > 1 else mix(t.bg, t.dim, 0.5))
        _tri(core, fb, cx + 30, ny + 9, False, t.fg if self.n < MAX_ZEROS else mix(t.bg, t.dim, 0.5))
        # 제로 보드 네 개
        saved = self.saved(v)
        bw, bh, gap, by = self.BW, self.BH, self.GAP, self.BY
        x0 = (W - (MAX_ZEROS * bw + (MAX_ZEROS - 1) * gap)) // 2
        faint = mix(t.bg, t.dim, 0.45)
        colors = {"dim": t.dim, "fg": t.fg, "accent": t.accent}
        for i in range(MAX_ZEROS):
            s = i + 1
            a = max(0.0, min(1.0, self.fill.x - i))
            x = x0 + i * (bw + gap)
            body = mix(faint, t.fg, a)
            round_rect(core, fb, x, by, bw, bh, 3.0, body)
            pin = mix(body, t.bg, 0.55)
            for k in range(6):                       # 40핀 줄
                core.fill_rect(fb, x + 4 + k * 4, by + 2, 2, 2, pin)
            _text(core, self.fonts, fb, str(s), x + bw // 2, by + 7 + dy, small, t.bg if a > 0.5 else t.dim,
                  "center")
            word, col = self._state(s, saved, lang)
            if col == "accent":                       # 연결된 제로는 보드 귀퉁이에 불빛
                core.fill_rect(fb, x + bw - 5, by + bh - 5, 2, 2, t.accent)
            _text(core, self.fonts, fb, word, x + bw // 2, by + bh + 3 + dy, small, colors[col], "center")
        # 아래 한 줄: 바꾸면 무엇이 되는지
        note = ""
        if self.n > saved:
            note = KO_ZH(lang, "새 칸은 짝을 맺어야 써요", "新格子配对后才能用")
        elif self.n < saved:
            note = KO_ZH(lang, "뺀 칸은 쉬어요 · 짝·핀은 그대로", "去掉的停用 · 配对和引脚保留")
        if note:
            lines = wrap(self, note, 152)[:1]
            _text(core, self.fonts, fb, lines[0] if lines else "", W // 2, 104 + dy, small, t.dim, "center")


# ── 제로 성능 (작업 관리자 "성능" 탭처럼) ───────────────────────────────

ITEM_TEXT = {"cpu": ("CPU", "CPU"), "mem": ("메모리", "内存"), "disk": ("디스크", "磁盘"),
             "net": ("네트워크", "网络"), "temp": ("온도", "温度")}
NEED_DETAIL = ("disk", "net")                      # 에이전트 2.1부터 오는 항목


def uptime_text(secs: float, lang: str) -> str:
    """켜진 시간 (작업 관리자처럼): "2:34:12", 하루가 넘으면 "3일 2:34"."""
    s = int(max(0, secs))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    if d:
        return KO_ZH(lang, f"{d}일 {h}:{m:02d}", f"{d}天 {h}:{m:02d}")
    return f"{h}:{m:02d}:{sec:02d}"


def item_name(item: str, lang: str) -> str:
    return ITEM_TEXT[item][1 if lang == "zh" else 0]


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def value_text(item: str, p: dict | None) -> str:
    """목록의 작은 값 ("23%", "12K/s", "48°C"). 모르면 "-"."""
    if not p:
        return "-"
    if item in ("cpu", "mem", "disk"):
        x = _num(p.get(item))
        return f"{x:.0f}%" if x is not None else "-"
    if item == "net":
        rx, tx = _num(p.get("rx")), _num(p.get("tx"))
        return zperf.rate((rx or 0.0) + (tx or 0.0)) if rx is not None or tx is not None else "-"
    if item == "temp":
        x = _num(p.get("temp"))
        return f"{x:.0f}°C" if x is not None else "-"
    return "-"


def scale(item: str, vals: list) -> tuple[float, float]:
    """그래프 세로 범위 (아래, 위)."""
    nums = [x for x in vals if x is not None]
    if item in ("cpu", "mem", "disk"):
        return 0.0, 100.0
    if item == "net":
        top = max(nums + [0.0]) * 1.15
        step = 8 * 1024
        while step < top:                            # 8K·16K·32K… 로 올림 (눈금이 덜 흔들리게)
            step *= 2
        return 0.0, float(step)
    if not nums:
        return 30.0, 60.0
    lo, hi = min(nums), max(nums)
    if hi - lo < 10:
        mid = (hi + lo) / 2
        lo, hi = mid - 5, mid + 5
    return lo - 1, hi + 1


def area(core, fb, x: int, y: int, w: int, h: int, vals: list, lo: float, hi: float, line, fill,
         grow: float = 1.0) -> None:
    """오른쪽이 최근인 면 그래프 (한 칸 = 한 점, 2초). None은 비운다. grow는 0→1로 솟아오르는 움직임."""
    pts = vals[-w:]
    x0 = x + w - len(pts)
    span = (hi - lo) or 1.0
    prev = None
    for i, val in enumerate(pts):
        if val is None:
            prev = None
            continue
        f = max(0.0, min(1.0, (val - lo) / span)) * grow
        yy = y + h - 1 - int(round(f * (h - 1)))
        xx = x0 + i
        if yy < y + h - 1:
            core.fill_rect(fb, xx, yy + 1, 1, y + h - 1 - yy, fill)
        if prev is not None and abs(prev - yy) > 1:
            a, b = sorted((prev, yy))
            core.fill_rect(fb, xx, a, 1, b - a + 1, line)
        else:
            core.fill_rect(fb, xx, yy, 1, 1, line)
        prev = yy


def grid(core, fb, x: int, y: int, w: int, h: int, color, shift: int = 0, step: int = 12) -> None:
    """눈금: 가로 3줄 + 세로 줄 (shift만큼 왼쪽으로 흘러서 시간이 가는 게 보인다)."""
    for k in (1, 2, 3):
        core.fill_rect(fb, x + 1, y + h * k // 4, w - 2, 1, color)
    gx = x + w - 1 - (shift % step)
    while gx > x:
        core.fill_rect(fb, gx, y + 1, 1, h - 2, color)
        gx -= step


class ZPerfApp(ZeroBits, Screen):
    app_id = "zperf"
    uses = frozenset({"up", "down", "left", "right", "enter", "digits"})
    repeat = True
    SIDE_W = 59                    # 왼쪽 목록 너비
    ROW, HEAD = 20, 12             # 항목 줄 · 제로 머리줄 높이
    GX, GY, GW, GH = 62, 29, 96, 37

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.sel: tuple[int, str] | None = None     # (제로 칸, 항목)
        self.cores = False                          # CPU를 코어별로
        self.bar = Spring(0.0, QUICK)               # 선택 막대 (목록 안 위치, 스크롤 전)
        self.scroll = Spring(0.0, QUICK)
        self.grow = Spring(1.0, QUICK)              # 고르면 그래프가 솟아오른다
        self._placed = False
        self._head_top: int | None = None           # 숫자 키로 건너뛴 제로: 그 머리줄을 목록 맨 위로

    # ── 무엇을 보이나 ──
    def slots(self) -> list[int]:
        n = int(getattr(self.svc, "zslot", 0) or 0) if self.svc is not None else 0
        if n:
            return [n]
        zs = self.zeros
        if zs is not None and zs.multi:
            return list(range(1, zs.count + 1))
        return [1]

    def rows(self) -> tuple[list[tuple], int]:
        """[(종류, 칸, 항목, y)], 전체 높이. 제로가 여럿이면 칸마다 머리줄."""
        slots = self.slots()
        heads = len(slots) > 1
        out, y = [], 0
        for s in slots:
            if heads:
                out.append(("head", s, "", y))
                y += self.HEAD
            for it in zperf.ITEMS:
                out.append(("item", s, it, y))
                y += self.ROW
        return out, y

    def _items(self) -> list[tuple[int, str]]:
        return [(r[1], r[2]) for r in self.rows()[0] if r[0] == "item"]

    def _cur(self) -> tuple[int, str]:
        items = self._items()
        if self.sel not in items:
            self.sel = items[0]
        return self.sel

    def _link(self, slot: int):
        zs = self.zeros
        if zs is not None:
            return zs.link(slot)
        return self.zero if slot == 1 else None

    @staticmethod
    def points(z) -> list[dict]:
        if z is None:
            return []
        return [p for _, p in list(getattr(z, "perf", ()) or ())]

    @staticmethod
    def shift(z) -> int:
        """눈금이 흐르는 만큼 (마지막 점의 시각 / 2초)."""
        perf = list(getattr(z, "perf", ()) or ()) if z is not None else []
        return int(perf[-1][0] / 2.0) if perf else 0

    def title(self, lang):
        t = super().title(lang)
        if self.sel is not None and len(self.slots()) > 1:
            return appids.slot_title(t, self.sel[0], lang)          # "제로 2 성능"
        return t

    # ── 키 ──
    def hints(self, lang):
        out = [("ud", KO_ZH(lang, "항목", "项目"))]
        if self.sel is None or self.sel[1] == "cpu":
            out.append(("OK", KO_ZH(lang, "전체", "总体") if self.cores else KO_ZH(lang, "코어별", "每核")))
        return out + [("left", tr(lang, "back"))]

    @property
    def moving(self) -> bool:
        return not (self.bar.settled and self.scroll.settled and self.grow.settled)

    def _pick(self, key: tuple[int, str]) -> None:
        if key != self.sel:
            self.sel = key
            self.cores = False
            self.grow.jump(0.25)
            self.grow.set(1.0)

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        items = self._items()
        cur = self._cur()
        i = items.index(cur)
        if base in ("up", "down"):
            j = max(0, min(len(items) - 1, i + (-1 if base == "up" else 1)))
            self._pick(items[j])
            return None
        if base.startswith("page") and base[4:].isdigit():          # 숫자 키 1~
            k = int(base[4:])
            slots = self.slots()
            if len(slots) > 1:                                         # 여러 대: 그 제로의 같은 항목으로
                if k < len(slots):
                    self._pick((slots[k], cur[1]))
                    self._head_top = slots[k]
            elif k < len(zperf.ITEMS):                                 # 한 대: 1 CPU · 2 메모리 …
                self._pick((slots[0], zperf.ITEMS[k]))
            return None
        if base == "left":
            if rep:
                return None
            if self.cores:
                self.cores = False
                return None
            return Outcome(pop=True)
        if base in ("enter", "right") and not rep:
            slot, item = cur
            if item != "cpu":
                return None
            if not self.cores and not zperf.has_detail(self.points(self._link(slot))):
                return Outcome(toast=(KO_ZH(v.lang, "코어별 그래프", "每核图表"),
                                      KO_ZH(v.lang, "에이전트 2.1부터 보여요", "代理 2.1 起可见")))
            self.cores = not self.cores
            self.grow.jump(0.25)
            self.grow.set(1.0)
        return None

    def tick(self, dt, v):
        rows, total = self.rows()
        cur = self._cur()
        row = next(r for r in rows if r[0] == "item" and (r[1], r[2]) == cur)
        top = row[3]
        if len(self.slots()) > 1:
            top -= self.HEAD             # 첫 항목이면 진짜 머리줄이, 아니면 위에 붙은 머리줄이 덮지 않게
        view = BODY_BOT - BODY_TOP
        want = self.scroll.target
        head = next((r for r in rows if r[0] == "head" and r[1] == self._head_top), None)
        self._head_top = None
        if head is not None:
            want = head[3]
        if top < want:
            want = top
        elif row[3] + self.ROW > want + view:
            want = row[3] + self.ROW - view
        want = max(0.0, min(float(max(0, total - view)), want))
        if not self._placed:
            self.scroll.jump(want)
            self.bar.jump(row[3])
            self._placed = True
        self.scroll.set(want)
        self.bar.set(row[3])
        self.scroll.step(dt)
        self.bar.step(dt)
        self.grow.step(dt)

    # ── 그리기 ──
    def render(self, fb, v):
        if not self._placed:
            self.tick(0.0, v)
        t = v.theme
        core = self.core
        self._sidebar(fb, v)
        core.fill_rect(fb, self.SIDE_W, BODY_TOP, 1, BODY_BOT - BODY_TOP, mix(t.bg, t.dim, 0.5))
        slot, item = self._cur()
        z = self._link(slot)
        prob = self.link_problem(z, slot, v.lang, need_online=False)
        if prob is not None:
            self._panel_note(fb, v, prob[0], prob[1])
            return
        self._panel(fb, v, slot, item, z)

    def _clip_rect(self, fb, x, y, w, h, color) -> None:
        y0, y1 = max(y, BODY_TOP), min(y + h, BODY_BOT)
        if y1 > y0 and w > 0:
            self.core.fill_rect(fb, x, y0, w, y1 - y0, color)

    def _sidebar(self, fb, v):
        t = v.theme
        lang = v.lang
        core = self.core
        ui, small = _faces(lang)
        dy = _dy(lang)
        rows, _ = self.rows()
        off = BODY_TOP - self.scroll.x
        clip = (BODY_TOP, BODY_BOT)
        cur = self._cur()
        # 선택 막대 (살짝 비친 색 + 왼쪽 띠), 목록과 같이 움직인다
        by = int(round(self.bar.x + off))
        by = max(BODY_TOP, min(BODY_BOT - self.ROW + 1, by))
        round_rect(core, fb, 1, by, self.SIDE_W - 2, self.ROW - 1, 3.0, mix(t.bg, t.accent, 0.28))
        core.fill_rect(fb, 1, by + 3, 2, self.ROW - 7, t.accent)
        pts_of: dict[int, list] = {}
        for kind, s, it, y in rows:
            yy = int(round(y + off))
            if yy + (self.HEAD if kind == "head" else self.ROW) <= BODY_TOP or yy >= BODY_BOT:
                continue
            z = self._link(s)
            if kind == "head":
                self._head(fb, v, s, yy)
                continue
            if s not in pts_of:
                pts_of[s] = self.points(z)
            pts = pts_of[s]
            last = pts[-1] if pts else None
            online = z is not None and z.online
            sel = (s, it) == cur
            # 작은 그래프 (최근 14점)
            gx, gy, gw, gh = 4, yy + 4, 11, 12
            box = mix(t.bg, t.dim, 0.55)
            self._clip_rect(fb, gx, gy, gw, 1, box)
            self._clip_rect(fb, gx, gy + gh - 1, gw, 1, box)
            self._clip_rect(fb, gx, gy, 1, gh, box)
            self._clip_rect(fb, gx + gw - 1, gy, 1, gh, box)
            vals = zperf.series(pts[-(gw - 2):], it)
            lo, hi = scale(it, zperf.series(pts, it))
            col = t.accent if online else t.dim
            for k, val in enumerate(vals):
                if val is None:
                    continue
                f = max(0.0, min(1.0, (val - lo) / ((hi - lo) or 1.0)))
                bh = max(1, int(round(f * (gh - 3))))
                self._clip_rect(fb, gx + 1 + (gw - 2 - len(vals)) + k, gy + gh - 1 - bh, 1, bh, col)
            name = self.fonts.fit(item_name(it, lang), *small, self.SIDE_W - 18) if hasattr(self.fonts, "fit") \
                else item_name(it, lang)
            _text(core, self.fonts, fb, name, 17, yy + 1 + dy, small, t.fg if (online or sel) else t.dim, clip=clip)
            _text(core, self.fonts, fb, value_text(it, last), 17, yy + 10 + dy, small,
                  t.accent if sel and online else t.dim, clip=clip)
        self._sticky(fb, v, rows, off)

    def _sticky(self, fb, v, rows, off) -> None:
        """제로가 여럿일 때: 지금 보이는 묶음의 머리줄을 맨 위에 붙여 둔다 (다음 묶음이 오면 밀려 올라간다)."""
        heads = [(s, y) for kind, s, _, y in rows if kind == "head"]
        if not heads:
            return
        top = self.scroll.x
        cur = None
        for s, y in heads:
            if y <= top + 0.5:
                cur = (s, y)
        if cur is None or cur[1] >= top - 0.5:          # 진짜 머리줄이 보인다
            return
        push = 0
        nxt = next((y for _, y in heads if y > cur[1]), None)
        if nxt is not None and nxt - top < self.HEAD:
            push = int(round(nxt - top - self.HEAD))
        hy = BODY_TOP + push
        self._clip_rect(fb, 0, hy, self.SIDE_W, self.HEAD, v.theme.bg)
        self._head(fb, v, cur[0], hy)

    def _head(self, fb, v, s: int, yy: int) -> None:
        t = v.theme
        lang = v.lang
        _, small = _faces(lang)
        dy = _dy(lang)
        clip = (BODY_TOP, BODY_BOT)
        z = self._link(s)
        on = z is not None and z.online
        _text(self.core, self.fonts, fb, KO_ZH(lang, f"제로 {s}", f"Zero {s}"), 4, yy + 1 + dy, small,
              t.accent if on else t.dim, clip=clip)
        state = (KO_ZH(lang, "연결", "在线") if on else
                 KO_ZH(lang, "짝 없음", "未配对") if z is None or not z.paired else KO_ZH(lang, "끊김", "断开"))
        _text(self.core, self.fonts, fb, state, self.SIDE_W - 3, yy + 1 + dy, small, t.dim, "right", clip=clip)

    def _panel_note(self, fb, v, title: str, body: str) -> None:
        t = v.theme
        ui, small = _faces(v.lang)
        x0 = self.SIDE_W + 3
        width = W - x0 - 2
        cx = x0 + width // 2
        self.icon(fb, "zero", cx - 6, 30, t.dim)
        y = 46
        for line in wrap(self, title, width, small=False)[:2]:
            _text(self.core, self.fonts, fb, line, cx, y + _dy(v.lang), ui, t.accent, "center")
            y += 14
        for line in wrap(self, body, width)[:4]:
            _text(self.core, self.fonts, fb, line, cx, y + 2 + _dy(v.lang), small, t.fg, "center")
            y += 11

    def _panel(self, fb, v, slot: int, item: str, z) -> None:
        t = v.theme
        lang = v.lang
        core = self.core
        ui, small = _faces(lang)
        dy = _dy(lang)
        pts = self.points(z)
        st = dict(getattr(z, "status", {}) or {}) if z.online else {}
        pf = st.get("perf") if isinstance(st.get("perf"), dict) else {}
        vals = zperf.series(pts, item)
        lo, hi = scale(item, vals)
        gx, gy, gw, gh = self.GX, self.GY, self.GW, self.GH
        # 머리줄: 항목 이름 + 오른쪽 작은 글
        _text(core, self.fonts, fb, item_name(item, lang), gx, 15 + dy, ui, t.fg)
        right = self._head_right(item, pts, pf, lo, hi, lang)
        if not z.online:
            right, rc = KO_ZH(lang, "끊김", "断开"), t.accent
        else:
            rc = t.dim
        _text(core, self.fonts, fb, right, W - 3, 17 + dy, small, rc, "right")
        detail = zperf.has_detail(pts)
        frame = mix(t.dim, t.accent, 0.35)
        if item in NEED_DETAIL and pts and not detail:             # 예전 에이전트
            frame_box(core, fb, gx, gy, gw, gh, mix(t.bg, t.dim, 0.6))
            lines = wrap(self, KO_ZH(lang, "에이전트 2.1부터 보여요", "代理 2.1 起可见"), gw - 6)[:2]
            for k, line in enumerate(lines):
                _text(core, self.fonts, fb, line, gx + gw // 2, gy + 6 + k * 11 + dy, small, t.dim, "center")
            tip = wrap(self, KO_ZH(lang, "제로 → 제로 업데이트에서 올려요", "在 Zero → Zero 更新 里升级"), gw)
            for k, line in enumerate(tip[:3]):
                _text(core, self.fonts, fb, line, gx, gy + gh + 3 + k * 11 + dy, small, t.fg)
            return
        if len(pts) < 2:
            frame_box(core, fb, gx, gy, gw, gh, frame)
            _text(core, self.fonts, fb, KO_ZH(lang, "모으는 중…", "收集中…"), gx + gw // 2, gy + 13 + dy, small, t.dim,
                  "center")
        elif item == "cpu" and self.cores and detail:
            self._cores(fb, v, pts, self.shift(z))
        else:
            gc = mix(t.bg, t.dim, 0.32)
            grid(core, fb, gx, gy, gw, gh, gc, self.shift(z))
            line = t.accent if z.online else t.dim
            area(core, fb, gx + 1, gy + 1, gw - 2, gh - 2, vals, lo, hi, line, mix(t.bg, line, 0.3),
                 grow=max(0.0, min(1.2, self.grow.x)))
            frame_box(core, fb, gx, gy, gw, gh, frame)
        self._stats(fb, v, self._stat_rows(item, pts, st, pf, lang))

    def _head_right(self, item, pts, pf, lo, hi, lang) -> str:
        last = pts[-1] if pts else {}
        if item == "cpu":
            n = len(last.get("cores") or []) if last else 0
            return KO_ZH(lang, f"{n}코어", f"{n} 核") if n else ""
        if item == "mem":
            mem = pf.get("mem") if isinstance(pf.get("mem"), dict) else {}
            return f"{mem['total']}MB" if _num(mem.get("total")) else ""
        if item == "disk":
            d = pf.get("disk") if isinstance(pf.get("disk"), dict) else {}
            total = _num(d.get("total"))
            dev = str(d.get("dev", ""))
            kind = "SD" if dev.startswith("mmcblk") else ("NVMe" if dev.startswith("nvme") else ("USB" if dev else ""))
            return (f"{kind} {total:.0f}GB" if total else kind).strip()
        if item == "net":
            return zperf.rate(hi)
        if item == "temp":
            temps = [x for x in zperf.series(pts, "temp") if x is not None]
            return f"{min(temps):.0f}–{max(temps):.0f}°C" if temps else ""
        return ""

    def _stat_rows(self, item, pts, st, pf, lang) -> list[tuple[str, str]]:
        last = pts[-1] if pts else {}
        rows: list[tuple[str, str]] = []
        if item == "cpu":
            rows.append((KO_ZH(lang, "이용률", "利用率"), value_text("cpu", last)))
            mhz, top = _num(pf.get("mhz")), _num(pf.get("max_mhz"))
            if mhz:
                rows.append((KO_ZH(lang, "속도", "速度"), f"{mhz / 1000:.1f}/{top / 1000:.1f}GHz" if top
                             else f"{mhz / 1000:.1f}GHz"))
            if _num(pf.get("procs")) is not None:
                th = _num(pf.get("threads"))
                rows.append((KO_ZH(lang, "프로세스", "进程"), f"{pf['procs']}" + (f" · {th}" if th else "")))
            load = st.get("load")
            if not mhz and isinstance(load, (list, tuple)) and load:
                rows.append((KO_ZH(lang, "부하", "负载"), f"{_num(load[0]) or 0:.2f}"))
            up = _num(st.get("up"))
            if up is not None:
                rows.append((KO_ZH(lang, "켜진 시간", "运行时间"), uptime_text(up, lang)))
        elif item == "mem":
            mem = pf.get("mem") if isinstance(pf.get("mem"), dict) else {}
            raw = st.get("mem")
            if _num(mem.get("total")):
                used = mem["total"] - (mem.get("avail") or 0)
                rows.append((KO_ZH(lang, "사용 중", "使用中"), f"{used}MB"))
                rows.append((KO_ZH(lang, "사용 가능", "可用"), f"{mem.get('avail', 0)}MB"))
                rows.append((KO_ZH(lang, "캐시", "缓存"), f"{mem.get('cached', 0)}MB"))
                sw = mem.get("swap")
                if isinstance(sw, list) and len(sw) == 2 and sw[1]:
                    rows.append((KO_ZH(lang, "스왑", "交换"), f"{sw[0]}/{sw[1]}MB"))
            elif isinstance(raw, list) and len(raw) == 2:
                rows.append((KO_ZH(lang, "사용 중", "使用中"), f"{raw[0]}/{raw[1]}MB"))
                rows.append((KO_ZH(lang, "사용 가능", "可用"), f"{raw[1] - raw[0]}MB"))
            else:
                rows.append((KO_ZH(lang, "사용 중", "使用中"), value_text("mem", last)))
        elif item == "disk":
            d = pf.get("disk") if isinstance(pf.get("disk"), dict) else {}
            rows.append((KO_ZH(lang, "바쁨", "活动时间"), value_text("disk", last)))
            if last:
                rows.append((KO_ZH(lang, "읽기", "读取"), zperf.rate(last.get("dr"))))
                rows.append((KO_ZH(lang, "쓰기", "写入"), zperf.rate(last.get("dw"))))
            if _num(d.get("total")):
                rows.append((KO_ZH(lang, "용량", "容量"), f"{d.get('used', 0):g}/{d['total']:g}GB"))
        elif item == "net":
            net = pf.get("net") if isinstance(pf.get("net"), dict) else {}
            ifs = sorted(((k, x) for k, x in net.items() if isinstance(x, list) and len(x) == 2),
                         key=lambda kv: -(kv[1][0] + kv[1][1]))
            for name, (rx, tx) in ifs[:4]:
                rows.append((name[:6], f"↓{zperf.rate(rx)[:-2]} ↑{zperf.rate(tx)[:-2]}"))
            if not rows:
                rows.append((KO_ZH(lang, "합계", "合计"), value_text("net", last)))
        elif item == "temp":
            temps = [x for x in zperf.series(pts, "temp") if x is not None]
            if temps:
                rows.append((KO_ZH(lang, "지금", "当前"), f"{temps[-1]:.1f}°C"))
                rows.append((KO_ZH(lang, "최고", "最高"), f"{max(temps):.1f}°C"))
                rows.append((KO_ZH(lang, "최저", "最低"), f"{min(temps):.1f}°C"))
            if st.get("throttled") is not None:
                rows.append((KO_ZH(lang, "전원", "电源"), throttle_text(st.get("throttled"), lang)))
        return rows

    def _stats(self, fb, v, rows: list[tuple[str, str]]) -> None:
        t = v.theme
        _, small = _faces(v.lang)
        dy = _dy(v.lang)
        x0, x1 = self.GX, W - 3
        y = self.GY + self.GH + 3
        for label, value in rows[:4]:
            lw = _text(self.core, self.fonts, fb, label, x0, y + dy, small, t.dim)
            room = x1 - x0 - lw - 4
            if hasattr(self.fonts, "fit"):
                value = self.fonts.fit(value, *small, room)
            _text(self.core, self.fonts, fb, value, x1, y + dy, small, t.fg, "right")
            y += 11

    def _cores(self, fb, v, pts, shift: int = 0) -> None:
        """코어별 그래프 (작업 관리자의 "논리 프로세서"처럼). 4개면 2×2."""
        t = v.theme
        core = self.core
        _, small = _faces(v.lang)
        dy = _dy(v.lang)
        n = min(4, max(len(p.get("cores") or []) for p in pts))
        cols = 1 if n == 1 else 2
        rows = 1 if n <= 2 else 2
        gap = 2
        cw = (self.GW - gap * (cols - 1)) // cols
        ch = (self.GH - gap * (rows - 1)) // rows
        frame = mix(t.dim, t.accent, 0.35)
        gc = mix(t.bg, t.dim, 0.32)
        last = pts[-1].get("cores") or []
        for k in range(n):
            x = self.GX + (k % cols) * (cw + gap)
            y = self.GY + (k // cols) * (ch + gap)
            vals = zperf.series(pts, "cpu", core=k)
            grid(core, fb, x, y, cw, ch, gc, shift, step=12)
            area(core, fb, x + 1, y + 1, cw - 2, ch - 2, vals, 0.0, 100.0, t.accent, mix(t.bg, t.accent, 0.3),
                 grow=max(0.0, min(1.2, self.grow.x)))
            frame_box(core, fb, x, y, cw, ch, frame)
            _text(core, self.fonts, fb, str(k), x + 2, y + 1 + dy, small, t.dim)
            if k < len(last):
                _text(core, self.fonts, fb, f"{last[k]:.0f}%", x + cw - 2, y + 1 + dy, small, t.fg, "right")


# ── 어느 제로로? (파일 묶음의 보내기·폴더 맞추기) ─────────────────────

PICK_APPS = ("zsend", "zsync")          # 제로가 여럿이면 열 때 먼저 제로를 고르는 앱


class ZeroPick(ZeroBits, Screen):
    """제로가 여러 대일 때 먼저 고른다. Enter(→)·숫자 키 1~4 → 그 제로의 앱으로 바뀐다 ("zsend@2").
    make(slot)을 주면 앱 대신 그 화면으로 바뀐다 (가져온 파일 → 제로 N으로 다시 보내기)."""
    app_id = "zpick"
    uses = frozenset({"up", "down", "enter", "right", "digits"})
    repeat = True

    def __init__(self, core, fonts, svc, base: str, make=None):
        super().__init__(core, fonts, svc)
        self.base = base
        self.make = make
        self.list = ListView()

    def title(self, lang):
        return appids.title(self.base, lang)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "pick")), ("ud", "")]

    @property
    def moving(self) -> bool:
        return self.list.moving

    def slots(self) -> list[int]:
        zs = self.zeros
        return list(range(1, (zs.count if zs is not None else 1) + 1))

    def rows(self, lang) -> list[Row]:
        out = []
        for s in self.slots():
            z = self._link(s)
            ok = z is not None and z.paired
            host = z.store.hostname if ok else ""
            if ok and z.online and z.route is not None:              # 붙어 있으면 짧게: "zero2w-b · USB"
                right = f"{host} · {path_text(z.route.path, lang)}"
            else:
                right = (f"{host} · " if host else "") + (z.state_text(lang) if z is not None else "-")
            out.append(Row(KO_ZH(lang, f"제로 {s}", f"Zero {s}"), right, icon="zero", more=True,
                           dim=not (ok and z.online)))
        return out

    def _link(self, slot: int):
        zs = self.zeros
        return zs.link(slot) if zs is not None else (self.zero if slot == 1 else None)

    def _go(self, slot: int) -> Outcome:
        return Outcome(push=self.make(slot) if self.make is not None else f"{self.base}@{slot}", pop=True)

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        n = len(self.slots())
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, n)
            return None
        if base.startswith("page") and base[4:].isdigit():
            k = int(base[4:]) + 1
            return self._go(k) if k <= n else None
        if base == "left" and not rep:
            return Outcome(pop=True)
        if base in ("enter", "right") and not rep:
            self.list.clamp(n)
            return self._go(self.list.sel + 1)
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        rows = self.rows(v.lang)
        self.list.clamp(len(rows))
        self.list.draw(self.core, self.fonts, fb, rows, v)


FACTORIES = {"zcount": ZCountApp, "zperf": ZPerfApp}
