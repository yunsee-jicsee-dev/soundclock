from soundclock.desktop.copy import (ALL_STATIC, LCD_MODE_OFF, LCD_MODE_ON, MIC_MISSING, NOTES_OFF, lcd_setting,
                                     lcd_trigger, note_trigger, run_failed)


def test_copy_rules():
    assert note_trigger("도", "F13", "C6", 1046.5, None) == ("도 감지 · F13", "C6 · 1046Hz를 0.5초 유지했어요")
    assert note_trigger("도", "F13", "C6", 1046.5, "chromium")[1] == "chromium 실행했어요"
    assert run_failed("도", "F13") == ("명령을 실행하지 못했어요", "도(F13)에 연결한 명령을 확인해 주세요")
    texts = [s for pair in ALL_STATIC for s in pair] + list(note_trigger("레", "F14", "D5", 587.3, None))
    assert not any("!" in s or "성공적으로" in s for s in texts)


def test_static_copy_is_exact():
    assert LCD_MODE_ON == ("LCD 조작 모드", "방향키가 LCD로 가요 · 같은 키를 다시 누르면 꺼져요")
    assert LCD_MODE_OFF == ("LCD 조작 모드 끝", "방향키가 다시 평소대로 동작해요")
    assert MIC_MISSING == ("마이크를 찾을 수 없어요", "웹캠이 꽂혀 있는지 확인해 주세요")
    assert NOTES_OFF == ("소리 명령 꺼짐", "설정 화면에서 다시 켤 수 있어요")
    assert lcd_trigger("C6", "F13") == ("C6 감지", "F13 실행") and lcd_setting("소리 명령", "꺼짐") == ("소리 명령", "꺼짐")
