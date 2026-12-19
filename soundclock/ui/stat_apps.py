"""핀 통계 더하기: 핀 활성(실시간) · 핀 상태 점검 · 통계 요약 · 전력 사용량 · 7일 히트맵.

모두 GpioHub의 PinStats(시간 칸·세션)와 PinLog(최근 사건)만 읽는다. 바꾸는 일은 없다.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ..gpio.schedule import DAY_NAMES
from ..render.pages import W, _faces, _text
from ..zero.backend import is_zero, zero_tag
from . import fmt
from .base import ListView, Outcome, Row, tr
from .gpio_apps import GpioScreen, PinDetail

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731

LONG_ON_S = 6 * 3600          # 이보다 오래 켜진 출력은 "주의"
FLAP_PER_HOUR = 120           # 한 시간에 이보다 많이 바뀌면 "주의" (접촉 불량·떨림)
IDLE_DAYS = 7                 # 입력이 이만큼 안 움직이면 "주의"


def _fit(scr, s: str, width: int, small: bool = False) -> str:
    fonts = scr.fonts
    if not hasattr(fonts, "fit"):
        return s
    ui, sm = _faces(scr._lang)
    face = sm if small else ui
    return fonts.fit(s, *face, width)


def spark(core, fb, x: int, y: int, w: int, h: int, vals: list[float], color, dim, top: float | None = None) -> None:
    """작은 막대 그래프 (오른쪽이 최근). vals는 0 이상."""
    core.fill_rect(fb, x, y + h, w, 1, dim)
    if not vals:
        return
    vals = vals[-w:]
    top = top if top is not None else max(vals + [1e-9])
    x0 = x + w - len(vals)
    for i, val in enumerate(vals):
        bh = int(round(min(1.0, val / top) * h)) if top > 0 else 0
        if bh:
            core.fill_rect(fb, x0 + i, y + h - bh, 1, bh, color)


# ── 핀 활성 (실시간) ──────────────────────────────────────────────────

SORTS = ("active", "busy", "recent", "name")
SORT_NAMES = {"active": ("켜진 것 먼저", "开启优先"), "busy": ("오늘 많이 바뀐 순", "今日变化最多"),
              "recent": ("최근에 바뀐 순", "最近变化"), "name": ("이름 순", "按名称")}


class PinActiveApp(GpioScreen):
    """모든 핀을 한 화면에: 켜짐 점 · 최근 40분 그래프 · 지금 상태가 이어진 시간. 0 = 정렬 바꾸기."""
    app_id = "pinactive"
    uses = frozenset({"up", "down", "enter", "right", "zero"})
    repeat = True
    ROW_H, Y0, ROWS = 17, 15, 6

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView(visible=self.ROWS, y0=self.Y0, row_h=self.ROW_H)
        self.sort = "active"

    def _names(self, v) -> list[str]:
        g = self.hub.gpio
        names = list(g.names)
        wall = self._wall(v)
        if self.sort == "name":
            return sorted(names, key=lambda n: g.spec(n).title.lower())
        if self.sort == "recent":
            return sorted(names, key=lambda n: -g.last_change(n)[1])
        if self.sort == "busy":
            return sorted(names, key=lambda n: (-self.hub.stats.sum_days(n, wall, 1)["changes"], n))
        return sorted(names, key=lambda n: (not g.is_on(n), g.on_since(n), n))

    def corner(self, v):
        if self.hub is None:
            return ""
        g = self.hub.gpio
        return f"● {sum(1 for n in g.names if g.is_on(n))}/{len(g.names)}"

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "자세히", "详情")), ("0", KO_ZH(lang, "정렬", "排序"))]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        base = cmd.split(":")[0]
        names = self._names(v)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(names))
        elif base == "zero":
            self.sort = SORTS[(SORTS.index(self.sort) + 1) % len(SORTS)]
            ko, zh = SORT_NAMES[self.sort]
            return Outcome(toast=(KO_ZH(v.lang, "정렬", "排序"), KO_ZH(v.lang, ko, zh)))
        elif base in ("enter", "right") and names:
            self.list.clamp(len(names))
            return Outcome(push=PinDetail(self.core, self.fonts, self.svc, names[self.list.sel]))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        ui, small = _faces(v.lang)
        g, st = self.hub.gpio, self.hub.stats
        wall = self._wall(v)
        now = self.hub.clock()
        st.flush(now, wall)
        names = self._names(v)
        lv = self.list
        lv.clamp(len(names))
        sel_y = self.Y0 + (lv.sel - lv.top) * self.ROW_H
        self.core.fill_rect(fb, 1, sel_y + 1, 154, self.ROW_H - 1, t.dim)
        for i in range(lv.top, min(len(names), lv.top + self.ROWS)):
            n = names[i]
            y = self.Y0 + (i - lv.top) * self.ROW_H
            spec = g.spec(n)
            on = g.is_on(n)
            err = g.pin_error(n)
            away = is_zero(n) and not g.remote_online(n)
            # 점
            if err or away:
                self.core.fill_rect(fb, 4, y + 6, 6, 6, t.accent)
                self.core.fill_rect(fb, 6, y + 7, 2, 4, t.bg)
            elif on:
                self.core.fill_rect(fb, 4, y + 6, 6, 6, t.accent)
            else:
                self.core.fill_rect(fb, 4, y + 6, 6, 6, t.fg)
                self.core.fill_rect(fb, 5, y + 7, 4, 4, t.bg if i != lv.sel else t.dim)
            tag = zero_tag(n)
            label = (f"{tag}·" if tag else "") + spec.title
            _text(self.core, self.fonts, fb, _fit(self, label, 56), 13, y + 3, ui, t.fg if not away else t.dim,
                  clip=(y + 1, y + self.ROW_H))
            mins = st.minutes(n, wall)[-36:]
            vals = [f if f > 0 else (0.15 if c else 0.0) for f, c in mins]
            spark(self.core, fb, 72, y + 4, 36, 9, vals, t.accent if on else t.fg, t.bg if i == lv.sel else t.dim,
                  top=1.0)
            since = now - g.on_since(n)
            if err:
                right = "!"
            elif spec.mode == "count":
                hz, _, _ = g.pulse_info(n)
                right = f"{hz:.0f}Hz"
            else:
                right = ("▲" if on else "▽") + fmt.short_dur(since)
            _text(self.core, self.fonts, fb, right, 155, y + 4, small, t.accent if on else t.fg, "right",
                  clip=(y + 1, y + self.ROW_H))
        if len(names) > self.ROWS:
            track = self.ROWS * self.ROW_H
            self.core.fill_rect(fb, 157, self.Y0 + 1, 2, track - 1, t.dim)
            h = max(6, track * self.ROWS // len(names))
            yy = self.Y0 + 1 + (track - h) * lv.top // max(1, len(names) - self.ROWS)
            self.core.fill_rect(fb, 157, yy, 2, h, t.fg)


# ── 핀 상태 점검 ──────────────────────────────────────────────────────

def pin_checks(hub, wall: float, lang: str) -> list[tuple[int, str, str]]:
    """핀마다 (단계 0 정상·1 주의·2 문제, 이름, 까닭)."""
    g, st = hub.gpio, hub.stats
    now = hub.clock()
    out = []
    for n in g.names:
        spec = g.spec(n)
        err = g.pin_error(n)
        if err:
            out.append((2, n, err[:30]))
            continue
        if is_zero(n) and not g.remote_online(n):
            out.append((2, n, KO_ZH(lang, "제로와 끊김", "与 Zero 断开")))
            continue
        on = g.is_on(n)
        on_for = now - g.on_since(n)
        limit = spec.warn_on_min * 60 if getattr(spec, "warn_on_min", 0) else LONG_ON_S
        if spec.is_output and on and on_for > limit:
            out.append((1, n, KO_ZH(lang, f"오래 켜짐 {fmt.short_dur(on_for)}", f"长时间开启 {fmt.short_dur(on_for)}")))
            continue
        changes_hour = sum(c for _, c in st.minutes(n, wall))
        if changes_hour > FLAP_PER_HOUR:
            out.append((1, n, KO_ZH(lang, f"1시간에 {changes_hour}번 바뀜", f"1 小时变化 {changes_hour} 次")))
            continue
        if spec.mode in ("in", "count"):
            week = st.sum_days(n, wall, IDLE_DAYS)
            if week["changes"] == 0 and week["pulses"] == 0 and on_for > IDLE_DAYS * 86400 * 0.5:
                out.append((1, n, KO_ZH(lang, f"{IDLE_DAYS}일 동안 조용함", f"{IDLE_DAYS} 天没有动静")))
                continue
        out.append((0, n, KO_ZH(lang, "정상", "正常")))
    return sorted(out, key=lambda r: (-r[0], r[1]))


class PinHealthApp(GpioScreen):
    """핀마다 정상·주의·문제를 매겨 위에 모아 보인다 (오류·끊김·오래 켜짐·떨림·안 움직임)."""
    app_id = "pinhealth"
    uses = frozenset({"up", "down", "enter", "right"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView(visible=5, y0=32)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "자세히", "详情")), ("ud", tr(lang, "pick"))]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        base = cmd.split(":")[0]
        rows = pin_checks(self.hub, self._wall(v), v.lang)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(rows))
        elif base in ("enter", "right") and rows:
            self.list.clamp(len(rows))
            return Outcome(push=PinDetail(self.core, self.fonts, self.svc, rows[self.list.sel][1]))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        ui, small = _faces(v.lang)
        rows = pin_checks(self.hub, self._wall(v), v.lang)
        counts = [sum(1 for r in rows if r[0] == k) for k in (0, 1, 2)]
        labels = (KO_ZH(v.lang, "정상", "正常"), KO_ZH(v.lang, "주의", "注意"), KO_ZH(v.lang, "문제", "问题"))
        for i, (c, lab) in enumerate(zip(counts, labels)):
            x = 4 + i * 52
            hot = i > 0 and c > 0
            self.core.fill_rect(fb, x, 15, 48, 15, t.accent if hot else t.dim)
            _text(self.core, self.fonts, fb, f"{lab} {c}", x + 24, 17, small, t.bg if hot else t.fg, "center")
        marks = ("", "! ", "!! ")
        icons = ("pin", "info", "bolt")
        out = []
        for lvl, n, why in rows:
            spec = self.hub.gpio.spec(n)
            out.append(Row(f"{marks[lvl]}{spec.title}", why, icon=icons[lvl], dim=lvl == 0))
        self.list.draw(self.core, self.fonts, fb, out, v)


# ── 통계 요약 ─────────────────────────────────────────────────────────

class StatSumApp(GpioScreen):
    """모든 핀을 더한 요약 4쪽: 오늘 숫자 · 24시간 활동 · 누가 바꿨나 · 처음부터."""
    app_id = "statsum"
    uses = frozenset({"left", "right", "enter"})
    PAGES = 4

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.page = 0
        self.days = 1

    def corner(self, v):
        return f"{self.page + 1}/{self.PAGES}"

    def hints(self, lang):
        h = [("lr", tr(lang, "page"))]
        if self.page in (1, 2):
            h.append(("OK", KO_ZH(lang, "오늘/7일", "今天/7天")))
        return h

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            if self.page == 0:
                return Outcome(pop=True)
            self.page -= 1
        elif base == "right":
            self.page = min(self.PAGES - 1, self.page + 1)
        elif base == "enter":
            self.days = 7 if self.days == 1 else 1
        return None

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        self.hub.stats.flush(self.hub.clock(), self._wall(v))
        [self._today, self._hours, self._sources, self._all][self.page](fb, v)
        for i in range(self.PAGES):
            self.core.fill_rect(fb, 64 + i * 9, 113, 5, 2, v.theme.accent if i == self.page else v.theme.dim)

    def _today(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        g, st = self.hub.gpio, self.hub.stats
        wall = self._wall(v)
        tot = {"changes": 0.0, "on_s": 0.0, "presses": 0.0, "pulses": 0.0, "wh": 0.0}
        active = 0
        best, best_n = "", -1.0
        for n in g.names:
            d = st.sum_days(n, wall, 1)
            for k in ("changes", "on_s", "presses", "pulses"):
                tot[k] += d[k]
            tot["wh"] += d["duty_s"] * g.spec(n).watts / 3600.0
            if d["changes"] > 0 or d["pulses"] > 0:
                active += 1
            if d["changes"] > best_n:
                best, best_n = n, d["changes"]
        cells = [(KO_ZH(v.lang, "바뀜", "变化"), fmt.compact(tot["changes"])),
                 (KO_ZH(v.lang, "켜진 시간", "开启"), fmt.short_dur(tot["on_s"])),
                 (KO_ZH(v.lang, "전력", "电量"), f"{tot['wh']:.0f}Wh" if tot["wh"] < 10000 else f"{tot['wh'] / 1000:.1f}k"),
                 (KO_ZH(v.lang, "눌림", "按下"), fmt.compact(tot["presses"])),
                 (KO_ZH(v.lang, "펄스", "脉冲"), fmt.compact(tot["pulses"])),
                 (KO_ZH(v.lang, "움직인 핀", "活跃引脚"), f"{active}/{len(g.names)}")]
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "오늘 모든 핀", "今天全部引脚"), 6, 15, small, t.dim)
        for i, (lab, val) in enumerate(cells):
            x = 4 + (i % 3) * 51
            y = 28 + (i // 3) * 34
            self.core.fill_rect(fb, x, y, 49, 31, t.dim)
            self.core.fill_rect(fb, x + 1, y + 1, 47, 29, t.bg)
            _text(self.core, self.fonts, fb, val, x + 24, y + 3, ui, t.accent if i == 0 else t.fg, "center")
            _text(self.core, self.fonts, fb, lab, x + 24, y + 18, small, t.dim, "center")
        if best and best_n > 0:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"가장 바쁜 핀: {g.spec(best).title}",
                                                   f"最忙引脚: {g.spec(best).title}"), W // 2, 98, small, t.fg,
                  "center")

    def _hours(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        wall = self._wall(v)
        prof = self.hub.stats.hour_profile(self.hub.gpio.names, wall, "changes", self.days)
        acc = [sum(r[h] for r in prof) for h in range(24)]
        top = max(acc + [1.0])
        label = KO_ZH(v.lang, "오늘", "今天") if self.days == 1 else KO_ZH(v.lang, "7일 합", "7 天合计")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"시간대별 바뀐 수 · {label}", f"各时段变化 · {label}"), 6, 15,
              small, t.fg)
        cur = datetime.fromtimestamp(wall).hour
        for h in range(24):
            x = 8 + h * 6
            bh = int(round(acc[h] / top * 58))
            self.core.fill_rect(fb, x, 88 - 58, 5, 58, t.dim if h % 2 else t.bg)
            if bh:
                self.core.fill_rect(fb, x, 88 - bh, 5, bh, t.accent if h == cur else t.fg)
            if h % 6 == 0:
                _text(self.core, self.fonts, fb, str(h), x, 91, small, t.dim)
        best = max(range(24), key=lambda h: (acc[h], -h))
        if acc[best] > 0:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"가장 바쁜 때 {best}시 ({acc[best]:.0f}번)",
                                                   f"最忙 {best} 点 ({acc[best]:.0f} 次)"), 154, 15 + 87, small,
                  t.accent, "right")

    def _sources(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        wall = self._wall(v)
        acc: dict[str, int] = {}
        for n in self.hub.gpio.names:
            for k, c in self.hub.stats.sources(n, wall, self.days).items():
                acc[k] = acc.get(k, 0) + c
        label = KO_ZH(v.lang, "오늘", "今天") if self.days == 1 else KO_ZH(v.lang, "7일", "7 天")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"누가 바꿨나 · {label}", f"变化来源 · {label}"), 6, 15, small,
              t.fg)
        if not acc:
            _text(self.core, self.fonts, fb, tr(v.lang, "none"), W // 2, 56, ui, t.dim, "center")
            return
        items = sorted(acc.items(), key=lambda kv: -kv[1])[:6]
        total = sum(acc.values())
        top = items[0][1]
        for i, (k, c) in enumerate(items):
            y = 29 + i * 13
            _text(self.core, self.fonts, fb, fmt.source_name(k, v.lang), 6, y, small, t.fg)
            w = max(1, int(round(c / top * 62)))
            self.core.fill_rect(fb, 56, y + 3, w, 6, t.accent if i == 0 else t.fg)
            _text(self.core, self.fonts, fb, f"{c} · {c * 100 // max(1, total)}%", 156, y, small, t.dim, "right")

    def _all(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        g, st = self.hub.gpio, self.hub.stats
        changes = on_s = sess = 0.0
        longest, longest_n = 0.0, ""
        first = 0.0
        for n in g.names:
            tot = st.totals(n)
            x = st.extra(n)
            changes += tot["changes"]
            on_s += tot["on_s"]
            sess += x["sessions"]
            if x["max_on_s"] > longest:
                longest, longest_n = x["max_on_s"], n
            if x["first"] and (not first or x["first"] < first):
                first = x["first"]
        rows = [(KO_ZH(v.lang, "핀 수", "引脚数"), str(len(g.names))),
                (KO_ZH(v.lang, "바뀐 수", "变化次数"), fmt.compact(changes)),
                (KO_ZH(v.lang, "켜진 시간 합", "开启总时长"), fmt.dur(on_s, v.lang)),
                (KO_ZH(v.lang, "켜짐 세션", "开启次数"), fmt.compact(sess)),
                (KO_ZH(v.lang, "가장 길게", "最长一次"),
                 f"{fmt.short_dur(longest)} · {g.spec(longest_n).title}" if longest_n else "-"),
                (KO_ZH(v.lang, "기록 시작", "开始记录"),
                 datetime.fromtimestamp(first).strftime("%Y-%m-%d") if first else "-")]
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "처음부터 (모든 핀)", "从开始至今 (全部引脚)"), 6, 15, small, t.fg)
        for i, (k, val) in enumerate(rows):
            y = 30 + i * 13
            _text(self.core, self.fonts, fb, k, 6, y, small, t.dim)
            _text(self.core, self.fonts, fb, _fit(self, val, 90, small=True), 154, y, small, t.fg, "right")


# ── 전력 사용량 ───────────────────────────────────────────────────────

class EnergyApp(GpioScreen):
    """전력(W)을 넣은 핀의 Wh: 위는 7일 막대(모든 핀 합), 아래는 핀별. Enter = 오늘/7일."""
    app_id = "energy"
    uses = frozenset({"up", "down", "enter"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.days = 1
        self.list = ListView(visible=2, y0=80)

    def _pins(self) -> list[str]:
        return [n for n in self.hub.gpio.names if self.hub.gpio.spec(n).watts > 0]

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "오늘/7일", "今天/7天")), ("ud", "")]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(self._pins()))
        elif base == "enter":
            self.days = 7 if self.days == 1 else 1
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        ui, small = _faces(v.lang)
        pins = self._pins()
        if not pins:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "전력을 넣은 핀이 없어요", "没有设置功率的引脚"), W // 2, 40,
                  ui, t.accent, "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "핀 고치기 → 전력(W)", "编辑引脚 → 功率(W)"), W // 2, 62,
                  small, t.fg, "center")
            return
        st, g = self.hub.stats, self.hub.gpio
        wall = self._wall(v)
        st.flush(self.hub.clock(), wall)
        per_day = [0.0] * 7
        for n in pins:
            w = g.spec(n).watts
            for i, (_, vals) in enumerate(st.last_days(n, wall, 7)):
                per_day[i] += vals["duty_s"] * w / 3600.0
        shown = per_day[-1] if self.days == 1 else sum(per_day)
        avg = sum(per_day) / 7.0
        label = KO_ZH(v.lang, "오늘", "今天") if self.days == 1 else KO_ZH(v.lang, "7일", "7 天")
        _text(self.core, self.fonts, fb, f"{shown:.1f} Wh", 6, 15, ui, t.accent)
        _text(self.core, self.fonts, fb, label, 154, 17, small, t.dim, "right")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"한 달 예상 {avg * 30 / 1000:.2f} kWh",
                                               f"每月预计 {avg * 30 / 1000:.2f} kWh"), 6, 31, small, t.fg)
        top = max(per_day + [0.1])
        for i, wh in enumerate(per_day):
            x = 92 + i * 9
            bh = int(round(wh / top * 30))
            self.core.fill_rect(fb, x, 46, 7, 30, t.dim)
            if bh:
                self.core.fill_rect(fb, x, 46 + 30 - bh, 7, bh, t.accent if i == 6 else t.fg)
        rows = []
        for n in sorted(pins, key=lambda n: -st.sum_days(n, wall, self.days)["duty_s"] * g.spec(n).watts):
            wh = st.sum_days(n, wall, self.days)["duty_s"] * g.spec(n).watts / 3600.0
            rows.append(Row(g.spec(n).title, f"{wh:.1f}Wh · {g.spec(n).watts:g}W"))
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "7일 (모든 핀)", "7 天 (全部)"), 6, 46, small, t.dim)
        _text(self.core, self.fonts, fb, f"{KO_ZH(v.lang, '하루 평균', '日均')} {avg:.0f}Wh", 6, 60, small, t.dim)
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 7일 히트맵 ───────────────────────────────────────────────────────

class HeatmapApp(GpioScreen):
    """7일 × 24시간 칸 (진할수록 많이). ↑↓ 핀 고르기(전체 포함), Enter 기준(바뀐 수/켜진 시간)."""
    app_id = "heatmap"
    uses = frozenset({"up", "down", "enter"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.target: str | None = None
        self.metric = "changes"

    def corner(self, v):
        if self.hub is None:
            return ""
        if self.target is None or self.hub.gpio.spec(self.target) is None:
            return KO_ZH(v.lang, "전체", "全部")
        return self.hub.gpio.spec(self.target).title[:8]

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("ud", KO_ZH(lang, "핀", "引脚")), ("OK", tr(lang, "metric"))]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            opts = [None] + self.hub.gpio.names
            i = opts.index(self.target) if self.target in opts else 0
            self.target = opts[(i + (1 if base == "down" else -1)) % len(opts)]
        elif base == "enter":
            self.metric = "on_s" if self.metric == "changes" else "changes"
            return Outcome(toast=(tr(v.lang, "metric"), fmt.metric_name(self.metric, v.lang)))
        return None

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        _, small = _faces(v.lang)
        wall = self._wall(v)
        self.hub.stats.flush(self.hub.clock(), wall)
        names = self.hub.gpio.names if self.target is None else [self.target]
        prof = self.hub.stats.hour_profile(names, wall, self.metric, 7)
        top = max([max(r) for r in prof] + [1e-9])
        days = DAY_NAMES.get(v.lang, DAY_NAMES["ko"])
        base = datetime.fromtimestamp(wall)
        x0, y0, cw, ch = 16, 28, 6, 11
        for h in (0, 6, 12, 18):
            _text(self.core, self.fonts, fb, str(h), x0 + h * cw, 15, small, t.dim)
        for r, row in enumerate(prof):
            y = y0 + r * ch
            wd = (base - timedelta(days=6 - r)).weekday()
            _text(self.core, self.fonts, fb, days[wd], 3, y, small, t.accent if r == 6 else t.dim)
            for h, val in enumerate(row):
                x = x0 + h * cw
                self.core.fill_rect(fb, x, y + 1, cw - 1, ch - 2, t.dim)
                a = int(round(min(1.0, val / top) * 255)) if top > 0 else 0
                if a:
                    self.core.blend_rect(fb, x, y + 1, cw - 1, ch - 2, t.accent, a)
        cur_h = base.hour
        self.core.fill_rect(fb, x0 + cur_h * cw, y0 - 2, cw - 1, 2, t.accent)
        unit = fmt.short_dur(top) if self.metric == "on_s" else f"{top:.0f}"
        _text(self.core, self.fonts, fb, f"{fmt.metric_name(self.metric, v.lang)} · max {unit}", W // 2, 105, small,
              t.fg, "center")


FACTORIES = {"pinactive": PinActiveApp, "pinhealth": PinHealthApp, "statsum": StatSumApp, "energy": EnergyApp,
             "heatmap": HeatmapApp}
