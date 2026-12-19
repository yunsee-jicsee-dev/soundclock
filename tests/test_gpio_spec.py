import tomllib

import pytest

from soundclock.config import LcdConfig, State, load_config, load_state, save_state
from soundclock.gpio.spec import locked_pins, parse_gpio, parse_value, value_ok


def _gpio(text: str, lcd=LcdConfig()):
    warns: list[str] = []
    cfg = parse_gpio(tomllib.loads(text), lcd, warns)
    return cfg, warns


def test_locked_pins_follow_lcd_wiring():
    lk = locked_pins(LcdConfig())
    assert set(lk) == {0, 1, 7, 8, 9, 10, 11, 23, 24, 25}
    lk = locked_pins(LcdConfig(spi_bus=1, pin_bl=18, pin_dc=5, pin_rst=6))
    assert {16, 17, 18, 19, 20, 21, 5, 6} <= set(lk) and 7 not in lk and lk[16] == "SPI1 CE2"


def test_pins_are_parsed_and_bad_ones_dropped_alone():
    cfg, warns = _gpio("""
[gpio.pins.lamp]
pin = 17
label = "전등"
watts = 9
[gpio.pins.door]
pin = 27
mode = "in"
pull = "down"
[gpio.pins.lcd]
pin = 25
[gpio.pins.twin]
pin = 17
[gpio.pins.Bad]
pin = 5
[gpio.pins.far]
pin = 30
[gpio.pins.arm]
pin = 12
mode = "servo"
min_us = 2600
max_us = 900
[gpio.pins.fl]
pin = 22
mode = "in"
follow = "level"
""")
    names = [p.name for p in cfg.pins]
    assert names == ["lamp", "door", "arm", "fl"]
    lamp = cfg.pin("lamp")
    assert lamp.title == "전등" and lamp.watts == 9.0 and isinstance(lamp.watts, float)
    assert cfg.pin("door").pull == "down" and not cfg.pin("door").is_output
    assert (cfg.pin("arm").min_us, cfg.pin("arm").max_us) == (500, 2500)
    assert cfg.pin("fl").follow == ""
    text = "\n".join(warns)
    assert "LCD DC" in text and "이미 'lamp'" in text and "2~27 밖" in text and "이름은" in text


def test_buttons_take_their_pins_first_and_fan_and_scenes_check_names():
    cfg, warns = _gpio("""
[buttons]
up = 5
ok = 6
back = 25
[gpio.pins.led]
pin = 5
[gpio.pins.fan]
pin = 13
mode = "pwm"
[gpio.pins.door]
pin = 26
mode = "in"
[fan]
pin = "fan"
on_c = 55
off_c = 45
[scene.movie]
label = "영화"
pins = { fan = "30%", door = "on", ghost = "off", "zero.desk" = "off" }
fade_s = 2
""")
    assert cfg.buttons.pins() == {"up": 5, "ok": 6}
    assert cfg.pin("led") is None and cfg.pin("fan").mode == "pwm"
    assert (cfg.fan.pin, cfg.fan.on_c, cfg.fan.off_c) == ("fan", 55.0, 45.0)
    sc = cfg.scene("movie")
    assert sc.title == "영화" and sc.pins == (("fan", "30%"),) and sc.fade_s == 2.0
    text = "\n".join(warns)
    assert "buttons.back" in text and "버튼 up" in text and "ghost" in text and "LCD 장면에서" in text


def test_fan_needs_output_pin_and_hysteresis():
    cfg, warns = _gpio("""
[gpio.pins.door]
pin = 26
mode = "in"
[fan]
pin = "door"
on_c = 50
off_c = 60
""")
    assert cfg.fan.pin == "" and (cfg.fan.on_c, cfg.fan.off_c) == (60.0, 50.0)
    assert len(warns) == 2


@pytest.mark.parametrize("text,want", [
    ("on", ("on", 1.0)), ("OFF", ("off", 0.0)), ("toggle", ("toggle", 0.0)),
    ("40%", ("pct", 0.4)), ("-30deg", ("deg", -30.0)), ("90°", ("deg", 90.0)),
    ("pulse", ("pulse", 200.0)), ("pulse:50", ("pulse", 50.0)),
])
def test_parse_value(text, want):
    assert parse_value(text) == want


@pytest.mark.parametrize("text", ["101%", "91deg", "pulse:5", "maybe", "", 3])
def test_parse_value_rejects(text):
    with pytest.raises(ValueError):
        parse_value(text)


def test_value_ok_by_mode():
    assert value_ok("pwm", "pct") and not value_ok("out", "pct")
    assert value_ok("servo", "deg") and not value_ok("servo", "toggle")
    assert not value_ok("in", "on") and not value_ok("count", "off")


def test_config_ui_favorites_and_default_file_touches_no_pins(tmp_path):
    p = tmp_path / "config.toml"
    cfg, warns = load_config(p)            # 기본 파일을 만든다
    cfg, warns = load_config(p)
    assert warns == [] and cfg.gpio.pins == () and cfg.gpio.enabled
    assert cfg.ui.favorites == ("home", "freq", "spectrum", "eye", "settings", "alarm", "timer", "pins", "binds")
    p.write_text('[ui]\nfavorites = ["tuner", "pins"]\nidle_home_s = 10\n[gpio.pins.x]\npin = 4\n',
                 encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.ui.favorites == ("home", "tuner", "pins") and cfg.ui.idle_home_s == 10.0
    assert cfg.gpio.pin("x").pin == 4 and any("1-Wire" in w for w in warns)
    p.write_text('[ui]\nfavorites = ["nope"]\n', encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.ui.favorites[0] == "home" and len(warns) == 1


def test_state_new_fields_and_schedule_sanitising(tmp_path, ):
    cfg, _ = load_config(tmp_path / "c.toml")
    path = tmp_path / "state.json"
    good = {"hh": 7, "mm": 30, "days": [True] * 7, "target": "lamp", "action": "on", "enabled": True}
    s = State(theme=6, page=8, fan_mode="on", schedules=[good, {"hh": 99}], pinlog_on=False)
    save_state(s, path)
    t = load_state(path, cfg)
    assert (t.theme, t.page, t.fan_mode, t.pinlog_on) == (6, 8, "on", False)
    assert t.schedules == [good]
    path.write_text('{"theme": 7, "page": 9, "fan_mode": "max"}', encoding="utf-8")
    t = load_state(path, cfg)
    assert (t.theme, t.page, t.fan_mode) == (0, 0, "auto")
