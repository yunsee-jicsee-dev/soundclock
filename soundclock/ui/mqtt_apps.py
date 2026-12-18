"""MQTT · Home Assistant 화면 (연결 묶음). 모두 LCD와 키만으로 한다.

MQTT 앱: 켜고 끄기 · 상태 · 브로커(주소·포트·TLS·사용자·비밀번호·찾기) · HA 자동 발견 · 보내는 것 ·
HA에 다시 알리기 · 제로를 브로커로 · 이 Pi 4를 브로커로 · HA 연결 방법 · 이름(주제) · HA에서 지우기.
브로커 만들기는 mosquitto를 깔고 사용자 soundclock과 무작위 비밀번호를 만든다 (익명 접속은 막는다).
비밀번호는 명령줄에 넣지 않고 0600 파일로 건넨다 (iot.broker).
"""
from __future__ import annotations

import os
import time

from ..iot import broker
from ..iot.hass import zero_lan_ip
from ..iot.store import NODE_RE, host_ok
from ..net.text import msg
from ..sysjob import LocalJob
from . import fmt
from .base import Outcome, Row
from .widgets import ConfirmScreen, TextEntry
from .zero_admin_apps import RemoteJob, TextView, ZJobView
from .zero_apps import KO_ZH, ListScreen, _on_off

STATE_TEXT = {"off": ("꺼짐", "关闭"), "connecting": ("붙는 중…", "连接中…"), "connected": ("붙음", "已连接"),
              "waiting": ("기다리는 중", "等待重连"), "problem": ("설정 필요", "需要设置")}
COMP_TEXT = {"switch": ("스위치", "开关"), "light": ("조명", "灯"), "number": ("숫자", "数值"),
             "binary_sensor": ("감지", "二元传感器"), "sensor": ("센서", "传感器"), "button": ("버튼", "按钮"),
             "notify": ("알림", "通知"), "text": ("글", "文本")}
KIND_TEXT = {"open": ("익명", "无需密码"), "auth": ("비밀번호", "需要密码"), "mqtt": ("MQTT", "MQTT")}   # 짧게 (주소가 보이게)
MASK = "****"


def state_text(b, lang: str) -> str:
    st = b.state
    ko, zh = STATE_TEXT.get(st, (st, st))
    text = KO_ZH(lang, ko, zh)
    c = b.client
    now = time.monotonic()                   # 클라이언트 시각은 진짜 monotonic
    if st == "connected" and c is not None:
        text += " " + fmt.short_dur(max(0.0, now - c.since))
    elif st == "waiting" and c is not None and c.retry_at is not None:
        text += f" {max(0, int(c.retry_at - now + 0.99))}s"
    return text


def broker_text(b, lang: str) -> str:
    s = b.store
    made = {"zero": KO_ZH(lang, "제로", "Zero"), "pi4": "Pi 4"}.get(s.made, "")
    if not s.host and not made:
        return KO_ZH(lang, "없음", "无")
    host = s.host or "-"
    if s.made == "pi4":
        host = "Pi 4"
    elif made:
        host = f"{made} {host}"
    return f"{host}{':' + str(s.port) if s.port != broker.PORT else ''}{' TLS' if s.tls else ''}"


def status_lines(b, lang: str) -> list[str]:
    s = b.store
    c = b.client
    out = [f"{KO_ZH(lang, '상태', '状态')}: {state_text(b, lang)}"]
    if b.error and b.state != "connected":
        out.append("→ " + b.error)
    host = b.broker_host() if s.made == "zero" else s.host
    out.append(f"{KO_ZH(lang, '브로커', '代理')}: {host or '-'}:{s.port}{' (TLS)' if s.tls else ''}")
    if s.user:
        out.append(f"{KO_ZH(lang, '사용자', '用户名')}: {s.user}")
    out.append(f"{KO_ZH(lang, '주제', '主题')}: {b.root}/…")
    if c is not None:
        line = f"{KO_ZH(lang, '보냄', '已发送')} {c.sent} · {KO_ZH(lang, '받음', '已接收')} {c.received}"
        if c.dropped:
            line += f" · {KO_ZH(lang, '버림', '丢弃')} {c.dropped}"
        out.append(line)
    out.append(f"HA {KO_ZH(lang, '자동 발견', '自动发现')}: {_on_off(s.discovery, lang)} · "
               f"{KO_ZH(lang, f'{len(b.announced)}개', f'{len(b.announced)} 个')}")
    last = b.last_cmd
    if last is not None:
        wall, rest, text, result = last[:4]
        ago = fmt.dur(max(0.0, b.wall() - wall), lang)          # 다리와 같은 시계
        out.append(f"{KO_ZH(lang, '마지막 명령', '最后命令')} ({KO_ZH(lang, f'{ago} 전', f'{ago}前')}):")
        out.append(f"  {rest} ← {text[:30]}")
        out.append("  → " + (result if result != "ok" else KO_ZH(lang, "됐어요", "完成")))
    out.append(f"{KO_ZH(lang, '받은 명령', '收到的命令')}: {b.commands}")
    return out


