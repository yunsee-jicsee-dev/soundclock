from soundclock.config import LcdConfig
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.fan import FanService, read_cpu_temp
from soundclock.gpio.manager import GpioManager
from soundclock.gpio.pinmap import BCM_TO_PHYS, POWER, ascii_pinout, header
from soundclock.gpio.spec import FanConfig, GpioConfig, PinSpec, locked_pins


def test_header_covers_40_pins_and_all_28_gpios():
    rows = header()
    assert [r.phys for r in rows] == list(range(1, 41))
    assert sorted(r.bcm for r in rows if r.bcm >= 0) == list(range(28))
    assert sum(1 for r in rows if r.kind == "GND") == 8 and POWER[1] == POWER[17] == "3V3"
    assert BCM_TO_PHYS[17] == 11 and BCM_TO_PHYS[25] == 22 and BCM_TO_PHYS[21] == 40


def test_ascii_pinout_marks_locked_named_and_levels():
    text = ascii_pinout(locked_pins(LcdConfig()), {17: "lamp"}, {17: True, 27: False})
    lines = text.splitlines()
    assert len(lines) == 20
    assert "lamp GPIO17 ●" in lines[5] and "[LCD DC]" in lines[10] and "○ GPIO27" not in lines[6]
    assert "3V3" in lines[0] and "5V" in lines[0]


def _fan(mode_spec="out", temps=(55.0,), mode="auto"):
    temps = list(temps)
    m = GpioManager(GpioConfig(pins=(PinSpec("fan", 13, mode=mode_spec),)), FakeBackend(),
                    clock=lambda: 0.0)
    f = FanService(m, FanConfig(pin="fan", on_c=60, off_c=50), mode, read_temp=lambda: temps.pop(0))
    return m, f


def test_fan_hysteresis_on_out_pin():
    m, f = _fan(temps=[55, 61, 55, 49])
    seen = []
    for i in range(4):
        f.tick(i * 2.0)
        seen.append(m.is_on("fan"))
    assert seen == [False, True, True, False]


def test_fan_pwm_ramp_and_forced_modes():
    m, f = _fan("pwm", temps=[60, 67.5, 80, 20, 20])
    f.tick(0)
    assert m.value("fan") == "50%"
    f.tick(2)
    assert m.value("fan") == "75%"
    f.tick(4)
    assert m.value("fan") == "100%"
    f.set_mode("off", 6)
    assert not m.is_on("fan")
    f.set_mode("on", 8)
    assert m.value("fan") == "100%"


def test_fan_waits_two_seconds_and_handles_missing_sensor(tmp_path):
    m, f = _fan(temps=[70, 70])
    f.tick(0)
    f.tick(1)          # 2초가 안 지남 → 온도를 다시 읽지 않는다
    assert m.is_on("fan")
    assert read_cpu_temp(tmp_path / "nope") is None
    (tmp_path / "t").write_text("48312\n")
    assert read_cpu_temp(tmp_path / "t") == 48.312
    assert not FanService(m, FanConfig(pin=""), "auto").enabled
