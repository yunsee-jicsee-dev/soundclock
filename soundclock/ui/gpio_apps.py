"""GPIO·핀 통계 앱 (1단계): 핀 목록·핀 상세·핀맵·대시보드·팬·펄스·장면·예약·타임라인·7일·순위·기록."""
from __future__ import annotations

from datetime import datetime

from ..config import MAX_SCHEDULES
from ..gpio.pinmap import BCM_TO_PHYS, header
from ..gpio.schedule import DAY_NAMES, ScheduleItem
from ..gpio.spec import locked_pins
from ..gpio.stats import date_key
from ..zero.backend import is_zero
from ..render.pages import W, _faces, _text
from . import fmt
from .base import ListView, Outcome, Row, Screen, tr
from .form import delete_via

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def _setting(key, value):
    from ..render.screen import SettingsChange
    return SettingsChange(key, value)


class GpioScreen(Screen):
    """hub가 없거나 핀이 없을 때의 안내를 공통으로 그린다."""

    @property
    def hub(self):
        return self.svc.hub if self.svc is not None else None

    def _wall(self, v) -> float:
        return v.wall.timestamp() if isinstance(v.wall, datetime) else float(v.wall)

    def no_gpio(self, fb, v) -> bool:
        """그릴 게 없으면 안내를 그리고 True."""
        t = v.theme
        ui, small = _faces(v.lang)
        if self.hub is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "GPIO가 꺼져 있어요", "GPIO 已关闭"), W // 2, 50, ui,
                  t.accent, "center")
            return True
        if not self.hub.gpio.names:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "등록한 핀이 없어요", "没有登记的引脚"), W // 2, 40,
                  ui, t.accent, "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "GPIO → 핀 목록 → + 새 핀", "GPIO → 引脚列表 → + 新引脚"),
                  W // 2, 64, small, t.fg, "center")
            return True
        return False

    def err_line(self, fb, v, y=104) -> None:
        if self.hub is not None and self.hub.gpio.error:
            _, small = _faces(v.lang)
            _text(self.core, self.fonts, fb, self.hub.gpio.error[:26], W // 2, y, small, v.theme.accent, "center")


def _pin_rows(hub, lang, names=None) -> list[Row]:
    """핀 줄들. 제로 핀은 번호 앞에 Z, 제로가 끊겨 있으면 흐리게."""
    rows = []
    for name in hub.gpio.names if names is None else names:
        spec = hub.gpio.spec(name)
        err = hub.gpio.pin_error(name)
        val = "!" if err else fmt.state_text(spec.mode, hub.gpio.value(name), hub.gpio.is_on(name), lang)
        zero = is_zero(name)
        away = zero and not hub.gpio.remote_online(name)
        rows.append(Row(spec.title, f"{val} · {'Z' if zero else ''}{spec.pin}",
                        icon=fmt.MODE_ICONS.get(spec.mode, "pin"), more=True, dim=bool(err) or away))
    return rows


# ── 핀 목록 ───────────────────────────────────────────────────────────

class PinsApp(GpioScreen):
    app_id = "pins"
    uses = frozenset({"up", "down", "enter", "right", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView()

    def corner(self, v):
        return f"{self.list.sel + 1}/{len(self.hub.gpio.names) + 1}" if self.hub else ""

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "toggle")), ("right", KO_ZH(lang, "자세히", "详情"))]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        names = self.hub.gpio.names
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(names) + 1)
            return None
        self.list.clamp(len(names) + 1)
        if self.list.sel >= len(names):                  # "+ 새 핀"
            if base in ("enter", "right"):
                from .edit_apps import PinEdit
                return Outcome(push=PinEdit(self.core, self.fonts, self.svc, None, v.lang))
            return None
        name = names[self.list.sel]
        if base == "del":
            from .edit_apps import PinEdit
            return delete_via(PinEdit(self.core, self.fonts, self.svc, name, v.lang), v)
        spec = self.hub.gpio.spec(name)
        if base == "right" or not spec.is_output:
            return Outcome(push=PinDetail(self.core, self.fonts, self.svc, name))
        if base == "enter":
            value = "0deg" if spec.mode == "servo" else "toggle"
            err = self.hub.gpio.set(name, value, "lcd", v.now)
            if err:
                return Outcome(toast=(spec.title, err))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        if self.hub is None:
            self.no_gpio(fb, v)
            return
        rows = _pin_rows(self.hub, v.lang) + [Row(KO_ZH(v.lang, "+ 새 핀", "+ 新引脚"), icon="pin")]
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 핀 상세 (5쪽) ─────────────────────────────────────────────────────

