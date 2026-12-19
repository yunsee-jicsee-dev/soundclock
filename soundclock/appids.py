"""앱 목록 (순수 데이터): 메뉴 12묶음, 앱 106개의 id·묶음·아이콘·이름(한국어/중국어)·만드는 단계.

제로가 여러 대면 (3.3) 제로 앱 id 뒤에 "@칸"이 붙는다 ("zstatus@2" = 제로 2의 상태). "zdev:2"는 제로 2의 앱 묶음.

화면 코드(apps/registry.py)와 설정 검사(config.py)가 같이 쓴다. 여기에는 무거운 import가 없다.
"""
from __future__ import annotations

from dataclasses import dataclass

CATEGORIES = ("clock", "sound", "commands", "gpio", "stats", "zero", "files", "connect", "tools", "system", "log",
              "settings")

CATEGORY_TITLES = {
    "ko": {"clock": "시계", "sound": "소리", "commands": "소리 명령", "gpio": "GPIO", "stats": "핀 통계",
           "zero": "제로", "files": "파일", "connect": "연결", "tools": "도구", "system": "시스템", "log": "기록",
           "settings": "설정"},
    "zh": {"clock": "时钟", "sound": "声音", "commands": "声音命令", "gpio": "GPIO", "stats": "引脚统计",
           "zero": "Zero", "files": "文件", "connect": "连接", "tools": "工具", "system": "系统", "log": "记录",
           "settings": "设置"},
}


@dataclass(frozen=True)
class AppId:
    app_id: str
    category: str
    icon: str
    ko: str
    zh: str
    stage: int          # 만드는 단계 (설계 §25). 아직 안 만든 앱은 "준비 중" 화면


