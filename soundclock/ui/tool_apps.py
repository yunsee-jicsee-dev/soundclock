"""도구 앱 (5단계): 메트로놈·미디어·손전등·주사위·카운터·반응 속도·그림판·생명 게임·화면 보호기·LCD 테스트."""
from __future__ import annotations

import math
import random
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from ..net.cmd import run_cmd
from ..render.pages import H, W, _faces, _text
from ..sound import tones
from . import gfx
from .base import MENU_STYLES, Outcome, Screen, menu_style, tr
from .icons import icon_mask
from .motion import QUICK, SNAPPY, Spring
from .widgets import JobHolder

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731
BODY_Y0, BODY_Y1 = 14, 116
PAINT_DIR = Path.home() / "SoundClock" / "paint"
WHITE = 0xFFFF
BLACK = 0x0000


def _setting(key, value):
    from ..render.screen import SettingsChange
    return SettingsChange(key, value)


class ToolScreen(Screen):
    @property
    def speaker(self):
        return getattr(self.svc, "speaker", None) if self.svc is not None else None

    def play(self, x) -> None:
        sp = self.speaker
        if sp is not None:
            sp.play(x)


# ── 메트로놈 ──────────────────────────────────────────────────────────

class MetronomeApp(ToolScreen):
    """↑↓ BPM (누르고 있으면 5씩), Enter 시작/멈춤, → 박 수 (2·3·4·6), 첫 박은 높은 소리."""
    app_id = "metronome"
    uses = frozenset({"up", "down", "enter", "right"})
    repeat = True
    METERS = (2, 3, 4, 6)

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.bpm = 100
        self.meter = 4
        self.running = False
        self.next_at = 0.0
        self.beat = 0
        self.last_beat_at = -99.0

    def corner(self, v):
        return f"{self.meter}/4"

    def hints(self, lang):
        return [("ud", "BPM"), ("OK", KO_ZH(lang, "시작", "开始")), ("right", KO_ZH(lang, "박자", "拍号"))]

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        if base in ("up", "down"):
            step = (5 if rep else 1) * (1 if base == "up" else -1)
            self.bpm = max(30, min(240, self.bpm + step))
        elif base == "enter":
            self.running = not self.running
            self.beat = 0
            self.next_at = v.now
        elif base == "right":
            self.meter = self.METERS[(self.METERS.index(self.meter) + 1) % len(self.METERS)]
            self.beat = 0
        return None

    def tick(self, dt, v):
        if not self.running:
            return
        if v.now - self.next_at > 1.0:              # 오래 멈췄다 돌아오면 지금부터
            self.next_at = v.now
        while v.now >= self.next_at:
            self.play(tones.click(first=self.beat % self.meter == 0))
            self.last_beat_at = self.next_at
            self.beat_shown = self.beat % self.meter
            self.beat += 1
            self.next_at += 60.0 / self.bpm

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        gfx.big(self, fb, v, str(self.bpm), 8, 18, t.accent if self.running else t.fg, "left", 33)
        _text(self.core, self.fonts, fb, "BPM", 70, 36, small, t.dim)
        word = tempo_word(self.bpm)
        _text(self.core, self.fonts, fb, word, 154, 20, small, t.dim, "right")
        # 진자
        period = 60.0 / self.bpm
        phase = ((v.now - self.last_beat_at) / period) if self.running else 0.0
        side = 1 if (self.beat % 2) else -1
        ang = side * math.cos(min(1.0, phase) * math.pi) * 0.5 if self.running else 0.0
        cx, cy = 120, 100
        self.core.line(fb, cx, cy, int(cx + 40 * math.sin(ang)), int(cy - 40 * math.cos(ang)), t.fg)
        self.core.fill_rect(fb, int(cx + 30 * math.sin(ang)) - 3, int(cy - 30 * math.cos(ang)) - 3, 7, 7, t.accent)
        self.core.fill_rect(fb, cx - 10, cy, 21, 3, t.dim)
        cur = getattr(self, "beat_shown", -1) if self.running else -1
        for i in range(self.meter):
            x = 8 + i * 14
            lit = i == cur and v.now - self.last_beat_at < 0.15
            self.core.fill_rect(fb, x, 70, 11, 11, t.accent if lit else (t.fg if i == 0 else t.dim))
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "도는 중" if self.running else "멈춤", "运行" if self.running else "停止"),
              8, 88, small, t.dim)


def tempo_word(bpm: int) -> str:
    for lim, word in ((60, "Largo"), (76, "Adagio"), (108, "Andante"), (120, "Moderato"), (168, "Allegro"),
                      (200, "Presto"), (999, "Prestissimo")):
        if bpm < lim:
            return word
    return ""


# ── 미디어 ────────────────────────────────────────────────────────────

MEDIA = (("PLAYPAUSE", "재생 / 멈춤", "播放 / 暂停", "media"), ("NEXTSONG", "다음 곡", "下一首", "beat"),
         ("PREVIOUSSONG", "이전 곡", "上一首", "back"), ("vol+", "소리 크게", "音量 +", "noise"),
         ("vol-", "소리 작게", "音量 -", "noise"), ("mute", "음소거", "静音", "noise"))


def read_volume(run=run_cmd) -> tuple[float | None, bool]:
    code, out, _ = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], 3.0)
    if code != 0:
        return None, False
    try:
        vol = float(out.split()[1])
    except (IndexError, ValueError):
        return None, False
    return vol, "MUTED" in out