class PinDetail(GpioScreen):
    app_id = "pindetail"
    uses = frozenset({"left", "right", "up", "down", "enter", "zero", "del"})
    repeat = True
    wants_pinctrl = True
    PAGES = 8

    def __init__(self, core, fonts, svc, name: str):
        super().__init__(core, fonts, svc)
        self.name = name
        self.page = 0
        self.src_days = 1
        self.ev_top = 0

    def title(self, lang):
        spec = self.hub.gpio.spec(self.name) if self.hub else None
        return spec.title if spec else self.name

    def corner(self, v):
        return f"{self.page + 1}/{self.PAGES}"

    def hints(self, lang):
        spec = self.hub.gpio.spec(self.name) if self.hub else None
        h = [("lr", tr(lang, "page"))]
        if self.page == 0 and spec is not None and spec.is_output:
            h.append(("OK", tr(lang, "toggle")))
            if spec.mode in ("pwm", "servo"):
                h.append(("ud", tr(lang, "value")))
            h.append(("0", tr(lang, "off")))
        elif self.page == 4:
            h.append(("OK", KO_ZH(lang, "오늘/7일", "今天/7天")))
        elif self.page == 5 and self._editable():
            h.append(("OK", KO_ZH(lang, "고치기", "编辑")))
        elif self.page == 7:
            h.append(("ud", KO_ZH(lang, "넘기기", "滚动")))
        return h

    def _editable(self) -> bool:
        return self.hub is not None and self.hub.is_lcd_pin(self.name)

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        if base == "left":
            if self.page == 0:
                return Outcome(pop=True)
            self.page -= 1
            return None
        if base == "right":
            self.page = min(self.PAGES - 1, self.page + 1)
            return None
        if self.hub is None:
            return None
        if base == "del":                                # 어느 쪽에서든 Del = 이 핀 지우기
            from .edit_apps import PinEdit
            return delete_via(PinEdit(self.core, self.fonts, self.svc, self.name, v.lang), v, pop=True)
        spec = self.hub.gpio.spec(self.name)
        if self.page == 7 and base in ("up", "down"):
            n = len(self._my_events())
            self.ev_top = max(0, min(max(0, n - 6), self.ev_top + (-1 if base == "up" else 1)))
            return None
        if self.page == 4 and base == "enter":
            self.src_days = 7 if self.src_days == 1 else 1
            return None
        if self.page == 5 and base == "enter":
            if not self._editable():
                return Outcome(toast=(spec.title if spec else self.name,
                                      KO_ZH(v.lang, "config.toml 핀이라 보기만 해요", "config.toml 的引脚只能查看")))
            from .edit_apps import PinEdit
            return Outcome(push=PinEdit(self.core, self.fonts, self.svc, self.name, v.lang))
        if self.page != 0 or spec is None or not spec.is_output:
            return None
        g = self.hub.gpio
        value = None
        if base == "enter":
            value = "0deg" if spec.mode == "servo" else "toggle"
        elif base == "zero":
            value = "off"
        elif base in ("up", "down"):
            step = (10 if rep else 5) * (1 if base == "up" else -1)
            if spec.mode == "pwm":
                value = f"{max(0, min(100, round(g.level(self.name) * 100) + step))}%"
            elif spec.mode == "servo":
                cur = g.value(self.name)
                ang = 0 if cur == "-" else int(cur.rstrip("°"))
                value = f"{max(-90, min(90, ang + step))}deg"
        if value is not None:
            err = g.set(self.name, value, "lcd", v.now)
            if err:
                return Outcome(toast=(spec.title, err))
        return None

    def render(self, fb, v):
        if self.hub is None or self.hub.gpio.spec(self.name) is None:
            if self.hub is not None:
                _text(self.core, self.fonts, fb, KO_ZH(v.lang, "핀이 없어요", "没有这个引脚"), W // 2, 50,
                      _faces(v.lang)[0], v.theme.accent, "center")
            else:
                self.no_gpio(fb, v)
            return
        self.hub.stats.flush(self.hub.clock(), self._wall(v))
        [self._now, self._hour, self._heat, self._week, self._sources, self._setup, self._sessions,
         self._events_page][self.page](fb, v)
        # 쪽 점
        x0 = W // 2 - (self.PAGES * 9 - 4) // 2
        for i in range(self.PAGES):
            self.core.fill_rect(fb, x0 + i * 9, 113, 5, 2, v.theme.accent if i == self.page else v.theme.dim)

    def _my_events(self) -> list:
        return [e for e in reversed(list(self.hub.log.recent)) if e.name == self.name]   # 복사 먼저 (GPIO 스레드)

    def _sessions(self, fb, v):
        """7쪽: 켜짐 세션 — 몇 번 켜졌고 한 번에 얼마나 (평균·최장), 마지막 켜짐/꺼짐, 켜짐 비율."""
        t = v.theme
        ui, small = _faces(v.lang)
        st, g = self.hub.stats, self.hub.gpio
        wall = self._wall(v)
        x = st.extra(self.name)
        n1, s1, m1 = st.day_sessions(self.name, wall, 1)
        n7, s7, m7 = st.day_sessions(self.name, wall, 7)
        cur = st.session_open(self.name)
        live = (self.hub.clock() - cur) if cur is not None else 0.0
        today = st.sum_days(self.name, wall, 1)
        midnight = datetime.fromtimestamp(wall).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        span = max(1.0, wall - midnight)
        duty = min(100.0, today["on_s"] / span * 100.0)
        press = g.spec(self.name).mode in ("in", "count")
        head = KO_ZH(v.lang, "눌림 세션" if press else "켜짐 세션", "按下次数" if press else "开启次数")
        _text(self.core, self.fonts, fb, head, 6, 16, small, t.fg)
        if cur is not None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"● 지금 {fmt.short_dur(live)}", f"● 当前 {fmt.short_dur(live)}"),
                  154, 16, small, t.accent, "right")
        # 표: 오늘 · 7일 · 처음부터
        cols = (KO_ZH(v.lang, "오늘", "今天"), KO_ZH(v.lang, "7일", "7天"), KO_ZH(v.lang, "전체", "全部"))
        rows = ((KO_ZH(v.lang, "횟수", "次数"), (str(n1), str(n7), fmt.compact(x["sessions"]))),
                (KO_ZH(v.lang, "평균", "平均"), (fmt.short_dur(s1 / n1) if n1 else "-",
                                               fmt.short_dur(s7 / n7) if n7 else "-",
                                               fmt.short_dur(x["sess_s"] / x["sessions"]) if x["sessions"] else "-")),
                (KO_ZH(v.lang, "최장", "最长"), (fmt.short_dur(max(m1, live)) if (n1 or live) else "-",
                                               fmt.short_dur(max(m7, live)) if (n7 or live) else "-",
                                               fmt.short_dur(max(x["max_on_s"], live)) if (x["sessions"] or live)
                                               else "-")))
        for i, c in enumerate(cols):
            _text(self.core, self.fonts, fb, c, 74 + i * 34, 30, small, t.dim, "center")
        for r, (label, vals) in enumerate(rows):
            y = 43 + r * 13
            _text(self.core, self.fonts, fb, label, 6, y, small, t.dim)
            for i, val in enumerate(vals):
                _text(self.core, self.fonts, fb, val, 74 + i * 34, y, small, t.fg, "center")
        # 오늘 켜짐 비율 막대
        y = 85
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "오늘 켜짐 비율", "今天开启比例"), 6, y, small, t.dim)
        _text(self.core, self.fonts, fb, f"{duty:.1f}%", 154, y, small, t.accent, "right")
        self.core.fill_rect(fb, 6, y + 13, 148, 4, t.dim)
        w = int(round(148 * duty / 100.0))
        if w:
            self.core.fill_rect(fb, 6, y + 13, w, 4, t.accent)
        if cur is None and x["last_off"]:
            ago = fmt.short_dur(max(0.0, wall - x["last_off"]))
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"꺼진 지 {ago}", f"关闭 {ago} 前"), 154, 16, small, t.dim,
                  "right")

    def _events_page(self, fb, v):
        """8쪽: 이 핀의 최근 사건 (시각 · 값 · 누가 · 그 전 상태가 얼마나 이어졌나)."""
        t = v.theme
        ui, small = _faces(v.lang)
        evs = self._my_events()
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"최근 사건 {len(evs)}개", f"最近事件 {len(evs)} 条"), 6, 16,
              small, t.fg)
        if not evs:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "아직 없어요", "还没有"), W // 2, 56, ui, t.dim, "center")
            return
        self.ev_top = max(0, min(self.ev_top, max(0, len(evs) - 6)))
        for i, e in enumerate(evs[self.ev_top:self.ev_top + 6]):
            k = self.ev_top + i
            y = 30 + i * 13
            held = ""
            if k + 1 < len(evs):
                held = fmt.short_dur(e.mono - evs[k + 1].mono)
            tm = datetime.fromtimestamp(e.wall).strftime("%H:%M:%S")
            _text(self.core, self.fonts, fb, tm, 4, y, small, t.dim)
            _text(self.core, self.fonts, fb, f"{e.old}→{e.new}", 52, y, small, t.accent if e.on_after else t.fg)
            _text(self.core, self.fonts, fb, fmt.source_name(e.source, v.lang)[:4], 120, y, small, t.dim, "right")
            if held:
                _text(self.core, self.fonts, fb, held, 156, y, small, t.fg, "right")

    def _now(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        g, st = self.hub.gpio, self.hub.stats
        spec = g.spec(self.name)
        wall = self._wall(v)
        on = g.is_on(self.name)
        err = g.pin_error(self.name)
        big = "!" if err else fmt.state_text(spec.mode, g.value(self.name), on, v.lang)
        _text(self.core, self.fonts, fb, big, 6, 17, ("nixie", 22) if big[:1].isdigit() or big[:1] == "-" else ui,
              t.accent if on else t.fg)
        since = self.hub.clock() - g.on_since(self.name)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"{fmt.dur(since, v.lang)}째", f"已持续 {fmt.dur(since, v.lang)}"),
              154, 20, small, t.fg, "right")
        src, lw = g.last_change(self.name)
        last = datetime.fromtimestamp(lw).strftime("%H:%M:%S") if lw else "--:--:--"
        _text(self.core, self.fonts, fb, f"{last} · {fmt.source_name(src, v.lang)}", 6, 40, small, t.fg)
        conf = [fmt.mode_name(spec.mode, v.lang), f"GPIO{spec.pin}(#{BCM_TO_PHYS[spec.pin]})"]
        if is_zero(self.name):
            conf.insert(0, KO_ZH(v.lang, "제로", "Zero") + ("" if g.remote_online(self.name)
                                                          else KO_ZH(v.lang, " 끊김", " 断开")))
        if spec.mode in ("out", "pwm", "buzzer") and not spec.active_high:
            conf.append("LOW=ON")
        if spec.follow:
            conf.append(f"follow {spec.follow}")
        _text(self.core, self.fonts, fb, " · ".join(conf), 6, 53, small, t.dim)
        if err:
            _text(self.core, self.fonts, fb, err[:26], 6, 66, small, t.accent)
            return
        today = st.sum_days(self.name, wall, 1)
        cells = [(KO_ZH(v.lang, "바뀜", "变化"), fmt.compact(today["changes"]))]
        if spec.mode == "in":
            cells.append((KO_ZH(v.lang, "눌림", "按下"), fmt.compact(today["presses"])))
        elif spec.mode == "count":
            hz, avg, total = g.pulse_info(self.name)
            cells.append(("Hz", f"{hz:.0f}"))
            cells.append((KO_ZH(v.lang, "펄스", "脉冲"), fmt.compact(today["pulses"])))
        elif spec.mode == "servo":
            cells.append((KO_ZH(v.lang, "움직임", "动作"), fmt.compact(today["moves"])))
        if spec.mode != "count" and spec.mode != "servo":
            cells.append((KO_ZH(v.lang, "켜짐", "开启"), fmt.short_dur(today["on_s"])))
        if spec.watts > 0:
            cells.append(("Wh", f"{today['duty_s'] * spec.watts / 3600:.1f}"))
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "오늘", "今天"), 6, 70, small, t.dim)
        cw = 148 // max(1, len(cells))
        for i, (label, val) in enumerate(cells):
            cx = 6 + i * cw + cw // 2
            _text(self.core, self.fonts, fb, val, cx, 82, ui, t.fg, "center")
            _text(self.core, self.fonts, fb, label, cx, 97, small, t.dim, "center")

    def _hour(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        wall = self._wall(v)
        mins = self.hub.stats.minutes(self.name, wall)
        x0, y_base, hmax = 18, 90, 60
        self.core.fill_rect(fb, x0, y_base + 1, 120, 1, t.dim)
        for i, (frac, changes) in enumerate(mins):
            h = int(round(frac * hmax))
            if h:
                self.core.fill_rect(fb, x0 + i * 2, y_base - h + 1, 2, h, t.fg)
            if changes:
                self.core.fill_rect(fb, x0 + i * 2, y_base + 3, 2, 2, t.accent)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "최근 1시간 (1분 칸)", "最近 1 小时"), 6, 17, small, t.fg)
        _text(self.core, self.fonts, fb, "-60m", x0, 97, small, t.dim)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "지금", "现在"), x0 + 120, 97, small, t.dim, "right")

    def _heat(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        wall = self._wall(v)
        day = date_key(wall)
        on = self.hub.stats.hours(self.name, day, "on_s")
        ch = self.hub.stats.hours(self.name, day, "changes")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "오늘 24시간 · 켜진 시간", "今天 24 小时 · 开启时长"), 6, 17,
              small, t.fg)
        cur = datetime.fromtimestamp(wall).hour
        for h in range(24):
            x, y = 8 + (h % 12) * 12, 40 + (h // 12) * 34
            self.core.fill_rect(fb, x, y, 11, 14, t.dim)
            a = int(round(min(1.0, on[h] / 3600.0) * 255))
            if a:
                self.core.blend_rect(fb, x, y, 11, 14, t.fg, a)
            if h == cur:
                self.core.fill_rect(fb, x, y + 15, 11, 1, t.accent)
            if ch[h]:
                _text(self.core, self.fonts, fb, fmt.compact(ch[h])[:3], x + 5, y + 17, small, t.fg, "center")
            if h % 6 == 0:
                _text(self.core, self.fonts, fb, str(h), x, y - 11, small, t.dim)

    def _week(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        days = self.hub.stats.last_days(self.name, self._wall(v), 7)
        names = DAY_NAMES.get(v.lang, DAY_NAMES["ko"])
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "7일 · 켜진 시간 / 바뀐 수", "7 天 · 开启时长 / 变化"), 6, 17,
              small, t.fg)
        top = max([d[1]["on_s"] for d in days] + [1.0])
        for i, (key, vals) in enumerate(days):
            x = 12 + i * 20
            h = int(round(vals["on_s"] / top * 50))
            self.core.fill_rect(fb, x, 88 - 50, 14, 50, t.dim)
            if h:
                self.core.fill_rect(fb, x, 88 - h, 14, h, t.accent if i == 6 else t.fg)
            _text(self.core, self.fonts, fb, fmt.compact(vals["changes"]), x + 7, 28, small, t.fg, "center")
            wd = datetime.strptime(key, "%Y-%m-%d").weekday()
            _text(self.core, self.fonts, fb, names[wd], x + 7, 92, small, t.dim, "center")

    def _setup(self, fb, v):
        """6쪽: 이 핀의 설정. LCD에서 만든 핀이면 Enter로 고친다."""
        t = v.theme
        _, small = _faces(v.lang)
        spec = self.hub.gpio.spec(self.name)
        lines = [(KO_ZH(v.lang, "이름", "名称"), f"{spec.title} ({spec.name})"),
                 (KO_ZH(v.lang, "핀", "引脚"), f"GPIO{spec.pin} · #{BCM_TO_PHYS.get(spec.pin, '?')}"),
                 (KO_ZH(v.lang, "모드", "模式"), fmt.mode_name(spec.mode, v.lang))]
        if spec.mode in ("out", "pwm", "buzzer"):
            lines.append((KO_ZH(v.lang, "켜짐 신호", "有效电平"), "HIGH" if spec.active_high else "LOW"))
        if spec.auto_off_min:
            lines.append((KO_ZH(v.lang, "자동 끄기", "自动关闭"), fmt.dur(spec.auto_off_min * 60, v.lang)))
        if spec.mode in ("in", "count"):
            lines.append((KO_ZH(v.lang, "풀", "上下拉"), spec.pull))
        if spec.watts:
            lines.append((KO_ZH(v.lang, "전력", "功率"), f"{spec.watts:g}W"))
        for i, (k, val) in enumerate(lines[:6]):
            y = 17 + i * 13
            _text(self.core, self.fonts, fb, k, 6, y, small, t.dim)
            _text(self.core, self.fonts, fb, val, 154, y, small, t.fg, "right")
        note = KO_ZH(v.lang, "LCD에서 만든 핀", "在 LCD 上创建") if self._editable() else "config.toml"
        _text(self.core, self.fonts, fb, note, W // 2, 98, small, t.accent, "center")

    def _sources(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        src = self.hub.stats.sources(self.name, self._wall(v), self.src_days)
        label = KO_ZH(v.lang, "오늘", "今天") if self.src_days == 1 else KO_ZH(v.lang, "7일", "7 天")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"누가 바꿨나 · {label}", f"变化来源 · {label}"), 6, 17,
              small, t.fg)
        if not src:
            _text(self.core, self.fonts, fb, tr(v.lang, "none"), W // 2, 56, ui, t.dim, "center")
            return
        top = max(src.values())
        for i, (k, n) in enumerate(list(src.items())[:6]):
            y = 31 + i * 13
            _text(self.core, self.fonts, fb, fmt.source_name(k, v.lang), 6, y, small, t.fg)
            w = max(1, int(round(n / top * 80)))
            self.core.fill_rect(fb, 56, y + 3, w, 6, t.fg)
            _text(self.core, self.fonts, fb, str(n), 154, y, small, t.accent, "right")


# ── 핀맵 (40핀) ───────────────────────────────────────────────────────

class PinMapApp(GpioScreen):
    app_id = "pinmap"
    uses = frozenset({"left", "right", "up", "down", "enter"})
    repeat = True
    wants_pinctrl = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.col, self.row = 5, 1          # 20칸 × 2줄 (위 = 짝수 핀)
        self.activity = False

    def hints(self, lang):
        return [("lr", tr(lang, "field")), ("OK", KO_ZH(lang, "활동", "活动") if not self.activity
                                            else KO_ZH(lang, "기본", "默认"))]

    def phys(self) -> int:
        return self.col * 2 + (2 if self.row == 0 else 1)

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            self.col = max(0, self.col - 1)
        elif base == "right":
            self.col = min(19, self.col + 1)
        elif base in ("up", "down"):
            self.row = 0 if base == "up" else 1
        elif base == "enter":
            self.activity = not self.activity
        return None

    # 바꿔 쓰는 곳 (제로 핀맵이 같은 그림을 쓴다)
    def _names(self) -> dict:
        """보일 등록 핀 (BCM → 이름). Pi 4 핀맵은 제로 핀을 뺀다."""
        if self.hub is None:
            return {}
        return {self.hub.gpio.spec(n).pin: n for n in self.hub.gpio.names if not is_zero(n)}

    def _locked(self) -> dict:
        lcd = getattr(getattr(self.svc, "hub", None), "lcd", None)
        return locked_pins(lcd) if lcd is not None else {}

    def _table(self) -> dict:
        return self.hub.poller.snapshot() if self.hub is not None else {}

    def _table_note(self, v) -> str:
        if self.hub is not None and not self.hub.poller.available:
            return self.hub.poller.error or "pinctrl"
        return ""

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        locked = self._locked()
        names = self._names()
        table = self._table()
        wall = self._wall(v)
        counts = {}
        if self.activity and self.hub is not None:
            for pin, n in names.items():
                counts[pin] = self.hub.stats.sum_days(n, wall, 1)["changes"]
        top = max(list(counts.values()) + [1.0])
        rows = header()
        x0, ys = 10, (26, 37)
        _text(self.core, self.fonts, fb, "2", 2, ys[0], small, t.dim)
        _text(self.core, self.fonts, fb, "1", 2, ys[1], small, t.dim)
        for hp in rows:
            col = (hp.phys - 1) // 2
            r = 0 if hp.phys % 2 == 0 else 1
            x, y = x0 + col * 7, ys[r]
            if hp.bcm < 0:
                if hp.kind == "GND":
                    self.core.fill_rect(fb, x, y, 6, 9, t.dim)
                else:
                    self.core.fill_rect(fb, x, y, 6, 9, t.accent)
                    self.core.fill_rect(fb, x + 2, y + 3, 2, 3, t.bg)
            elif hp.bcm in locked:
                self.core.fill_rect(fb, x, y, 6, 9, t.dim)
                for k in range(0, 9, 3):
                    self.core.fill_rect(fb, x, y + k, 6, 1, t.bg)
            elif hp.bcm in names:
                if self.activity:
                    self.core.fill_rect(fb, x, y, 6, 9, t.dim)
                    a = int(round(counts.get(hp.bcm, 0) / top * 255))
                    if a:
                        self.core.blend_rect(fb, x, y, 6, 9, t.accent, a)
                else:
                    on = self.hub.gpio.is_on(names[hp.bcm])
                    self.core.fill_rect(fb, x, y, 6, 9, t.accent if on else t.fg)
            else:
                self.core.fill_rect(fb, x, y, 6, 1, t.dim)
                self.core.fill_rect(fb, x, y + 8, 6, 1, t.dim)
                self.core.fill_rect(fb, x, y, 1, 9, t.dim)
                self.core.fill_rect(fb, x + 5, y, 1, 9, t.dim)
                line = table.get(hp.bcm)
                if line is not None and line.high:
                    self.core.fill_rect(fb, x + 2, y + 3, 2, 3, t.fg)
        # 커서
        cx, cy = x0 + self.col * 7 - 1, ys[self.row] - 1
        for (rx, ry, rw, rh) in ((cx, cy, 8, 1), (cx, cy + 10, 8, 1), (cx, cy, 1, 11), (cx + 7, cy, 1, 11)):
            self.core.fill_rect(fb, rx, ry, rw, rh, t.accent)
        _text(self.core, self.fonts, fb, "40", 158, ys[0], small, t.dim, "right")
        # 아래 설명
        phys = self.phys()
        hp = rows[phys - 1]
        if hp.bcm < 0:
            line1, line2 = f"#{phys} · {hp.kind}", KO_ZH(v.lang, "전원" if hp.kind != "GND" else "접지",
                                                          "电源" if hp.kind != "GND" else "接地")
        else:
            line1 = f"#{phys} · GPIO{hp.bcm}"
            if hp.bcm in names:
                n = names[hp.bcm]
                spec = self.hub.gpio.spec(n)
                line2 = f"{spec.title} · {fmt.mode_name(spec.mode, v.lang)} · " + fmt.state_text(
                    spec.mode, self.hub.gpio.value(n), self.hub.gpio.is_on(n), v.lang)
                if self.activity:
                    line2 = f"{spec.title} · {KO_ZH(v.lang, '오늘', '今天')} {counts.get(hp.bcm, 0):.0f}"
            elif hp.bcm in locked:
                line2 = KO_ZH(v.lang, f"잠김 · {locked[hp.bcm]}", f"锁定 · {locked[hp.bcm]}")
            else:
                pc = table.get(hp.bcm)
                line2 = (hp.alt + " · " if hp.alt else "") + (
                    f"{pc.func} {'HIGH' if pc.high else 'LOW'}" if pc else KO_ZH(v.lang, "비어 있음", "空闲"))
        _text(self.core, self.fonts, fb, line1, 6, 56, ui, t.fg)
        _text(self.core, self.fonts, fb, line2, 6, 74, small, t.fg)
        mode = KO_ZH(v.lang, "보기: 활동(오늘 바뀐 수)", "视图: 活动") if self.activity else \
            KO_ZH(v.lang, "■등록 ▒잠김 □빈 핀", "■登记 ▒锁定 □空闲")
        _text(self.core, self.fonts, fb, mode, 6, 92, small, t.dim)
        note = self._table_note(v)
        if note:
            _text(self.core, self.fonts, fb, note[:30], 154, 104, small, t.dim, "right")


# ── 핀 대시보드 (GPIO 0~27) ───────────────────────────────────────────

def count_outside(hub) -> int:
    """다른 프로그램이 바꾼 Pi 4 핀 사건 수 (최근 기록).

    기록은 GPIO 서비스 스레드가 채우므로 한 번에 복사(list)한 뒤 센다: 세는 도중에 들어오면
    deque가 "mutated during iteration"으로 멈춘다."""
    if hub is None:
        return 0
    return sum(1 for e in list(hub.log.recent) if e.source == "external" and not is_zero(e.name))


class DashboardApp(GpioScreen):
    app_id = "dashboard"
    uses = frozenset({"left", "right", "up", "down", "enter"})
    repeat = True
    wants_pinctrl = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.cur = 17

    def hints(self, lang):
        return [("lr", tr(lang, "field")), ("ud", ""), ("OK", KO_ZH(lang, "핀 상세", "详情"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            self.cur = (self.cur - 1) % 28
        elif base == "right":
            self.cur = (self.cur + 1) % 28
        elif base == "up":
            self.cur = (self.cur - 7) % 28
        elif base == "down":
            self.cur = (self.cur + 7) % 28
        elif base == "enter" and self.hub is not None:
            for n in self.hub.gpio.names:
                if self.hub.gpio.spec(n).pin == self.cur and not is_zero(n):
                    return Outcome(push=PinDetail(self.core, self.fonts, self.svc, n))
            return Outcome(toast=(f"GPIO{self.cur}", KO_ZH(v.lang, "등록한 핀이 아니에요", "不是登记的引脚")))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        hub = self.hub
        lcd = getattr(hub, "lcd", None)
        locked = locked_pins(lcd) if lcd is not None else {}
        names = {hub.gpio.spec(n).pin: n for n in hub.gpio.names if not is_zero(n)} if hub else {}
        table = hub.poller.snapshot() if hub else {}
        changed = hub.poller.changed_at if hub else {}
        now = hub.clock() if hub else 0.0
        outs = sum(1 for n in names.values() if hub.gpio.spec(n).is_output and hub.gpio.is_on(n))
        ins = sum(1 for n in names.values() if not hub.gpio.spec(n).is_output)
        ext = count_outside(hub)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"켜짐 {outs} · 입력 {ins} · 잠김 {len(locked)} · 바깥 {ext}",
                                               f"开 {outs} · 输入 {ins} · 锁 {len(locked)} · 外部 {ext}"),
              W // 2, 15, small, t.dim, "center")
        for g in range(28):
            col, row = g % 7, g // 7
            x, y = 3 + col * 22, 27 + row * 15
            name = names.get(g)
            line = table.get(g)
            if g in locked:
                self.core.fill_rect(fb, x, y, 21, 14, t.dim)
                for k in range(0, 14, 3):
                    self.core.fill_rect(fb, x, y + k, 21, 1, t.bg)
                fg = t.fg
            elif name is not None:
                on = hub.gpio.is_on(name)
                self.core.fill_rect(fb, x, y, 21, 14, t.accent if on else t.fg)
                fg = t.bg
            else:
                self.core.fill_rect(fb, x, y, 21, 14, t.dim)
                fg = t.fg
            age = now - changed.get(g, -99.0)
            if age < 3.0:
                self.core.blend_rect(fb, x, y, 21, 14, t.accent, int(round((1 - age / 3.0) * 200)))
            _text(self.core, self.fonts, fb, str(g), x + 2, y + 1, small, fg)
            high = line.high if line is not None else (hub.gpio.is_on(name) if name else None)
            if high is not None:
                self.core.fill_rect(fb, x + 15, y + 5, 4, 4, fg)
                if not high:
                    self.core.fill_rect(fb, x + 16, y + 6, 2, 2, t.bg if fg != t.bg else t.fg)
            if g == self.cur:
                for (rx, ry, rw, rh) in ((x - 1, y - 1, 23, 1), (x - 1, y + 14, 23, 1), (x - 1, y - 1, 1, 16),
                                         (x + 21, y - 1, 1, 16)):
                    self.core.fill_rect(fb, rx, ry, rw, rh, t.accent)
        g = self.cur
        line = table.get(g)
        head = f"GPIO{g} · #{BCM_TO_PHYS[g]}"
        if g in names:
            n = names[g]
            spec = hub.gpio.spec(n)
            head += f" · {spec.title}"
            src, lw = hub.gpio.last_change(n)
            wall = self._wall(v)
            today = hub.stats.sum_days(n, wall, 1)
            detail = (fmt.state_text(spec.mode, hub.gpio.value(n), hub.gpio.is_on(n), v.lang) + " · "
                      + fmt.dur(now - hub.gpio.on_since(n), v.lang) + " · "
                      + KO_ZH(v.lang, f"오늘 {today['changes']:.0f}번", f"今天 {today['changes']:.0f} 次"))
        elif g in locked:
            detail = KO_ZH(v.lang, f"잠김 · {locked[g]}", f"锁定 · {locked[g]}")
        elif line is not None:
            pull = {"up": "풀업", "down": "풀다운", "none": "풀 없음"}.get(line.pull, "") if v.lang != "zh" else line.pull
            detail = f"{line.func} · {pull} · {'HIGH' if line.high else 'LOW'} · {line.name}"
        else:
            detail = hub.poller.error if hub and hub.poller.error else KO_ZH(v.lang, "읽는 중…", "读取中…")
        _text(self.core, self.fonts, fb, head, 4, 89, small, t.fg)
        _text(self.core, self.fonts, fb, detail[:30], 4, 102, small, t.dim)


# ── 팬 ────────────────────────────────────────────────────────────────

class FanApp(GpioScreen):
    app_id = "fan"
    uses = frozenset({"enter"})
    MODES = ("auto", "on", "off")

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "mode"))]

    def key(self, cmd, v):
        if cmd == "enter" and self.hub is not None and self.hub.fan.enabled:
            m = self.MODES[(self.MODES.index(self.hub.fan.mode) + 1) % 3]
            return Outcome(setting=_setting("fan_mode", m),
                           toast=(self.title(v.lang), fmt.FAN_MODES.get(v.lang, fmt.FAN_MODES["ko"])[m]))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.hub is None or not self.hub.fan.enabled:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "팬이 설정되지 않았어요", "未设置风扇"), W // 2, 44, ui,
                  t.accent, "center")
            _text(self.core, self.fonts, fb, '[fan] pin = "<이름>"', W // 2, 66, small, t.fg, "center")
            return
        fan = self.hub.fan
        temp = fan.temp if fan.temp is not None else fan.read_temp()
        txt = "--.-" if temp is None else f"{temp:.1f}"
        _text(self.core, self.fonts, fb, txt, 92, 18, ("nixie", 30), t.fg, "right", glow=1)
        _text(self.core, self.fonts, fb, "°C", 96, 30, ui, t.accent)
        cfg = fan.cfg
        if temp is not None:   # 온도 막대: 30~90°C, 켜짐/꺼짐 눈금
            x0, w = 10, 140
            self.core.fill_rect(fb, x0, 62, w, 4, t.dim)
            k = max(0.0, min(1.0, (temp - 30) / 60))
            self.core.fill_rect(fb, x0, 62, int(round(k * w)), 4, t.accent if temp >= cfg.on_c else t.fg)
            for c in (cfg.off_c, cfg.on_c):
                xx = x0 + int(round((c - 30) / 60 * w))
                self.core.fill_rect(fb, xx, 59, 1, 10, t.fg)
        on = self.hub.gpio.is_on(cfg.pin)
        val = self.hub.gpio.value(cfg.pin)
        state = (KO_ZH(v.lang, "도는 중", "运转") + (f" {val}" if val.endswith("%") else "")) if on \
            else KO_ZH(v.lang, "멈춤", "停止")
        self.icon(fb, "fan", 8, 76, t.accent if on else t.dim)
        _text(self.core, self.fonts, fb, state, 26, 76, ui, t.fg)
        _text(self.core, self.fonts, fb, fmt.FAN_MODES.get(v.lang, fmt.FAN_MODES["ko"])[fan.mode], 154, 76, ui,
              t.accent, "right")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"켜짐 {cfg.on_c:g}° · 꺼짐 {cfg.off_c:g}°",
                                               f"开 {cfg.on_c:g}° · 关 {cfg.off_c:g}°"), 8, 96, small, t.dim)