APPS: tuple[AppId, ...] = (
    # 시계 7
    AppId("faces", "clock", "faces", "시계 모양", "表盘", 2),
    AppId("alarm", "clock", "alarm", "알람", "闹钟", 2),
    AppId("timer", "clock", "timer", "타이머", "计时器", 2),
    AppId("stopwatch", "clock", "stopwatch", "스톱워치", "秒表", 2),
    AppId("pomodoro", "clock", "pomodoro", "뽀모도로", "番茄钟", 2),
    AppId("worldclock", "clock", "globe", "세계 시각", "世界时间", 2),
    AppId("calendar", "clock", "calendar", "달력", "日历", 2),
    # 소리 14
    AppId("freq", "sound", "wave", "주파수", "频率", 1),
    AppId("tuner", "sound", "tuner", "튜너", "调音器", 3),
    AppId("chord", "sound", "chord", "화음 보기", "和弦识别", 3),
    AppId("bpm", "sound", "beat", "박자 찾기", "节拍检测", 3),
    AppId("spectrum", "sound", "bars", "스펙트럼", "频谱", 1),
    AppId("spectrogram", "sound", "waterfall", "스펙트로그램", "频谱瀑布", 3),
    AppId("scope", "sound", "scope", "오실로스코프", "示波器", 3),
    AppId("eye", "sound", "eye", "매직아이", "电眼", 1),
    AppId("vu", "sound", "vu", "VU 미터", "VU 表", 3),
    AppId("noise", "sound", "noise", "소음계", "噪音计", 3),
    AppId("pitchgraph", "sound", "graph", "음높이 그래프", "音高曲线", 3),
    AppId("piano", "sound", "piano", "피아노", "钢琴", 3),
    AppId("recorder", "sound", "rec", "되감기 녹음기", "回放录音机", 3),
    AppId("singalong", "sound", "mic", "따라 부르기", "跟唱", 3),
    # 소리 명령 6
    AppId("notes", "commands", "note", "음 명령표", "音符命令", 2),
    AppId("melody", "commands", "melody", "멜로디 명령", "旋律命令", 2),
    AppId("clap", "commands", "clap", "박수", "拍手", 2),
    AppId("knock", "commands", "knock", "비밀 박자", "暗号节奏", 2),
    AppId("morse", "commands", "morse", "모스 부호", "摩尔斯电码", 2),
    AppId("binds", "commands", "link", "연결 목록", "绑定列表", 2),
    # GPIO 13
    AppId("pins", "gpio", "pin", "핀 목록", "引脚列表", 1),
    AppId("pinmap", "gpio", "header", "핀맵", "引脚图", 1),
    AppId("scenes", "gpio", "scene", "장면", "场景", 1),
    AppId("schedules", "gpio", "schedule", "핀 예약", "引脚定时", 1),
    AppId("inputmon", "gpio", "logic", "입력 모니터", "输入监视", 5),
    AppId("pulse", "gpio", "pulse", "펄스 카운터", "脉冲计数", 1),
    AppId("blink", "gpio", "blink", "깜빡이", "闪烁", 5),
    AppId("servo", "gpio", "servo", "서보", "舵机", 5),
    AppId("play", "gpio", "piano", "연주", "演奏", 5),
    AppId("fan", "gpio", "fan", "팬", "风扇", 1),
    AppId("i2c", "gpio", "chip", "I2C 스캐너", "I2C 扫描", 5),
    AppId("onewire", "gpio", "thermo", "1-Wire 온도", "1-Wire 温度", 5),
    AppId("gpioset", "gpio", "gear", "GPIO 설정", "GPIO 设置", 2),
    # 핀 통계 10
    AppId("pinactive", "stats", "bolt", "핀 활성", "引脚活动", 6),
    AppId("pinhealth", "stats", "heart", "핀 상태 점검", "引脚健康检查", 6),
    AppId("statsum", "stats", "dashboard", "통계 요약", "统计总览", 6),
    AppId("energy", "stats", "volt", "전력 사용량", "用电量", 6),
    AppId("heatmap", "stats", "grid", "7일 히트맵", "7 天热图", 6),
    AppId("dashboard", "stats", "grid", "핀 대시보드", "引脚仪表板", 1),
    AppId("timeline", "stats", "logic", "핀 타임라인", "引脚时间线", 1),
    AppId("week", "stats", "week", "7일 통계", "7 天统计", 1),
    AppId("ranking", "stats", "rank", "활동 순위", "活跃排行", 1),
    AppId("pinlog", "stats", "list", "핀 기록", "引脚记录", 1),
    # 제로 21 (제로 개수 · 제로 한 대의 앱 19 · 성능)
    AppId("zcount", "zero", "zeros", "제로 개수", "Zero 数量", 6),
    AppId("zconnect", "zero", "key", "제로 연결", "连接 Zero", 4),
    AppId("zstatus", "zero", "zero", "제로 상태", "Zero 状态", 4),
    AppId("zpins", "zero", "pin", "제로 핀", "Zero 引脚", 4),
    AppId("zpinmap", "zero", "header", "제로 핀맵", "Zero 引脚图", 4),
    AppId("zsensors", "zero", "thermo", "제로 센서", "Zero 传感器", 4),
    AppId("znet", "zero", "net", "제로 네트워크", "Zero 网络", 4),
    AppId("zpkg", "zero", "box", "제로 패키지", "Zero 软件包", 4),
    AppId("zshell", "zero", "term", "제로 명령", "Zero 命令", 4),
    AppId("zjobs", "zero", "list", "제로 작업", "Zero 任务", 4),
    AppId("zsvc", "zero", "gear", "제로 서비스", "Zero 服务", 4),
    AppId("zlogs", "zero", "scroll", "제로 로그", "Zero 日志", 4),
    AppId("zssh", "zero", "lock", "제로 SSH", "Zero SSH", 4),
    AppId("zfiles", "zero", "file", "제로 파일", "Zero 文件", 4),
    AppId("zcam", "zero", "camera", "제로 카메라", "Zero 摄像头", 4),
    AppId("zupdate", "zero", "update", "제로 업데이트", "Zero 更新", 4),
    AppId("zpower", "zero", "power", "제로 전원", "Zero 电源", 4),
    AppId("ztools", "zero", "tool", "제로 진단 도구", "Zero 诊断工具", 6),
    AppId("zspeed", "zero", "bolt", "제로 길 속도", "Zero 连接测速", 6),
    AppId("zbackup", "zero", "box", "제로 백업", "Zero 备份", 6),
    AppId("zperf", "zero", "perf", "제로 성능", "Zero 性能", 6),
    # 파일 5
    AppId("zsend", "files", "send", "제로로 보내기", "发送到 Zero", 6),
    AppId("zsync", "files", "update", "폴더 맞추기", "文件夹同步", 6),
    AppId("zinbox", "files", "inbox", "가져온 파일", "已下载文件", 6),
    AppId("recfiles", "files", "rec", "녹음 파일", "录音文件", 6),
    AppId("paintfiles", "files", "paint", "그림 파일", "图画文件", 6),
    # 연결 6
    AppId("network", "connect", "nodes", "네트워크", "网络", 4),
    AppId("wifi", "connect", "wifi", "Wi-Fi", "Wi-Fi", 4),
    AppId("lan", "connect", "lan", "랜선", "网线", 4),
    AppId("usb", "connect", "usb", "USB 장치", "USB 设备", 4),
    AppId("bluetooth", "connect", "bt", "블루투스", "蓝牙", 4),
    AppId("mqtt", "connect", "home", "MQTT · HA", "MQTT · HA", 4),
    # 도구 10
    AppId("metronome", "tools", "metronome", "메트로놈", "节拍器", 5),
    AppId("media", "tools", "media", "미디어", "媒体", 5),
    AppId("flashlight", "tools", "light", "손전등", "手电筒", 5),
    AppId("dice", "tools", "dice", "주사위", "骰子", 5),
    AppId("counter", "tools", "counter", "카운터", "计数器", 5),
    AppId("reaction", "tools", "bolt", "반응 속도", "反应速度", 5),
    AppId("paint", "tools", "paint", "그림판", "画板", 5),
    AppId("life", "tools", "life", "생명 게임", "生命游戏", 5),
    AppId("saver", "tools", "star", "화면 보호기", "屏幕保护", 5),
    AppId("lcdtest", "tools", "test", "LCD 테스트", "LCD 测试", 5),
    # 시스템 6
    AppId("sysupdate", "system", "update", "시스템 업데이트", "系统更新", 4),
    AppId("sysinfo", "system", "info", "시스템 정보", "系统信息", 5),
    AppId("cpugraph", "system", "graph", "CPU 그래프", "CPU 曲线", 5),
    AppId("power", "system", "volt", "전원 상태", "电源状态", 5),
    AppId("procs", "system", "list", "프로세스", "进程", 5),
    AppId("powermenu", "system", "power", "전원 메뉴", "电源菜单", 5),
    # 기록 2
    AppId("recent", "log", "list", "최근 일", "最近事件", 5),
    AppId("today", "log", "rank", "오늘 통계", "今日统计", 5),
    # 설정 6
    AppId("settings", "settings", "gear", "설정 목록", "设置列表", 1),
    AppId("soundset", "settings", "noise", "소리 설정", "声音设置", 2),
    AppId("clockset", "settings", "clock", "시계 설정", "时钟设置", 2),
    AppId("favset", "settings", "star", "즐겨찾기 고르기", "选择收藏", 2),
    AppId("lookset", "settings", "faces", "화면 모양", "界面风格", 6),
    AppId("about", "settings", "info", "정보", "关于", 5),
)

