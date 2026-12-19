"""시계 앱 (2단계 C): 시계 모양, 알람(+고치기), 타이머, 스톱워치, 뽀모도로, 세계 시각, 달력, 시계 설정.
알람·타이머 울림 창(render_ring)도 여기 있다.

모두 LCD 화면과 키만으로 쓴다. 저장할 것은 SettingsChange로 돌려준다 (App이 상태 파일에 쓴다).
"""
from __future__ import annotations

import calendar
from datetime import datetime

from ..clocks import (EVERYDAY, WEEKDAYS, WEEKEND, alarm_days_text, days_preset, fmt_mmss, new_alarm,
                      next_alarm_dt)
from ..config import HOME_FACES, MAX_ALARMS, valid_alarm
from ..render.faces import draw_face, face_name, seg_digit
from ..render.pages import H, W, _faces, _text
from .base import ListView, Outcome, Row, Screen, tr
from .form import Field, FormScreen, delete_via

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731
DAY_KO, DAY_ZH = "월화수목금토일", "一二三四五六日"
TIMER_PRESETS = (1, 3, 5, 10, 15, 20, 30, 45, 60)        # 숫자 1~9

CITIES = (   # 시간대, 한국어, 중국어
    ("Asia/Seoul", "서울", "首尔"), ("Asia/Shanghai", "상하이", "上海"), ("Asia/Tokyo", "도쿄", "东京"),
    ("Asia/Hong_Kong", "홍콩", "香港"), ("Asia/Taipei", "타이베이", "台北"), ("Asia/Singapore", "싱가포르", "新加坡"),
    ("Asia/Bangkok", "방콕", "曼谷"), ("Asia/Kolkata", "델리", "德里"), ("Asia/Dubai", "두바이", "迪拜"),
    ("Europe/Moscow", "모스크바", "莫斯科"), ("Europe/Berlin", "베를린", "柏林"), ("Europe/Paris", "파리", "巴黎"),
    ("Europe/London", "런던", "伦敦"), ("UTC", "UTC", "UTC"), ("America/Sao_Paulo", "상파울루", "圣保罗"),
    ("America/New_York", "뉴욕", "纽约"), ("America/Chicago", "시카고", "芝加哥"),
    ("America/Denver", "덴버", "丹佛"), ("America/Los_Angeles", "LA", "洛杉矶"), ("Pacific/Honolulu", "호놀룰루", "檀香山"),
    ("Australia/Sydney", "시드니", "悉尼"), ("Pacific/Auckland", "오클랜드", "奥克兰"),
)
_CITY = {c[0]: c for c in CITIES}


def _setting(key, value):
    from ..render.screen import SettingsChange
    return SettingsChange(key, value)


def city_name(tz: str, lang: str) -> str:
    c = _CITY.get(tz)
    if c is not None:
        return c[2] if lang == "zh" else c[1]
    return tz.rsplit("/", 1)[-1].replace("_", " ")[:10]


def city_time(tz: str, wall: datetime) -> datetime | None:
    """그 도시의 지금 시각. 시간대 정보가 없으면 None."""
    try:
        from zoneinfo import ZoneInfo
        aware = wall.astimezone() if wall.tzinfo is None else wall
        return aware.astimezone(ZoneInfo(tz))
    except Exception:
        return None


class ClockScreen(Screen):
    @property
    def clocks(self):
        return self.svc.clocks if self.svc is not None else None

    @property
    def hub(self):
        return self.svc.hub if self.svc is not None else None