class MediaApp(ToolScreen):
    """데스크톱 미디어 키 (가상 키보드)와 기본 스피커 음량 (wpctl)."""
    app_id = "media"
    uses = frozenset({"up", "down", "enter", "right"})
    repeat = True

    def __init__(self, core, fonts, svc, run=run_cmd):
        super().__init__(core, fonts, svc)
        from .base import ListView
        self.list = ListView(visible=4, y0=48)
        self.run = run
        self.jobs = JobHolder()
        self.vol: float | None = None
        self.muted = False
        self.read_at = -99.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "run")), ("ud", tr(lang, "pick"))]

    def _vk(self):
        app = getattr(self.svc, "app", None) if self.svc is not None else None
        return getattr(app, "vk", None)

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(MEDIA))
            return None
        if base not in ("enter", "right"):
            return None
        code = MEDIA[self.list.sel][0]
        if code.startswith("vol") or code == "mute":
            argv = (["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"] if code == "mute" else
                    ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+" if code == "vol+" else "5%-"])

            def go():
                c, _, err = self.run(argv, 3.0)
                vol, muted = read_volume(self.run)
                return (c == 0), ((vol, muted) if c == 0 else err)

            def done(ok, data, v2):
                if ok:
                    self.vol, self.muted = data
                    return None
                return Outcome(toast=(self.title(v2.lang), str(data)[:50]))
            self.jobs.start(go, "", done)
            return None
        vk = self._vk()
        if vk is None:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "가상 키보드가 없어요", "没有虚拟键盘")))
        vk.tap(code)
        return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, MEDIA[self.list.sel][1], MEDIA[self.list.sel][2])))

    def tick(self, dt, v):
        self.list.tick(dt)
        if v.now - self.read_at > 3.0 and not self.jobs.busy:
            self.read_at = v.now

            def done(ok, data, v2):
                if ok:
                    self.vol, self.muted = data
                return None
            self.jobs.start(lambda: (True, read_volume(self.run)), "", done)
        self.jobs.poll(v)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        from .base import Row
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "스피커 음량", "扬声器音量"), 6, 16, small, t.dim)
        if self.vol is None:
            _text(self.core, self.fonts, fb, "?", 154, 16, small, t.dim, "right")
        else:
            _text(self.core, self.fonts, fb, (KO_ZH(v.lang, "음소거 ", "静音 ") if self.muted else "")
                  + f"{self.vol * 100:.0f}%", 154, 16, small, t.accent if self.muted else t.fg, "right")
            self.core.fill_rect(fb, 6, 31, 148, 8, t.dim)
            self.core.fill_rect(fb, 6, 31, int(148 * min(1.0, self.vol)), 8, t.dim if self.muted else t.accent)
        rows = [Row(KO_ZH(v.lang, ko, zh), icon=ic) for _, ko, zh, ic in MEDIA]
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 손전등 ────────────────────────────────────────────────────────────

LIGHT_MODES = (("white", "흰 빛", "白光"), ("red", "빨간 빛 (밤눈)", "红光 (夜视)"), ("strobe", "깜빡이", "闪烁"),
               ("sos", "SOS", "SOS"), ("rainbow", "무지개", "彩虹"))
SOS = [(1, .2), (0, .2)] * 3 + [(0, .4)] + [(1, .6), (0, .2)] * 3 + [(0, .4)] + [(1, .2), (0, .2)] * 3 + [(0, 1.4)]


class FlashlightApp(ToolScreen):
    """화면 전체를 빛으로. Enter 모드, ↑↓ 밝기."""
    app_id = "flashlight"
    uses = frozenset({"up", "down", "enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.mode = 0
        self.level = 4

    def corner(self, v):
        return f"{self.level * 25}%"

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "모드", "模式")), ("ud", KO_ZH(lang, "밝기", "亮度"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter":
            self.mode = (self.mode + 1) % len(LIGHT_MODES)
            _, ko, zh = LIGHT_MODES[self.mode]
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, ko, zh)))
        if base in ("up", "down"):
            self.level = max(1, min(4, self.level + (1 if base == "up" else -1)))
        return None

    def render(self, fb, v):
        mode = LIGHT_MODES[self.mode][0]
        k = self.level / 4.0
        on = True
        if mode == "strobe":
            on = int(v.now * 8) % 2 == 0
        elif mode == "sos":
            total = sum(d for _, d in SOS)
            p = v.now % total
            for lit, d in SOS:
                if p < d:
                    on = bool(lit)
                    break
                p -= d
        if mode == "red":
            color = gfx.pack(255 * k, 0, 0)
        elif mode == "rainbow":
            h = (v.now * 0.15) % 1.0
            from ..dsp import hsv
            r, g, b = hsv(h, 1.0, k)
            color = gfx.pack(r, g, b)
        else:
            color = gfx.pack(255 * k, 255 * k, 255 * k)
        self.core.fill_rect(fb, 0, BODY_Y0, W, BODY_Y1 - BODY_Y0 + 1, color if on else BLACK)


# ── 주사위 ────────────────────────────────────────────────────────────

DICE = (("d6", "주사위 1개", "1 个骰子"), ("2d6", "주사위 2개", "2 个骰子"), ("d20", "20면체", "20 面骰"),
        ("coin", "동전", "硬币"), ("100", "1~100", "1~100"), ("yn", "예/아니요", "是/否"))