# 메뉴에 없는 화면: 홈(시계), 메인 메뉴, 묶음 메뉴, 핀 상세 등
SPECIAL_TITLES = {
    "home": ("시계", "时钟"),
    "menu": ("메뉴", "菜单"),
    "pindetail": ("핀 상세", "引脚详情"),
    "schedit": ("예약 고치기", "编辑定时"),
    "pinedit": ("핀 고치기", "编辑引脚"),
    "sceneedit": ("장면 고치기", "编辑场景"),
    "bindedit": ("연결 고치기", "编辑绑定"),
    "melodylearn": ("멜로디 배우기", "学习旋律"),
    "confirm": ("확인", "确认"),
    "textentry": ("글자 넣기", "输入文字"),
    "codeentry": ("코드 넣기", "输入配对码"),
    "zfind": ("제로 찾기", "寻找 Zero"),
    "zhelp": ("제로 도움말", "Zero 帮助"),
    "zwifi": ("제로 Wi-Fi", "Zero Wi-Fi"),
    "zjob": ("작업 보기", "任务输出"),
    "ztext": ("글 보기", "查看文本"),
    "zpkgpick": ("추천 패키지", "推荐软件包"),
    "zpkgfind": ("apt 찾기", "搜索 apt"),
    "zpiplist": ("pip 패키지", "pip 包"),
    "zsvcinfo": ("서비스", "服务"),
    "zsshkeys": ("로그인 열쇠", "登录密钥"),
    "zfile": ("파일 보기", "查看文件"),
    "zsshinst": ("SSH로 설치", "通过 SSH 安装"),
    "wifiap": ("Wi-Fi", "Wi-Fi"),
    "usbdev": ("USB 장치", "USB 设备"),
    "lanif": ("랜선", "网线"),
    "mqttbroker": ("MQTT 브로커", "MQTT 代理"),
    "mqttfind": ("브로커 찾기", "搜索代理"),
}