def _digits(core, fb, text, x, y, w, h, on, off, gap=4, t=4):
    """7세그 숫자 줄 (콜론 포함). 다 그린 폭을 돌려준다."""
    x0 = x
    for ch in text:
        if ch == ":":
            core.fill_rect(fb, x + 1, y + h // 3 - 2, t, t, on)
            core.fill_rect(fb, x + 1, y + 2 * h // 3 - 1, t, t, on)
            x += t + 4
        elif ch == ".":
            core.fill_rect(fb, x + 1, y + h - t, t, t, on)
            x += t + 4
        else:
            seg_digit(core, fb, x, y, w, h, ch, on, off, t)
            x += w + gap
    return x - x0


def _digits_width(text, w, gap=4, t=4):
    return sum((t + 4) if ch in ":." else (w + gap) for ch in text)


# ── 울림 창 ───────────────────────────────────────────────────────────

def render_ring(core, fonts, fb, ring, v) -> None:
    t = v.theme
    ui, small = _faces(v.lang)
    core.fill(fb, t.bg)
    phase = int((v.now - ring.started) * 4) % 2 == 0
    col = t.accent if phase else t.fg
    for k in range(3):
        core.fill_rect(fb, k * 2, k * 2, W - k * 4, 2, col)
        core.fill_rect(fb, k * 2, H - 2 - k * 2, W - k * 4, 2, col)
        core.fill_rect(fb, k * 2, k * 2, 2, H - k * 4, col)
        core.fill_rect(fb, W - 2 - k * 2, k * 2, 2, H - k * 4, col)
    head = KO_ZH(v.lang, "알람", "闹钟") if ring.kind == "alarm" else ring.title
    _text(core, fonts, fb, head, W // 2, 12, ui, t.fg, "center")
    w = _digits_width(ring.big, 18, 4, 3)
    _digits(core, fb, ring.big, (W - w) // 2, 32, 18, 34, t.accent, t.dim, 4, 3)
    sub = ring.sub if ring.kind == "alarm" else ring.body
    _text(core, fonts, fb, sub, W // 2, 74, small, t.fg, "center")
    bell = int(v.now * 6) % 2
    _text(core, fonts, fb, "♪" if bell else "♫", 14, 30, ui, t.accent)
    _text(core, fonts, fb, "♫" if bell else "♪", 140, 30, ui, t.accent)
    if ring.kind == "alarm":
        snooze = getattr(v.state, "snooze_min", 5)
        lines = (KO_ZH(v.lang, f"OK 끄기 · ▼ {snooze}분 뒤 다시", f"OK 关闭 · ▼ {snooze} 分后再响"),
                 KO_ZH(v.lang, "휘파람을 2초 불어도 꺼져요", "吹口哨 2 秒也能关闭"))
    else:
        lines = (KO_ZH(v.lang, "아무 키나 누르면 꺼요", "按任意键关闭"), "")
    for k, ln in enumerate(lines):
        if ln:
            _text(core, fonts, fb, ln, W // 2, 92 + k * 13, small, t.dim if k else t.fg, "center")


# ── 시계 모양 ─────────────────────────────────────────────────────────

class FacesApp(ClockScreen):
    """6가지 미리보기. ←→ 고르기, Enter 홈 시계로 정하기."""
    app_id = "faces"
    uses = frozenset({"left", "right", "enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.sel = None

    def on_show(self, v):
        if self.sel is None:
            self.sel = HOME_FACES.index(v.state.home_face) if v.state.home_face in HOME_FACES else 0

    def corner(self, v):
        return f"{(self.sel or 0) + 1}/{len(HOME_FACES)}"

    def hints(self, lang):
        return [("lr", KO_ZH(lang, "고르기", "选择")), ("OK", KO_ZH(lang, "홈 시계로", "设为主页"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if self.sel is None:
            self.on_show(v)
        if base in ("left", "right"):
            self.sel = (self.sel + (1 if base == "right" else -1)) % len(HOME_FACES)
        elif base == "enter":
            face = HOME_FACES[self.sel]
            return Outcome(setting=_setting("home_face", face),
                           toast=(self.title(v.lang), KO_ZH(v.lang, f"홈 시계: {face_name(face, 'ko')}",
                                                            f"主页时钟：{face_name(face, 'zh')}")))
        return None

    def render(self, fb, v):
        if self.sel is None:
            self.on_show(v)
        t = v.theme
        ui, small = _faces(v.lang)
        face = HOME_FACES[self.sel]
        if face == "nixie":
            from ..render.pages import _clock
            _clock(self.core, self.fonts, fb, _with_face(v, "nixie"))
        else:
            draw_face(face, self.core, self.fonts, fb, v)
        mark = " ✓" if face == v.state.home_face else ""
        label = face_name(face, v.lang) + mark
        lw = self.fonts.measure(label, *small)[0]
        self.core.fill_rect(fb, W - lw - 10, 15, lw + 8, 12, t.fg)
        _text(self.core, self.fonts, fb, label, W - 6, 15, small, t.bg, "right")


def _with_face(v, face):
    """닉시 미리보기: 상태의 home_face가 달라도 닉시로 그리게 한 겉모습."""
    class _S:
        def __init__(self, st):
            self._st = st

        def __getattr__(self, k):
            return face if k == "home_face" else getattr(self._st, k)
    from dataclasses import replace
    return replace(v, state=_S(v.state), svc=None)


# ── 알람 ──────────────────────────────────────────────────────────────

class AlarmApp(ClockScreen):
    """알람 5개까지: "07:30 평일 ☀ ●". Enter 고치기, → 켜고 끄기, 맨 아래 "+ 새 알람"."""
    app_id = "alarm"
    uses = frozenset({"up", "down", "enter", "right", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView(visible=5, y0=31)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "고치기", "编辑")), ("right", KO_ZH(lang, "켜기", "开关"))]

    def _alarms(self, v):
        return [a for a in v.state.alarms if valid_alarm(a)]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        alarms = self._alarms(v)
        n = len(alarms) + (1 if len(alarms) < MAX_ALARMS else 0)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, n)
            return None
        self.list.clamp(n)
        i = self.list.sel
        if base == "enter":
            if i >= len(alarms):
                return Outcome(push=AlarmEdit(self.core, self.fonts, self.svc, None, v))
            return Outcome(push=AlarmEdit(self.core, self.fonts, self.svc, i, v))
        if base == "del" and i < len(alarms):
            return delete_via(AlarmEdit(self.core, self.fonts, self.svc, i, v), v)
        if base == "right" and i < len(alarms):
            lst = [dict(a) for a in alarms]
            lst[i]["on"] = not lst[i]["on"]
            return Outcome(setting=_setting("alarms", lst),
                           toast=(self.title(v.lang), _alarm_line(lst[i], v.lang) + " · " +
                                  (KO_ZH(v.lang, "켜짐", "开") if lst[i]["on"] else KO_ZH(v.lang, "꺼짐", "关"))))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        alarms = self._alarms(v)
        nxt = self.clocks.next_alarm(v.wall) if self.clocks else None
        if nxt is not None:
            left = nxt[1] - v.wall.replace(second=0, microsecond=0)
            mins = int(left.total_seconds() // 60)
            txt = KO_ZH(v.lang, f"다음 알람까지 {mins // 60}시간 {mins % 60}분", f"距下个闹钟 {mins // 60} 小时 {mins % 60} 分")
        else:
            txt = KO_ZH(v.lang, "켜진 알람이 없어요", "没有开启的闹钟")
        _text(self.core, self.fonts, fb, txt, W // 2, 16, small, t.accent if nxt else t.dim, "center")
        rows = []
        for a in alarms:
            right = alarm_days_text(a["days"], v.lang) + (" ☀" if a.get("sunrise") else "") + (" ●" if a["on"] else " ○")
            rows.append(Row(f"{a['hh']:02d}:{a['mm']:02d}", right, icon="alarm", dim=not a["on"]))
        if len(alarms) < MAX_ALARMS:
            rows.append(Row(KO_ZH(v.lang, "+ 새 알람", "+ 新闹钟"), icon="alarm"))
        self.list.draw(self.core, self.fonts, fb, rows, v)


def _alarm_line(a, lang):
    return f"{a['hh']:02d}:{a['mm']:02d} {alarm_days_text(a['days'], lang)}"


class AlarmEdit(FormScreen):
    """시·분·반복(한 번/매일/평일/주말/직접 → 요일 7칸)·해 뜨기·켜짐. Enter 저장, 0 두 번 지우기."""
    app_id = "alarm"

    def __init__(self, core, fonts, svc, index, v):
        self.index = index
        lst = [a for a in v.state.alarms if valid_alarm(a)]
        a = dict(lst[index]) if index is not None and index < len(lst) else new_alarm(7, 0)
        vals = {"hh": a["hh"], "mm": a["mm"], "rep": days_preset(a["days"]), "on": a["on"],
                "sunrise": bool(a.get("sunrise"))}
        for k, d in enumerate(a["days"]):
            vals[f"d{k}"] = d
        super().__init__(core, fonts, svc, vals)
        self.can_delete = index is not None

    def title(self, lang):
        return KO_ZH(lang, "알람 고치기", "编辑闹钟") if self.index is not None else KO_ZH(lang, "새 알람", "新闹钟")

    def fields(self, lang):
        onoff = [(True, KO_ZH(lang, "켜짐", "开")), (False, KO_ZH(lang, "꺼짐", "关"))]
        fs = [Field("hh", KO_ZH(lang, "시", "时"), [(h, f"{h:02d}") for h in range(24)]),
              Field("mm", KO_ZH(lang, "분", "分"), [(m, f"{m:02d}") for m in range(60)]),
              Field("rep", KO_ZH(lang, "반복", "重复"),
                    [("weekdays", KO_ZH(lang, "평일", "工作日")), ("daily", KO_ZH(lang, "매일", "每天")),
                     ("weekend", KO_ZH(lang, "주말", "周末")), ("once", KO_ZH(lang, "한 번", "一次")),
                     ("custom", KO_ZH(lang, "요일 고르기", "自选"))])]
        if self.values.get("rep") == "custom":
            names = DAY_ZH if lang == "zh" else DAY_KO
            for k in range(7):
                fs.append(Field(f"d{k}", ("  星期" if lang == "zh" else "  ") + names[k] +
                                ("" if lang == "zh" else "요일"), onoff))
        sun_pin = getattr(self, "_sun_pin", "")
        fs.append(Field("sunrise", KO_ZH(lang, "해 뜨기", "日出"),
                        [(False, KO_ZH(lang, "꺼짐", "关")),
                         (True, KO_ZH(lang, "켜짐", "开") + ("" if sun_pin else KO_ZH(lang, " (화면만)", " (仅屏幕)")))]))
        fs.append(Field("on", KO_ZH(lang, "켜짐", "开启"), onoff))
        return fs

    def on_show(self, v):
        self._sun_pin = v.state.sunrise_pin

    def changed(self, key, lang):
        if key == "rep" and self.values["rep"] == "custom" and not any(self.values[f"d{k}"] for k in range(7)):
            for k in range(5):
                self.values[f"d{k}"] = True

    def _days(self):
        rep = self.values["rep"]
        return {"daily": list(EVERYDAY), "weekdays": list(WEEKDAYS), "weekend": list(WEEKEND),
                "once": [False] * 7}.get(rep) or [bool(self.values[f"d{k}"]) for k in range(7)]

    def save(self, v):
        self.current_fields(v.lang)
        a = {"hh": self.values["hh"], "mm": self.values["mm"], "days": self._days(), "on": self.values["on"],
             "sunrise": self.values["sunrise"]}
        lst = [dict(x) for x in v.state.alarms if valid_alarm(x)]
        if self.index is not None and self.index < len(lst):
            lst[self.index] = a
        else:
            lst.append(a)
        lst = lst[:MAX_ALARMS]
        body = _alarm_line(a, v.lang)
        t = next_alarm_dt(a, v.wall)
        if t is not None:
            mins = int((t - v.wall.replace(second=0, microsecond=0)).total_seconds() // 60)
            body += KO_ZH(v.lang, f" · {mins // 60}시간 {mins % 60}분 뒤", f" · {mins // 60} 小时 {mins % 60} 分后")
        return Outcome(pop=True, setting=_setting("alarms", lst), toast=(KO_ZH(v.lang, "알람 저장", "闹钟已保存"), body))

    def delete(self, v):
        lst = [dict(x) for x in v.state.alarms if valid_alarm(x)]
        if self.index is not None and self.index < len(lst):
            lst.pop(self.index)
        return Outcome(pop=True, setting=_setting("alarms", lst),
                       toast=(KO_ZH(v.lang, "알람", "闹钟"), KO_ZH(v.lang, "지웠어요", "已删除")))


# ── 타이머 ────────────────────────────────────────────────────────────

class TimerApp(ClockScreen):
    """큰 분:초. 멈춰 있을 때 ←→ 칸(분·초), ↑↓ 값, 1~9 빠른 설정. Enter 시작/멈춤, 0 처음으로."""
    app_id = "timer"
    uses = frozenset({"up", "down", "left", "right", "enter", "zero", "digits"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.field = 0                   # 0 분, 1 초

    def hints(self, lang):
        c = self.clocks
        if c is not None and c.timer.running():
            return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "멈춤", "暂停")), ("0", KO_ZH(lang, "처음", "重置"))]
        return [("lr", KO_ZH(lang, "칸", "栏")), ("ud", KO_ZH(lang, "값", "值")), ("OK", KO_ZH(lang, "시작", "开始")),
                ("0", KO_ZH(lang, "처음", "重置"))]

    def key(self, cmd, v):
        c = self.clocks
        if c is None:
            return None
        base, _, rep = cmd.partition(":")
        running = c.timer.running()
        if base == "enter":
            started = c.timer_toggle(v.now)
            if started and c.timer.total != v.state.timer_s:
                return Outcome(setting=_setting("timer_s", int(c.timer.total)))
            return None
        if base == "zero":
            c.timer_reset()
            return None
        if running:
            if base == "left":
                return Outcome(pop=True)
            return None
        total = int(c.timer.total)
        if base.startswith("page") and base[4:].isdigit():      # 숫자 키 1~9 = page0~page8
            n = int(base[4:]) + 1
            if 1 <= n <= 9:
                c.timer_set(TIMER_PRESETS[n - 1] * 60)
            return None
        if base in ("left", "right"):
            if base == "left" and self.field == 0:
                return Outcome(pop=True)
            self.field = 1 if base == "right" else 0
            return None
        if base in ("up", "down"):
            sign = 1 if base == "up" else -1
            m, s = divmod(total, 60)
            if self.field == 0:
                m = (m + sign * (5 if rep and m >= 10 else 1)) % 181
            else:
                s = (s + sign * (5 if rep else 1)) % 60
            c.timer_set(max(1, m * 60 + s))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        c = self.clocks
        if c is None:
            return
        tm = c.timer
        left = tm.remaining(v.now)
        running = tm.running()
        text = fmt_mmss(left if (running or tm.left < tm.total) else tm.total)
        dw, dh = (22, 40) if len(text) <= 5 else (15, 32)
        w = _digits_width(text, dw)
        x = (W - w) // 2
        y = 30
        blink = running or tm.left >= tm.total or int(v.now * 2) % 2 == 0
        _digits(self.core, fb, text, x, y, dw, dh, t.fg if blink else t.dim, t.dim)
        if not running and tm.left >= tm.total and len(text) <= 5:
            ux = x + (0 if self.field == 0 else 2 * (dw + 4) + 8)
            self.core.fill_rect(fb, ux, y + dh + 4, 2 * dw + 4, 3, t.accent)
        frac = (left / tm.total) if tm.total else 0
        self.core.fill_rect(fb, 10, 88, 140, 6, t.dim)
        self.core.fill_rect(fb, 10, 88, int(140 * frac), 6, t.accent if running else t.fg)
        state = (KO_ZH(v.lang, "도는 중", "运行中") if running else
                 KO_ZH(v.lang, "멈춤", "已暂停") if tm.left < tm.total else KO_ZH(v.lang, "1~9: 1·3·5·10…60분", "1~9：1·3·5·10…60 分"))
        _text(self.core, self.fonts, fb, state, W // 2, 98, small, t.accent if running else t.dim, "center")


# ── 스톱워치 ──────────────────────────────────────────────────────────

class StopwatchApp(ClockScreen):
    """분:초.1/100초와 최근 랩 3개. Enter 시작/멈춤, ↓ 랩, 0 처음으로."""
    app_id = "stopwatch"
    uses = frozenset({"enter", "down", "zero"})

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "시작/멈춤", "开始/停")), ("down", KO_ZH(lang, "랩", "计圈")),
                ("0", KO_ZH(lang, "처음", "重置"))]

    def key(self, cmd, v):
        c = self.clocks
        if c is None:
            return None
        base = cmd.split(":")[0]
        if base == "enter":
            c.sw_toggle(v.now)
        elif base == "down":
            c.sw_lap(v.now)
        elif base == "zero":
            c.sw_reset()
        return None

    @staticmethod
    def fmt(sec: float) -> str:
        cs = int(sec * 100)
        m, rem = divmod(cs, 6000)
        s, c = divmod(rem, 100)
        return f"{m:02d}:{s:02d}.{c:02d}"

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        c = self.clocks
        if c is None:
            return
        sw = c.sw
        el = sw.elapsed(v.now)
        text = self.fmt(el)
        w = _digits_width(text, 15, 3, 3)
        _digits(self.core, fb, text, (W - w) // 2, 24, 15, 30, t.fg if sw.start is not None or el == 0 else t.accent,
                t.dim, 3, 3)
        laps = sw.laps[-3:][::-1]
        for i, (n, lap, total) in enumerate(laps):
            y = 64 + i * 14
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"랩 {n}", f"第 {n} 圈"), 8, y, small, t.dim)
            _text(self.core, self.fonts, fb, self.fmt(lap), 96, y, small, t.fg, "right")
            _text(self.core, self.fonts, fb, self.fmt(total), 154, y, small, t.dim, "right")
        if not laps:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "↓로 랩을 남겨요", "按 ↓ 记录计圈"), W // 2, 78, small, t.dim,
                  "center")


# ── 뽀모도로 ──────────────────────────────────────────────────────────

class PomodoroApp(ClockScreen):
    """둥근 진행 표시, 단계(집중·쉬기·긴 쉬기), 오늘 몇 번째. Enter 시작/멈춤, → 다음 단계, 0 처음으로."""
    app_id = "pomodoro"
    uses = frozenset({"enter", "right", "zero"})

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "시작/멈춤", "开始/停")), ("right", KO_ZH(lang, "다음", "下一步")),
                ("0", KO_ZH(lang, "처음", "重置"))]

    def key(self, cmd, v):
        c = self.clocks
        if c is None:
            return None
        base = cmd.split(":")[0]
        if base == "enter":
            c.pomo_toggle(v.now)
        elif base == "right":
            c.pomo_next(v.now)
        elif base == "zero":
            c.pomo_reset()
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        c = self.clocks
        if c is None:
            return
        p = c.pomo
        total = c.pomo_len(p.phase)
        left = c.pomo_left(v.now)
        frac = 1.0 - left / total if total else 0.0
        cx, cy, r = 46, 64, 36
        col = t.accent if p.phase == "focus" else t.fg
        self.core.sector(fb, cx * 16, cy * 16, (r - 6) * 16, r * 16, 0, 360000, t.dim)
        if frac > 0:
            self.core.sector(fb, cx * 16, cy * 16, (r - 6) * 16, r * 16, 0, int(360000 * min(1.0, frac)), col)
        mm = fmt_mmss(left)
        _text(self.core, self.fonts, fb, mm, cx, cy - 8, ui, t.fg if p.running() or int(v.now * 2) % 2 else t.dim,
              "center")
        phase = {"focus": KO_ZH(v.lang, "집중", "专注"), "short": KO_ZH(v.lang, "쉬기", "休息"),
                 "long": KO_ZH(v.lang, "긴 쉬기", "长休息")}[p.phase]
        _text(self.core, self.fonts, fb, phase, 122, 26, ui, col, "center")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"{int(total // 60)}분", f"{int(total // 60)} 分"), 122, 44, small,
              t.dim, "center")
        every = v.state.pomo[3]
        k = p.done % every
        for i in range(every):
            x = 122 - (every * 10) // 2 + i * 10 + 5
            self.core.fill_rect(fb, x - 3, 64, 6, 6, t.accent if i < k else t.dim)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"오늘 {p.done}번", f"今天 {p.done} 次"), 122, 78, small, t.fg, "center")
        state = KO_ZH(v.lang, "도는 중", "运行中") if p.running() else KO_ZH(v.lang, "멈춤", "已暂停")
        _text(self.core, self.fonts, fb, state, 122, 94, small, t.accent if p.running() else t.dim, "center")