# ── 펄스 카운터 ───────────────────────────────────────────────────────

class PulseApp(GpioScreen):
    app_id = "pulse"
    uses = frozenset({"up", "down"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.sel = 0

    def _pins(self):
        if self.hub is None:
            return []
        return [n for n in self.hub.gpio.names if self.hub.gpio.spec(n).mode == "count"]

    def corner(self, v):
        p = self._pins()
        return f"{self.sel + 1}/{len(p)}" if len(p) > 1 else ""

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("ud", tr(lang, "pick"))]

    def key(self, cmd, v):
        p = self._pins()
        if p and cmd in ("up", "down"):
            self.sel = (self.sel + (-1 if cmd == "up" else 1)) % len(p)
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        pins = self._pins()
        if not pins:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "count 핀이 없어요", "没有 count 引脚"), W // 2, 44, ui,
                  t.accent, "center")
            _text(self.core, self.fonts, fb, 'mode = "count"', W // 2, 66, small, t.fg, "center")
            return
        self.sel %= len(pins)
        name = pins[self.sel]
        spec = self.hub.gpio.spec(name)
        hz, avg, total = self.hub.gpio.pulse_info(name)
        _text(self.core, self.fonts, fb, f"{spec.title} · GPIO{spec.pin}", 6, 16, small, t.dim)
        if spec.per_rev:
            big, unit = f"{hz * 60 / spec.per_rev:.0f}", "RPM"
        else:
            big, unit = f"{hz:.0f}", "Hz"
        _text(self.core, self.fonts, fb, big, 112, 26, ("nixie", 34), t.fg, "right", glow=1)
        _text(self.core, self.fonts, fb, unit, 116, 46, ui, t.accent)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"1분 평균 {avg:.1f} Hz", f"1 分钟平均 {avg:.1f} Hz"), 6, 74,
              small, t.fg)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"합계 {total:,}", f"合计 {total:,}"), 6, 88, small, t.fg)
        if spec.per_unit:
            _text(self.core, self.fonts, fb, f"{total / spec.per_unit:.2f} {spec.unit}", 154, 88, ui, t.accent,
                  "right")