def entity_lines(b, lang: str) -> list[str]:
    out = []
    for e in b.entities():
        ko, zh = COMP_TEXT.get(e["comp"], (e["comp"], e["comp"]))
        where = " (Zero)" if e["dev"] == "zero" else ""
        out.append(f"{KO_ZH(lang, ko, zh)} · {e['name']}{where}")
        topic = e["cfg"].get("state_topic") or e["cfg"].get("command_topic", "")
        out.append("  " + topic.replace(b.root + "/", "…/"))
    return out or [KO_ZH(lang, "(없어요)", "(无)")]


def help_lines(b, lang: str) -> list[str]:
    s = b.store
    host = b.ha_host()
    r = b.root
    out = []
    if not host:
        out.append("→ " + KO_ZH(lang, "먼저 브로커를 정해요 (브로커 줄 · 제로를 브로커로)", "请先设置代理 (代理 · 把 Zero 设为代理)"))
    if lang == "zh":
        out += ["在 Home Assistant 里:", "设置 → 设备与服务 → 添加集成 → MQTT"]
    else:
        out += ["Home Assistant에서:", "설정 → 기기 및 서비스 → 통합 추가 → MQTT"]
    out.append(f"{KO_ZH(lang, '브로커', '代理')}: {host or '-'}")
    out.append(f"{KO_ZH(lang, '포트', '端口')}: {s.port}")
    if s.user:
        out.append(f"{KO_ZH(lang, '사용자', '用户名')}: {s.user}")
    if s.password:
        out.append(f"{KO_ZH(lang, '비밀번호', '密码')}: {s.password}")
    out.append(KO_ZH(lang, f"그러면 'SOUND CLOCK {b.hostname}' 기기가 저절로 나타나요 (HA 자동 발견).",
                     f"之后会自动出现「SOUND CLOCK {b.hostname}」设备 (HA 自动发现)。"))
    out += ["", KO_ZH(lang, "주제 (직접 쓸 때):", "主题 (手动使用):"),
            f"{r}/pin/<{KO_ZH(lang, '핀', '引脚')}>/set ← ON · OFF",
            f"{r}/scene/<{KO_ZH(lang, '장면', '场景')}>/run",
            f"{r}/notify ← {KO_ZH(lang, '글', '文字')}",
            f"{r}/do ← scene:night · timer:5",
            KO_ZH(lang, "run: 동작은 MQTT로 받지 않아요.", "MQTT 不接受 run: 动作。")]
    return out


class LiveView(TextView):
    """조용히 2초마다 새로 읽는 글 (MQTT 상태)."""
    EVERY = 2.0

    def __init__(self, core, fonts, svc, title: str, load):
        super().__init__(core, fonts, svc, title, load=load)
        self._at = -99.0

    def tick(self, dt, v):
        super().tick(dt, v)
        if self.load is not None and not self.jobs.busy and v.now - self._at >= self.EVERY:
            self._at = v.now
            self.jobs.start(self.load, "", self._got)


class BrokerJob(LocalJob):
    """이 Pi 4에 mosquitto 브로커 만들기 (sudo -n). 비밀번호는 0600 임시 파일로 건네고 끝나면 지운다."""

    def __init__(self, password: str, popen=None, folder: str | None = None):
        self.pw_path = ""
        self._password = password
        self._folder = folder
        super().__init__("MQTT 브로커 만들기 (Pi 4)", [self._prep, self._setup], popen=popen)

    def _prep(self, job) -> bool:
        self.pw_path = broker.write_pw_file(self._password, self._folder)
        return True

    def _setup(self, job) -> bool:
        argv = ["bash", "-c", broker.SETUP_SCRIPT, "soundclock-mqtt", self.pw_path]
        return self.sh(argv, show="bash soundclock-mqtt (mosquitto)", timeout=900.0) == 0

    def after(self) -> None:
        if self.pw_path:
            try:
                os.unlink(self.pw_path)
            except OSError:
                pass


