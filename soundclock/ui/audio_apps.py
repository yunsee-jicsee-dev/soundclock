"""소리 앱 (3단계): 튜너·화음·박자·스펙트로그램·오실로스코프·VU·소음계·음높이 그래프·피아노·되감기 녹음기·따라 부르기.

분석 스레드가 만든 v.frame(음높이·음량·32밴드)과, 필요하면 마이크 원본(svc.audio.buf, 최근 2초 48kHz)·
되감기 버퍼(svc.rewind, 최근 30초 16kHz)를 읽는다. 소리를 내는 앱은 svc.speaker를 쓴다.
"""
from __future__ import annotations

import math
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from ..render.pages import W, _faces, _text
from ..sound import tones
from . import gfx
from .base import Outcome, Screen, tr

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731
NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
SOL_KO = {"C": "도", "D": "레", "E": "미", "F": "파", "G": "솔", "A": "라", "B": "시"}
RATE = 48000
REC_DIR = Path.home() / "SoundClock" / "rec"


def midi_hz(m: float, a4: float = 440.0) -> float:
    return a4 * 2 ** ((m - 69) / 12.0)


def hz_midi(hz: float, a4: float = 440.0) -> float:
    return 69 + 12 * math.log2(hz / a4)


def note_label(m: int) -> str:
    return f"{NAMES[m % 12]}{m // 12 - 1}"