# ── 장면 ──────────────────────────────────────────────────────────────

class ScenesApp(GpioScreen):
    app_id = "scenes"
    uses = frozenset({"up", "down", "enter", "right", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView()

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "run")), ("right", KO_ZH(lang, "고치기", "编辑"))]

    def _scenes(self):
        return list(self.hub.scenes.scenes.values()) if self.hub else []

    def key(self, cmd, v):
        if self.hub is None:
            return None
        sc = self._scenes()
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(sc) + 1)
            return None
        self.list.clamp(len(sc) + 1)
        if base == "del" and self.list.sel < len(sc):
            from .edit_apps import SceneEdit
            return delete_via(SceneEdit(self.core, self.fonts, self.svc, sc[self.list.sel].name, v.lang), v)
        if base in ("enter", "right") and self.list.sel >= len(sc):      # "+ 새 장면"
            from .edit_apps import SceneEdit
            return Outcome(push=SceneEdit(self.core, self.fonts, self.svc, None, v.lang))
        if base == "right":
            s = sc[self.list.sel]
            if not self.hub.is_lcd_scene(s.name):
                return Outcome(toast=(s.title, KO_ZH(v.lang, "config.toml 장면이라 보기만 해요",
                                                     "config.toml 的场景只能查看")))
            from .edit_apps import SceneEdit
            return Outcome(push=SceneEdit(self.core, self.fonts, self.svc, s.name, v.lang))
        if base == "enter" and sc:
            s = sc[self.list.sel]
            err = self.hub.scenes.run(s.name, "scene", v.now)
            return Outcome(toast=(KO_ZH(v.lang, "장면", "场景") + f" · {s.title}",
                                  err or KO_ZH(v.lang, f"핀 {len(s.pins)}개", f"{len(s.pins)} 个引脚")))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        ui, small = _faces(v.lang)
        if self.hub is None:
            self.no_gpio(fb, v)
            return
        sc = self._scenes()
        last = self.hub.scenes.last_run[0] if self.hub.scenes.last_run else None
        rows = [Row(s.title, ("● " if s.name == last else "") + f"{len(s.pins)}", icon="scene") for s in sc]
        rows.append(Row(KO_ZH(v.lang, "+ 새 장면", "+ 新场景"), icon="scene"))
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 핀 예약 ───────────────────────────────────────────────────────────