APP_IDS = tuple(a.app_id for a in APPS)
_BY_ID = {a.app_id: a for a in APPS}
# 제로 한 대의 앱 (제로가 여러 대면 "제로 N" 칸 안에 들어간다)
ZERO_DEVICE_APPS = tuple(a.app_id for a in APPS if a.category == "zero" and a.app_id not in ("zcount", "zperf"))
MAX_ZEROS = 4
FAVORITE_IDS = ("home",) + APP_IDS          # 즐겨찾기에 넣을 수 있는 화면
DEFAULT_FAVORITES = ("home", "freq", "spectrum", "eye", "settings", "alarm", "timer", "pins", "binds")
OLD_DEFAULT_FAVORITES = ("home", "freq", "spectrum", "eye", "settings")   # 2단계 A·B가 config.toml에 적은 값


def app(app_id: str) -> AppId | None:
    return _BY_ID.get(app_id)


def apps_in(category: str) -> list[AppId]:
    return [a for a in APPS if a.category == category]


def split_slot(sid: str) -> tuple[str, int]:
    """"zstatus@2" → ("zstatus", 2), 그 밖 → (sid, 0)."""
    base, at, n = sid.partition("@")
    if at and n.isdigit() and 1 <= int(n) <= MAX_ZEROS:
        return base, int(n)
    return sid, 0


def zdev_slot(sid: str) -> int:
    """"zdev:2" → 2, 그 밖 → 0."""
    n = sid[5:] if sid.startswith("zdev:") else ""
    return int(n) if n.isdigit() and 1 <= int(n) <= MAX_ZEROS else 0


def slot_title(text: str, slot: int, lang: str) -> str:
    """제로 앱 이름에 칸 번호를 넣는다: "제로 상태" → "제로 2 상태", "连接 Zero" → "连接 Zero 2"."""
    if slot <= 0:
        return text
    word = "Zero" if lang == "zh" else "제로"
    i = text.find(word)
    if i < 0:
        return f"{word} {slot} · {text}"
    j = i + len(word)
    return f"{text[:j]} {slot}{text[j:]}"


def zero_menu_items(count: int) -> list[str]:
    """제로 묶음 메뉴: 한 대면 예전 그대로 (+ 개수·성능), 여러 대면 [개수, 제로 1, 제로 2 …, 성능]."""
    if count <= 1:
        return ["zcount", *ZERO_DEVICE_APPS, "zperf"]
    return ["zcount", *(f"zdev:{n}" for n in range(1, min(count, MAX_ZEROS) + 1)), "zperf"]


def zero_device_items(slot: int) -> list[str]:
    """"제로 N" 칸 안: 그 제로의 앱 19개 + 성능."""
    return [f"{a}@{slot}" for a in ZERO_DEVICE_APPS] + [f"zperf@{slot}"]


def title(app_id: str, lang: str) -> str:
    zh = lang == "zh"
    if app_id.startswith("cat:"):
        return CATEGORY_TITLES["zh" if zh else "ko"].get(app_id[4:], app_id)
    if app_id.startswith("zdev:"):
        n = zdev_slot(app_id)
        return (f"Zero {n}" if zh else f"제로 {n}") if n else app_id
    base, slot = split_slot(app_id)
    if slot:
        return slot_title(title(base, lang), slot, lang)
    if app_id in SPECIAL_TITLES:
        return SPECIAL_TITLES[app_id][1 if zh else 0]
    a = _BY_ID.get(app_id)
    if a is None:
        return app_id
    return a.zh if zh else a.ko
