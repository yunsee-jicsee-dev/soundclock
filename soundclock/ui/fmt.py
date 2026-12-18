"""화면 글자 만들기: 시간 길이, 출처 이름, 핀 종류·값."""
from __future__ import annotations

SOURCE_NAMES = {
    "ko": {"lcd": "LCD", "note": "휘파람", "melody": "멜로디", "clap": "박수", "knock": "비밀 박자",
           "morse": "모스", "button": "입력", "schedule": "예약", "scene": "장면", "terminal": "터미널",
           "follow": "소리 따라", "fan": "팬", "blink": "깜빡이", "alarm": "알람", "auto_off": "자동 끄기",
           "zero": "제로", "external": "바깥", "start": "시작", "end": "끝", "pulse": "펄스", "play": "연주",
           "net": "연결", "mqtt": "MQTT"},
    "zh": {"lcd": "LCD", "note": "口哨", "melody": "旋律", "clap": "拍手", "knock": "暗号",
           "morse": "摩尔斯", "button": "输入", "schedule": "定时", "scene": "场景", "terminal": "终端",
           "follow": "跟随声音", "fan": "风扇", "blink": "闪烁", "alarm": "闹钟", "auto_off": "自动关闭",
           "zero": "Zero", "external": "外部", "start": "启动", "end": "结束", "pulse": "脉冲", "play": "演奏",
           "net": "连接", "mqtt": "MQTT"},
}

MODE_NAMES = {
    "ko": {"out": "출력", "pwm": "밝기", "in": "입력", "count": "펄스", "servo": "서보", "buzzer": "부저"},
    "zh": {"out": "输出", "pwm": "PWM", "in": "输入", "count": "脉冲", "servo": "舵机", "buzzer": "蜂鸣器"},
}
MODE_ICONS = {"out": "bolt", "pwm": "light", "in": "pin", "count": "pulse", "servo": "servo", "buzzer": "noise"}

METRIC_NAMES = {
    "ko": {"changes": "바뀐 수", "on_s": "켜진 시간", "presses": "눌린 수", "pulses": "펄스 수", "moves": "움직임"},
    "zh": {"changes": "变化次数", "on_s": "开启时长", "presses": "按下次数", "pulses": "脉冲数", "moves": "动作"},
}

FAN_MODES = {"ko": {"auto": "자동", "on": "켜짐", "off": "꺼짐"}, "zh": {"auto": "自动", "on": "开", "off": "关"}}


def source_name(src: str, lang: str) -> str:
    return SOURCE_NAMES.get(lang, SOURCE_NAMES["ko"]).get(src, src)


def mode_name(mode: str, lang: str) -> str:
    return MODE_NAMES.get(lang, MODE_NAMES["ko"]).get(mode, mode)


def metric_name(m: str, lang: str) -> str:
    return METRIC_NAMES.get(lang, METRIC_NAMES["ko"]).get(m, m)


def dur(seconds: float, lang: str = "ko") -> str:
    """'12분 30초', '1시간 2분', '3일 4시간' (中文: 12分30秒)."""
    s = int(max(0, seconds))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    if lang == "zh":
        if d:
            return f"{d}天{h}小时"
        if h:
            return f"{h}小时{m}分"
        if m:
            return f"{m}分{sec}秒"
        return f"{sec}秒"
    if d:
        return f"{d}일 {h}시간"
    if h:
        return f"{h}시간 {m}분"
    if m:
        return f"{m}분 {sec}초"
    return f"{sec}초"


def short_dur(seconds: float) -> str:
    """칸 안에 넣는 짧은 길이: 45s · 12m · 3.5h."""
    s = max(0.0, seconds)
    if s < 60:
        return f"{int(s)}s"
    if s < 3600:
        return f"{int(s // 60)}m"
    return f"{s / 3600:.1f}h"


def state_text(mode: str, value: str, on: bool, lang: str) -> str:
    ko = lang != "zh"
    if mode in ("out", "buzzer", "in", "count"):
        if mode in ("in", "count"):
            return ("눌림" if on else "놓임") if ko else ("按下" if on else "松开")
        return ("켜짐" if on else "꺼짐") if ko else ("开" if on else "关")
    if mode == "servo" and value == "-":
        return "쉼" if ko else "放松"
    return value


def compact(n: float) -> str:
    n = float(n)
    if n >= 10000:
        return f"{n / 1000:.0f}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return f"{n:.0f}"