def _action_label(it: ScheduleItem, lang: str) -> str:
    if it.is_scene:
        return KO_ZH(lang, "장면", "场景")
    names = {"on": KO_ZH(lang, "켜기", "开"), "off": KO_ZH(lang, "끄기", "关"), "toggle": KO_ZH(lang, "토글", "切换")}
    return names.get(it.action, it.action)


def _target_label(hub, target: str) -> str:
    if target.startswith("scene:"):
        sc = hub.scenes.scenes.get(target[6:]) if hub else None
        return sc.title if sc else target[6:]
    spec = hub.gpio.spec(target) if hub else None
    return spec.title if spec else target


class SchedulesApp(GpioScreen):
    app_id = "schedules"
    uses = frozenset({"up", "down", "enter", "zero", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView()

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "고치기", "编辑")), ("0", KO_ZH(lang, "켜고 끄기", "开关"))]

    def _items(self, v):
        return [ScheduleItem.from_dict(d) for d in v.state.schedules]

    def corner(self, v):
        return f"{len(v.state.schedules)}/{MAX_SCHEDULES}"

    def key(self, cmd, v):
        items = self._items(v)
        n = len(items) + (1 if len(items) < MAX_SCHEDULES else 0)
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, n)
        elif base == "enter":
            idx = self.list.sel if self.list.sel < len(items) else None
            return Outcome(push=ScheduleEdit(self.core, self.fonts, self.svc, idx, v))
        elif base == "del" and self.list.sel < len(items):
            return delete_via(ScheduleEdit(self.core, self.fonts, self.svc, self.list.sel, v), v)
        elif base == "zero" and self.list.sel < len(items):
            lst = [dict(d) for d in v.state.schedules]
            lst[self.list.sel]["enabled"] = not lst[self.list.sel]["enabled"]
            return Outcome(setting=_setting("schedules", lst))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        rows = []
        for it in self._items(v):
            label = f"{it.hh:02d}:{it.mm:02d} {_target_label(self.hub, it.target)}"
            rows.append(Row(label, f"{it.days_text(v.lang)} {_action_label(it, v.lang)}", icon="schedule",
                            dim=not it.enabled))
        if len(rows) < MAX_SCHEDULES:
            rows.append(Row(KO_ZH(v.lang, "+ 새 예약", "+ 新建定时"), icon="schedule"))
        self.list.draw(self.core, self.fonts, fb, rows, v)
        nxt = self.hub.next_schedule() if self.hub else None
        if nxt is not None and len(rows) <= 5:
            _, small = _faces(v.lang)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "다음 ", "下次 ") + nxt[1].strftime("%m/%d %H:%M"),
                  W // 2, 104, small, v.theme.dim, "center")