class MqttBits:
    @property
    def bridge(self):
        return getattr(self.svc, "mqtt", None) if self.svc is not None else None


# ── MQTT 앱 ───────────────────────────────────────────────────────────

class MqttApp(MqttBits, ListScreen):
    app_id = "mqtt"

    def __init__(self, core, fonts, svc, popen=None):
        super().__init__(core, fonts, svc)
        self.popen = popen
        self._count = (-99.0, 0)

    def _n_entities(self, b, now: float) -> int:
        at, n = self._count
        if now - at >= 1.0:
            n = len(b.entities())
            self._count = (now, n)
        return n

    def items(self, v):
        lang = v.lang
        b = self.bridge
        if b is None:
            return [("none", Row(KO_ZH(lang, "MQTT를 못 써요", "无法使用 MQTT"), dim=True))]
        s = b.store
        on = b.connected
        return [
            ("on", Row("MQTT", _on_off(s.on, lang), icon="power")),
            ("state", Row(KO_ZH(lang, "상태", "状态"), state_text(b, lang), icon="home", more=True)),
            ("broker", Row(KO_ZH(lang, "브로커", "代理"), broker_text(b, lang), icon="nodes", more=True)),
            ("disc", Row(KO_ZH(lang, "HA 자동 발견", "HA 自动发现"), _on_off(s.discovery, lang), icon="info")),
            ("ents", Row(KO_ZH(lang, "보내는 것", "发布的实体"),
                         KO_ZH(lang, f"{self._n_entities(b, v.now)}개", f"{self._n_entities(b, v.now)} 个"),
                         icon="list", more=True)),
            ("resend", Row(KO_ZH(lang, "HA에 다시 알리기", "重新通知 HA"), icon="update", dim=not on)),
            ("zero", Row(KO_ZH(lang, "제로를 브로커로", "把 Zero 设为代理"), "✓" if s.made == "zero" else "",
                         icon="zero", more=True)),
            ("pi4", Row(KO_ZH(lang, "이 Pi 4를 브로커로", "把本机设为代理"), "✓" if s.made == "pi4" else "",
                        icon="chip", more=True)),
            ("help", Row(KO_ZH(lang, "HA 연결 방법", "连接 HA 的方法"), icon="info", more=True)),
            ("node", Row(KO_ZH(lang, "이름 (주제)", "名称 (主题)"), s.node_id(), icon="key")),
            ("forget", Row(KO_ZH(lang, "HA에서 지우기", "从 HA 删除"), icon="eject", dim=not on)),
        ]

    def pick(self, key, v):
        lang = v.lang
        b = self.bridge
        if b is None:
            return None
        s = b.store
        title = self.title(lang)
        if key == "on":
            if not s.on and not s.host and s.made != "zero":
                return Outcome(push=MqttBrokerScreen(self.core, self.fonts, self.svc),
                               toast=(title, KO_ZH(lang, "브로커 주소를 먼저 넣어요", "请先填写代理地址")))
            b.set_config(on=not s.on)
            return Outcome(toast=("MQTT", _on_off(s.on, lang)))
        if key == "state":
            return Outcome(push=LiveView(self.core, self.fonts, self.svc, KO_ZH(lang, "MQTT 상태", "MQTT 状态"),
                                         lambda: (True, status_lines(b, lang))))
        if key == "broker":
            return Outcome(push=MqttBrokerScreen(self.core, self.fonts, self.svc))
        if key == "disc":
            on = not s.discovery
            b.set_config(discovery=on)
            body = (KO_ZH(lang, "HA에 핀·장면·센서를 알려요", "向 HA 发布引脚·场景·传感器") if on
                    else KO_ZH(lang, "HA에서 이 기기를 지워요", "从 HA 删除本设备"))
            return Outcome(toast=(f"{KO_ZH(lang, 'HA 자동 발견', 'HA 自动发现')} {_on_off(on, lang)}", body))
        if key == "ents":
            return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(lang, "보내는 것", "发布的实体"),
                                         load=lambda: (True, entity_lines(b, lang))))
        if key == "resend":
            if not b.connected:
                return Outcome(toast=(title, KO_ZH(lang, "브로커에 붙어 있지 않아요", "未连接代理")))
            b.resend()
            return Outcome(toast=(title, KO_ZH(lang, "HA에 다시 알렸어요", "已重新通知 HA")))
        if key == "zero":
            return self._zero_broker(v)
        if key == "pi4":
            return self._pi4_broker(v)
        if key == "help":
            return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(lang, "HA 연결 방법", "连接 HA 的方法"),
                                         load=lambda: (True, help_lines(b, lang))))
        if key == "node":
            def done(text, v2):
                t = text.strip().lower()
                if not NODE_RE.match(t):
                    return Outcome(toast=(KO_ZH(v2.lang, "이름 (주제)", "名称 (主题)"),
                                          KO_ZH(v2.lang, "영문 소문자·숫자·_·- (32자까지)", "小写字母·数字·_·- (最多 32 个)")))
                b.set_config(node=t)
                return Outcome(pop=True, toast=(KO_ZH(v2.lang, "이름 (주제)", "名称 (主题)"), f"{s.base}/{t}/…"))
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, KO_ZH(lang, "이름 (주제)", "名称 (主题)"),
                                          done, value=s.node_id(), min_len=1, max_len=32, note=f"{s.base}/<…>/"))
        if key == "forget":
            ftitle = KO_ZH(lang, "HA에서 지우기", "从 HA 删除")

            def yes(v2):
                err = b.forget_ha()
                return Outcome(toast=(ftitle, msg(err, v2.lang) if err else
                                      KO_ZH(v2.lang, "지웠어요 (자동 발견 끔)", "已删除 (自动发现已关闭)")))
            return Outcome(push=ConfirmScreen(
                self.core, self.fonts, self.svc, ftitle,
                KO_ZH(lang, "HA에서 이 기기의 핀·장면·센서를 모두 지우고 자동 발견을 꺼요. 다시 켜면 다시 나타나요.",
                      "从 HA 删除本设备的全部引脚·场景·传感器并关闭自动发现。重新打开后会再次出现。"),
                yes, yes=KO_ZH(lang, "지우기", "删除"), danger=True))
        return None

    # 브로커 만들기
    def _made(self, where: str, password: str):
        """작업이 잘 끝나면 MQTT를 그 브로커로 켠다."""
        def on_end(state, v):
            b = self.bridge
            if state != "done" or b is None:
                return
            if where == "zero":
                z = self.zero
                host = zero_lan_ip(z) or (z.route.host if z is not None and z.route is not None else "")
            else:
                host = "127.0.0.1"
            b.set_config(on=True, host=host, port=broker.PORT, tls=False, user=broker.USER, password=password,
                         made=where)
        return on_end

    def _zero_broker(self, v):
        lang = v.lang
        title = KO_ZH(lang, "제로를 브로커로", "把 Zero 设为代理")
        z = self.zero
        p = self.zero_problem(lang)
        if p is None and not (z.has("jobs") and z.has("files")):
            p = (KO_ZH(lang, "에이전트가 예전 것이에요", "Zero 代理版本太旧"),
                 KO_ZH(lang, "제로 → 제로 업데이트에서 새로 넣어요", "在 Zero → Zero 更新 里升级"))
        if p is None and not z.admin:
            p = (KO_ZH(lang, "관리 기능이 꺼져 있어요", "管理功能已关闭"),
                 KO_ZH(lang, "제로에서 켜기: soundclock_zero.py --admin on", "在 Zero 上开启: soundclock_zero.py --admin on"))
        if p is not None:
            return Outcome(toast=p)

        def yes(v2):
            pw = broker.new_password()
            cmd = (f"bash {broker.ZERO_SH} {broker.ZERO_PW}; c=$?; rm -f {broker.ZERO_SH} {broker.ZERO_PW}; "
                   "exit $c")

            def go():
                ok, res = z.send_file(broker.pw_line(pw), broker.ZERO_PW, mode=0o600)
                if not ok:
                    return False, res
                ok, res = z.send_file(broker.SETUP_SCRIPT.encode(), broker.ZERO_SH, mode=0o600)
                if not ok:
                    return False, res
                ok, res = z.request("job_start", 15.0, kind="sh", cmd=cmd, title="MQTT 브로커 만들기", limit=900)
                if not ok:
                    return False, res
                if not isinstance(res, dict) or not res.get("jid"):
                    return False, "제로의 답이 이상해요"
                return True, RemoteJob(z, str(res["jid"]), str(res.get("title", "")))

            def done(ok, data, v3):
                if not ok:
                    return Outcome(toast=(title, msg(str(data), v3.lang)[:60]))
                return Outcome(push=ZJobView(self.core, self.fonts, self.svc, data, on_end=self._made("zero", pw)))
            self.jobs.start(go, KO_ZH(v2.lang, "보내는 중…", "发送中…"), done)
            return None
        return Outcome(push=ConfirmScreen(
            self.core, self.fonts, self.svc, title,
            KO_ZH(lang, "제로에 mosquitto(MQTT 브로커)를 깔고 사용자·비밀번호를 만들어요. 이 Pi 4와 Home Assistant가 "
                        "제로에 붙어요. 몇 분 걸려요.",
                  "在 Zero 上安装 mosquitto (MQTT 代理) 并创建用户和密码。本机和 Home Assistant 会连接到 Zero。需要几分钟。"),
            yes, yes=KO_ZH(lang, "만들기", "创建")))

    def _pi4_broker(self, v):
        lang = v.lang
        title = KO_ZH(lang, "이 Pi 4를 브로커로", "把本机设为代理")

        def yes(v2):
            pw = broker.new_password()
            job = BrokerJob(pw, popen=self.popen)
            return Outcome(push=ZJobView(self.core, self.fonts, self.svc, job, on_end=self._made("pi4", pw)))
        return Outcome(push=ConfirmScreen(
            self.core, self.fonts, self.svc, title,
            KO_ZH(lang, "이 Pi 4에 mosquitto(MQTT 브로커)를 깔고 사용자·비밀번호를 만들어요. Home Assistant가 "
                        "이 Pi 4에 붙어요. 몇 분 걸려요.",
                  "在本机安装 mosquitto (MQTT 代理) 并创建用户和密码。Home Assistant 会连接到本机。需要几分钟。"),
            yes, yes=KO_ZH(lang, "만들기", "创建")))


