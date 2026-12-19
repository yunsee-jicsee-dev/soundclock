"""GPIO 더하기 (5단계): 입력 모니터(로직 분석기)·깜빡이·서보·연주·I2C 스캐너·1-Wire 온도."""
from __future__ import annotations

import math
from collections import deque

from ..gpio import sensors
from ..render.pages import W, _faces, _text
from ..sound import tones
from ..zero.backend import zero_tag
from .base import ListView, Outcome, Row, tr
from .form import Field, FormScreen
from .gpio_apps import GpioScreen
from .widgets import JobHolder

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def _outputs(hub, modes=("out", "pwm", "buzzer")) -> list[str]:
    return [n for n in hub.gpio.names if hub.gpio.spec(n).mode in modes] if hub else []


# ── 입력 모니터 (로직 분석기) ─────────────────────────────────────────

WINDOWS = (5, 10, 30, 60, 300)


class InputMonApp(GpioScreen):
    """핀마다 높음/낮음 줄 (최근 사건으로 다시 그림). ↑↓ 시간 폭, Enter 멈춤, 0 = 출력 핀도 보기."""
    app_id = "inputmon"
    uses = frozenset({"up", "down", "enter", "zero"})
    ROW_H = 16

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.win = 1
        self.frozen_at: float | None = None
        self.outputs = False

    def corner(self, v):
        return ("II " if self.frozen_at is not None else "") + f"{WINDOWS[self.win]}s"

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "시간 폭", "时间")), ("OK", KO_ZH(lang, "멈춤", "暂停")),
                ("0", KO_ZH(lang, "출력도", "含输出"))]

    def _pins(self) -> list[str]:
        g = self.hub.gpio
        return [n for n in g.names if self.outputs or g.spec(n).mode in ("in", "count")]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.win = max(0, min(len(WINDOWS) - 1, self.win + (1 if base == "up" else -1)))
        elif base == "enter":
            self.frozen_at = None if self.frozen_at is not None else (self.hub.clock() if self.hub else 0.0)
        elif base == "zero":
            self.outputs = not self.outputs
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "출력 핀도 보기" if self.outputs else "입력 핀만",
                                                            "显示输出" if self.outputs else "仅输入")))
        return None

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        _, small = _faces(v.lang)
        g = self.hub.gpio
        now = self.frozen_at if self.frozen_at is not None else self.hub.clock()
        span = WINDOWS[self.win]
        pins = self._pins()[:6]
        if not pins:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "입력 핀이 없어요 (0 = 출력도)", "没有输入引脚 (0 = 含输出)"), W // 2,
                  56, small, t.dim, "center")
            return
        x0, x1 = 44, 156
        width = x1 - x0
        evs = list(self.hub.log.recent)
        for r, n in enumerate(pins):
            y = 16 + r * self.ROW_H
            spec = g.spec(n)
            _text(self.core, self.fonts, fb, zero_tag(n) + spec.title[:6], 2, y + 2, small,
                  t.fg if g.is_on(n) else t.dim)
            # 지금 상태에서 거꾸로
            state = g.is_on(n)
            mine = [e for e in evs if e.name == n and e.kind == "change" and e.mono <= now]
            segs = []
            right = now
            for e in reversed(mine):
                if e.mono < now - span:
                    break
                segs.append((e.mono, right, state))
                right = e.mono
                state = e.on_before
            segs.append((now - span, right, state))
            hi_y, lo_y = y + 2, y + 11
            for a, b, on in segs:
                xa = x0 + int((max(a, now - span) - (now - span)) / span * width)
                xb = x0 + int((b - (now - span)) / span * width)
                yy = hi_y if on else lo_y
                self.core.fill_rect(fb, xa, yy, max(1, xb - xa), 1, t.accent if on else t.fg)
                if a > now - span:
                    self.core.fill_rect(fb, xa, hi_y, 1, lo_y - hi_y + 1, t.dim)
            if spec.mode == "count":
                hz, _, _ = g.pulse_info(n)
                _text(self.core, self.fonts, fb, f"{hz:.0f}Hz", x1, y + 2, small, t.accent, "right")
        for k in range(0, 5):
            x = x0 + k * width // 4
            self.core.fill_rect(fb, x, 112, 1, 2, t.dim)
        _text(self.core, self.fonts, fb, f"-{span}s", x0, 104, small, t.dim)