class ScheduleEdit(GpioScreen):
    app_id = "schedit"
    uses = frozenset({"left", "right", "up", "down", "enter", "zero", "del"})
    repeat = True
    FIELDS = ("hh", "mm", "d0", "d1", "d2", "d3", "d4", "d5", "d6", "target", "action", "enabled")

    def __init__(self, core, fonts, svc, index, v):
        super().__init__(core, fonts, svc)
        self.index = index
        self.can_delete = index is not None
        if index is not None:
            self.item = ScheduleItem.from_dict(v.state.schedules[index])
        else:
            targets = self._targets()
            self.item = ScheduleItem(target=targets[0] if targets else "")
        self.field = 0

    def _targets(self) -> list[str]:
        if self.hub is None:
            return []
        outs = [n for n in self.hub.gpio.names if self.hub.gpio.spec(n).is_output
                and self.hub.gpio.spec(n).mode != "servo"]
        return outs + [f"scene:{s}" for s in self.hub.scenes.names()]

    def _actions(self) -> list[str]:
        if self.item.is_scene:
            return ["scene"]
        spec = self.hub.gpio.spec(self.item.target) if self.hub else None
        base = ["on", "off", "toggle"]
        return base + ["25%", "50%", "75%"] if spec is not None and spec.mode == "pwm" else base

    def hints(self, lang):
        return [("lr", tr(lang, "field")), ("ud", tr(lang, "value")), ("OK", tr(lang, "save")),
                ("0", KO_ZH(lang, "지우기", "删除"))]

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        it = self.item
        f = self.FIELDS[self.field]
        if base in ("left", "right"):
            self.field = (self.field + (-1 if base == "left" else 1)) % len(self.FIELDS)
            return None
        if base in ("up", "down"):
            d = 1 if base == "up" else -1
            if f == "hh":
                it.hh = (it.hh + d) % 24
            elif f == "mm":
                it.mm = (it.mm + d * (5 if rep else 1)) % 60
            elif f.startswith("d"):
                i = int(f[1])
                it.days[i] = not it.days[i]
            elif f == "target":
                tg = self._targets()
                if tg:
                    k = tg.index(it.target) if it.target in tg else -1
                    it.target = tg[(k + d) % len(tg)]
                    if it.action not in self._actions():
                        it.action = self._actions()[0]
            elif f == "action":
                acts = self._actions()
                k = acts.index(it.action) if it.action in acts else 0
                it.action = acts[(k + d) % len(acts)]
            elif f == "enabled":
                it.enabled = not it.enabled
            return None
        lst = [dict(d) for d in v.state.schedules]
        if base == "enter":
            if not it.target:
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "대상이 없어요", "没有对象")))
            if it.is_scene:
                it.action = "scene"
            if self.index is None:
                lst.append(it.to_dict())
            else:
                lst[self.index] = it.to_dict()
            return Outcome(pop=True, setting=_setting("schedules", lst[:MAX_SCHEDULES]),
                           toast=(KO_ZH(v.lang, "예약 저장", "已保存定时"), f"{it.hh:02d}:{it.mm:02d}"))
        if base in ("zero", "del"):
            return self.delete(v)
        return None

    def delete(self, v):
        lst = [dict(d) for d in v.state.schedules]
        if self.index is not None and self.index < len(lst):
            del lst[self.index]
        return Outcome(pop=True, setting=_setting("schedules", lst),
                       toast=(KO_ZH(v.lang, "예약", "定时"), KO_ZH(v.lang, "지웠어요", "已删除")))

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        it = self.item
        f = self.FIELDS[self.field]
        hh, mm = f"{it.hh:02d}", f"{it.mm:02d}"
        _text(self.core, self.fonts, fb, hh, 58, 16, ("nixie", 28), t.accent if f == "hh" else t.fg, "right")
        _text(self.core, self.fonts, fb, ":", 64, 18, ui, t.fg)
        _text(self.core, self.fonts, fb, mm, 72, 16, ("nixie", 28), t.accent if f == "mm" else t.fg)
        if f in ("hh", "mm"):
            x = 26 if f == "hh" else 72
            self.core.fill_rect(fb, x, 50, 32, 2, t.accent)
        names = DAY_NAMES.get(v.lang, DAY_NAMES["ko"])
        for i in range(7):
            x = 10 + i * 20
            on = it.days[i]
            if on:
                self.core.fill_rect(fb, x, 56, 16, 15, t.fg)
            _text(self.core, self.fonts, fb, names[i], x + 8, 57, ui, t.bg if on else t.dim, "center")
            if f == f"d{i}":
                self.core.fill_rect(fb, x, 72, 16, 2, t.accent)
        rows = ((KO_ZH(v.lang, "대상", "对象"), _target_label(self.hub, it.target) or "-", "target"),
                (KO_ZH(v.lang, "동작", "动作"), _action_label(it, v.lang) if it.target else "-", "action"),
                (KO_ZH(v.lang, "켜짐", "启用"), KO_ZH(v.lang, "예", "是") if it.enabled else KO_ZH(v.lang, "아니요", "否"),
                 "enabled"))
        for i, (label, val, key) in enumerate(rows):
            y = 78 + i * 12
            sel = f == key
            _text(self.core, self.fonts, fb, label, 10, y, small, t.accent if sel else t.dim)
            _text(self.core, self.fonts, fb, ("▶ " if sel else "") + val, 150, y, small, t.accent if sel else t.fg,
                  "right")


