"""네트워크 사건 → 화면 알림 문구 (한국어·중국어)."""
from __future__ import annotations

import re

from .usb import KIND_KO, KIND_ZH


def event_toast(ev, lang: str) -> tuple[str, str] | None:
    zh = lang == "zh"
    k, w = ev.kind, ev.what
    if k == "usb":
        kind = (KIND_ZH if zh else KIND_KO).get(ev.detail, "")
        if w == "added":
            return ("USB 已插入" if zh else "USB 꽂힘", f"{ev.name}" + (f" · {kind}" if kind else ""))
        return ("USB 已拔出" if zh else "USB 뽑힘", ev.name)
    if k == "lan":
        if w == "up":
            return ("网线已连接" if zh else "랜선 연결됨", ev.detail or ev.name)
        return ("网线断开" if zh else "랜선 빠짐", ev.name)
    if k == "wifi":
        if w == "up":
            return ("Wi-Fi 已连接" if zh else "Wi-Fi 연결됨", ev.name)
        return ("Wi-Fi 断开" if zh else "Wi-Fi 끊김", ev.name)
    if k == "net":
        if w == "online":
            return ("网络已连通" if zh else "인터넷 연결됨", "")
        return ("网络断开" if zh else "인터넷 끊김", "请检查 Wi-Fi·网线" if zh else "Wi-Fi·랜선을 확인하세요")
    if k == "hijack" and w == "on":
        return ("网络走了 USB" if zh else "인터넷이 USB로 가요",
                "Zero USB 占用了上网线路。连接 → 网络 里修复" if zh
                else "제로 USB가 인터넷 길을 가져갔어요. 연결 → 네트워크에서 고쳐요")
    return None


def zero_toast(online: bool, path: str, lang: str) -> tuple[str, str]:
    from ..zero.discover import path_text
    zh = lang == "zh"
    if online:
        return ("Zero 已连接" if zh else "제로 연결됨", ("经 " if zh else "") + path_text(path, lang)
                + ("" if zh else "로 붙었어요"))
    return ("Zero 断开" if zh else "제로 끊김", "正在重新寻找" if zh else "다시 찾는 중이에요")


# ── 연결 도우미·제로가 돌려주는 한국어 말 → 중국어 ──
# (helper 함수와 제로 에이전트는 한국어로 답한다. 화면이 중국어면 여기서 바꾼다. 모르는 말은 그대로.)

_ZH = {
    # 제로 연결 상태 (ZeroLink.problem)
    "찾는 중": "寻找中",
    "닿지 않아요": "连不上",
    "다시 짝을 맺어 주세요": "请重新配对",
    "답이 없어서 다시 연결해요": "没有回应，重新连接",
    "다른 연결이 이어받았어요": "已被另一个连接接管",
    "제로가 꺼지는 중": "Zero 正在关机",
    # 제로 연결·짝
    "짝을 맺었어요": "已配对",
    "짝을 풀었어요": "已解除配对",
    "Pi 4에서만 풀었어요 (제로는 나중에 코드로 다시 맺으면 돼요)": "仅在 Pi 4 上解除 (之后可用配对码重新配对)",
    "코드는 숫자 6자리예요": "配对码是 6 位数字",
    "제로 주소를 모르겠어요": "不知道 Zero 的地址",
    "제로에 닿지 않아요": "连不上 Zero",
    "SOUND CLOCK 제로 에이전트가 아니에요": "不是 SOUND CLOCK Zero 代理",
    "짝 맺기를 거절했어요": "Zero 拒绝配对",
    "제로의 답이 이상해요": "Zero 的回应异常",
    "코드가 여러 번 틀려서 잠겼어요. 1분 뒤에 다시": "输错太多次已锁定，1 分钟后再试",
    "제로에 연결되어 있지 않아요": "未连接 Zero",
    "제로가 답하지 않아요": "Zero 没有回应",
    "제로와 연결이 끊겼어요": "与 Zero 的连接断开了",
    "바빠요, 잠시 뒤에": "忙碌中，请稍后",
    "실패했어요": "失败了",
    "모르는 명령": "未知命令",
    "pinctrl을 못 읽었어요": "无法读取 pinctrl",
    "제로에서 끌 권한이 없어요 (install_zero.sh를 다시 돌려 주세요)": "Zero 没有关机权限 (请重新运行 install_zero.sh)",
    "I2C가 꺼져 있어요 (raspi-config → Interface → I2C)": "I2C 未开启 (raspi-config → Interface → I2C)",
    "1-Wire가 꺼져 있어요 (raspi-config → Interface → 1-Wire)": "1-Wire 未开启 (raspi-config → Interface → 1-Wire)",
    # Wi-Fi
    "앞서 바꾼 Wi-Fi를 확인하는 중이에요": "正在确认刚才切换的 Wi-Fi",
    "비밀번호는 8~63자예요": "密码需 8~63 个字符",
    "Wi-Fi 이름이 잘못됐어요": "Wi-Fi 名称不正确",
    "Wi-Fi 이름이 비어 있어요": "Wi-Fi 名称为空",
    "Wi-Fi 목록을 못 읽었어요": "无法读取 Wi-Fi 列表",
    "비밀번호가 틀렸거나 필요해요": "密码错误或需要密码",
    "그 Wi-Fi가 안 보여요": "找不到这个 Wi-Fi",
    "nmcli가 없어요": "没有 nmcli",
    "Wi-Fi를 켰어요": "已打开 Wi-Fi",
    "Wi-Fi를 껐어요": "已关闭 Wi-Fi",
    # 유선·공유
    "연결했어요": "已连接",
    "끊었어요": "已断开",
    "연결하지 못했어요": "连接失败",
    "끊지 못했어요": "断开失败",
    "바꾸지 못했어요": "更改失败",
    "지우지 못했어요": "删除失败",
    "켜지 못했어요": "打开失败",
    "끄지 못했어요": "关闭失败",
    "이미 꺼져 있어요": "已经关闭",
    "연결을 만들지 못했어요": "无法创建连接",
    "제로에게 인터넷을 나눠 줘요": "正在向 Zero 共享网络",
    "나눠 주기를 껐어요": "已关闭共享",
    "그 장치에 연결이 없어요": "该设备没有连接",
    "인터넷 길을 되찾았어요": "已恢复上网线路",
    # 블루투스
    "블루투스를 켰어요": "已打开蓝牙",
    "블루투스를 껐어요": "已关闭蓝牙",
    "bluetoothctl이 없어요": "没有 bluetoothctl",
    "블루투스 장치가 없어요": "没有蓝牙设备",
    "rfkill로 막혀 있어요 (sudo rfkill unblock bluetooth)": "被 rfkill 阻止 (sudo rfkill unblock bluetooth)",
    "기기가 안 보여요 (켜져 있나요?)": "找不到设备 (开机了吗?)",
    # USB 저장장치
    "꺼냈어요. 뽑아도 돼요": "已弹出，可以拔出",
    "떼었어요 (전원은 못 껐지만 뽑아도 돼요)": "已卸载 (未断电，但可以拔出)",
    "쓰는 중이라 못 떼요 (파일 창을 닫아 보세요)": "正在使用，无法卸载 (请关闭文件窗口)",
    "udisksctl이 없어요 (sudo apt install udisks2)": "没有 udisksctl (sudo apt install udisks2)",
    "떼지 못했어요": "卸载失败",
    "시간이 너무 걸려요": "超时了",
    # 알림 제목
    "제로 Wi-Fi": "Zero Wi-Fi",
    "제로 Wi-Fi 되돌림": "Zero Wi-Fi 已恢复",
    "제로 핀": "Zero 引脚",
    "제로 전원": "Zero 电源",
    "전압이 부족해요 · 짧은 데이터 케이블이나 따로 전원을 써요": "电压不足 · 请用短数据线或单独供电",
}