# ── 깜빡이 ────────────────────────────────────────────────────────────

PERIODS = ((0.1, "0.1s"), (0.2, "0.2s"), (0.5, "0.5s"), (1.0, "1s"), (2.0, "2s"), (5.0, "5s"))
DUTIES = [(d, f"{d}%") for d in (10, 25, 50, 75, 90)]
COUNTS = [(0, "계속")] + [(n, f"{n}번") for n in (3, 10, 30, 100)]


class BlinkApp(FormScreen):
    """출력 핀을 정한 주기로 깜빡인다. Enter = 시작/멈춤. (Esc로 나가도 계속 깜빡여요)"""
    app_id = "blink"

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {"pin": "", "period": 0.5, "duty": 50, "count": 0})

    def hints(self, lang):
        return [("ud", tr(lang, "field")), ("lr", tr(lang, "value")),
                ("OK", KO_ZH(lang, "멈춤" if self._running() else "시작", "停止" if self._running() else "开始"))]

    def _running(self) -> bool:
        pin = self.values.get("pin")
        return bool(self.hub and pin and self.hub.sequencing(pin))

    def fields(self, lang):
        pins = _outputs(self.hub)
        cnt = [(n, KO_ZH(lang, "계속", "持续") if n == 0 else KO_ZH(lang, f"{n}번", f"{n} 次")) for n, _ in COUNTS]
        return [Field("pin", KO_ZH(lang, "핀", "引脚"), [(n, self.hub.gpio.spec(n).title) for n in pins] or [("", "-")]),
                Field("period", KO_ZH(lang, "주기", "周期"), list(PERIODS)),
                Field("duty", KO_ZH(lang, "켜짐 비율", "占空比"), DUTIES),
                Field("count", KO_ZH(lang, "횟수", "次数"), cnt)]

    def save(self, v):
        pin = self.values.get("pin")
        if not self.hub or not pin:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "출력 핀이 없어요", "没有输出引脚")))
        if self.hub.sequencing(pin):
            self.hub.stop_sequence(pin, "blink", v.now)
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "멈췄어요", "已停止")))
        per = float(self.values["period"])
        duty = int(self.values["duty"]) / 100.0
        n = int(self.values["count"]) or 3000
        steps = [(True, per * duty), (False, per * (1 - duty))] * n
        err = self.hub.sequence(pin, steps, "blink", v.now)
        if err:
            return Outcome(toast=(self.title(v.lang), err))
        return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "깜빡이는 중", "闪烁中")))

    def render(self, fb, v):
        super().render(fb, v)
        if self._running():
            on = self.hub.gpio.is_on(self.values["pin"])
            self.core.fill_rect(fb, 70, 100, 20, 10, v.theme.accent if on else v.theme.dim)


# ── 서보 ──────────────────────────────────────────────────────────────