# ── 핀 타임라인 (로직 분석기처럼) ─────────────────────────────────────

class TimelineApp(GpioScreen):
    app_id = "timeline"
    uses = frozenset({"up", "down", "enter"})
    repeat = True
    ZOOMS = (60, 10, 1)       # 분

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.zoom = 0
        self.top = 0

    def corner(self, v):
        return f"{self.ZOOMS[self.zoom]}m"

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "zoom")), ("ud", KO_ZH(lang, "핀", "引脚"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        n = len(self.hub.gpio.names) if self.hub else 0
        if base == "enter":
            self.zoom = (self.zoom + 1) % len(self.ZOOMS)
        elif base in ("up", "down") and n:
            self.top = max(0, min(max(0, n - 5), self.top + (-1 if base == "up" else 1)))
        return None

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        _, small = _faces(v.lang)
        hub = self.hub
        wall = self._wall(v)
        hub.stats.flush(hub.clock(), wall)
        span_min = self.ZOOMS[self.zoom]
        span = span_min * 60.0
        x0, w = 40, 116
        names = hub.gpio.names[self.top:self.top + 5]
        for i, name in enumerate(names):
            y = 16 + i * 19
            spec = hub.gpio.spec(name)
            _text(self.core, self.fonts, fb, spec.title[:5], 3, y + 3, small, t.fg)
            self.core.fill_rect(fb, x0, y + 15, w, 1, t.dim)
            mins = hub.stats.minutes(name, wall)[-span_min:] if span_min > 1 else hub.stats.minutes(name, wall)[-1:]
            cw = w / len(mins)
            for k, (frac, _) in enumerate(mins):
                h = int(round(frac * 13))
                if h:
                    xs = int(round(x0 + k * cw))
                    self.core.fill_rect(fb, xs, y + 15 - h, max(1, int(round(cw))), h, t.fg)
            for m in hub.stats.marks(name):
                age = wall - m
                if 0 <= age <= span:
                    xm = int(round(x0 + w - age / span * w))
                    self.core.fill_rect(fb, min(x0 + w - 1, xm), y + 1, 1, 15, t.accent)
            if hub.gpio.is_on(name):
                self.core.fill_rect(fb, x0 + w + 1, y + 2, 2, 13, t.accent)
        _text(self.core, self.fonts, fb, f"-{span_min}m", x0, 106, small, t.dim)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "지금", "现在"), x0 + w, 106, small, t.dim, "right")