_ZH_RE = [
    (re.compile(r"^코드가 달라요 \(남은 기회 (\d+)번\)$"), "配对码不对 (还剩 {0} 次)"),
    (re.compile(r"^잠겨 있어요\. (\d+)초 뒤에 다시$"), "已锁定，{0} 秒后再试"),
    (re.compile(r"^제로에 닿지 않아요 \((.+)\)$"), "连不上 Zero ({0})"),
    (re.compile(r"^짝 맺기 중에 끊겼어요 \((.+)\)$"), "配对时断开 ({0})"),
    (re.compile(r"^(.+)로 바꾼 뒤 닿지 않아서 예전 Wi-Fi로 돌아갔어요$"), "切换到 {0} 后连不上，已恢复原来的 Wi-Fi"),
    (re.compile(r"^되돌리지 못했어요: (.*)$"), "恢复失败: {0}"),
    (re.compile(r"^(.+)을\(를\) 잊었어요$"), "已忘记 {0}"),
    (re.compile(r"^(.+)에 연결했어요$"), "已连接 {0}"),
    (re.compile(r"^모르는 명령: (.+)$"), "未知命令: {0}"),
    (re.compile(r"^제로 (.+)$"), "Zero {0}"),
]


def msg(text: str, lang: str) -> str:
    """도우미·제로가 준 한국어 말을 화면 언어로 (중국어가 아니면 그대로)."""
    if lang != "zh" or not text:
        return text
    if text in _ZH:
        return _ZH[text]
    for rx, tpl in _ZH_RE:
        m = rx.match(text)
        if m:
            return tpl.format(*(msg(g, lang) for g in m.groups()))
    return text


def _ko_zh(lang: str, ko: str, zh: str) -> str:
    return zh if lang == "zh" else ko


def throttle_text(bits, lang: str) -> str:
    """get_throttled 비트 → 짧은 말 (전압 부족이 제일 흔한 문제)."""
    if not isinstance(bits, int):
        return "?"
    now = []
    if bits & 0x1:
        now.append(_ko_zh(lang, "전압 부족!", "电压不足!"))
    if bits & 0x8:
        now.append(_ko_zh(lang, "과열 제한", "过热降频"))
    elif bits & 0x6:
        now.append(_ko_zh(lang, "속도 제한", "降频"))
    if now:
        return " · ".join(now)
    if bits & 0x10000:
        return _ko_zh(lang, "전에 전압 부족", "曾电压不足")
    if bits & 0xE0000:
        return _ko_zh(lang, "전에 속도 제한", "曾降频")
    return _ko_zh(lang, "정상", "正常")
