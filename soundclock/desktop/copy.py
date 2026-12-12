"""알림 문구 (한국어·중국어). 느낌표와 "성공적으로/成功"은 쓰지 않는다. 문구는 여기 있는 그대로만 쓴다."""
from __future__ import annotations

from functools import partial
from types import SimpleNamespace

LCD_MODE_ON = ("LCD 조작 모드", "방향키가 LCD로 가요 · 같은 키를 다시 누르면 꺼져요")
LCD_MODE_OFF = ("LCD 조작 모드 끝", "방향키가 다시 평소대로 동작해요")
MIC_MISSING = ("마이크를 찾을 수 없어요", "웹캠이 꽂혀 있는지 확인해 주세요")
NOTES_OFF = ("소리 명령 꺼짐", "설정 화면에서 다시 켤 수 있어요")
ALL_STATIC = (LCD_MODE_ON, LCD_MODE_OFF, MIC_MISSING, NOTES_OFF)


STATIC = {
    "ko": {"LCD_MODE_ON": LCD_MODE_ON, "LCD_MODE_OFF": LCD_MODE_OFF, "MIC_MISSING": MIC_MISSING,
           "NOTES_OFF": NOTES_OFF},
    "zh": {"LCD_MODE_ON": ("LCD 操作模式", "方向键现在控制 LCD · 再按一次同一个键即可退出"),
           "LCD_MODE_OFF": ("LCD 操作模式已结束", "方向键恢复正常"),
           "MIC_MISSING": ("找不到麦克风", "请检查摄像头是否已插好"),
           "NOTES_OFF": ("声音命令已关闭", "可以在设置界面重新打开")},
}


def note_trigger(solfege: str, key: str, note_name: str, hz: float, ran_prog: str | None,
                 lang: str = "ko") -> tuple[str, str]:
    if lang == "zh":
        title = f"检测到 {solfege} · {key}"
        return (title, f"已运行 {ran_prog}") if ran_prog else (title, f"{note_name} · {round(hz)}Hz 保持了 0.5 秒")
    title = f"{solfege} 감지 · {key}"
    if ran_prog:
        return title, f"{ran_prog} 실행했어요"
    return title, f"{note_name} · {round(hz)}Hz를 0.5초 유지했어요"


def run_failed(solfege: str, key: str, lang: str = "ko") -> tuple[str, str]:
    if lang == "zh":
        return "无法运行命令", f"请检查 {solfege}({key}) 绑定的命令"
    return "명령을 실행하지 못했어요", f"{solfege}({key})에 연결한 명령을 확인해 주세요"


def lcd_trigger(note_name: str, key: str, lang: str = "ko") -> tuple[str, str]:
    if lang == "zh":
        return f"检测到 {note_name}", f"执行 {key}"
    return f"{note_name} 감지", f"{key} 실행"


def lcd_setting(label: str, value: str) -> tuple[str, str]:
    return label, value


def for_lang(lang: str) -> SimpleNamespace:
    """그 언어의 문구 묶음 (LCD_MODE_ON, note_trigger(...) 등 이름은 같음)."""
    lang = lang if lang in STATIC else "ko"
    return SimpleNamespace(**STATIC[lang], note_trigger=partial(note_trigger, lang=lang),
                           run_failed=partial(run_failed, lang=lang), lcd_trigger=partial(lcd_trigger, lang=lang),
                           lcd_setting=lcd_setting)