# ── 7일 통계 (모든 핀 × 7일) ──────────────────────────────────────────

class WeekApp(GpioScreen):
    app_id = "week"
    uses = frozenset({"up", "down", "enter"})
    repeat = True
    METRICS = ("changes", "on_s")

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.metric = 0
        self.top = 0

    def corner(self, v):
        return fmt.metric_name(self.METRICS[self.metric], v.lang)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "metric")), ("ud", "")]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        n = len(self.hub.gpio.names) if self.hub else 0
        if base == "enter":
            self.metric = (self.metric + 1) % len(self.METRICS)
        elif base in ("up", "down") and n:
            self.top = max(0, min(max(0, n - 6), self.top + (-1 if base == "up" else 1)))
        return None

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        _, small = _faces(v.lang)
        hub = self.hub
        wall = self._wall(v)
        hub.stats.flush(hub.clock(), wall)
        metric = self.METRICS[self.metric]
        names_d = DAY_NAMES.get(v.lang, DAY_NAMES["ko"])
        names = hub.gpio.names[self.top:self.top + 6]
        data = {n: hub.stats.last_days(n, wall, 7) for n in names}
        top = max([d[1][metric] for rows in data.values() for d in rows] + [1.0])
        days = data[names[0]] if names else []
        for k, (key, _) in enumerate(days):
            wd = datetime.strptime(key, "%Y-%m-%d").weekday()
            _text(self.core, self.fonts, fb, names_d[wd], 46 + k * 16 + 7, 15, small, t.accent if k == 6 else t.dim,
                  "center")
        for i, n in enumerate(names):
            y = 28 + i * 14
            _text(self.core, self.fonts, fb, hub.gpio.spec(n).title[:5], 3, y, small, t.fg)
            for k, (_, vals) in enumerate(data[n]):
                x = 46 + k * 16
                val = vals[metric]
                self.core.fill_rect(fb, x, y, 15, 13, t.dim)
                a = int(round(val / top * 255))
                if a:
                    self.core.blend_rect(fb, x, y, 15, 13, t.fg, a)
                txt = fmt.compact(val) if metric == "changes" else fmt.short_dur(val)
                if val:
                    _text(self.core, self.fonts, fb, txt[:3], x + 8, y + 1, small, t.bg if a > 140 else t.fg,
                          "center")


# ── 활동 순위 ─────────────────────────────────────────────────────────

class RankingApp(GpioScreen):
    app_id = "ranking"
    uses = frozenset({"enter", "zero"})
    METRICS = ("changes", "on_s", "presses", "pulses")

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.metric = 0
        self.days = 1

    def corner(self, v):
        return KO_ZH(v.lang, "오늘", "今天") if self.days == 1 else KO_ZH(v.lang, "7일", "7 天")

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "metric")), ("0", KO_ZH(lang, "오늘/7일", "今天/7天"))]

    def key(self, cmd, v):
        if cmd == "enter":
            self.metric = (self.metric + 1) % len(self.METRICS)
        elif cmd == "zero":
            self.days = 7 if self.days == 1 else 1
        return None

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        ui, small = _faces(v.lang)
        hub = self.hub
        wall = self._wall(v)
        hub.stats.flush(hub.clock(), wall)
        metric = self.METRICS[self.metric]
        _text(self.core, self.fonts, fb, fmt.metric_name(metric, v.lang), 6, 15, small, t.accent)
        rows = hub.stats.ranking(hub.gpio.names, metric, wall, self.days)[:6]
        top = max([r[1] for r in rows] + [1.0])
        for i, (n, val) in enumerate(rows):
            y = 29 + i * 14
            _text(self.core, self.fonts, fb, f"{i + 1}", 6, y, small, t.dim)
            _text(self.core, self.fonts, fb, hub.gpio.spec(n).title[:6], 16, y, small, t.fg)
            w = int(round(val / top * 64))
            self.core.fill_rect(fb, 62, y + 3, 64, 7, t.dim)
            if w:
                self.core.fill_rect(fb, 62, y + 3, w, 7, t.accent if i == 0 else t.fg)
            txt = fmt.short_dur(val) if metric == "on_s" else fmt.compact(val)
            _text(self.core, self.fonts, fb, txt, 156, y, small, t.fg, "right")


# ── 핀 기록 ───────────────────────────────────────────────────────────

class PinLogApp(GpioScreen):
    app_id = "pinlog"
    uses = frozenset({"up", "down", "enter", "zero"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.top = 0
        self.filter: str | None = None

    def corner(self, v):
        if self.hub is None:
            return ""
        on = self.hub.log.enabled
        return (KO_ZH(v.lang, "파일 ", "文件 ") + ("ON" if on else "OFF"))

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "filter")), ("0", tr(lang, "file"))]

    def _events(self):
        evs = list(self.hub.log.recent)[::-1] if self.hub else []
        return [e for e in evs if self.filter is None or e.name == self.filter]

    def key(self, cmd, v):
        if self.hub is None:
            return None
        base, _, rep = cmd.partition(":")
        if base in ("up", "down"):
            n = len(self._events())
            step = 3 if rep else 1
            self.top = max(0, min(max(0, n - 7), self.top + (-step if base == "up" else step)))
        elif base == "enter":
            names = [None] + self.hub.gpio.names
            self.filter = names[(names.index(self.filter) + 1) % len(names)] if self.filter in names else None
            self.top = 0
            label = self.hub.gpio.spec(self.filter).title if self.filter else KO_ZH(v.lang, "전체", "全部")
            return Outcome(toast=(tr(v.lang, "filter"), label))
        elif base == "zero":
            on = not v.state.pinlog_on
            return Outcome(setting=_setting("pinlog_on", on),
                           toast=(KO_ZH(v.lang, "핀 기록 파일", "引脚记录文件"),
                                  KO_ZH(v.lang, "켜짐" if on else "꺼짐", "开" if on else "关")))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.hub is None:
            self.no_gpio(fb, v)
            return
        evs = self._events()
        if not evs:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "아직 기록이 없어요", "还没有记录"), W // 2, 50, ui, t.dim,
                  "center")
            return
        for i, e in enumerate(evs[self.top:self.top + 7]):
            y = 15 + i * 14
            tm = datetime.fromtimestamp(e.wall).strftime("%H:%M:%S")
            spec = self.hub.gpio.spec(e.name)
            _text(self.core, self.fonts, fb, tm, 3, y, small, t.dim)
            _text(self.core, self.fonts, fb, (spec.title if spec else e.name)[:5], 48, y, small, t.fg)
            _text(self.core, self.fonts, fb, f"{e.old}→{e.new}", 84, y, small, t.accent if e.on_after else t.fg)
            _text(self.core, self.fonts, fb, fmt.source_name(e.source, v.lang)[:4], 157, y, small, t.dim, "right")
        if self.hub.log.error:
            _text(self.core, self.fonts, fb, self.hub.log.error[:28], W // 2, 106, small, t.accent, "center")


FACTORIES = {
    "pins": PinsApp, "pinmap": PinMapApp, "dashboard": DashboardApp, "fan": FanApp, "pulse": PulseApp,
    "scenes": ScenesApp, "schedules": SchedulesApp, "timeline": TimelineApp, "week": WeekApp,
    "ranking": RankingApp, "pinlog": PinLogApp,
}
