"""ST7735S 160×128 SPI LCD 드라이버 (가로, RGB565 빅엔디언)."""
from __future__ import annotations

import time
from typing import Callable, Protocol

import numpy as np

from ..config import LcdConfig
from ..render.core import rgb565

W, H = 160, 128
FRAME_BYTES = W * H * 2

# (명령, 데이터, 보낸 뒤 대기 ms). 반전·MADCTL은 설정에 따라 끼워 넣는다.
_INIT_HEAD = (
    (0x01, b"", 150), (0x11, b"", 120),
    (0xB1, bytes([0x01, 0x2C, 0x2D]), 0), (0xB2, bytes([0x01, 0x2C, 0x2D]), 0),
    (0xB3, bytes([0x01, 0x2C, 0x2D, 0x01, 0x2C, 0x2D]), 0), (0xB4, bytes([0x07]), 0),
    (0xC0, bytes([0xA2, 0x02, 0x84]), 0), (0xC1, bytes([0xC5]), 0), (0xC2, bytes([0x0A, 0x00]), 0),
    (0xC3, bytes([0x8A, 0x2A]), 0), (0xC4, bytes([0x8A, 0xEE]), 0), (0xC5, bytes([0x0E]), 0),
)
_INIT_TAIL = (
    (0x3A, bytes([0x05]), 0),
    (0xE0, bytes([0x02, 0x1C, 0x07, 0x12, 0x37, 0x32, 0x29, 0x2D, 0x29, 0x25, 0x2B, 0x39, 0x00, 0x01, 0x03, 0x10]), 0),
    (0xE1, bytes([0x03, 0x1D, 0x07, 0x06, 0x2E, 0x2C, 0x29, 0x2D, 0x2E, 0x2E, 0x37, 0x3F, 0x00, 0x00, 0x02, 0x10]), 0),
    (0x13, b"", 10), (0x29, b"", 100),
)


class SpiBus(Protocol):
    def write(self, data: bytes) -> None: ...


class Pins(Protocol):
    def dc(self, v: bool) -> None: ...
    def rst(self, v: bool) -> None: ...
    def bl(self, v: bool) -> None: ...


def madctl(cfg: LcdConfig) -> int:
    return (0xA0 if cfg.rotation == 0 else 0x60) | (0x08 if cfg.bgr else 0x00)


class ST7735S:
    def __init__(self, spi: SpiBus, pins: Pins, cfg: LcdConfig, sleep: Callable[[float], None] = time.sleep):
        self.spi, self.pins, self.cfg, self.sleep = spi, pins, cfg, sleep
        self._blank = False          # 백라이트 핀이 없을 때 "꺼짐" = 검은 화면

    def _cmd(self, cmd: int, data: bytes = b"", wait_ms: int = 0) -> None:
        self.pins.dc(False)
        self.spi.write(bytes([cmd]))
        if data:
            self.pins.dc(True)
            self.spi.write(data)
        if wait_ms:
            self.sleep(wait_ms / 1000)

    def init(self) -> None:
        self.pins.rst(False)
        self.sleep(0.01)
        self.pins.rst(True)
        self.sleep(0.12)
        for c in _INIT_HEAD:
            self._cmd(*c)
        self._cmd(0x21 if self.cfg.invert else 0x20)
        self._cmd(0x36, bytes([madctl(self.cfg)]))
        for c in _INIT_TAIL:
            self._cmd(*c)

    def show(self, frame_be: bytes) -> None:
        if len(frame_be) != FRAME_BYTES:
            raise ValueError(f"프레임은 {FRAME_BYTES}바이트여야 해요 (받은 것: {len(frame_be)})")
        x0, y0 = max(0, self.cfg.x_offset), max(0, self.cfg.y_offset)   # 컨트롤러 주소는 음수가 없음
        x1, y1 = x0 + W - 1, y0 + H - 1
        self._cmd(0x2A, bytes([x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF]))
        self._cmd(0x2B, bytes([y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF]))
        self._cmd(0x2C)
        self.pins.dc(True)
        self.spi.write(bytes(FRAME_BYTES) if self._blank else frame_be)

    def backlight(self, on: bool) -> None:
        if self.cfg.pin_bl >= 0:
            self.pins.bl(bool(on))
        else:                        # BL이 3.3V에 바로 연결됨: 끌 수 없으니 화면을 검게
            self._blank = not on


def test_pattern_fb(core) -> np.ndarray:
    """배선 확인용: 세로 색 막대 8개 → 1px 흰 테두리 → 왼쪽 위 4×4 빨간 표시(회전·오프셋 확인)."""
    fb = np.zeros((H, W), np.uint16)
    colors = ((255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
              (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0))
    for i, c in enumerate(colors):
        core.fill_rect(fb, i * 20, 0, 20, H, rgb565(*c))
    white = rgb565(255, 255, 255)
    core.fill_rect(fb, 0, 0, W, 1, white)
    core.fill_rect(fb, 0, H - 1, W, 1, white)
    core.fill_rect(fb, 0, 0, 1, H, white)
    core.fill_rect(fb, W - 1, 0, 1, H, white)
    core.fill_rect(fb, 1, 1, 4, 4, rgb565(255, 0, 0))
    return fb


# ── 실제 하드웨어 ──────────────────────────────────────────────────────
class _CoreSpi:
    """liblcdcore의 lc_spi_* (GIL을 풀고 4096바이트씩 보냄)."""

    def __init__(self, core, cfg: LcdConfig):
        self.core, self.hz = core, cfg.spi_hz
        self.fd = core.spi_open(f"/dev/spidev{cfg.spi_bus}.{cfg.spi_cs}", cfg.spi_hz)

    def write(self, data: bytes) -> None:
        self.core.spi_write(self.fd, data, self.hz)

    def close(self) -> None:
        self.core.spi_close(self.fd)


class _SpidevSpi:
    def __init__(self, cfg: LcdConfig):
        import spidev
        self.dev = spidev.SpiDev()
        self.dev.open(cfg.spi_bus, cfg.spi_cs)
        self.dev.max_speed_hz = cfg.spi_hz
        self.dev.mode = 0

    def write(self, data: bytes) -> None:
        self.dev.writebytes2(data)

    def close(self) -> None:
        self.dev.close()


class _GpioPins:
    def __init__(self, cfg: LcdConfig):
        from gpiozero import DigitalOutputDevice
        self._dc = DigitalOutputDevice(cfg.pin_dc)
        self._rst = DigitalOutputDevice(cfg.pin_rst, initial_value=True)
        self._bl = DigitalOutputDevice(cfg.pin_bl, initial_value=False) if cfg.pin_bl >= 0 else None

    def dc(self, v: bool) -> None:
        self._dc.value = bool(v)

    def rst(self, v: bool) -> None:
        self._rst.value = bool(v)

    def bl(self, v: bool) -> None:
        if self._bl is not None:
            self._bl.value = bool(v)

    def close(self) -> None:
        for d in (self._dc, self._rst, self._bl):
            if d is not None:
                d.close()


def open_display(cfg: LcdConfig, core) -> ST7735S:
    """실제 LCD를 열고 초기화한 뒤 백라이트를 켠다. 실패하면 OSError/ImportError 등을 그대로 올린다."""
    spi = _CoreSpi(core, cfg) if getattr(core, "name", "") == "c" else _SpidevSpi(cfg)
    try:
        pins = _GpioPins(cfg)
    except Exception:
        spi.close()
        raise
    display = ST7735S(spi, pins, cfg)
    display.init()
    display.backlight(True)
    return display