class ServoApp(GpioScreen):
    """←→ 각도 (누르고 있으면 15°씩), ↑↓ 서보 고르기, Enter 왔다갔다, 0 가운데, Del 힘 빼기."""
    app_id = "servo"
    uses = frozenset({"left", "right", "up", "down", "enter", "zero", "del"})
    repeat = True
    SWEEP_EVERY = 0.25

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.i = 0
        self.sweep = False
        self.dir = 1
        self._acc = 0.0

    def _pins(self):
        return _outputs(self.hub, ("servo",))

    def _name(self):
        pins = self._pins()
        return pins[self.i % len(pins)] if pins else None

    def _angle(self) -> int | None:
        n = self._name()
        if n is None:
            return None
        val = self.hub.gpio.value(n)
        return None if val == "-" else int(val.rstrip("°"))

    def hints(self, lang):
        return [("lr", KO_ZH(lang, "각도", "角度")), ("OK", KO_ZH(lang, "왕복", "往返")), ("0", KO_ZH(lang, "가운데", "居中"))]

    def _set(self, ang, v, source="lcd"):
        n = self._name()
        if n is None:
            return None
        err = self.hub.gpio.set(n, "off" if ang is None else f"{max(-90, min(90, int(ang)))}deg", source, v.now)
        return Outcome(toast=(self.title(v.lang), err)) if err else None

    def key(self, cmd, v):
        if self.hub is None or not self._pins():
            return Outcome(pop=True) if cmd.split(":")[0] == "left" else None
        base, _, rep = cmd.partition(":")
        cur = self._angle() or 0
        if base in ("left", "right"):
            self.sweep = False
            step = (15 if rep else 5) * (1 if base == "right" else -1)
            return self._set(cur + step, v)
        if base in ("up", "down"):
            self.sweep = False
            self.i = (self.i + (1 if base == "down" else -1)) % len(self._pins())
        elif base == "enter":
            self.sweep = not self.sweep
        elif base == "zero":
            self.sweep = False
            return self._set(0, v)
        elif base == "del":
            self.sweep = False
            return self._set(None, v)
        return None

    def tick(self, dt, v):
        if not self.sweep or self.hub is None or self._name() is None:
            return
        self._acc += dt
        if self._acc < self.SWEEP_EVERY:
            return
        self._acc = 0.0
        cur = self._angle() or 0
        nxt = cur + 15 * self.dir
        if nxt > 90 or nxt < -90:
            self.dir = -self.dir
            nxt = cur + 15 * self.dir
        self._set(nxt, v, "blink")

    def render(self, fb, v):
        if self.no_gpio(fb, v):
            return
        t = v.theme
        ui, small = _faces(v.lang)
        n = self._name()
        if n is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "서보 핀이 없어요", "没有舵机引脚"), W // 2, 44, ui, t.accent, "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "핀 목록 → + 새 핀 → 모드 서보", "引脚列表 → + 新引脚 → 舵机"),
                  W // 2, 64, small, t.fg, "center")
            return
        spec = self.hub.gpio.spec(n)
        ang = self._angle()
        _text(self.core, self.fonts, fb, spec.title, 6, 15, ui, t.fg)
        _text(self.core, self.fonts, fb, f"{self.i % len(self._pins()) + 1}/{len(self._pins())}", 154, 17, small, t.dim,
              "right")
        cx, cy, r = W // 2, 100, 58
        for d in range(-90, 91, 15):
            a = math.radians(d)
            x1, y1 = cx + r * math.sin(a), cy - r * math.cos(a)
            x2, y2 = cx + (r - 5) * math.sin(a), cy - (r - 5) * math.cos(a)
            self.core.line(fb, int(x1), int(y1), int(x2), int(y2), t.fg if d % 45 == 0 else t.dim)
        if ang is not None:
            a = math.radians(ang)
            self.core.line(fb, cx, cy, int(cx + (r - 8) * math.sin(a)), int(cy - (r - 8) * math.cos(a)), t.accent)
            self.core.fill_rect(fb, cx - 3, cy - 3, 7, 7, t.accent)
        word = KO_ZH(v.lang, "힘 뺌", "放松") if ang is None else f"{ang}°"
        _text(self.core, self.fonts, fb, word, W // 2, 104, ui, t.accent if self.sweep else t.fg, "center")
        if self.sweep:
            _text(self.core, self.fonts, fb, "↔", 6, 100, ui, t.accent)


# ── 연주 ──────────────────────────────────────────────────────────────

class PlayApp(FormScreen):
    """노래를 스피커와/또는 핀(부저·LED)으로. 핀은 음 길이대로 켜고 끈다. Enter = 연주/멈춤."""
    app_id = "play"

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {"song": 0, "out": "speaker", "tempo": 120})

    def hints(self, lang):
        return [("ud", tr(lang, "field")), ("lr", tr(lang, "value")), ("OK", KO_ZH(lang, "연주", "演奏"))]

    def fields(self, lang):
        from .audio_apps import SONGS
        outs = [("speaker", KO_ZH(lang, "스피커", "扬声器"))]
        for n in _outputs(self.hub, ("out", "buzzer", "pwm")):
            spec = self.hub.gpio.spec(n)
            outs.append((n, spec.title))
            outs.append(("both:" + n, KO_ZH(lang, f"둘 다 + {spec.title}", f"两者 + {spec.title}")))
        return [Field("song", KO_ZH(lang, "노래", "歌曲"), [(i, KO_ZH(lang, ko, zh)) for i, (ko, zh, _) in enumerate(SONGS)]),
                Field("out", KO_ZH(lang, "소리 내는 곳", "输出"), outs),
                Field("tempo", KO_ZH(lang, "빠르기", "速度"), [(b, f"{b} BPM") for b in range(60, 241, 20)])]

    def save(self, v):
        from .audio_apps import SONGS, midi_hz, parse_song
        notes = parse_song(SONGS[int(self.values["song"])][2])
        beat = 60.0 / int(self.values["tempo"])
        out = str(self.values["out"])
        pin = out.split(":", 1)[1] if out.startswith("both:") else (out if out != "speaker" else "")
        if pin and self.hub is not None:
            if self.hub.sequencing(pin):
                self.hub.stop_sequence(pin, "play", v.now)
                sp = getattr(self.svc, "speaker", None)
                if sp is not None:
                    sp.stop_all()
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "멈췄어요", "已停止")))
            steps = []
            for _ in notes:
                steps += [(True, beat * 0.7), (False, beat * 0.3)]
            err = self.hub.sequence(pin, steps, "play", v.now)
            if err:
                return Outcome(toast=(self.title(v.lang), err))
        if out == "speaker" or out.startswith("both:"):
            sp = getattr(self.svc, "speaker", None)
            if sp is not None:
                import numpy as np
                parts = []
                for m in notes:
                    parts.append(tones.pluck(midi_hz(m), beat * 0.9))
                    parts.append(tones.silence(beat * 0.1))
                sp.play(np.concatenate(parts))
        ko, zh, _ = SONGS[int(self.values["song"])]
        return Outcome(toast=(KO_ZH(v.lang, "연주", "演奏"), KO_ZH(v.lang, ko, zh)))


