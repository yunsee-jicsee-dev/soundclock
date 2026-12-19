from soundclock.config import Config, State, load_config, load_state, save_state


def test_missing_config_writes_default(tmp_path):
    p = tmp_path / "c" / "config.toml"
    cfg, warns = load_config(p)
    assert p.exists() and "[notes.keys]" in p.read_text()
    assert cfg.lcd.spi_hz == 24_000_000 and cfg.notes.keys["C"] == "F13" and warns == []


def test_default_file_round_trips(tmp_path):
    p = tmp_path / "config.toml"
    load_config(p)
    cfg, warns = load_config(p)
    assert warns == [] and cfg == Config()


def test_overrides_parsed(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[lcd]\nspi_hz = 16000000\nrotation = 180\n[notes.keys]\nC = "F19"\n'
                 '[notes.run]\nC = ["chromium"]\n[ui]\nclock_24h = false\n')
    cfg, warns = load_config(p)
    assert warns == [] and (cfg.lcd.spi_hz, cfg.lcd.rotation) == (16_000_000, 180)
    assert cfg.notes.keys["C"] == "F19" and cfg.notes.keys["D"] == "F14"     # 덮어쓴 음만 바뀜
    assert cfg.notes.run == {"C": ["chromium"]} and cfg.ui.clock_24h is False


def test_invalid_values_fall_back_with_warning(tmp_path):   # Review Focus 3
    p = tmp_path / "config.toml"
    p.write_text('[lcd]\nfps = "fast"\nrotation = 45\n[audio]\nsource = "radio"\n'
                 '[notes.keys]\nH = "F13"\nC = "F99"\n[ui]\ntoggle_keys = ["scroll"]\n[bogus]\nx = 1\n')
    cfg, warns = load_config(p)
    assert (cfg.lcd.fps, cfg.lcd.rotation, cfg.audio.source) == (30, 0, "mic")
    assert "H" not in cfg.notes.keys and cfg.notes.keys["C"] == "F13"
    assert cfg.ui.toggle_keys == ("KEY_SCROLLLOCK", "KEY_PAUSE")
    assert len(warns) >= 6


def test_f20_to_f23_allowed_with_warning(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[notes.keys]\nG = "F20"\n')
    cfg, warns = load_config(p)
    assert cfg.notes.keys["G"] == "F20" and len(warns) == 1


def test_bool_is_not_accepted_as_number(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[lcd]\nfps = true\n')
    cfg, warns = load_config(p)
    assert cfg.lcd.fps == 30 and len(warns) == 1


def test_unparseable_toml_returns_defaults(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[lcd\nfps=")
    cfg, warns = load_config(p)
    assert cfg == Config() and len(warns) == 1


def test_state_roundtrip_and_corrupt(tmp_path):
    cfg = Config()
    p = tmp_path / "s" / "state.json"
    s = State.from_config(cfg)
    s.theme = 2
    s.notes_enabled = False
    save_state(s, p)
    assert load_state(p, cfg) == s and not list(p.parent.glob("*.tmp"))
    p.write_text("{nope")
    assert load_state(p, cfg) == State.from_config(cfg)


def test_state_from_config_uses_config_defaults(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[audio]\nsource = "desktop"\n[notes]\nenabled = false\n[ui]\nauto_page = false\n')
    cfg, _ = load_config(p)
    s = State.from_config(cfg)
    assert (s.source, s.notes_enabled, s.auto_page) == ("desktop", False, False)


def test_negative_lcd_offset_falls_back_with_warning(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[lcd]\nx_offset = -1\ny_offset = 26\n", encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.lcd.x_offset == 0 and cfg.lcd.y_offset == 26
    assert any("x_offset" in w for w in warns)


def test_default_wiring_matches_gbcam():
    lcd = Config().lcd
    assert (lcd.pin_dc, lcd.pin_rst, lcd.pin_bl, lcd.spi_hz) == (25, 24, -1, 24_000_000)


def test_backlight_pin_can_be_unwired(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[lcd]\npin_bl = 18\n", encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.lcd.pin_bl == 18 and not warns
    p.write_text("[lcd]\npin_bl = -1\n", encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.lcd.pin_bl == -1 and not warns
    p.write_text("[lcd]\npin_bl = -5\npin_dc = -1\n", encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.lcd.pin_bl == -1 and cfg.lcd.pin_dc == 25 and len(warns) == 2


def test_language_config_and_state(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[ui]\nlanguage = "zh"\n', encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.ui.language == "zh" and not warns and State.from_config(cfg).language == "zh"
    p.write_text('[ui]\nlanguage = "jp"\n', encoding="utf-8")
    cfg, warns = load_config(p)
    assert cfg.ui.language == "ko" and len(warns) == 1


def test_missing_fonts_are_reported(tmp_path):
    from soundclock.render.text import FACES, missing_fonts
    assert sorted(missing_fonts(tmp_path)) == sorted(set(FACES.values()))
    from soundclock.__main__ import FONTS_DIR
    assert missing_fonts(FONTS_DIR) == []
