import pytest

from soundclock.config import LcdConfig
from soundclock.hw.st7735 import H, W, ST7735S, test_pattern_fb as make_pattern
from soundclock.render.core import load_core, rgb565


class FakePins:
    def __init__(self, log):
        self.log = log

    def dc(self, v):
        self.log.append(("dc", bool(v)))

    def rst(self, v):
        self.log.append(("rst", bool(v)))

    def bl(self, v):
        self.log.append(("bl", bool(v)))


class FakeSpi:
    """(DC 레벨, 보낸 바이트)를 기록한다."""

    def __init__(self, log):
        self.log = log

    def write(self, data):
        dc = next((v for k, v in reversed(self.log) if k == "dc"), None)
        self.log.append((dc, bytes(data)))


def cmds(log):
    return [b[0] for dc, b in log if dc is False]


def data_after(log, cmd):
    """그 명령 바로 다음의 DC=high 데이터 (마지막으로 보낸 것)."""
    spi = [(dc, b) for dc, b in log if dc in (True, False)]
    idx = max(i for i, (dc, b) in enumerate(spi) if dc is False and b == bytes([cmd]))
    nxt = spi[idx + 1]
    return nxt[1] if nxt[0] is True else None


def make(log, **kw):
    return ST7735S(FakeSpi(log), FakePins(log), LcdConfig(**kw), sleep=lambda s: None)


def test_init_sequence_order_and_values():
    log = []
    make(log).init()
    assert cmds(log)[:3] == [0x01, 0x11, 0xB1] and cmds(log)[-2:] == [0x13, 0x29]
    assert data_after(log, 0x36) == b"\xA0" and data_after(log, 0x3A) == b"\x05" and 0x20 in cmds(log)
    assert data_after(log, 0xB3) == bytes([0x01, 0x2C, 0x2D, 0x01, 0x2C, 0x2D]) and len(data_after(log, 0xE0)) == 16


def test_reset_pulse_and_waits_before_commands():
    log, waits = [], []
    d = ST7735S(FakeSpi(log), FakePins(log), LcdConfig(), sleep=waits.append)
    d.init()
    assert log[:2] == [("rst", False), ("rst", True)]
    assert waits[:4] == [0.01, 0.12, 0.15, 0.12] and waits[-2:] == [0.01, 0.1]


@pytest.mark.parametrize("rot,bgr,inv,mad,invcmd", [(0, False, False, 0xA0, 0x20), (180, True, True, 0x68, 0x21)])
def test_madctl_and_invert(rot, bgr, inv, mad, invcmd):
    log = []
    make(log, rotation=rot, bgr=bgr, invert=inv).init()
    assert data_after(log, 0x36) == bytes([mad]) and invcmd in cmds(log)


def test_show_window_offsets_and_data():
    log = []
    d = make(log, x_offset=1, y_offset=2)
    d.show(bytes(40960))
    assert data_after(log, 0x2A) == bytes([0, 1, 0, 160]) and data_after(log, 0x2B) == bytes([0, 2, 0, 129])
    dc, data = log[-1]
    assert dc is True and len(data) == 40960 and cmds(log)[-1] == 0x2C
    n = len(log)
    with pytest.raises(ValueError):
        d.show(b"\x00")
    assert len(log) == n                       # 잘못된 길이면 아무것도 안 보냄


def test_backlight_pin_toggles_when_wired():
    log = []
    d = make(log, pin_bl=18)
    d.backlight(False)
    d.backlight(True)
    assert log == [("bl", False), ("bl", True)]


def test_unwired_backlight_blanks_the_screen_instead():
    log = []
    d = make(log)                                        # 기본: BL을 3.3V에 바로 (GB CAM 배선)
    d.backlight(False)
    d.show(b"\xff" * 40960)
    assert log[-1] == (True, bytes(40960)) and not any(k == "bl" for k, _ in log)
    d.backlight(True)
    d.show(b"\xff" * 40960)
    assert log[-1] == (True, b"\xff" * 40960)


def test_gpio_pins_skip_unwired_backlight(monkeypatch):
    import sys
    import types
    made = []

    class FakeDOD:
        def __init__(self, pin, initial_value=False):
            made.append(pin)
            self.value = initial_value

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "gpiozero", types.SimpleNamespace(DigitalOutputDevice=FakeDOD))
    from soundclock.hw.st7735 import _GpioPins
    pins = _GpioPins(LcdConfig())
    assert made == [25, 24]
    pins.bl(False)                                       # 연결 안 됐으면 아무 일도 안 함
    pins.close()


def test_pattern_has_red_corner():
    fb = make_pattern(load_core("numpy"))
    assert fb.shape == (H, W) and fb[1, 1] == rgb565(255, 0, 0) and fb[0, 80] == 0xFFFF
    assert fb[60, 30] == rgb565(255, 255, 0) and fb[60, 150] == 0 and fb[4, 4] == rgb565(255, 0, 0)
    assert fb[5, 5] == 0xFFFF                   # 표시는 4×4


def test_show_clamps_negative_offsets():
    log = []
    d = make(log, x_offset=-2, y_offset=-1)            # 검증을 거치지 않고 들어온 값이어도
    d.show(bytes(40960))
    assert data_after(log, 0x2A) == bytes([0, 0, 0, 159]) and data_after(log, 0x2B) == bytes([0, 0, 0, 127])
