"""LCD와 알림에 쓰는 문구: 한국어(ko)와 중국어 간체(zh).

문구 규칙(두 언어 모두): 느낌표를 쓰지 않고, "성공적으로/成功" 같은 자랑하는 말을 쓰지 않는다.
"""
from __future__ import annotations

LANGS = ("ko", "zh")

S = {
    "ko": {
        "pages": ("시계", "주파수", "스펙트럼", "매직아이", "설정"),
        "settings": ("소리 입력", "소리 명령", "자동 화면 전환", "백라이트", "언어"),
        "mic": "마이크", "desktop": "Pi 소리", "on": "켜짐", "off": "꺼짐", "lang_name": "한국어",
        "am": "오전", "pm": "오후", "weekdays": "월화수목금토일", "date": "{m}월 {d}일 {w}요일",
        "quiet": "조용해요", "mic_missing": "마이크 없음", "badge": "조작",
        "theme_changed": "테마 바뀜",
        "themes": ("닉시 주황", "VFD 청록", "게임보이", "주황 LCD", "레드 LED", "아이스 블루", "흰 종이"),
        "solfege": {"C": "도", "D": "레", "E": "미", "F": "파", "G": "솔", "A": "라", "B": "시"},
        "faces": ("ui", "small"),
    },
    "zh": {
        "pages": ("时钟", "频率", "频谱", "电眼", "设置"),
        "settings": ("声音输入", "声音命令", "自动切换", "背光", "语言"),
        "mic": "麦克风", "desktop": "Pi 声音", "on": "开", "off": "关", "lang_name": "中文",
        "am": "上午", "pm": "下午", "weekdays": "一二三四五六日", "date": "{m}月{d}日 星期{w}",
        "quiet": "很安静", "mic_missing": "无麦克风", "badge": "操作",
        "theme_changed": "主题已切换",
        "themes": ("辉光橙", "VFD 青绿", "GB 绿", "橙色 LCD", "红色 LED", "冰蓝", "白纸"),
        "solfege": {"C": "Do", "D": "Re", "E": "Mi", "F": "Fa", "G": "Sol", "A": "La", "B": "Si"},
        "faces": ("ui_zh", "small_zh"),
    },
}


def strings(lang: str) -> dict:
    return S.get(lang, S["ko"])


def next_lang(lang: str) -> str:
    i = LANGS.index(lang) if lang in LANGS else 0
    return LANGS[(i + 1) % len(LANGS)]