PIPS = {1: [(1, 1)], 2: [(0, 0), (2, 2)], 3: [(0, 0), (1, 1), (2, 2)], 4: [(0, 0), (2, 0), (0, 2), (2, 2)],
        5: [(0, 0), (2, 0), (1, 1), (0, 2), (2, 2)], 6: [(0, 0), (2, 0), (0, 1), (2, 1), (0, 2), (2, 2)]}


def roll(kind: str, rng=random) -> list:
    if kind == "d6":
        return [rng.randint(1, 6)]
    if kind == "2d6":
        return [rng.randint(1, 6), rng.randint(1, 6)]
    if kind == "d20":
        return [rng.randint(1, 20)]
    if kind == "coin":
        return [rng.choice(("앞", "뒤"))]
    if kind == "yn":
        return [rng.choice(("예", "아니요"))]
    return [rng.randint(1, 100)]


class DiceApp(ToolScreen):
    """Enter 굴리기 (0.6초 굴러가요), ↑↓ 종류. 최근 6번."""
    app_id = "dice"
    uses = frozenset({"up", "down", "enter"})
    ROLL_S = 0.6

    def __init__(self, core, fonts, svc, rng=None):
        super().__init__(core, fonts, svc)
        self.rng = rng or random.Random()
        self.kind = 0
        self.result = roll("d6", self.rng)
        self.rolling_until = -99.0
        self.history: deque = deque(maxlen=6)

    def corner(self, v):
        return KO_ZH(v.lang, DICE[self.kind][1], DICE[self.kind][2])

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "굴리기", "掷")), ("ud", KO_ZH(lang, "종류", "种类"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.kind = (self.kind + (1 if base == "down" else -1)) % len(DICE)
            self.result = roll(DICE[self.kind][0], self.rng)
        elif base == "enter":
            self.rolling_until = v.now + self.ROLL_S
            self.result = roll(DICE[self.kind][0], self.rng)
            self.history.appendleft(self._text(self.result, v.lang))
            self.play(tones.pluck(660, 0.08))
        return None

    @staticmethod
    def _text(res, lang):
        if lang == "zh":
            res = [{"앞": "正", "뒤": "反", "예": "是", "아니요": "否"}.get(r, r) if isinstance(r, str) else r for r in res]
        return "+".join(str(r) for r in res) + (f"={sum(res)}" if len(res) > 1 else "")

    def _die(self, fb, v, x, y, n, color):
        t = v.theme
        s = 36
        self.core.fill_rect(fb, x, y, s, s, color)
        for cx, cy in ((x, y), (x + s - 1, y), (x, y + s - 1), (x + s - 1, y + s - 1)):
            self.core.fill_rect(fb, cx, cy, 1, 1, t.bg)
        for px, py in PIPS.get(n, []):
            self.core.fill_rect(fb, x + 6 + px * 10, y + 6 + py * 10, 5, 5, t.bg)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        rolling = v.now < self.rolling_until
        kind = DICE[self.kind][0]
        res = roll(kind, random) if rolling else self.result
        if kind in ("d6", "2d6"):
            xs = (W // 2 - 18,) if kind == "d6" else (W // 2 - 42, W // 2 + 6)
            jig = (lambda: random.randint(-3, 3)) if rolling else (lambda: 0)
            for x, n in zip(xs, res):
                self._die(fb, v, x + jig(), 26 + jig(), n, t.accent if not rolling else t.fg)
            if kind == "2d6" and not rolling:
                _text(self.core, self.fonts, fb, f"= {sum(res)}", W // 2, 68, ui, t.fg, "center")
        else:
            s = self._text(res, v.lang).split("=")[0]
            gfx.big(self, fb, v, s, W // 2, 30, t.fg if rolling else t.accent, "center", 33)
        _text(self.core, self.fonts, fb, "  ".join(list(self.history)[1 if not rolling else 0:6]), W // 2, 92, small,
              t.dim, "center")


# ── 카운터 ────────────────────────────────────────────────────────────

class CounterApp(ToolScreen):
    """세기: Enter·↑ +1, ↓ -1, 0 두 번 = 0으로. 숫자는 저장된다."""
    app_id = "counter"
    uses = frozenset({"up", "down", "enter", "zero"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.zero_at = -99.0
        self.bumped = -99.0
        self.taps: deque = deque(maxlen=30)

    def hints(self, lang):
        return [("OK", "+1"), ("ud", "±1"), ("0", KO_ZH(lang, "0으로", "清零"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        n = int(getattr(v.state, "counter", 0))
        if base in ("enter", "up"):
            n += 1
            self.taps.append(v.now)
            self.play(tones.click())
        elif base == "down":
            n = max(-99999, n - 1)
        elif base == "zero":
            if v.now - self.zero_at < 3.0:
                self.zero_at = -99.0
                n = 0
            else:
                self.zero_at = v.now
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "0을 한 번 더 누르면 0으로", "再按一次 0 清零")))
        else:
            return None
        self.bumped = v.now
        return Outcome(setting=_setting("counter", max(-99999, min(999999, n))))

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        n = int(getattr(v.state, "counter", 0))
        hot = v.now - self.bumped < 0.15
        _text(self.core, self.fonts, fb, str(n), W // 2, 34 - (2 if hot else 0), ("nixie", 44 if abs(n) < 10000 else 30),
              t.accent if hot else t.fg, "center")
        recent = [x for x in self.taps if v.now - x < 60]
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"최근 1분 {len(recent)}번", f"最近 1 分钟 {len(recent)} 次"), W // 2,
              96, small, t.dim, "center")


# ── 반응 속도 ─────────────────────────────────────────────────────────

class ReactionApp(ToolScreen):
    """Enter로 시작 → 화면이 바뀌면 바로 Enter. 너무 빨리 누르면 다시. 최고·평균 기록."""
    app_id = "reaction"
    uses = frozenset({"enter", "zero"})

    def __init__(self, core, fonts, svc, rng=None):
        super().__init__(core, fonts, svc)
        self.rng = rng or random.Random()
        self.state = "idle"
        self.go_at = 0.0
        self.last_ms = None
        self.results: deque = deque(maxlen=5)
        self.best = None

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "누르기", "按")), ("0", KO_ZH(lang, "기록 지우기", "清除"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "zero":
            self.results.clear()
            self.best = None
            self.state = "idle"
            return None
        if base != "enter":
            return None
        if self.state in ("idle", "result", "early"):
            self.state = "wait"
            self.go_at = v.now + self.rng.uniform(1.5, 4.0)
        elif self.state == "wait":
            if v.now < self.go_at:
                self.state = "early"
            else:
                self._hit(v)
        elif self.state == "go":
            self._hit(v)
        return None

    def _hit(self, v):
        ms = max(0.0, (v.now - self.go_at) * 1000)
        self.last_ms = ms
        self.results.append(ms)
        self.best = ms if self.best is None else min(self.best, ms)
        self.state = "result"

    def tick(self, dt, v):
        if self.state == "wait" and v.now >= self.go_at:
            self.state = "go"

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.state == "go":
            self.core.fill_rect(fb, 0, BODY_Y0, W, BODY_Y1 - BODY_Y0 + 1, t.accent)
            gfx.big(self, fb, v, KO_ZH(v.lang, "지금!", "就是现在!"), W // 2, 50, t.bg, "center", 33)
            return
        msg = {"idle": KO_ZH(v.lang, "OK로 시작", "按 OK 开始"), "wait": KO_ZH(v.lang, "기다려요…", "等待…"),
               "early": KO_ZH(v.lang, "너무 빨라요!", "太早了!"), "result": ""}[self.state]
        if self.state == "result" and self.last_ms is not None:
            gfx.big(self, fb, v, f"{self.last_ms:.0f}", W // 2, 26, t.accent, "center", 33)
            _text(self.core, self.fonts, fb, "ms", W // 2 + 44, 46, small, t.dim)
            msg = KO_ZH(v.lang, "OK = 다시", "OK = 再来")
        else:
            _text(self.core, self.fonts, fb, msg, W // 2, 44, ui, t.accent if self.state == "early" else t.fg, "center")
            msg = ""
        if msg:
            _text(self.core, self.fonts, fb, msg, W // 2, 70, small, t.dim, "center")
        if self.results:
            avg = sum(self.results) / len(self.results)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"최고 {self.best:.0f} · 평균 {avg:.0f} ms",
                                                   f"最佳 {self.best:.0f} · 平均 {avg:.0f} ms"), W // 2, 92, small,
                  t.fg, "center")


# ── 그림판 ────────────────────────────────────────────────────────────

class PaintApp(ToolScreen):
    """76×50 칸 (2px). 방향키 붓 옮기기, Enter 붓 올리기/내리기, 1~3 색, 4 지우개, 0 두 번 다 지우기, 9 저장(PNG).
    나가기는 Esc."""
    app_id = "paint"
    uses = frozenset({"up", "down", "left", "right", "enter", "zero", "digits"})
    repeat = True
    CW, CH, S, X0, Y0 = 76, 50, 2, 4, 15

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.img = np.zeros((self.CH, self.CW), np.uint8)       # 0 빈칸, 1 글자색, 2 강조, 3 흐림
        self.x, self.y = self.CW // 2, self.CH // 2
        self.down = False
        self.color = 1
        self.zero_at = -99.0

    def corner(self, v):
        return (KO_ZH(v.lang, "붓 ", "笔 ") if self.down else "") + f"{self.x},{self.y}"

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "붓", "画笔")), ("1~4", KO_ZH(lang, "색", "颜色")), ("9", tr(lang, "save"))]

    def _stamp(self):
        self.img[self.y, self.x] = 0 if self.color == 4 else self.color

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        moves = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
        if base in moves:
            dx, dy = moves[base]
            self.x = max(0, min(self.CW - 1, self.x + dx))
            self.y = max(0, min(self.CH - 1, self.y + dy))
            if self.down:
                self._stamp()
        elif base == "enter":
            self.down = not self.down
            if self.down:
                self._stamp()
        elif base.startswith("page") and base[4:].isdigit():
            n = int(base[4:]) + 1
            if 1 <= n <= 4:
                self.color = n
            elif n == 9:
                return self.save(v)
        elif base == "zero":
            if v.now - self.zero_at < 3.0:
                self.img[:] = 0
                self.zero_at = -99.0
            else:
                self.zero_at = v.now
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "0을 한 번 더 = 다 지우기", "再按一次 0 = 全部清除")))
        return None

    def save(self, v) -> Outcome:
        from PIL import Image
        t = v.theme
        pal = [gfx.unpack(c) for c in (t.bg, t.fg, t.accent, t.dim)]
        rgb = np.array(pal, np.uint8)[self.img]
        PAINT_DIR.mkdir(parents=True, exist_ok=True)
        path = PAINT_DIR / f"paint-{datetime.now():%Y%m%d-%H%M%S}.png"
        try:
            Image.fromarray(rgb, "RGB").resize((self.CW * 4, self.CH * 4), Image.NEAREST).save(path)
        except OSError as e:
            return Outcome(toast=(self.title(v.lang), str(e)[:40]))
        return Outcome(toast=(KO_ZH(v.lang, "저장했어요", "已保存"), f"~/SoundClock/paint/{path.name}"))

    def render(self, fb, v):
        t = v.theme
        colors = np.array([t.bg, t.fg, t.accent, t.dim], np.uint16)
        big = np.kron(self.img, np.ones((self.S, self.S), np.uint8))
        fb[self.Y0:self.Y0 + self.CH * self.S, self.X0:self.X0 + self.CW * self.S] = colors[big]
        gfx.frame_box(self.core, fb, self.X0 - 1, self.Y0 - 1, self.CW * self.S + 2, self.CH * self.S + 2, t.dim)
        cx, cy = self.X0 + self.x * self.S, self.Y0 + self.y * self.S
        blink = int(v.now * 4) % 2 == 0
        c = colors[0 if self.color == 4 else self.color]
        self.core.fill_rect(fb, cx - 2, cy, 1, 2, t.accent if blink else t.fg)
        self.core.fill_rect(fb, cx + 3, cy, 1, 2, t.accent if blink else t.fg)
        self.core.fill_rect(fb, cx, cy - 2, 2, 1, t.accent if blink else t.fg)
        self.core.fill_rect(fb, cx, cy + 3, 2, 1, t.accent if blink else t.fg)
        if self.down:
            self.core.fill_rect(fb, cx, cy, 2, 2, c)


# ── 생명 게임 ─────────────────────────────────────────────────────────

class LifeApp(ToolScreen):
    """콘웨이 생명 게임 (78×50, 가장자리는 이어짐). Enter 멈춤, ↑↓ 빠르기, 0 새로 뿌리기, → 한 세대."""
    app_id = "life"
    uses = frozenset({"up", "down", "enter", "zero", "right"})
    CW, CH, S = 78, 50, 2
    SPEEDS = (1, 3, 6, 12, 24)

    def __init__(self, core, fonts, svc, rng=None):
        super().__init__(core, fonts, svc)
        self.rng = np.random.default_rng(rng)
        self.speed = 2
        self.paused = False
        self._acc = 0.0
        self.seed()

    def seed(self):
        self.grid = (self.rng.random((self.CH, self.CW)) < 0.28).astype(np.uint8)
        self.gen = 0
        self.age = np.zeros_like(self.grid, np.float32)
        self.pops: deque = deque(maxlen=40)

    def step(self):
        g = self.grid
        n = sum(np.roll(np.roll(g, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx)
        new = ((n == 3) | ((g == 1) & (n == 2))).astype(np.uint8)
        self.age = np.where(new == 1, np.minimum(self.age + 0.08, 1.0), 0.0).astype(np.float32)
        self.grid = new
        self.gen += 1
        self.pops.append(int(new.sum()))
        if len(self.pops) == self.pops.maxlen and len(set(self.pops)) <= 2:
            self.seed()                              # 굳거나 반복하면 새로

    def corner(self, v):
        return ("II " if self.paused else "") + f"{self.gen}"

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "멈춤", "暂停")), ("ud", KO_ZH(lang, "빠르기", "速度")), ("0", KO_ZH(lang, "새로", "重来"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter":
            self.paused = not self.paused
        elif base in ("up", "down"):
            self.speed = max(0, min(len(self.SPEEDS) - 1, self.speed + (1 if base == "up" else -1)))
        elif base == "zero":
            self.seed()
        elif base == "right":
            self.step()
        return None

    def tick(self, dt, v):
        if self.paused:
            return
        self._acc += dt
        per = 1.0 / self.SPEEDS[self.speed]
        k = 0
        while self._acc >= per and k < 4:
            self._acc -= per
            self.step()
            k += 1

    def render(self, fb, v):
        img = np.where(self.grid == 1, 0.5 + self.age * 0.5, 0.0).astype(np.float32)
        big = np.kron(img, np.ones((self.S, self.S), np.float32))
        gfx.paint(fb, 2, 15, big, v.theme)


# ── 화면 보호기 ───────────────────────────────────────────────────────

SAVERS = (("stars", "별 여행", "星空"), ("rain", "글자 비", "字符雨"), ("bounce", "튀는 시계", "弹跳时钟"),
          ("fire", "모닥불", "篝火"), ("plasma", "플라스마", "等离子"))


class SaverApp(ToolScreen):
    """↑↓ 고르기. 그냥 두고 보는 화면."""
    app_id = "saver"
    uses = frozenset({"up", "down"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.mode = 0
        rng = np.random.default_rng(7)
        self.stars = rng.uniform(-1, 1, (90, 3))
        self.stars[:, 2] = rng.uniform(0.05, 1, 90)
        self.drops = rng.integers(0, 60, 27).astype(float)
        self.bx, self.by, self.dx, self.dy = 20.0, 30.0, 31.0, 23.0
        self.fire = np.zeros((52, 80), np.float32)
        self.rng = rng
        self.last = None

    def corner(self, v):
        return KO_ZH(v.lang, SAVERS[self.mode][1], SAVERS[self.mode][2])

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("ud", KO_ZH(lang, "바꾸기", "切换"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.mode = (self.mode + (1 if base == "down" else -1)) % len(SAVERS)
        return None

    def tick(self, dt, v):
        dt = min(dt, 0.1)
        mode = SAVERS[self.mode][0]
        if mode == "stars":
            self.stars[:, 2] -= dt * 0.4
            dead = self.stars[:, 2] <= 0.02
            n = int(dead.sum())
            if n:
                self.stars[dead, 0:2] = self.rng.uniform(-1, 1, (n, 2))
                self.stars[dead, 2] = 1.0
        elif mode == "rain":
            self.drops += dt * 25
            self.drops[self.drops > 75] = self.rng.uniform(-20, 0, int((self.drops > 75).sum()))
        elif mode == "bounce":
            self.bx += self.dx * dt
            self.by += self.dy * dt
            if self.bx < 2 or self.bx > W - 62:
                self.dx = -self.dx
                self.bx = max(2, min(W - 62, self.bx))
            if self.by < 16 or self.by > 100:
                self.dy = -self.dy
                self.by = max(16, min(100, self.by))
        elif mode == "fire":
            f = self.fire
            f[-1] = self.rng.uniform(0.6, 1.0, f.shape[1]) * (self.rng.random(f.shape[1]) > 0.3)
            up = (np.roll(f, -1, 0) + np.roll(np.roll(f, -1, 0), 1, 1) + np.roll(np.roll(f, -1, 0), -1, 1)
                  + np.roll(f, -2, 0)) / 4.08
            up[-1] = f[-1]
            self.fire = np.clip(up, 0, 1)

    def render(self, fb, v):
        t = v.theme
        mode = SAVERS[self.mode][0]
        self.core.fill_rect(fb, 0, BODY_Y0, W, BODY_Y1 - BODY_Y0 + 1, t.bg)
        if mode == "stars":
            cx, cy = W // 2, 65
            for x, y, z in self.stars:
                sx, sy = int(cx + x / z * 40), int(cy + y / z * 30)
                if 0 <= sx < W and BODY_Y0 <= sy < BODY_Y1:
                    s = 2 if z < 0.3 else 1
                    self.core.fill_rect(fb, sx, sy, s, s, t.accent if z < 0.3 else (t.fg if z < 0.7 else t.dim))
        elif mode == "rain":
            _, small = _faces(v.lang)
            chars = "0123456789ABCDEF"
            for i, d in enumerate(self.drops):
                for k in range(6):
                    row = int(d) - k
                    y = BODY_Y0 + row * 10 % 120
                    if row < 0 or y >= BODY_Y1 - 8:
                        continue
                    ch = chars[(i * 7 + row * 3 + int(v.now * 3)) % len(chars)]
                    _text(self.core, self.fonts, fb, ch, 2 + i * 6, y, small, t.accent if k == 0 else (t.fg if k < 3 else t.dim))
        elif mode == "bounce":
            now = datetime.now()
            _text(self.core, self.fonts, fb, now.strftime("%H:%M"), int(self.bx), int(self.by), ("nixie", 22), t.accent)
        elif mode == "fire":
            big = np.kron(self.fire, np.ones((2, 2), np.float32))[:102, :160]
            gfx.paint(fb, 0, BODY_Y0, big, t)
        elif mode == "plasma":
            yy, xx = np.mgrid[0:51, 0:80].astype(np.float32)
            tt = v.now
            p = (np.sin(xx / 7 + tt) + np.sin(yy / 5 - tt * 1.3) + np.sin((xx + yy) / 9 + tt * 0.7)
                 + np.sin(np.hypot(xx - 40, yy - 25) / 6 - tt)) / 8 + 0.5
            gfx.paint(fb, 0, BODY_Y0, np.kron(p, np.ones((2, 2), np.float32)), t)


# ── LCD 테스트 ────────────────────────────────────────────────────────

LCD_TESTS = (("bars", "색 막대", "彩条"), ("grad", "그러데이션", "渐变"), ("grid", "격자·가장자리", "网格与边缘"),
             ("check", "체크무늬", "棋盘格"), ("white", "흰색", "白色"), ("red", "빨강", "红色"), ("green", "초록", "绿色"),
             ("blue", "파랑", "蓝色"), ("black", "검정 (죽은 픽셀)", "黑色 (坏点)"), ("text", "글자 크기", "字号"))


class LcdTestApp(ToolScreen):
    """LCD 점검 무늬 10가지. ↑↓ 무늬, Enter 자동 넘김 (2초), → 전체 화면(가장자리·오프셋 점검)."""
    app_id = "lcdtest"
    uses = frozenset({"up", "down", "right", "enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.i = 0
        self.auto = False
        self.fullscreen = False
        self._acc = 0.0

    def corner(self, v):
        return f"{self.i + 1}/{len(LCD_TESTS)}" + (" ▶" if self.auto else "")

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "무늬", "图案")), ("OK", KO_ZH(lang, "자동", "自动")),
                ("right", KO_ZH(lang, "전체", "全屏"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.i = (self.i + (1 if base == "down" else -1)) % len(LCD_TESTS)
        elif base == "right":
            self.fullscreen = not self.fullscreen
        elif base == "enter":
            self.auto = not self.auto
        return None

    def tick(self, dt, v):
        if self.auto:
            self._acc += dt
            if self._acc >= 2.0:
                self._acc = 0.0
                self.i = (self.i + 1) % len(LCD_TESTS)

    def render(self, fb, v):
        kind = LCD_TESTS[self.i][0]
        y0, h = (0, H) if self.fullscreen else (BODY_Y0, BODY_Y1 - BODY_Y0 + 1)
        full = {"white": WHITE, "red": gfx.pack(255, 0, 0), "green": gfx.pack(0, 255, 0), "blue": gfx.pack(0, 0, 255),
                "black": BLACK}
        if kind in full:
            self.core.fill_rect(fb, 0, y0, W, h, full[kind])
        elif kind == "bars":
            cols = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255), (255, 0, 0),
                    (0, 0, 255), (0, 0, 0)]
            for i, c in enumerate(cols):
                self.core.fill_rect(fb, i * 20, y0, 20, h, gfx.pack(*c))
        elif kind == "grad":
            for x in range(W):
                k = x * 255 // (W - 1)
                for j, rgb in enumerate(((k, 0, 0), (0, k, 0), (0, 0, k), (k, k, k))):
                    self.core.fill_rect(fb, x, y0 + j * (h // 4), 1, h // 4, gfx.pack(*rgb))
        elif kind == "grid":
            self.core.fill_rect(fb, 0, y0, W, h, BLACK)
            for x in range(0, W, 10):
                self.core.fill_rect(fb, x, y0, 1, h, gfx.pack(80, 80, 80))
            for y in range(y0, y0 + h, 10):
                self.core.fill_rect(fb, 0, y, W, 1, gfx.pack(80, 80, 80))
            self.core.line(fb, 0, y0, W - 1, y0 + h - 1, gfx.pack(255, 0, 0))
            self.core.line(fb, W - 1, y0, 0, y0 + h - 1, gfx.pack(0, 255, 0))
            gfx.frame_box(self.core, fb, 0, y0, W, h, WHITE)     # 테두리는 맨 위에 (귀퉁이 점까지 보이게)
            if self.fullscreen:
                self.core.fill_rect(fb, 1, 1, 4, 4, gfx.pack(255, 0, 0))
        elif kind == "check":
            yy, xx = np.mgrid[0:h, 0:W]
            fb[y0:y0 + h, :] = np.where(((yy // 4) + (xx // 4)) % 2 == 0, WHITE, BLACK).astype(np.uint16)
        elif kind == "text":
            t = v.theme
            self.core.fill_rect(fb, 0, y0, W, h, t.bg)
            ui, small = _faces(v.lang)
            y = y0 + 2
            for size, face in ((10, small[0]), (12, ui[0]), (22, ui[0]), (33, ui[0])):
                _text(self.core, self.fonts, fb, f"{size}px 가A1", 4, y, (face, size), t.fg)
                y += size + 2


# ── 화면 모양 (설정) ─────────────────────────────────────────────────

class LookSetApp(Screen):
    """화면 모양: 메뉴 모양(아이콘 격자 · 큰 카드 · 목록), 아래 상태 줄, 부드러운 움직임.

    ↑↓ 칸. 메뉴 모양은 ←→ 앞뒤, Enter 다음. 스위치는 ← 끄기, → 켜기, Enter 바꾸기.
    선택 막대와 스위치 손잡이는 스프링으로 움직이고, 미리 보기는 새 모양이 옆에서 밀고 들어온다."""
    app_id = "lookset"
    uses = frozenset({"up", "down", "left", "right", "enter"})
    ROWS = ("menu_style", "status_bar", "smooth_motion")
    Y0, RH = 16, 19
    BOX = (20, 78, 120, 35)                        # 미리 보기 (x, y, 너비, 높이)

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.sel = 0
        self.bar = Spring(0.0, QUICK)
        self.knobs: dict[str, Spring] = {}
        self.slide = Spring(0.0, QUICK)            # 미리 보기: 1이면 오른쪽 밖, -1이면 왼쪽 밖, 0이면 제자리
        self.prev: str | None = None               # 밀려 나가는 앞 모양
        self._bufs = [np.zeros((self.BOX[3] - 2, self.BOX[2] - 2), np.uint16) for _ in range(2)]

    @property
    def moving(self) -> bool:
        return not (self.bar.settled and self.slide.settled and all(k.settled for k in self.knobs.values()))

    def hints(self, lang):
        return [("ud", tr(lang, "field")), ("lr", tr(lang, "value")), ("OK", KO_ZH(lang, "바꾸기", "切换"))]

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        if base in ("up", "down"):
            self.sel = (self.sel + (1 if base == "down" else -1)) % len(self.ROWS)
            self.bar.set(self.sel)
            return None
        if base not in ("left", "right", "enter") or rep:
            return None
        key = self.ROWS[self.sel]
        if key == "menu_style":
            cur = menu_style(v)
            step = -1 if base == "left" else 1
            new = MENU_STYLES[(MENU_STYLES.index(cur) + step) % len(MENU_STYLES)]
            self.prev = cur
            self.slide.jump(float(step))
            self.slide.set(0.0)
            v.state.menu_style = new
            return Outcome(setting=_setting("menu_style", new))
        cur = bool(getattr(v.state, key, True))
        new = (not cur) if base == "enter" else (base == "right")
        if new == cur:
            return None
        setattr(v.state, key, new)
        return Outcome(setting=_setting(key, new))

    def tick(self, dt, v):
        self.bar.step(dt)
        self.slide.step(dt)
        if self.slide.settled:
            self.prev = None
        for k in self.ROWS[1:]:
            want = 1.0 if getattr(v.state, k, True) else 0.0
            sp = self.knobs.get(k)
            if sp is None:
                self.knobs[k] = Spring(want, SNAPPY, 0.72)
            else:
                sp.set(want)
                sp.step(dt)

    def _names(self, lang):
        return {"icons": KO_ZH(lang, "아이콘", "图标"), "card": KO_ZH(lang, "큰 카드", "大卡片"),
                "list": KO_ZH(lang, "목록", "列表")}

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        style = menu_style(v)
        labels = (KO_ZH(v.lang, "메뉴 모양", "菜单样式"), KO_ZH(v.lang, "상태 줄", "状态栏"),
                  KO_ZH(v.lang, "부드러운 움직임", "流畅动画"))
        name = self._names(v.lang)[style]
        value = f"◀ {name} ▶" if self.sel == 0 else name
        by, bh = self.Y0 + self.bar.value * self.RH + 1, self.RH - 1
        for i, lab in enumerate(labels):                                   # 1) 평소 색
            y = self.Y0 + i * self.RH
            _text(self.core, self.fonts, fb, lab, 8, y + 3, ui, t.fg)
        _text(self.core, self.fonts, fb, value, 152, self.Y0 + 4, small, t.accent, "right")
        gfx.slide_bar(self.core, fb, 2, by, 156, bh, t.fg)                # 2) 미끄러지는 막대
        for i, lab in enumerate(labels):                                   # 3) 막대 밑은 뒤집힌 색
            gfx.text_cover(self.core, self.fonts, fb, lab, 8, self.Y0 + i * self.RH + 3, ui, t.bg, by, bh)
        gfx.text_cover(self.core, self.fonts, fb, value, 152, self.Y0 + 4, small, t.bg, by, bh, "right")
        for i, k in enumerate(self.ROWS[1:], start=1):                     # 4) 스위치
            y = self.Y0 + i * self.RH
            amount = self.knobs[k].value if k in self.knobs else (1.0 if getattr(v.state, k, True) else 0.0)
            on_bar = abs((y + self.RH / 2.0) - (by + bh / 2.0)) < self.RH / 2.0
            gfx.switch(self.core, fb, 152 - gfx.SWITCH_W, y + 3, amount, t, on_bar)
        self._render_preview(fb, v, style)

    def _render_preview(self, fb, v, style):
        t = v.theme
        bx, by, bw, bh = self.BOX
        gfx.frame_box(self.core, fb, bx, by, bw, bh, t.dim)
        iw, ih = bw - 2, bh - 2
        bar = bool(getattr(v.state, "status_bar", True))
        a, b = self._bufs
        self._preview(a, style, t, bar)
        s = self.slide.value
        off = int(round(s * iw))
        if self.prev is None or off == 0:
            fb[by + 1:by + 1 + ih, bx + 1:bx + 1 + iw] = a
            return
        self._preview(b, self.prev, t, bar)
        dst = fb[by + 1:by + 1 + ih, bx + 1:bx + 1 + iw]
        if off > 0:                                  # 새 모양이 오른쪽에서 들어온다
            dst[:, off:] = a[:, :iw - off]
            dst[:, :off] = b[:, iw - off:]
        else:
            off = -off
            dst[:, :iw - off] = a[:, off:]
            dst[:, iw - off:] = b[:, :off]

    def _preview(self, buf, style, t, bar):
        """미리 보기 안쪽 (118×33)."""
        core = self.core
        core.fill(buf, t.bg)
        tile = gfx.mix(t.bg, t.dim, 0.7)
        if style == "icons":
            for k in range(8):
                r, c = divmod(k, 4)
                x, y = 7 + c * 27, 3 + r * 14
                gfx.round_rect(core, buf, x, y, 23, 12, 3, t.fg if k == 0 else tile)
                core.fill_rect(buf, x + 9, y + 4, 5, 4, t.bg if k == 0 else t.fg)
        elif style == "card":
            core.fill_rect(buf, 20, 3, 40, 2, t.dim)
            gfx.round_rect(core, buf, 9, 8, 100, 17, 3, t.fg)
            gfx.round_rect(core, buf, 10, 9, 98, 15, 2, t.bg)
            core.blit_mask(buf, 13, 11, icon_mask("star"), t.accent)
            core.fill_rect(buf, 29, 15, 50, 3, t.fg)
            core.fill_rect(buf, 20, 28, 40, 2, t.dim)
        else:
            for k in range(4):
                core.fill_rect(buf, 4, 2 + k * 7, 110, 5, t.fg if k == 1 else t.dim)
        if bar:
            core.fill_rect(buf, 2, buf.shape[0] - 3, buf.shape[1] - 4, 2, t.accent)


FACTORIES = {"lookset": LookSetApp, "metronome": MetronomeApp, "media": MediaApp, "flashlight": FlashlightApp, "dice": DiceApp,
             "counter": CounterApp, "reaction": ReactionApp, "paint": PaintApp, "life": LifeApp, "saver": SaverApp,
             "lcdtest": LcdTestApp}
