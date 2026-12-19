"""하드웨어 없이 정해진 소리와 키 입력으로 앱을 돌려 LCD 프레임 PNG를 만든다 (결정적, 스레드 없음).

0~1초 무음 → 1~4초 C6(1046.5Hz, 5Hz 비브라토 ±15cent) → 4~5초 무음 → 5~6초 440→880Hz 미끄러짐 → 6~8초 무음.
키: 6.0초 LCD 조작 모드, 6.2초 →, 6.6초 →, 7.0초 ↑(테마 변경), 7.3초 숫자 5(설정), 7.6초 ↓, 7.8초 Enter.
"""
from __future__ import annotations

import math
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PIL import Image

from .analysis import Analyzer, RingBuffer
from .app import App
from .config import Config, State
from .notecmd import Trigger
from .render.core import load_core
from .render.pages import H, W
from .render.text import FontBank

RATE = 48000
FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
KEY_SCRIPT = ((6.0, "toggle"), (6.2, "right"), (6.6, "right"), (7.0, "up"),
              (7.3, "page4"), (7.6, "down"), (7.8, "enter"))
SIM_WALL = datetime(2026, 12, 12, 15, 5, 0)
SHEET_COLS = 12


def synth(seconds: float, rate: int = RATE) -> np.ndarray:
    n = int(round(seconds * rate))
    t = np.arange(n) / rate
    f = np.zeros(n)
    amp = np.zeros(n)
    tone = (t >= 1.0) & (t < 4.0)
    f[tone] = 1046.5 * 2.0 ** (15 / 1200 * np.sin(2 * math.pi * 5.0 * t[tone]))
    amp[tone] = 0.4
    glide = (t >= 5.0) & (t < 6.0)
    f[glide] = 440.0 * 2.0 ** (t[glide] - 5.0)
    amp[glide] = 0.4
    phase = 2 * math.pi * np.cumsum(f) / rate
    noise = np.random.default_rng(12345).standard_normal(n) * 0.0005     # 조용한 방 소음
    return (amp * np.sin(phase) + noise).astype(np.float32)


class _SimAudio:
    def __init__(self):
        self.buf = RingBuffer(RATE * 2)
        self.last_audio_at = 0.0
        self.status = "ok"

    def restart(self):
        pass

    def start(self):
        pass

    def stop(self):
        pass


class _Null:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **kw: self.calls.append((name, a))


def to_image(fb: np.ndarray) -> Image.Image:
    v = fb.astype(np.uint32)
    rgb = np.stack([((v >> 11) & 31) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31], axis=-1)
    return Image.fromarray(rgb.astype(np.uint8))


def contact_sheet(images: list[Image.Image], cols: int = SHEET_COLS, gap: int = 4) -> Image.Image:
    rows = max(1, math.ceil(len(images) / cols))
    sheet = Image.new("RGB", (cols * (W + gap) + gap, rows * (H + gap) + gap), (40, 40, 40))
    for i, im in enumerate(images):
        sheet.paste(im, (gap + (i % cols) * (W + gap), gap + (i // cols) * (H + gap)))
    return sheet


def run_sim(out_dir: Path, seconds: float = 8.0, fps: int = 10, core=None) -> list[Trigger]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("frame_*.png"):
        old.unlink()
    core = core or load_core("c")
    now = [0.0]
    cfg = Config()
    state = State.from_config(cfg)
    audio = _SimAudio()
    triggers: list[Trigger] = []
    with tempfile.TemporaryDirectory() as tmp:
        app = App(cfg, state, Path(tmp) / "state.json", display=_Null(), audio=audio, keyboard=None, vk=_Null(),
                  notifier=_Null(), core=core, fonts=FontBank(FONTS_DIR), clock=lambda: now[0],
                  wall=lambda: SIM_WALL + timedelta(seconds=now[0]))
        x = synth(seconds)
        hop = Analyzer.HOP
        pos, last_t = 0, 0.0
        keys = list(KEY_SCRIPT)
        thumbs = []
        for k in range(1, int(round(seconds * fps)) + 1):
            t_frame = k / fps
            while pos + hop <= len(x) and (pos + hop) / RATE <= t_frame + 1e-9:
                audio.buf.write(x[pos:pos + hop])
                pos += hop
                now[0] = audio.last_audio_at = pos / RATE
                trig = app.analysis_step(now[0], now[0] - last_t)
                last_t = now[0]
                if trig is not None:
                    triggers.append(trig)
            while keys and keys[0][0] <= t_frame + 1e-9:
                kt, cmd = keys.pop(0)
                now[0] = kt
                app.handle_lcd_command(cmd, kt)
            now[0] = t_frame
            img = to_image(app.render_step(t_frame))
            img.resize((W * 3, H * 3), Image.NEAREST).save(out / f"frame_{k:04d}.png")
            thumbs.append(img)
    contact_sheet(thumbs).save(out / "sheet.png")
    return triggers