# ── I2C 스캐너 ────────────────────────────────────────────────────────

class I2cApp(GpioScreen):
    """Pi 4 I2C 버스 1의 장치 주소 (이름 추측). Enter = 다시 훑기. 위는 0x00~0x7F 지도."""
    app_id = "i2c"
    uses = frozenset({"enter", "up", "down"})

    def __init__(self, core, fonts, svc, scan=sensors.i2c_scan):
        super().__init__(core, fonts, svc)
        self.scan = scan
        self.jobs = JobHolder()
        self.data = None
        self.err = ""
        self.started = False
        self.list = ListView(visible=3, y0=63)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "다시 훑기", "重新扫描"))]

    def _start(self, v):
        def done(ok, data, v2):
            if ok:
                self.data, self.err = data, ""
            else:
                self.err = str(data)
            return None

        def go():
            d, err = self.scan()
            return (True, d) if err is None else (False, err)
        self.jobs.start(go, KO_ZH(v.lang, "훑는 중…", "扫描中…"), done)

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter" and not self.jobs.busy:
            self._start(v)
        elif base in ("up", "down") and self.data:
            self.list.move(-1 if base == "up" else 1, len(self.data.get("found", [])) + len(self.data.get("busy", [])))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)
        if not self.started:
            self.started = True
            self._start(v)
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        found = set(self.data.get("found", [])) if self.data else set()
        busy = set(self.data.get("busy", [])) if self.data else set()
        for a in range(0x80):
            x, y = 8 + (a % 16) * 9, 16 + (a // 16) * 6
            c = t.accent if a in found else (t.fg if a in busy else t.dim)
            self.core.fill_rect(fb, x, y, 7, 4, c)
        if self.err:
            _text(self.core, self.fonts, fb, self.err[:28], W // 2, 70, small, t.accent, "center")
        elif self.data is not None:
            rows = [Row(f"0x{a:02X}", sensors.I2C_KNOWN.get(a, "?")) for a in sorted(found)]
            rows += [Row(f"0x{a:02X}", KO_ZH(v.lang, "커널 사용", "内核占用"), dim=True) for a in sorted(busy)]
            if not rows:
                _text(self.core, self.fonts, fb, KO_ZH(v.lang, "장치가 없어요", "没有设备"), W // 2, 76, ui, t.dim, "center")
            else:
                self.list.draw(self.core, self.fonts, fb, rows, v)
        self.jobs.draw(self, fb, v)


# ── 1-Wire 온도 ───────────────────────────────────────────────────────

class OneWireApp(GpioScreen):
    """DS18B20 온도 (5초마다). ↑↓ 센서, 아래는 10분 그래프."""
    app_id = "onewire"
    uses = frozenset({"up", "down", "enter"})
    EVERY = 5.0

    def __init__(self, core, fonts, svc, read=sensors.onewire):
        super().__init__(core, fonts, svc)
        self.read = read
        self.jobs = JobHolder()
        self.items: list = []
        self.err = ""
        self.at = -99.0
        self.sel = 0
        self.hist: dict[str, deque] = {}

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("ud", KO_ZH(lang, "센서", "传感器")), ("OK", KO_ZH(lang, "읽기", "读取"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down") and self.items:
            self.sel = (self.sel + (1 if base == "down" else -1)) % len(self.items)
        elif base == "enter":
            self.at = -99.0
        return None

    def tick(self, dt, v):
        if v.now - self.at >= self.EVERY and not self.jobs.busy:
            self.at = v.now

            def go():
                d, err = self.read()
                return (True, d) if err is None else (False, err)

            def done(ok, data, v2):
                if ok:
                    self.items, self.err = data, ""
                    for it in data:
                        if it.get("c") is not None:
                            self.hist.setdefault(it["id"], deque(maxlen=120)).append(it["c"])
                else:
                    self.err = str(data)
                return None
            self.jobs.start(go, "", done)
        self.jobs.poll(v)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.err:
            from .widgets import draw_lines, wrap
            self.icon(fb, "thermo", W // 2 - 18, 18, t.dim, scale=3)
            y = draw_lines(self, fb, v, wrap(self, self.err, 148), 58, t.accent, max_lines=3)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "DS18B20 → GPIO4 + 4.7kΩ 풀업", "DS18B20 → GPIO4 + 4.7kΩ 上拉"),
                  W // 2, y + 4, small, t.dim, "center")
            return
        if not self.items:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "센서를 찾는 중…", "正在寻找传感器…"), W // 2, 56, ui, t.dim,
                  "center")
            return
        self.sel %= len(self.items)
        it = self.items[self.sel]
        c = it.get("c")
        from . import gfx
        gfx.big(self, fb, v, "--.-" if c is None else f"{c:.1f}", 8, 16, t.accent, "left", 33)
        _text(self.core, self.fonts, fb, "°C", 92, 34, ui, t.dim)
        _text(self.core, self.fonts, fb, f"{self.sel + 1}/{len(self.items)}", 154, 17, small, t.dim, "right")
        _text(self.core, self.fonts, fb, it["id"], 154, 34, small, t.fg, "right")
        h = list(self.hist.get(it["id"], []))
        if len(h) > 1:
            lo, hi = min(h), max(h)
            span = max(0.5, hi - lo)
            for i, val in enumerate(h[-140:]):
                y = 104 - int((val - lo) / span * 40)
                self.core.fill_rect(fb, 10 + i, y, 1, 2, t.fg)
            _text(self.core, self.fonts, fb, f"{lo:.1f}~{hi:.1f}", 6, 56, small, t.dim)


FACTORIES = {"inputmon": InputMonApp, "blink": BlinkApp, "servo": ServoApp, "play": PlayApp, "i2c": I2cApp,
             "onewire": OneWireApp}