# ── 세계 시각 ─────────────────────────────────────────────────────────

class WorldClockApp(ClockScreen):
    """도시 5곳의 시각과 날짜 차이. ↑↓ 고르기, ←→ 그 줄의 도시 바꾸기 (바로 저장)."""
    app_id = "worldclock"
    uses = frozenset({"up", "down", "left", "right"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView(visible=5, y0=18, row_h=19)

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "고르기", "选择")), ("lr", KO_ZH(lang, "도시 바꾸기", "换城市"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        world = list(v.state.world)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(world))
            return None
        if base in ("left", "right") and world:
            self.list.clamp(len(world))
            i = self.list.sel
            ids = [c[0] for c in CITIES]
            cur = ids.index(world[i]) if world[i] in ids else -1
            world[i] = ids[(cur + (1 if base == "right" else -1)) % len(ids)]
            return Outcome(setting=_setting("world", world))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        rows = []
        local = v.wall
        for tz in v.state.world:
            ct = city_time(tz, local)
            if ct is None:
                rows.append(Row(city_name(tz, v.lang), "—", icon="globe"))
                continue
            diff = (ct.date() - local.date()).days
            day = "" if diff == 0 else (f" {diff:+d}" + KO_ZH(v.lang, "일", "天"))
            hh = ct.hour if v.clock_24h else (ct.hour % 12 or 12)
            rows.append(Row(city_name(tz, v.lang), f"{hh}:{ct.minute:02d}{day}", icon="globe"))
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 달력 ──────────────────────────────────────────────────────────────

class CalendarApp(ClockScreen):
    """이번 달 표, 오늘 강조, 토·일 색 다르게, 알람이 있는 날 점. ←→ 달, Enter 이번 달로."""
    app_id = "calendar"
    uses = frozenset({"left", "right", "enter", "up", "down"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.offset = 0

    def corner(self, v):
        y, m = self._ym(v)
        return f"{y}"

    def hints(self, lang):
        return [("lr", KO_ZH(lang, "달", "月")), ("OK", KO_ZH(lang, "이번 달", "本月"))]

    def _ym(self, v):
        k = v.wall.year * 12 + (v.wall.month - 1) + self.offset
        return k // 12, k % 12 + 1

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("left", "up"):
            self.offset -= 1
        elif base in ("right", "down"):
            self.offset += 1
        elif base == "enter":
            self.offset = 0
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        y, m = self._ym(v)
        title = f"{m}月" if v.lang == "zh" else f"{m}월"
        _text(self.core, self.fonts, fb, title, W // 2, 15, small, t.accent, "center")
        names = DAY_ZH if v.lang == "zh" else DAY_KO
        x0, cw, y0, rh = 3, 22, 28, 13
        for k, n in enumerate(names):
            col = t.accent if k >= 5 else t.dim
            _text(self.core, self.fonts, fb, n, x0 + k * cw + cw // 2, y0, small, col, "center")
        weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(y, m)
        alarm_days = self._alarm_weekdays(v)
        for r, week in enumerate(weeks):
            for k, d in enumerate(week):
                if not d:
                    continue
                cx = x0 + k * cw + cw // 2
                cy = y0 + 13 + r * rh
                today = (y, m, d) == (v.wall.year, v.wall.month, v.wall.day)
                if today:
                    self.core.fill_rect(fb, cx - 9, cy, 19, 12, t.fg)
                col = t.bg if today else (t.accent if k >= 5 else t.fg)
                _text(self.core, self.fonts, fb, str(d), cx, cy, small, col, "center")
                if alarm_days[k] and not today:
                    self.core.fill_rect(fb, cx + 8, cy + 1, 2, 2, t.accent)

    @staticmethod
    def _alarm_weekdays(v):
        days = [False] * 7
        for a in v.state.alarms:
            if valid_alarm(a) and a["on"] and any(a["days"]):
                days = [x or y for x, y in zip(days, a["days"])]
        return days


# ── 시계 설정 ─────────────────────────────────────────────────────────

class ClockSettings(FormScreen):
    """설정 → 시계 설정: 정각 알림, 알람 소리, 울릴 때 깜빡일 핀, 다시 울림, 해 뜨기 핀·시간, 뽀모도로 시간."""
    app_id = "clockset"
    METERS = ("snooze_min", "sunrise_min", "pomo0", "pomo1", "pomo2", "pomo3")
    KEYS = ("chime", "alarm_sound", "alarm_pin", "snooze_min", "sunrise_pin", "sunrise_min", "pomo0", "pomo1",
            "pomo2", "pomo3")

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {})
        self._loaded = False

    def _load(self, v):
        st = v.state
        self.values = {"chime": st.chime, "alarm_sound": st.alarm_sound, "alarm_pin": st.alarm_pin,
                       "snooze_min": st.snooze_min, "sunrise_pin": st.sunrise_pin, "sunrise_min": st.sunrise_min}
        for k in range(4):
            self.values[f"pomo{k}"] = st.pomo[k]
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

    def _pins(self, modes):
        hub = self.svc.hub if self.svc else None
        if hub is None:
            return []
        return [(n, hub.gpio.spec(n).title) for n in hub.gpio.names if hub.gpio.spec(n).mode in modes]

    def fields(self, lang):
        onoff = [(True, KO_ZH(lang, "켜짐", "开")), (False, KO_ZH(lang, "꺼짐", "关"))]
        none = [("", KO_ZH(lang, "없음", "无"))]
        return [
            Field("chime", KO_ZH(lang, "정각 알림", "整点报时"), onoff),
            Field("alarm_sound", KO_ZH(lang, "알람 소리", "闹钟声音"),
                  [("speaker", KO_ZH(lang, "스피커", "扬声器")), ("screen", KO_ZH(lang, "화면만", "仅屏幕"))]),
            Field("alarm_pin", KO_ZH(lang, "깜빡일 핀", "闪烁引脚"), none + self._pins(("out", "pwm", "buzzer"))),
            Field("snooze_min", KO_ZH(lang, "다시 울림", "稍后再响"),
                  [(n, KO_ZH(lang, f"{n}분 뒤", f"{n} 分后")) for n in (1, 3, 5, 10, 15, 20, 30)]),
            Field("sunrise_pin", KO_ZH(lang, "해 뜨기 핀", "日出引脚"), none + self._pins(("pwm",))),
            Field("sunrise_min", KO_ZH(lang, "해 뜨기 시간", "日出时长"),
                  [(n, KO_ZH(lang, f"{n}분", f"{n} 分")) for n in range(5, 65, 5)]),
            Field("pomo0", KO_ZH(lang, "집중", "专注"), [(n, KO_ZH(lang, f"{n}분", f"{n} 分")) for n in range(5, 95, 5)]),
            Field("pomo1", KO_ZH(lang, "쉬기", "休息"), [(n, KO_ZH(lang, f"{n}분", f"{n} 分")) for n in range(1, 31)]),
            Field("pomo2", KO_ZH(lang, "긴 쉬기", "长休息"), [(n, KO_ZH(lang, f"{n}분", f"{n} 分")) for n in range(5, 65, 5)]),
            Field("pomo3", KO_ZH(lang, "긴 쉬기 간격", "长休息间隔"),
                  [(n, KO_ZH(lang, f"{n}번마다", f"每 {n} 次")) for n in range(2, 9)]),
        ]

    def save(self, v):
        self.current_fields(v.lang)
        out = []
        for k in ("chime", "alarm_sound", "alarm_pin", "snooze_min", "sunrise_pin", "sunrise_min"):
            if self.values[k] != getattr(v.state, k):
                out.append(_setting(k, self.values[k]))
        pomo = [self.values[f"pomo{k}"] for k in range(4)]
        if pomo != list(v.state.pomo):
            out.append(_setting("pomo", pomo))
        return Outcome(pop=True, setting=out or None,
                       toast=(self.title(v.lang), KO_ZH(v.lang, "저장했어요", "已保存") if out else
                              KO_ZH(v.lang, "바뀐 것이 없어요", "没有变化")))


FACTORIES = {
    "faces": FacesApp, "alarm": AlarmApp, "timer": TimerApp, "stopwatch": StopwatchApp, "pomodoro": PomodoroApp,
    "worldclock": WorldClockApp, "calendar": CalendarApp, "clockset": ClockSettings,
}