# ── 브로커 설정 ───────────────────────────────────────────────────────

class MqttBrokerScreen(MqttBits, ListScreen):
    app_id = "mqttbroker"

    def items(self, v):
        lang = v.lang
        b = self.bridge
        if b is None:
            return []
        s = b.store
        made = {"zero": KO_ZH(lang, "제로", "Zero"), "pi4": "Pi 4"}.get(s.made, "")
        return [
            ("host", Row(KO_ZH(lang, "주소", "地址"), (f"{made} · " if made else "") + (s.host or "-"), icon="nodes")),
            ("port", Row(KO_ZH(lang, "포트", "端口"), str(s.port), icon="net")),
            ("tls", Row("TLS", _on_off(s.tls, lang), icon="lock")),
            ("user", Row(KO_ZH(lang, "사용자", "用户名"), s.user or "-", icon="key")),
            ("pw", Row(KO_ZH(lang, "비밀번호", "密码"), MASK if s.password else "-", icon="lock")),
            ("find", Row(KO_ZH(lang, "브로커 찾기", "搜索代理"), icon="wifi", more=True)),
        ]

    def _entry(self, title: str, value: str, check, note: str = "", secret: bool = False, max_len: int = 64):
        """글자 넣기 → check(글, v) → 설정 dict 또는 (오류 말)."""
        b = self.bridge

        def done(text, v):
            res = check(text.strip(), v)
            if isinstance(res, str):
                return Outcome(toast=(title, res))
            b.set_config(**res)
            return Outcome(pop=True, toast=(title, KO_ZH(v.lang, "바꿨어요 · 다시 붙어요", "已更改 · 重新连接")))
        return Outcome(push=TextEntry(self.core, self.fonts, self.svc, title, done, value=value, secret=secret,
                                      max_len=max_len, note=note))

    def pick(self, key, v):
        lang = v.lang
        b = self.bridge
        if b is None:
            return None
        s = b.store
        if key == "host":
            def check(t, v2):
                if not host_ok(t):
                    return KO_ZH(v2.lang, "주소가 이상해요 (예: 192.168.0.10)", "地址格式不对 (例: 192.168.0.10)")
                return {"host": t, "made": ""}
            return self._entry(KO_ZH(lang, "브로커 주소", "代理地址"), s.host, check,
                               note=KO_ZH(lang, "IP나 이름 (예: homeassistant.local)", "IP 或主机名 (例: homeassistant.local)"))
        if key == "port":
            def check(t, v2):
                if not t.isdigit() or not 0 < int(t) < 65536:
                    return KO_ZH(v2.lang, "1~65535 숫자를 넣어요", "请输入 1~65535")
                return {"port": int(t)}
            return self._entry(KO_ZH(lang, "포트", "端口"), str(s.port), check, max_len=5,
                               note=KO_ZH(lang, "보통 1883 · TLS는 8883", "通常 1883 · TLS 用 8883"))
        if key == "tls":
            on = not s.tls
            port = s.port
            if on and port == broker.PORT:
                port = 8883
            elif not on and port == 8883:
                port = broker.PORT
            b.set_config(tls=on, port=port)
            return Outcome(toast=("TLS", f"{_on_off(on, lang)} · {KO_ZH(lang, '포트', '端口')} {port}"))
        if key == "user":
            def check(t, v2):
                if t and (len(t) > 64 or any(ch.isspace() for ch in t)):
                    return KO_ZH(v2.lang, "빈칸 없이 넣어요", "请勿包含空格")
                return {"user": t}
            return self._entry(KO_ZH(lang, "사용자", "用户名"), s.user, check,
                               note=KO_ZH(lang, "비워 두면 익명으로 붙어요", "留空则匿名连接"))
        if key == "pw":
            def check(t, v2):
                return {"password": t}
            return self._entry(KO_ZH(lang, "비밀번호", "密码"), "", check, secret=True, max_len=64,
                               note=KO_ZH(lang, "비워 두고 OK = 비밀번호 지우기", "留空按 OK = 清除密码"))
        if key == "find":
            return Outcome(push=MqttFindScreen(self.core, self.fonts, self.svc))
        return None


