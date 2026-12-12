from datetime import datetime

from soundclock.config import State
from soundclock.desktop import copy as C
from soundclock.i18n import LANGS, S, next_lang, strings
from soundclock.render.pages import clock_text, date_text, setting_value_text


def test_both_languages_have_the_same_keys():
    assert LANGS == ("ko", "zh") and set(S["ko"]) == set(S["zh"])
    for lang in LANGS:
        assert len(S[lang]["pages"]) == 5 and len(S[lang]["settings"]) == 5 and len(S[lang]["themes"]) == 3
    assert next_lang("ko") == "zh" and next_lang("zh") == "ko" and strings("xx") is S["ko"]


def test_zh_clock_date_and_settings():
    d = datetime(2026, 12, 12, 15, 5)
    assert clock_text(d, False, "zh") == ("下午", "3:05") and date_text(d, "zh") == "12月12日 星期六"
    s = State(language="zh")
    assert setting_value_text("source", s) == "麦克风" and setting_value_text("language", s) == "中文"
    assert setting_value_text("language", State()) == "한국어"


def test_zh_copy():
    z = C.for_lang("zh")
    assert z.note_trigger("Do", "F13", "C6", 1046.5, None) == ("检测到 Do · F13", "C6 · 1046Hz 保持了 0.5 秒")
    assert z.note_trigger("Do", "F13", "C6", 1046.5, "chromium")[1] == "已运行 chromium"
    assert z.run_failed("Re", "F14") == ("无法运行命令", "请检查 Re(F14) 绑定的命令")
    assert z.lcd_trigger("C6", "F13") == ("检测到 C6", "执行 F13")
    texts = [s for pair in (z.LCD_MODE_ON, z.LCD_MODE_OFF, z.MIC_MISSING, z.NOTES_OFF) for s in pair]
    assert not any(ch in s for s in texts for ch in ("!", "！")) and not any("成功" in s for s in texts)
    assert C.for_lang("ko").LCD_MODE_ON == C.LCD_MODE_ON