class AudioScreen(Screen):
    """마이크가 없거나 소리가 끊겼을 때의 안내와 원본 샘플 읽기."""

    def frame(self, v):
        f = v.frame
        return None if f is None or f.stale else f

    def samples(self, n: int):
        a = getattr(self.svc, "audio", None) if self.svc is not None else None
        buf = getattr(a, "buf", None)
        if buf is None:
            return None
        try:
            return buf.latest(n)
        except Exception:
            return None

    @property
    def speaker(self):
        return getattr(self.svc, "speaker", None) if self.svc is not None else None

    @property
    def a4(self) -> float:
        cfg = getattr(self.svc, "cfg", None) if self.svc is not None else None
        return float(getattr(getattr(cfg, "audio", None), "a4_hz", 440.0) or 440.0)

    def play(self, samples) -> None:
        sp = self.speaker
        if sp is not None:
            sp.play(samples)

    def no_sound(self, fb, v, y: int = 50) -> bool:
        if self.frame(v) is not None:
            return False
        t = v.theme
        ui, small = _faces(v.lang)
        self.icon(fb, "mic", W // 2 - 18, y - 30, t.dim, scale=3)
        text = KO_ZH(v.lang, "마이크 없음", "没有麦克风") if v.mic_missing else KO_ZH(v.lang, "소리를 기다려요", "等待声音")
        _text(self.core, self.fonts, fb, text, W // 2, y + 12, ui, t.fg, "center")
        return True


# ── 튜너 ──────────────────────────────────────────────────────────────

class TunerApp(AudioScreen):
    """반음 ±50 cent 눈금 바늘. ±5 cent 안이면 맞음 표시. Enter = 그 음 기준 소리 2초."""
    app_id = "tuner"
    uses = frozenset({"enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.cents = 0.0
        self.last_note = None
        self.last_hz = 0.0
        self.seen_at = -99.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "기준음", "参考音"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter":
            m = self.last_note.midi if self.last_note is not None else 69
            self.play(tones.reference(midi_hz(m, self.a4), 2.0))
            return Outcome(toast=(KO_ZH(v.lang, "기준음", "参考音"), f"{note_label(m)} · {midi_hz(m, self.a4):.1f}Hz"))
        return None

    def tick(self, dt, v):
        f = self.frame(v)
        if f is not None and f.voiced and f.note is not None and f.hz_display:
            self.last_note = f.note
            self.last_hz = f.hz_display
            self.seen_at = v.now
            k = min(1.0, dt * 10)
            self.cents += (f.note.cents - self.cents) * k

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        fresh = v.now - self.seen_at < 1.5
        # 눈금
        x0, x1, y = 10, 150, 30
        self.core.fill_rect(fb, x0, y + 8, x1 - x0, 1, t.dim)
        for c in range(-50, 51, 10):
            x = x0 + (c + 50) * (x1 - x0) // 100
            h = 8 if c == 0 else (5 if c % 50 == 0 else 3)
            self.core.fill_rect(fb, x, y + 8 - h, 1, h, t.fg if c == 0 else t.dim)
        _text(self.core, self.fonts, fb, "-50", x0, y + 11, small, t.dim)
        _text(self.core, self.fonts, fb, "+50", x1, y + 11, small, t.dim, "right")
        good = fresh and abs(self.cents) <= 5
        if fresh:
            x = x0 + int(round((max(-50, min(50, self.cents)) + 50) * (x1 - x0) / 100))
            self.core.fill_rect(fb, x - 1, y - 6, 3, 16, t.accent)
            self.core.fill_rect(fb, x0 + (x1 - x0) // 2 - 6, 16, 13, 6, t.accent if good else t.dim)
        if self.last_note is None:
            if not self.no_sound(fb, v, 66):
                _text(self.core, self.fonts, fb, KO_ZH(v.lang, "음을 내 보세요", "请发声"), W // 2, 66, ui, t.dim, "center")
            return
        n = self.last_note
        color = t.accent if good else (t.fg if fresh else t.dim)
        gfx.big(self, fb, v, n.letter, W // 2 - 8, 50, color, "right", 33)
        _text(self.core, self.fonts, fb, str(n.octave), W // 2 - 6, 70, ui, color)
        sol = SOL_KO.get(n.letter, "") if v.lang != "zh" else ""
        _text(self.core, self.fonts, fb, sol, W // 2 + 12, 54, ui, t.dim)
        sign = "+" if self.cents >= 0 else ""
        _text(self.core, self.fonts, fb, f"{sign}{self.cents:.0f}¢", 154, 54, ui, color, "right")
        _text(self.core, self.fonts, fb, f"{self.last_hz:.1f} Hz", 154, 72, small, t.fg, "right")
        word = KO_ZH(v.lang, "맞아요!", "准了!") if good else (
            KO_ZH(v.lang, "낮아요 ↑", "偏低 ↑") if self.cents < 0 else KO_ZH(v.lang, "높아요 ↓", "偏高 ↓"))
        if fresh:
            _text(self.core, self.fonts, fb, word, W // 2, 92, ui, t.accent if good else t.fg, "center")


# ── 화음 ──────────────────────────────────────────────────────────────

CHORDS = (("", (0, 4, 7)), ("m", (0, 3, 7)), ("dim", (0, 3, 6)), ("aug", (0, 4, 8)), ("sus2", (0, 2, 7)),
          ("sus4", (0, 5, 7)), ("7", (0, 4, 7, 10)), ("maj7", (0, 4, 7, 11)), ("m7", (0, 3, 7, 10)))


def chroma(x: np.ndarray, rate: int = RATE, a4: float = 440.0) -> np.ndarray:
    """12칸 음 세기 (0~1). 65~2000Hz만."""
    if x is None or x.size < 1024 or not np.any(x):
        return np.zeros(12)
    win = np.hanning(x.size)
    mag = np.abs(np.fft.rfft(x * win))
    freqs = np.fft.rfftfreq(x.size, 1.0 / rate)
    sel = (freqs >= 65) & (freqs <= 2000)
    f, m = freqs[sel], mag[sel] ** 2
    pc = np.mod(np.round(12 * np.log2(f / a4)) + 9, 12).astype(int)
    out = np.bincount(pc, weights=m, minlength=12)
    top = out.max()
    return out / top if top > 0 else out


def best_chord(ch: np.ndarray) -> tuple[str, float]:
    if ch.max() <= 0:
        return "", 0.0
    v = ch / (np.linalg.norm(ch) + 1e-12)
    best, score = "", 0.0
    for root in range(12):
        for suffix, iv in CHORDS:
            tpl = np.zeros(12)
            for i in iv:
                tpl[(root + i) % 12] = 1.0
            tpl /= np.linalg.norm(tpl)
            s = float(v @ tpl) - (0.02 if len(iv) == 4 else 0.0)
            if s > score:
                best, score = NAMES[root] + suffix, s
    return best, score


class ChordApp(AudioScreen):
    """마이크 소리의 12음 세기(크로마)와 가장 닮은 화음. Enter = 멈춤/다시."""
    app_id = "chord"
    uses = frozenset({"enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.ch = np.zeros(12)
        self.name, self.score, self.held = "", 0.0, -99.0
        self.frozen = False
        self._acc = 0.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "멈춤", "暂停"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter":
            self.frozen = not self.frozen
        return None

    def tick(self, dt, v):
        self._acc += dt
        if self.frozen or self._acc < 0.1:
            return
        self._acc = 0.0
        f = self.frame(v)
        if f is None or f.level_db < f.gate_db:
            return
        x = self.samples(8192)
        c = chroma(x, a4=self.a4)
        self.ch = self.ch * 0.5 + c * 0.5
        name, score = best_chord(self.ch)
        if score > 0.75:
            self.name, self.score, self.held = name, score, v.now

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.samples(16) is None:
            self.no_sound(fb, v)
            return
        fresh = v.now - self.held < 2.0 or self.frozen
        if self.name:
            gfx.big(self, fb, v, self.name, W // 2, 16, t.accent if fresh else t.dim, "center", 33)
            _text(self.core, self.fonts, fb, f"{self.score * 100:.0f}%", 154, 18, small, t.dim, "right")
        else:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "화음을 연주해 보세요", "请弹奏和弦"), W // 2, 30, ui, t.dim,
                  "center")
        if self.frozen:
            _text(self.core, self.fonts, fb, "II", 6, 18, ui, t.accent)
        for i in range(12):
            x = 8 + i * 12
            h = int(self.ch[i] * 40)
            self.core.fill_rect(fb, x, 96 - 40, 10, 40, t.dim)
            if h:
                self.core.fill_rect(fb, x, 96 - h, 10, h, t.fg if self.ch[i] < 0.6 else t.accent)
            _text(self.core, self.fonts, fb, NAMES[i][0], x + 5, 98, small, t.fg if "#" not in NAMES[i] else t.dim,
                  "center")


# ── 박자 찾기 ─────────────────────────────────────────────────────────

class BpmApp(AudioScreen):
    """소리 세기 변화(온셋)의 자기상관으로 BPM을 찾는다 (8초). Enter = 손으로 박자 두드리기."""
    app_id = "bpm"
    uses = frozenset({"enter", "zero"})
    HZ = 30.0
    WINDOW_S = 8.0

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.env: deque = deque(maxlen=int(self.HZ * self.WINDOW_S))
        self.prev = -120.0
        self.bpm = 0.0
        self.conf = 0.0
        self.taps: deque = deque(maxlen=8)
        self._acc = 0.0
        self._calc = 0.0
        self.flash = -99.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "두드리기", "敲击")), ("0", KO_ZH(lang, "지우기", "清除"))]

    def tap_bpm(self) -> float:
        if len(self.taps) < 2:
            return 0.0
        d = np.diff(np.array(self.taps))
        d = d[d < 2.5]
        return 60.0 / float(np.median(d)) if d.size else 0.0

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter":
            if self.taps and v.now - self.taps[-1] > 2.5:
                self.taps.clear()
            self.taps.append(v.now)
            self.flash = v.now
        elif base == "zero":
            self.taps.clear()
            self.env.clear()
            self.bpm = 0.0
        return None

    def tick(self, dt, v):
        self._acc += dt
        f = self.frame(v)
        while self._acc >= 1.0 / self.HZ:
            self._acc -= 1.0 / self.HZ
            lvl = f.level_db if f is not None else -120.0
            self.env.append(max(0.0, lvl - self.prev))
            self.prev = lvl
        self._calc += dt
        if self._calc > 0.5 and len(self.env) >= self.HZ * 4:
            self._calc = 0.0
            self.bpm, self.conf = estimate_bpm(np.array(self.env), self.HZ)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        tb = self.tap_bpm()
        main = tb if tb and v.now - self.taps[-1] < 5 else self.bpm
        label = KO_ZH(v.lang, "두드림", "敲击") if (tb and main == tb) else KO_ZH(v.lang, "들은 박자", "听到的节拍")
        if main:
            gfx.big(self, fb, v, f"{main:.0f}", W // 2, 18, t.accent, "center", 33)
            _text(self.core, self.fonts, fb, "BPM", W // 2 + 40, 34, small, t.dim)
            # 박자 점
            period = 60.0 / main
            phase = ((v.now - (self.taps[-1] if (tb and main == tb) else 0.0)) % period) / period
            self.core.fill_rect(fb, 12, 22, 14, 14, t.accent if phase < 0.18 else t.dim)
        else:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "박자를 듣는 중…", "正在听节拍…"), W // 2, 30, ui, t.dim, "center")
        _text(self.core, self.fonts, fb, label, W // 2, 56, small, t.dim, "center")
        if self.bpm and tb:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"들음 {self.bpm:.0f} · 두드림 {tb:.0f}",
                                                   f"听 {self.bpm:.0f} · 敲 {tb:.0f}"), W // 2, 68, small, t.fg, "center")
        env = list(self.env)[-140:]
        top = max(env + [1.0])
        for i, e in enumerate(env):
            h = int(min(1.0, e / top) * 22)
            if h:
                self.core.fill_rect(fb, 10 + i, 106 - h, 1, h, t.fg)
        self.core.fill_rect(fb, 10, 107, 140, 1, t.dim)
        if v.now - self.flash < 0.12:
            self.core.blend_rect(fb, 0, 14, W, 102, t.accent, 60)


def estimate_bpm(env: np.ndarray, hz: float, lo: float = 60.0, hi: float = 180.0) -> tuple[float, float]:
    """온셋 세기 줄의 자기상관에서 lo~hi BPM 사이 가장 센 주기. (BPM, 믿음 0~1)."""
    x = env - env.mean()
    if not np.any(x):
        return 0.0, 0.0
    ac = np.correlate(x, x, "full")[x.size - 1:]
    if ac[0] <= 0:
        return 0.0, 0.0
    ac = ac / ac[0]
    lag_lo, lag_hi = int(hz * 60 / hi), int(hz * 60 / lo)
    lag_hi = min(lag_hi, ac.size - 1)
    if lag_hi <= lag_lo:
        return 0.0, 0.0
    seg = ac[lag_lo:lag_hi + 1]
    i = int(np.argmax(seg))
    lag = lag_lo + i
    if 0 < lag < ac.size - 1:                       # 꼭짓점 보간
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        den = a - 2 * b + c
        frac = 0.5 * (a - c) / den if den else 0.0
    else:
        frac = 0.0
    return 60.0 * hz / (lag + frac), float(max(0.0, seg[i]))


# ── 스펙트로그램 ──────────────────────────────────────────────────────

class SpectrogramApp(AudioScreen):
    """32밴드가 위에서 아래로 흐르는 폭포. Enter 멈춤, ↑↓ 빠르기."""
    app_id = "spectrogram"
    uses = frozenset({"enter", "up", "down"})
    ROWS, BANDS = 96, 32
    SPEEDS = (0.02, 0.05, 0.1, 0.25)

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.img = np.zeros((self.ROWS, self.BANDS), np.float32)
        self.paused = False
        self.speed = 1
        self._acc = 0.0

    def corner(self, v):
        return "II" if self.paused else f"{self.SPEEDS[self.speed] * self.ROWS:.0f}s"

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "멈춤", "暂停")), ("ud", KO_ZH(lang, "빠르기", "速度"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter":
            self.paused = not self.paused
        elif base in ("up", "down"):
            self.speed = max(0, min(len(self.SPEEDS) - 1, self.speed + (-1 if base == "up" else 1)))
        return None

    def tick(self, dt, v):
        if self.paused:
            return
        self._acc += dt
        step = self.SPEEDS[self.speed]
        while self._acc >= step:
            self._acc -= step
            f = self.frame(v)
            row = np.asarray(f.bands if f is not None else np.zeros(self.BANDS), np.float32)[:self.BANDS]
            self.img = np.roll(self.img, 1, axis=0)
            self.img[0] = np.clip(row, 0, 1)

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        big = np.repeat(self.img, 4, axis=1)              # 32 × 4 = 128px
        gfx.paint(fb, 16, 16, big ** 0.8, t)
        for lab, x in (("50", 16), ("500", 56), ("2k", 96), ("8k", 132)):
            _text(self.core, self.fonts, fb, lab, x, 104, small, t.dim)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "지금", "现在"), 2, 16, small, t.accent)


# ── 오실로스코프 ──────────────────────────────────────────────────────

class ScopeApp(AudioScreen):
    """마이크 파형 (올라가며 0을 지나는 곳에 맞춤). ↑↓ 시간 확대, Enter 멈춤."""
    app_id = "scope"
    uses = frozenset({"enter", "up", "down"})
    ZOOMS = (1, 2, 4, 8, 16, 32)          # 한 픽셀 = 샘플 수

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.zoom = 2
        self.frozen = None

    def corner(self, v):
        ms = 140 * self.ZOOMS[self.zoom] / RATE * 1000
        return ("II " if self.frozen is not None else "") + f"{ms:.0f}ms"

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "멈춤", "暂停")), ("ud", tr(lang, "zoom"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter":
            self.frozen = None if self.frozen is not None else self.samples(8192)
        elif base in ("up", "down"):
            self.zoom = max(0, min(len(self.ZOOMS) - 1, self.zoom + (1 if base == "up" else -1)))
        return None

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        x = self.frozen if self.frozen is not None else self.samples(8192)
        if x is None:
            self.no_sound(fb, v)
            return
        z = self.ZOOMS[self.zoom]
        n = 140 * z
        x0, y0, h = 10, 20, 80
        mid = y0 + h // 2
        for gx in range(x0, x0 + 141, 35):
            self.core.fill_rect(fb, gx, y0, 1, h, t.dim)
        self.core.fill_rect(fb, x0, mid, 140, 1, t.dim)
        seg = x[-(n + 4096):]
        start = 0
        for i in range(1, min(4096, seg.size - n)):
            if seg[i - 1] < 0 <= seg[i]:
                start = i
                break
        w = seg[start:start + n]
        if w.size < n:
            w = x[-n:]
        peak = float(np.max(np.abs(w))) if w.size else 0.0
        gain = 0.9 / peak if peak > 1e-3 else 1.0
        cols = w[:n].reshape(140, z)
        lo = np.clip(mid - (cols.max(axis=1) * gain * h / 2), y0, y0 + h - 1).astype(int)
        hi = np.clip(mid - (cols.min(axis=1) * gain * h / 2), y0, y0 + h - 1).astype(int)
        prev = None
        for i in range(140):
            a, b = lo[i], hi[i]
            if prev is not None:
                a, b = min(a, prev), max(b, prev)
            self.core.fill_rect(fb, x0 + i, a, 1, max(1, b - a + 1), t.accent)
            prev = (lo[i] + hi[i]) // 2
        db = 20 * math.log10(max(peak, 1e-6))
        f = self.frame(v)
        hz = f"{f.hz_display:.0f}Hz" if f is not None and f.hz_display else ""
        _text(self.core, self.fonts, fb, f"{db:.0f}dBFS ×{gain:.1f}", x0, 103, small, t.dim)
        _text(self.core, self.fonts, fb, hz, 150, 103, small, t.fg, "right")


# ── VU 미터 ───────────────────────────────────────────────────────────

class VuApp(AudioScreen):
    """옛날 바늘 VU 미터 (0VU = -18dBFS). 빨간 칸에 닿으면 피크 등이 켜진다."""
    app_id = "vu"

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.vu = -20.0
        self.peak_at = -99.0
        self.hold = -20.0

    def tick(self, dt, v):
        f = self.frame(v)
        target = (f.level_db + 18.0) if f is not None else -40.0
        k = min(1.0, dt / 0.3)
        self.vu += (target - self.vu) * k
        if target > 0:
            self.peak_at = v.now
        self.hold = max(self.vu, self.hold - dt * 4)

    @staticmethod
    def angle(vu: float) -> float:
        vu = max(-20.0, min(3.0, vu))
        p = (10 ** (vu / 20) - 0.1) / (10 ** (3 / 20) - 0.1)
        return math.radians(-50 + 100 * max(0.0, min(1.0, p)))

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        cx, cy, r = W // 2, 122, 92
        self.core.fill_rect(fb, 6, 16, 148, 96, t.dim)
        self.core.fill_rect(fb, 8, 18, 144, 92, t.bg)
        for mark in (-20, -10, -7, -5, -3, -2, -1, 0, 1, 2, 3):
            a = self.angle(mark)
            x1, y1 = cx + r * math.sin(a), cy - r * math.cos(a)
            x2, y2 = cx + (r - (7 if mark in (-20, -10, -5, 0, 3) else 4)) * math.sin(a), cy - (r - 6) * math.cos(a)
            self.core.line(fb, int(x1), int(y1), int(x2), int(y2), t.accent if mark > 0 else t.fg)
            if mark in (-20, -10, -5, 0, 3):
                lx, ly = cx + (r + 0) * math.sin(a), cy - (r + 9) * math.cos(a)
                _text(self.core, self.fonts, fb, str(mark).replace("-", ""), int(lx), int(ly) - 6, small,
                      t.accent if mark > 0 else t.dim, "center")
        a = self.angle(self.vu)
        r0 = 16                                    # 축은 상자 밑 (보이는 곳부터 그린다)
        self.core.line(fb, int(cx + r0 * math.sin(a)), int(cy - r0 * math.cos(a)), int(cx + (r - 2) * math.sin(a)),
                       int(cy - (r - 2) * math.cos(a)), t.accent)
        a = self.angle(self.hold)
        x, y = int(cx + (r - 10) * math.sin(a)), int(cy - (r - 10) * math.cos(a))
        self.core.fill_rect(fb, x - 1, y - 1, 2, 2, t.fg)
        _text(self.core, self.fonts, fb, "VU", 14, 90, small, t.fg)
        on = v.now - self.peak_at < 0.5
        self.core.fill_rect(fb, 132, 90, 14, 8, t.accent if on else t.dim)
        _text(self.core, self.fonts, fb, "PEAK", 130, 90, small, t.dim, "right")
        if self.frame(v) is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "소리 없음", "无声音"), W // 2, 60, small, t.dim, "center")


# ── 소음계 ────────────────────────────────────────────────────────────

LEVEL_WORDS = ((30, "아주 조용", "非常安静"), (45, "조용함", "安静"), (60, "대화", "交谈"), (75, "시끄러움", "嘈杂"),
               (90, "아주 시끄러움", "非常嘈杂"), (999, "귀 조심!", "注意听力!"))


class NoiseApp(AudioScreen):
    """어림 dB (마이크 dBFS + 보정). ↑↓ 보정, Enter = 최소·최대·평균 다시. 60초 그래프."""
    app_id = "noise"
    uses = frozenset({"up", "down", "enter"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.cal = 100
        self.hist: deque = deque(maxlen=120)
        self._reset()
        self._acc = 0.0
        self.cur = 0.0

    def _reset(self):
        self.lo, self.hi, self.e_sum, self.n = 999.0, 0.0, 0.0, 0

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "보정", "校准")), ("OK", KO_ZH(lang, "다시", "重置"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.cal = max(60, min(130, self.cal + (1 if base == "up" else -1)))
            return Outcome(toast=(KO_ZH(v.lang, "보정", "校准"), f"dBFS + {self.cal}"))
        if base == "enter":
            self._reset()
            self.hist.clear()
        return None

    def tick(self, dt, v):
        f = self.frame(v)
        if f is None:
            return
        db = max(20.0, f.level_db + self.cal)
        self.cur += (db - self.cur) * min(1.0, dt * 4)
        self.lo, self.hi = min(self.lo, db), max(self.hi, db)
        self.e_sum += 10 ** (db / 10)
        self.n += 1
        self._acc += dt
        if self._acc >= 0.5:
            self._acc = 0.0
            self.hist.append(self.cur)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.no_sound(fb, v):
            return
        word = next(KO_ZH(v.lang, ko, zh) for lim, ko, zh in LEVEL_WORDS if self.cur < lim)
        hot = self.cur >= 75
        gfx.big(self, fb, v, f"{self.cur:.0f}", 8, 15, t.accent if hot else t.fg, "left", 33)
        _text(self.core, self.fonts, fb, "dB", 66, 34, ui, t.dim)
        _text(self.core, self.fonts, fb, word, 154, 18, ui, t.accent if hot else t.fg, "right")
        leq = 10 * math.log10(self.e_sum / self.n) if self.n else 0.0
        _text(self.core, self.fonts, fb, f"min {self.lo:.0f} · max {self.hi:.0f} · avg {leq:.0f}", W // 2, 52, small,
              t.dim, "center")
        # 막대
        p = max(0.0, min(1.0, (self.cur - 30) / 80))
        self.core.fill_rect(fb, 6, 66, 148, 5, t.dim)
        self.core.fill_rect(fb, 6, 66, int(148 * p), 5, t.accent if hot else t.fg)
        hist = list(self.hist)
        for i, d in enumerate(hist):
            h = int(max(0.0, min(1.0, (d - 30) / 80)) * 30)
            if h:
                self.core.fill_rect(fb, 154 - len(hist) + i, 106 - h, 1, h, t.accent if d >= 75 else t.fg)
        self.core.fill_rect(fb, 34, 106, 120, 1, t.dim)
        _text(self.core, self.fonts, fb, "60s", 6, 96, small, t.dim)


# ── 음높이 그래프 ─────────────────────────────────────────────────────

class PitchGraphApp(AudioScreen):
    """최근 6초 음높이를 음계 줄 위에. Enter 멈춤."""
    app_id = "pitchgraph"
    uses = frozenset({"enter"})
    N = 136

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.pts: deque = deque(maxlen=self.N)
        self.center = 72.0
        self.paused = False
        self._acc = 0.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "멈춤", "暂停"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter":
            self.paused = not self.paused
        return None

    def tick(self, dt, v):
        if self.paused:
            return
        self._acc += dt
        if self._acc < 6.0 / self.N:
            return
        self._acc = 0.0
        f = self.frame(v)
        m = hz_midi(f.hz_display, self.a4) if (f is not None and f.voiced and f.hz_display) else None
        self.pts.append(m)
        vals = [p for p in self.pts if p is not None]
        if vals:
            self.center += (float(np.median(vals[-30:])) - self.center) * 0.1

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        x0, y0, h = 22, 16, 88
        span = 14.0                                # 반음 수 (위아래 합)
        lo = self.center - span / 2

        def y_of(m):
            return int(y0 + h - (m - lo) / span * h)
        for m in range(int(math.floor(lo)), int(math.ceil(lo + span)) + 1):
            y = y_of(m)
            if y0 <= y < y0 + h and "#" not in NAMES[m % 12]:
                self.core.fill_rect(fb, x0, y, self.N, 1, t.dim)
                _text(self.core, self.fonts, fb, note_label(m), 2, y - 5, small, t.accent if m % 12 == 0 else t.dim)
        prev = None
        for i, m in enumerate(self.pts):
            if m is None:
                prev = None
                continue
            y = max(y0, min(y0 + h - 1, y_of(m)))
            if prev is not None and abs(prev - y) < 20:
                self.core.line(fb, x0 + i - 1, prev, x0 + i, y, t.accent)
            else:
                self.core.fill_rect(fb, x0 + i, y, 1, 2, t.accent)
            prev = y
        last = next((p for p in reversed(self.pts) if p is not None), None)
        if last is not None:
            _text(self.core, self.fonts, fb, f"{note_label(int(round(last)))} {midi_hz(last, self.a4):.0f}Hz", 156, 15,
                  small, t.fg, "right")
        if self.paused:
            _text(self.core, self.fonts, fb, "II", 150, 100, small, t.accent)


# ── 피아노 ────────────────────────────────────────────────────────────

WHITE = (0, 2, 4, 5, 7, 9, 11)
BLACK = {1: 0, 3: 1, 6: 3, 8: 4, 10: 5}      # 반음 → 왼쪽 흰 건반 번호


class PianoApp(AudioScreen):
    """2옥타브 건반. ←→ 건반 고르기, Enter 치기, 숫자 1~8 = 도~높은 도, ↑↓ 옥타브.
    마이크로 들리는 음은 건반에 점으로 보인다."""
    app_id = "piano"
    uses = frozenset({"left", "right", "up", "down", "enter", "digits"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.octave = 4
        self.sel = 0                              # 0~24 반음 (C부터)
        self.hit: dict[int, float] = {}

    def corner(self, v):
        return f"C{self.octave}–C{self.octave + 2}"

    def hints(self, lang):
        return [("lr", KO_ZH(lang, "건반", "琴键")), ("OK", KO_ZH(lang, "치기", "弹")), ("1~8", "")]

    def strike(self, semi: int, v) -> None:
        m = 12 * (self.octave + 1) + semi
        self.play(tones.pluck(midi_hz(m, self.a4), 0.6))
        self.hit[semi] = v.now

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            if self.sel == 0 and not cmd.endswith("rep"):
                return Outcome(pop=True)
            self.sel = max(0, self.sel - 1)
        elif base == "right":
            self.sel = min(24, self.sel + 1)
        elif base in ("up", "down"):
            self.octave = max(1, min(6, self.octave + (1 if base == "up" else -1)))
        elif base == "enter":
            self.strike(self.sel, v)
        elif base.startswith("page") and base[4:].isdigit():
            n = int(base[4:])
            if n < 8:
                semi = (WHITE + (12,))[n]
                self.sel = semi
                self.strike(semi, v)
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        kw, y0, hw, hb = 10, 40, 64, 38
        x0 = (W - 15 * kw) // 2
        f = self.frame(v)
        heard = None
        if f is not None and f.voiced and f.hz_display:
            heard = int(round(hz_midi(f.hz_display, self.a4))) - 12 * (self.octave + 1)
        whites = [s + 12 * o for o in range(2) for s in WHITE] + [24]
        for i, semi in enumerate(whites):
            x = x0 + i * kw
            lit = v.now - self.hit.get(semi, -99) < 0.3
            self.core.fill_rect(fb, x, y0, kw - 1, hw, t.accent if lit else t.fg)
            if semi == self.sel:
                self.core.fill_rect(fb, x + 2, y0 + hw - 8, kw - 5, 5, t.bg)
            if heard == semi:
                self.core.fill_rect(fb, x + 3, y0 + hw - 18, 3, 3, t.bg)
            if semi % 12 == 0:
                _text(self.core, self.fonts, fb, f"C{self.octave + semi // 12}", x + 1, y0 + hw + 1, small, t.dim)
        for o in range(2):
            for semi_b, wi in BLACK.items():
                semi = semi_b + 12 * o
                x = x0 + (wi + 7 * o) * kw + kw - 3
                lit = v.now - self.hit.get(semi, -99) < 0.3
                self.core.fill_rect(fb, x, y0, 6, hb, t.accent if lit else t.bg)
                self.core.fill_rect(fb, x, y0, 1, hb, t.dim)
                if semi == self.sel:
                    self.core.fill_rect(fb, x + 1, y0 + hb - 6, 4, 4, t.fg)
                if heard == semi:
                    self.core.fill_rect(fb, x + 2, y0 + hb - 14, 2, 2, t.fg)
        m = 12 * (self.octave + 1) + self.sel
        name = NAMES[m % 12]
        sol = SOL_KO.get(name, "") if v.lang != "zh" else ""
        _text(self.core, self.fonts, fb, f"{note_label(m)} {sol}", 6, 18, ui, t.fg)
        _text(self.core, self.fonts, fb, f"{midi_hz(m, self.a4):.1f}Hz", 154, 20, small, t.dim, "right")


# ── 되감기 녹음기 ─────────────────────────────────────────────────────

class RecorderApp(AudioScreen):
    """늘 최근 30초를 담아 둔다. ↑↓ 길이(5·10·20·30초), Enter 저장(WAV), → 들어보기, 0 녹음 파일."""
    app_id = "recorder"
    uses = frozenset({"up", "down", "enter", "right", "zero"})
    LENS = (5, 10, 20, 30)

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.len_i = 1
        self.last_saved = ""

    @property
    def rewind(self):
        return getattr(self.svc, "rewind", None) if self.svc is not None else None

    def corner(self, v):
        return f"{self.LENS[self.len_i]}s"

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "길이", "长度")), ("OK", tr(lang, "save")), ("right", KO_ZH(lang, "듣기", "试听")),
                ("0", KO_ZH(lang, "파일", "文件"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        rw = self.rewind
        if base in ("up", "down"):
            self.len_i = max(0, min(len(self.LENS) - 1, self.len_i + (1 if base == "up" else -1)))
            return None
        if base == "zero":
            from .zero_more_apps import ZInboxApp
            REC_DIR.mkdir(parents=True, exist_ok=True)
            scr = ZInboxApp(self.core, self.fonts, self.svc, REC_DIR)
            scr.app_id = "recfiles"
            return Outcome(push=scr)
        if rw is None or rw.filled_s < 0.5:
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "아직 담긴 소리가 없어요", "还没有录到声音")))
        secs = self.LENS[self.len_i]
        if base == "enter":
            path = REC_DIR / f"rec-{datetime.now():%Y%m%d-%H%M%S}.wav"
            try:
                got = rw.save_wav(path, secs)
            except OSError as e:
                return Outcome(toast=(self.title(v.lang), str(e)[:40]))
            self.last_saved = path.name
            return Outcome(toast=(KO_ZH(v.lang, f"{got:.0f}초 저장", f"已保存 {got:.0f} 秒"), f"~/SoundClock/rec/{path.name}"))
        if base == "right":
            from ..sound.rewind import to_48k
            x = rw.last(secs)
            peak = float(np.max(np.abs(x))) if x.size else 0.0
            self.play(to_48k(x) * (0.8 / peak if peak > 1e-4 else 1.0))
            return Outcome(toast=(KO_ZH(v.lang, "듣기", "试听"), KO_ZH(v.lang, f"최근 {secs}초", f"最近 {secs} 秒")))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        rw = self.rewind
        if rw is None:
            self.no_sound(fb, v)
            return
        env = rw.envelope(30, 140)
        secs = self.LENS[self.len_i]
        sel_x = 10 + int(140 * (1 - secs / 30))
        self.core.fill_rect(fb, sel_x, 24, 150 - sel_x, 60, t.dim)
        mid = 54
        for i, e in enumerate(env):
            h = int(min(1.0, float(e) ** 0.5) * 28)
            self.core.fill_rect(fb, 10 + i, mid - h, 1, 2 * h + 1, t.accent if 10 + i >= sel_x else t.fg)
        _text(self.core, self.fonts, fb, "-30s", 10, 86, small, t.dim)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "지금", "现在"), 150, 86, small, t.dim, "right")
        rec = int(v.now * 2) % 2 == 0
        self.core.fill_rect(fb, 6, 15, 7, 7, t.accent if rec else t.dim)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"담는 중 {rw.filled_s:.0f}s", f"缓存中 {rw.filled_s:.0f}s"), 16, 14,
              small, t.fg)
        if self.last_saved:
            _text(self.core, self.fonts, fb, self.last_saved[-24:], W // 2, 100, small, t.dim, "center")


# ── 따라 부르기 ───────────────────────────────────────────────────────

SONGS = (
    ("작은 별", "小星星", "C C G G A A G F F E E D D C"),
    ("도레미 음계", "音阶", "C D E F G A B C5 C5 B A G F E D C"),
    ("학교 종", "上课铃", "G G A A G G E G G E E D"),
    ("나비야", "蝴蝶", "G E E F D D C D E F G G G"),
    ("생일 축하", "生日快乐", "G G A G C5 B G G A G D5 C5"),
)


def parse_song(text: str) -> list[int]:
    """'C D E C5' → MIDI (기본 4옥타브)."""
    out = []
    for tok in text.split():
        name, octave = (tok[:-1], int(tok[-1])) if tok[-1].isdigit() else (tok, 4)
        out.append(12 * (octave + 1) + NAMES.index(name))
    return out


class SingAlongApp(AudioScreen):
    """노래 음을 하나씩 따라 부른다 (옥타브는 상관없이 같은 음이름 ±50 cent를 0.4초).
    ↑↓ 노래, Enter 처음부터, → 지금 음 들려주기."""
    app_id = "singalong"
    uses = frozenset({"up", "down", "enter", "right"})
    HOLD_S = 0.4

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.song = 0
        self._start()

    def _start(self):
        self.notes = parse_song(SONGS[self.song][2])
        self.i = 0
        self.held = 0.0
        self.tries = 0.0
        self.started = None
        self.done_at = None
        self.ok_flash = -99.0
        self.cents = 0.0

    def corner(self, v):
        return f"{min(self.i, len(self.notes))}/{len(self.notes)}"

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "노래", "歌曲")), ("OK", KO_ZH(lang, "처음", "重来")), ("right", KO_ZH(lang, "들려줘", "示范"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.song = (self.song + (1 if base == "down" else -1)) % len(SONGS)
            self._start()
            ko, zh, _ = SONGS[self.song]
            return Outcome(toast=(KO_ZH(v.lang, "노래", "歌曲"), KO_ZH(v.lang, ko, zh)))
        if base == "enter":
            self._start()
        elif base == "right" and self.i < len(self.notes):
            self.play(tones.pluck(midi_hz(self.notes[self.i], self.a4), 0.7))
        return None

    def tick(self, dt, v):
        if self.i >= len(self.notes):
            return
        f = self.frame(v)
        if f is None or not f.voiced or not f.hz_display:
            self.held = max(0.0, self.held - dt)
            return
        if self.started is None:
            self.started = v.now
        self.tries += dt
        m = hz_midi(f.hz_display, self.a4)
        want = self.notes[self.i]
        diff = ((m - want + 6) % 12) - 6            # 옥타브 무시
        self.cents = diff * 100
        if abs(diff) <= 0.5:
            self.held += dt
            if self.held >= self.HOLD_S:
                self.i += 1
                self.held = 0.0
                self.ok_flash = v.now
                if self.i >= len(self.notes):
                    self.done_at = v.now
        else:
            self.held = max(0.0, self.held - dt * 0.5)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        ko, zh, _ = SONGS[self.song]
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, ko, zh), 6, 15, small, t.dim)
        if self.i >= len(self.notes):
            secs = (self.done_at or v.now) - (self.started or v.now)
            gfx.big(self, fb, v, KO_ZH(v.lang, "끝!", "完成!"), W // 2, 34, t.accent, "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"{secs:.0f}초 걸렸어요", f"用时 {secs:.0f} 秒"), W // 2, 66,
                  ui, t.fg, "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "OK = 다시", "OK = 再来"), W // 2, 86, small, t.dim, "center")
            return
        want = self.notes[self.i]
        name = NAMES[want % 12]
        label = SOL_KO.get(name, name) if v.lang != "zh" else name
        hot = v.now - self.ok_flash < 0.3
        gfx.big(self, fb, v, label, W // 2, 26, t.accent if hot else t.fg, "center", 33)
        _text(self.core, self.fonts, fb, note_label(want), W // 2 + 34, 44, small, t.dim)
        # 붙잡는 진행
        p = min(1.0, self.held / self.HOLD_S)
        self.core.fill_rect(fb, 30, 64, 100, 5, t.dim)
        self.core.fill_rect(fb, 30, 64, int(100 * p), 5, t.accent)
        f = self.frame(v)
        if f is not None and f.voiced:
            c = max(-100.0, min(100.0, self.cents))
            x = 80 + int(c / 100 * 48)
            self.core.fill_rect(fb, x - 1, 58, 3, 5, t.fg)
        # 다음 음들
        nxt = self.notes[self.i + 1:self.i + 8]
        for k, m in enumerate(nxt):
            nm = NAMES[m % 12]
            _text(self.core, self.fonts, fb, SOL_KO.get(nm, nm) if v.lang != "zh" else nm, 14 + k * 20, 80, small,
                  t.fg if k == 0 else t.dim)
        done = self.i / len(self.notes)
        self.core.fill_rect(fb, 6, 100, 148, 3, t.dim)
        self.core.fill_rect(fb, 6, 100, int(148 * done), 3, t.fg)


FACTORIES = {"tuner": TunerApp, "chord": ChordApp, "bpm": BpmApp, "spectrogram": SpectrogramApp, "scope": ScopeApp,
             "vu": VuApp, "noise": NoiseApp, "pitchgraph": PitchGraphApp, "piano": PianoApp, "recorder": RecorderApp,
             "singalong": SingAlongApp}