def find_targets(svc) -> tuple[list, list]:
    """브로커 찾기: 먼저 물어볼 이름들, 훑을 망 [(주소, 접두 길이)]."""
    first = ["127.0.0.1"]
    zs = getattr(svc, "zeros", None)
    links = zs.links() if zs is not None else [getattr(svc, "zero", None)]
    for z in links:                                      # 제로가 여럿이면 모두 (브로커는 어느 제로에나 있을 수 있다)
        if z is None or not z.online:
            continue
        if z.route is not None and z.route.host and z.route.host not in first:
            first.append(z.route.host)
        ip = zero_lan_ip(z)
        if ip and ip not in first:
            first.append(ip)
    first.append("homeassistant.local")                  # Home Assistant OS의 Mosquitto 애드온
    ifaces = []
    net = getattr(svc, "net", None)
    if net is not None:
        for kind in ("wifi", "lan"):
            for f in net.iface(kind):
                if f.v4:
                    ifaces.append((f.v4[0][0], f.v4[0][1]))
    return first, ifaces


class MqttFindScreen(MqttBits, ListScreen):
    app_id = "mqttfind"

    def __init__(self, core, fonts, svc, finder=None):
        super().__init__(core, fonts, svc)
        self.finder = finder or broker.find_brokers
        self.found: list | None = None

    def on_show(self, v):
        if self.found is None and not self.jobs.busy:
            self.search(v)

    def search(self, v) -> None:
        first, ifaces = find_targets(self.svc)
        self.jobs.start(lambda: (True, self.finder(first, ifaces)), KO_ZH(v.lang, "찾는 중…", "搜索中…"), self._got)

    def _got(self, ok, data, v):
        self.found = list(data) if ok and isinstance(data, list) else []
        self.list.sel = 0
        if not ok:
            return Outcome(toast=(self.title(v.lang), msg(str(data), v.lang)[:60]))
        return None

    def items(self, v):
        lang = v.lang
        if self.found is None:
            return []
        rows = [(f"h:{h}", Row(h, KO_ZH(lang, *KIND_TEXT.get(k, (k, k))), icon="home")) for h, k in self.found]
        if not rows:
            rows.append(("none", Row(KO_ZH(lang, "못 찾았어요", "未找到"), dim=True)))
        rows.append(("again", Row(KO_ZH(lang, "다시 찾기", "重新搜索"), icon="wifi")))
        return rows

    def pick(self, key, v):
        lang = v.lang
        b = self.bridge
        if key == "again":
            self.found = None
            self.search(v)
            return None
        if not key.startswith("h:") or b is None:
            return None
        host = key[2:]
        kind = next((k for h, k in (self.found or []) if h == host), "")
        b.set_config(host=host, port=broker.PORT, tls=False, made="")
        body = host
        if kind == "auth" and not b.store.user:
            body += " · " + KO_ZH(lang, "사용자·비밀번호를 넣어요", "请填写用户名和密码")
        return Outcome(pop=True, toast=(KO_ZH(lang, "브로커", "代理"), body))


FACTORIES = {"mqtt": MqttApp}
