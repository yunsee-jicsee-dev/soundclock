"""제로 묶음 화면 (4단계): 제로 연결(찾기·짝·설정·도움말), 상태, 핀, 핀맵, 센서, 네트워크(Wi-Fi 바꾸기), 전원.

모든 일은 LCD와 키만으로 한다. 제로에 묻는 일(요청)은 JobHolder로 백그라운드에서 돌리고,
끝나면 알림을 띄운다. 제로가 끊겨 있어도 화면은 열리고, 무엇을 하면 되는지 알려 준다.
"""
from __future__ import annotations

import dataclasses

from ..gpio.pinctrl import parse_pinctrl
from ..net import nm
from ..net.text import msg, throttle_text  # noqa: F401 (throttle_text: 이 화면들이 쓴다)
from ..render.pages import W, _faces, _text
from ..zero.backend import ZERO_LOCKED, is_zero, zero_slot
from ..zero import logins
from ..zero.discover import path_text
from ..zero.names import josa, slotify
from . import fmt
from .base import ListView, Outcome, Row, Screen, tr
from .form import delete_via
from .gpio_apps import PinDetail, PinMapApp, _pin_rows, _setting
from .widgets import CodeEntry, ConfirmScreen, JobHolder, TextEntry, draw_kv, draw_lines, job_toast, wrap

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def _on_off(on: bool, lang: str) -> str:
    return KO_ZH(lang, "켬", "开") if on else KO_ZH(lang, "끔", "关")


def rate_text(bps) -> str:
    """바이트/초 → 850KB/s · 1.2MB/s."""
    b = float(bps or 0)
    if b >= 1 << 20:
        return f"{b / (1 << 20):.1f}MB/s"
    return f"{b / 1024:.0f}KB/s"


def short_model(model: str) -> str:
    return (model or "").replace("Raspberry Pi ", "").replace(" Rev ", " r")[:22]


def wifi_error(text: str, lang: str) -> str:
    """nmcli 영어 오류 → 짧은 말."""
    t = str(text)
    if "Secrets were required" in t or "802-11-wireless-security.psk" in t or "psk: property is invalid" in t:
        return KO_ZH(lang, "비밀번호가 틀렸거나 필요해요", "密码错误或需要密码")
    if "No network with SSID" in t:
        return KO_ZH(lang, "그 Wi-Fi가 안 보여요", "找不到这个 Wi-Fi")
    if "Timeout" in t or "timed out" in t:
        return KO_ZH(lang, "시간이 너무 걸려요 (신호가 약해요?)", "超时 (信号太弱?)")
    return msg(t, lang)[:60]



def slot_svc(svc, slot: int):
    """제로 N의 화면이 쓸 Services (zero = 제로 N의 연결, zslot = N). slot 0이면 그대로."""
    if not slot or svc is None:
        return svc
    zs = getattr(svc, "zeros", None)
    z = zs.link(slot) if zs is not None else (svc.zero if slot == 1 else None)
    return dataclasses.replace(svc, zero=z, zslot=slot)


class ZeroBits:
    """제로 화면들이 같이 쓰는 것: 연결·네트워크 감시와, 쓸 수 없을 때의 안내.

    제로가 여러 대면 화면마다 맡은 칸이 있다 (svc.zslot, 없으면 1). svc.zero는 그 칸의 연결.
    """

    @property
    def zero(self):
        return getattr(self.svc, "zero", None) if self.svc is not None else None

    @property
    def zeros(self):
        return getattr(self.svc, "zeros", None) if self.svc is not None else None

    @property
    def slot(self) -> int:
        """이 화면이 맡은 제로 칸 (1~4)."""
        return int(getattr(self.svc, "zslot", 0) or 0) or 1 if self.svc is not None else 1

    @property
    def multi(self) -> bool:
        zs = self.zeros
        return zs is not None and zs.multi

    def slot_id(self, app_id: str) -> str:
        """같은 칸의 다른 앱 id ("zstatus" → 칸이 정해져 있으면 "zstatus@2")."""
        n = int(getattr(self.svc, "zslot", 0) or 0) if self.svc is not None else 0
        return f"{app_id}@{n}" if n else app_id

    def zname(self, text: str, lang: str) -> str:
        """맨 앞 "제로"를 칸 번호와 함께 ("제로가 …" → "제로 2가 …"). 한 대면 그대로."""
        return slotify(text, self.slot, lang) if self.multi else text

    def mine(self, name: str) -> bool:
        """이 칸 제로의 핀인지 (zero.이름 = 제로 1, zero2.이름 = 제로 2)."""
        return is_zero(name) and zero_slot(name) == self.slot

    @property
    def net(self):
        return getattr(self.svc, "net", None) if self.svc is not None else None

    def zero_problem(self, lang: str, need_online: bool = True) -> tuple[str, str] | None:
        """(제목, 할 일) 또는 None (쓸 수 있음)."""
        return self.link_problem(self.zero, self.slot, lang, need_online)

    def link_problem(self, z, n: int, lang: str, need_online: bool = True) -> tuple[str, str] | None:
        """제로 n번 칸의 연결 z를 쓸 수 없는 까닭 (성능 창처럼 여러 제로를 한 화면에서 볼 때)."""
        multi = self.multi
        where = (KO_ZH(lang, f"제로 → 제로 {n} → 제로 연결", f"Zero → Zero {n} → 连接 Zero") if multi
                 else KO_ZH(lang, "제로 → 제로 연결", "Zero → 连接 Zero"))
        if z is None:
            return (KO_ZH(lang, f"제로 {n} 연결을 못 써요", f"无法使用 Zero {n} 连接") if multi
                    else KO_ZH(lang, "제로 연결을 못 써요", "无法使用 Zero 连接"),
                    KO_ZH(lang, "프로그램을 다시 켜 보세요", "请重启程序"))
        if not z.paired:
            title = (KO_ZH(lang, f"제로 {n}{josa(n, '과', '와')} 짝을 안 맺었어요", f"Zero {n} 还没有配对") if multi
                     else KO_ZH(lang, "짝을 맺은 제로가 없어요", "还没有配对的 Zero"))
            return title, where + KO_ZH(lang, " → 찾기 · 짝 맺기", " → 寻找 · 配对")
        if not z.enabled:
            return (KO_ZH(lang, "제로 연결을 꺼 뒀어요", "Zero 连接已关闭"),
                    KO_ZH(lang, f"{where}에서 켜요", f"在 {where} 里打开"))
        if need_online and not z.online:
            why = msg(z.problem, lang) if z.problem else KO_ZH(lang, "연결 중", "连接中")
            tip = (KO_ZH(lang, f"제로 {n} 전원과 케이블(데이터 포트)을 확인하세요",
                         f"请检查 Zero {n} 电源和数据线 (USB 数据口)") if multi
                   else KO_ZH(lang, "제로 전원과 케이블(데이터 포트)을 확인하세요", "请检查 Zero 电源和数据线 (USB 数据口)"))
            state = slotify(z.state_text(lang), n, lang) if multi else z.state_text(lang)
            return (state if z.denied else why), tip
        return None

    def draw_problem(self, fb, v, need_online: bool = True) -> bool:
        p = self.zero_problem(v.lang, need_online)
        if p is None:
            return False
        t = v.theme
        ui, small = _faces(v.lang)
        self.core.blit_mask(fb, W // 2 - 6, 24, _icon("zero"), t.dim)
        _text(self.core, self.fonts, fb, p[0][:24], W // 2, 44, ui, t.accent, "center")
        y = 64
        for line in wrap(self, p[1], 148)[:3]:
            _text(self.core, self.fonts, fb, line, W // 2, y, small, t.fg, "center")
            y += 12
        return True


def _icon(name):
    from .icons import icon_mask
    return icon_mask(name)


class ZeroScreen(ZeroBits, Screen):
    @property
    def hub(self):
        return getattr(self.svc, "hub", None) if self.svc is not None else None


class ListScreen(ZeroScreen):
    """줄 목록 + 백그라운드 일 하나. items(v) → [(키, Row)], pick(키, v) → Outcome."""
    uses = frozenset({"up", "down", "enter", "right"})
    repeat = True
    need_online = False              # 제로가 붙어 있어야 쓰는 화면 (아니면 안내를 그린다)

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView()
        self.jobs = JobHolder()

    def items(self, v) -> list[tuple[str, Row]]:
        return []

    def pick(self, key: str, v) -> Outcome | None:
        return None

    def corner(self, v):
        if self.need_online and self.zero_problem(v.lang) is not None:
            return ""
        n = len(self.items(v))
        return f"{self.list.sel + 1}/{n}" if n > 6 else ""

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "pick")), ("ud", "")]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        items = self.items(v)
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(items))
            return None
        if base in ("enter", "right") and items:
            self.list.clamp(len(items))
            if self.jobs.busy:
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "하는 중이에요. 잠시만요", "处理中，请稍候")))
            return self.pick(items[self.list.sel][0], v)
        return None

    def tick(self, dt, v):
        self.list.tick(dt)
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        self.list.draw(self.core, self.fonts, fb, [r for _, r in self.items(v)], v)
        self.jobs.draw(self, fb, v)


# ── 제로 연결 (짝·설정) ───────────────────────────────────────────────

class ZConnectApp(ListScreen):
    app_id = "zconnect"

    def _usb_dev(self) -> str:
        net = self.net
        if net is None:
            return ""
        devs = [f.name for f in net.usb_net_ifaces()]
        z = self.zero
        if z is not None and z.route is not None and z.route.ifname in devs:
            return z.route.ifname
        return devs[0] if devs else ""

    def _sharing(self) -> bool:
        net = self.net
        return bool(net is not None and any(d.get("conn") == nm.SHARE_CONN for d in net.nmdev.values()))

    def items(self, v):
        lang = v.lang
        z = self.zero
        if z is None:
            return [("none", Row(KO_ZH(lang, "제로 연결을 못 써요", "无法使用 Zero 连接"), dim=True))]
        state = z.state_text(lang)
        if z.online and z.latency_ms is not None:
            state += f" {z.latency_ms:.0f}ms"
        out = [("state", Row(KO_ZH(lang, "상태", "状态"), state, icon="zero", more=z.paired)),
               ("on", Row(KO_ZH(lang, "제로 연결", "Zero 连接"), _on_off(v.state.zero_on, lang), icon="power")),
               ("find", Row(KO_ZH(lang, "찾기 · 짝 맺기", "寻找 · 配对"), icon="key", more=True)),
               ("off", Row(KO_ZH(lang, "끊기면 핀", "断开时引脚"),
                           KO_ZH(lang, "그대로", "保持") if v.state.zero_off_mode == "keep" else KO_ZH(lang, "끄기", "关闭"),
                           icon="pin"))]
        dev, share = self._usb_dev(), self._sharing()
        out.append(("share", Row(KO_ZH(lang, "USB로 인터넷 주기", "经 USB 共享网络"),
                                 _on_off(share, lang) if (dev or share) else KO_ZH(lang, "USB 없음", "无 USB"),
                                 icon="usb", dim=not dev and not share)))
        net = self.net
        if net is not None and net.hijack:
            out.append(("fix", Row(KO_ZH(lang, "인터넷 길 되찾기", "恢复上网线路"), net.hijack.get("dev", ""),
                                   icon="nodes")))
        out.append(("sshinst", Row(KO_ZH(lang, "SSH로 설치 · 업데이트", "通过 SSH 安装 · 更新"), icon="lock", more=True)))
        if z.paired:
            out.append(("unpair", Row(KO_ZH(lang, "짝 풀기", "解除配对"), z.store.hostname[:12], icon="key")))
        out.append(("help", Row(KO_ZH(lang, "도움말", "帮助"), icon="info", more=True)))
        return out

    def pick(self, key, v):
        lang = v.lang
        z = self.zero
        if z is None:
            return None
        if key == "state":
            return Outcome(push=self.slot_id("zstatus")) if z.paired else None
        if key == "on":
            on = not v.state.zero_on
            return Outcome(setting=_setting("zero_on", on),
                           toast=(KO_ZH(lang, "제로 연결", "Zero 连接"), _on_off(on, lang)))
        if key == "find":
            return Outcome(push=ZFindScreen(self.core, self.fonts, self.svc))
        if key == "off":
            mode = "off" if v.state.zero_off_mode == "keep" else "keep"
            body = (KO_ZH(lang, "끊기고 10초 뒤 제로 핀을 모두 꺼요", "断开 10 秒后关闭全部引脚") if mode == "off"
                    else KO_ZH(lang, "끊겨도 제로 핀은 마지막 값 그대로", "断开后引脚保持原值"))
            return Outcome(setting=_setting("zero_off_mode", mode), toast=(KO_ZH(lang, "끊기면 핀", "断开时引脚"), body))
        if key == "share":
            return self._share(v)
        if key == "fix":
            net = self.net
            dev = (net.hijack or {}).get("dev", "") if net is not None else ""
            run = net.run if net is not None else nm.run_cmd
            title = KO_ZH(lang, "인터넷 길 되찾기", "恢复上网线路")

            def yes(v2):
                self.jobs.start(lambda: nm.never_default(run, dev), KO_ZH(lang, "바꾸는 중…", "更改中…"),
                                self._net_done(title))
                return None
            return Outcome(push=ConfirmScreen(
                self.core, self.fonts, self.svc, title,
                KO_ZH(lang, f"인터넷이 USB({dev})로 가고 있어요. USB는 제로와 이야기만 하게 바꿔요. "
                            "인터넷은 Wi-Fi·랜선으로 가요.",
                      f"网络走了 USB ({dev})。把 USB 改为只和 Zero 通信，上网走 Wi-Fi·网线。"), yes))
        if key == "unpair":
            title = KO_ZH(lang, "짝 풀기", "解除配对")

            def yes(v2):
                self.jobs.start(z.unpair, KO_ZH(lang, "푸는 중…", "解除中…"), job_toast(title))
                return None
            return Outcome(push=ConfirmScreen(
                self.core, self.fonts, self.svc, title,
                KO_ZH(lang, "이 Pi 4와 제로의 짝을 풀어요. 다시 쓰려면 코드 6자리로 짝을 맺어요. 제로 핀 설정은 남아요.",
                      "解除这台 Pi 4 与 Zero 的配对。再用时需输入 6 位配对码。Zero 引脚设置会保留。"),
                yes, yes=KO_ZH(lang, "풀기", "解除"), danger=True))
        if key == "help":
            return Outcome(push=ZHelpScreen(self.core, self.fonts, self.svc))
        if key == "sshinst":
            from .zero_admin_apps import SshWizard
            return Outcome(push=SshWizard(self.core, self.fonts, self.svc))
        return None

    def _net_done(self, title):
        def done(ok, data, v):
            if self.net is not None:
                self.net.refresh()
            if self.zero is not None:
                self.zero.kick()                       # 주소가 바뀌었을 수 있다 → 바로 다시 찾기
            return Outcome(toast=(title, msg(str(data), v.lang)[:60]))
        return done

    def _share(self, v):
        lang = v.lang
        net = self.net
        title = KO_ZH(lang, "USB로 인터넷 주기", "经 USB 共享网络")
        if net is None:
            return Outcome(toast=(title, KO_ZH(lang, "네트워크 감시가 꺼져 있어요", "网络监视未运行")))
        run = net.run
        if self._sharing():
            def off(v2):
                self.jobs.start(lambda: nm.unshare(run), KO_ZH(lang, "끄는 중…", "关闭中…"), self._net_done(title))
                return None
            return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, title,
                                              KO_ZH(lang, "USB로 제로에게 인터넷 나눠 주기를 꺼요.",
                                                    "关闭经 USB 给 Zero 共享网络。"), off))
        dev = self._usb_dev()
        if not dev:
            return Outcome(toast=(title, KO_ZH(lang, "제로를 USB 데이터 포트로 꽂아 주세요", "请用 USB 数据口连接 Zero")))

        def on(v2):
            self.jobs.start(lambda: nm.share_to_zero(run, dev), KO_ZH(lang, "켜는 중…", "打开中…"),
                            self._net_done(title))
            return None
        return Outcome(push=ConfirmScreen(
            self.core, self.fonts, self.svc, title,
            KO_ZH(lang, f"Pi 4 인터넷을 USB({dev})로 제로에게 나눠 줘요. 제로는 Wi-Fi 없이도 인터넷을 써요. "
                        "연결이 몇 초 끊겼다 다시 붙어요.",
                  f"经 USB ({dev}) 把 Pi 4 的网络共享给 Zero。Zero 不用 Wi-Fi 也能上网。连接会断开几秒后恢复。"), on))


class ZFindScreen(ListScreen):
    """제로 찾기 → 고르기 → 코드 6자리. "주소로 찾기"에 넣은 주소는 제로 칸마다 기억해서 다음에도 같이 찾는다."""
    app_id = "zfind"

    def __init__(self, core, fonts, svc, memory: logins.LoginMemory | None = None):
        super().__init__(core, fonts, svc)
        self.memory = memory or logins.shared()
        self.found: list | None = None
        self.target = self.memory.get(self.slot).get("find", "")

    def on_show(self, v):
        if self.found is None and not self.jobs.busy:
            self._search(v, self.target)

    def _search(self, v, target: str = "") -> None:
        z = self.zero
        if z is None:
            return
        self.target = target
        targets = [target] if target else []
        self.jobs.start(lambda: (True, z.discover(timeout=2.0, targets=targets)),
                        KO_ZH(v.lang, "찾는 중…", "寻找中…"), self._found)

    def _found(self, ok, data, v):
        self.found = list(data) if ok and isinstance(data, list) else []
        self.list.sel = 0
        if not self.found:
            return Outcome(toast=(KO_ZH(v.lang, "제로 찾기", "寻找 Zero"),
                                  KO_ZH(v.lang, "못 찾았어요 · 아래 도움말을 봐요", "没找到 · 请看下面的帮助")))
        return None

    def items(self, v):
        lang = v.lang
        z = self.zero
        mine = z.store.id if z is not None else ""
        out = []
        for f in self.found or []:
            label = ("● " if f.id == mine else "") + (f.host or f.id[:8])
            paths = "·".join(path_text(p, lang) for p in f.paths)
            out.append((f"f:{f.id}", Row(label[:16], paths, icon="zero", more=True)))
        out.append(("again", Row(KO_ZH(lang, "다시 찾기", "重新寻找"), icon="nodes")))
        out.append(("addr", Row(KO_ZH(lang, "주소로 찾기", "按地址寻找"), self.target[:14], icon="net", more=True)))
        out.append(("help", Row(KO_ZH(lang, "안 보일 때", "找不到时"), icon="info", more=True)))
        return out

    def pick(self, key, v):
        lang = v.lang
        z = self.zero
        if z is None:
            return None
        if key == "again":
            self._search(v, self.target)
            return None
        if key == "addr":
            def done(text, v2):
                self.memory.put(self.slot, find=text.strip())          # 비우고 OK = 잊기
                self._search(v2, text.strip())
                return Outcome(pop=True)
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, KO_ZH(lang, "제로 주소", "Zero 地址"), done,
                                          value=self.target or "", min_len=0, max_len=40,
                                          note=KO_ZH(lang, "IP 또는 이름.local · 비우면 잊기", "IP 或 名称.local · 留空 = 忘记")))
        if key == "help":
            return Outcome(push=ZHelpScreen(self.core, self.fonts, self.svc, page=2))
        if key.startswith("f:"):
            f = next((x for x in self.found or [] if x.id == key[2:]), None)
            if f is None:
                return None
            if f.id == z.store.id and z.online:
                return Outcome(toast=(f.host or f.id[:8], KO_ZH(lang, "이미 짝이고 연결돼 있어요", "已配对并已连接")))
            name = f.host or f.id[:8]
            return Outcome(push=PairCodeEntry(self.core, self.fonts, self.svc, f, name, lang))
        return None

    def render(self, fb, v):
        if self.found is None and self.jobs.busy:
            t = v.theme
            ui, small = _faces(v.lang)
            self.icon(fb, "nodes", W // 2 - 18, 30, t.dim, 3)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "제로를 찾는 중…", "正在寻找 Zero…"), W // 2, 74, ui, t.fg,
                  "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "USB · 랜선 · Wi-Fi", "USB · 网线 · Wi-Fi"), W // 2, 92,
                  small, t.dim, "center")
            return
        super().render(fb, v)


class PairCodeEntry(CodeEntry):
    """고른 제로에 코드 6자리로 짝 맺기. 맞으면 제로 연결 화면으로 돌아간다."""

    def __init__(self, core, fonts, svc, found, name: str, lang: str):
        super().__init__(core, fonts, svc, KO_ZH(lang, f"{name} 코드", f"{name} 配对码"), self._go,
                         note=KO_ZH(lang, "제로를 설치할 때 나온 숫자 6자리", "安装 Zero 时显示的 6 位数字"))
        self.found = found

    def _go(self, code: str, v):
        z = getattr(self.svc, "zero", None)
        if z is None:
            return None
        title = KO_ZH(v.lang, "짝 맺기", "配对")

        def done(ok, data, v2):
            text = msg(str(data), v2.lang)
            if ok:
                return Outcome(pop=2, toast=(title, text))       # 코드 칸 + 찾기 화면을 닫는다
            self.digits = [None] * self.n                        # 틀리면 처음부터
            self.cur = 0
            return Outcome(toast=(title, text[:60]))
        self.jobs.start(lambda: z.pair(self.found, code), KO_ZH(v.lang, "짝 맺는 중…", "配对中…"), done)
        return None


HELP = {
    "ko": [
        ("연결하는 길", "USB 케이블이 제일 쉬워요. 제로의 가운데 포트(USB, 데이터)를 Pi 4의 USB에 꽂으면 "
                    "전원도 같이 가요. 바깥쪽 PWR IN은 전원만이라 연결이 안 돼요. 랜선·같은 Wi-Fi도 돼요."),
        ("처음 설치", "1) Imager로 제로 SD를 만들어요 (사용자·Wi-Fi·SSH). 2) Pi 4에서 "
                  "zero/push_to_zero.sh 사용자@이름.local 3) 끝에 나온 숫자 6자리를 '찾기 · 짝 맺기'에 넣어요."),
        ("안 보일 때", "제로가 다 켜질 때까지 1분쯤 기다려요. 손님용 Wi-Fi는 기기끼리 막혀요 → USB나 집 Wi-Fi. "
                   "'주소로 찾기'에 IP나 이름.local을 넣어 봐요. 번개 표시는 전원 부족이에요."),
        ("끊겼을 때", "Pi 4가 1~5초마다 다시 찾아요 (USB → 랜선 → Wi-Fi 순). '끊기면 핀'이 그대로면 마지막 값을 "
                  "지키고, 끄기면 10초 뒤 모두 꺼요. 끊긴 동안 바꾼 값은 다시 붙으면 맞춰요."),
        ("인터넷", "USB로 꽂으면 Pi 4 인터넷이 USB로 갈 수 있어요 (알림이 떠요). '인터넷 길 되찾기'나 "
                 "'USB로 인터넷 주기'로 고쳐요. 제로 Wi-Fi를 바꾸고 2분 안에 다시 닿지 않으면 예전 Wi-Fi로 돌아가요."),
    ],
    "zh": [
        ("连接方式", "USB 线最简单。把 Zero 中间的接口 (USB 数据口) 接到 Pi 4 的 USB，同时供电。外侧 PWR IN 只供电，"
                 "不能通信。网线或同一 Wi-Fi 也可以。"),
        ("首次安装", "1) 用 Imager 制作 Zero 的 SD 卡 (用户·Wi-Fi·SSH)。2) 在 Pi 4 上运行 "
                 "zero/push_to_zero.sh 用户@名称.local 3) 把最后显示的 6 位数字输入到「寻找 · 配对」。"),
        ("找不到时", "等 Zero 完全开机约 1 分钟。访客 Wi-Fi 会隔离设备 → 用 USB 或家里的 Wi-Fi。"
                 "在「按地址寻找」输入 IP 或 名称.local。闪电标志表示电源不足。"),
        ("断开时", "Pi 4 每 1~5 秒重新寻找 (USB → 网线 → Wi-Fi)。「断开时引脚」为保持则保留最后的值，"
                "为关闭则 10 秒后全部关闭。断开期间的更改会在重连后同步。"),
        ("网络", "用 USB 连接后 Pi 4 可能经 USB 上网 (会有提醒)。用「恢复上网线路」或「经 USB 共享网络」解决。"
               "Zero 换 Wi-Fi 后 2 分钟内连不上就会恢复原来的 Wi-Fi。"),
    ],
}


class ZHelpScreen(Screen):
    app_id = "zhelp"
    uses = frozenset({"left", "right"})

    def __init__(self, core, fonts, svc, page: int = 0):
        super().__init__(core, fonts, svc)
        self.page = page

    def corner(self, v):
        return f"{self.page + 1}/{len(HELP['ko'])}"

    def hints(self, lang):
        return [("lr", tr(lang, "page"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            if self.page == 0:
                return Outcome(pop=True)
            self.page -= 1
        elif base == "right":
            self.page = min(len(HELP["ko"]) - 1, self.page + 1)
        return None

    def render(self, fb, v):
        t = v.theme
        ui, _ = _faces(v.lang)
        head, body = HELP["zh" if v.lang == "zh" else "ko"][self.page]
        _text(self.core, self.fonts, fb, head, 6, 16, ui, t.accent)
        draw_lines(self, fb, v, wrap(self, body, 150), 32, max_lines=7, x=5, step=11)
        for i in range(len(HELP["ko"])):
            self.core.fill_rect(fb, 58 + i * 9, 113, 5, 2, t.accent if i == self.page else t.dim)


# ── 제로 상태 ─────────────────────────────────────────────────────────

class ZStatusApp(ZeroScreen):
    app_id = "zstatus"
    uses = frozenset({"left", "right", "enter"})
    PAGES = 2

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.page = 0

    def corner(self, v):
        return f"{self.page + 1}/{self.PAGES}"

    def hints(self, lang):
        h = [("lr", tr(lang, "page"))]
        z = self.zero
        if z is not None and z.paired and not z.online:
            h.append(("OK", KO_ZH(lang, "다시 연결", "重连")))
        return h

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            if self.page == 0:
                return Outcome(pop=True)
            self.page -= 1
        elif base == "right":
            self.page = min(self.PAGES - 1, self.page + 1)
        elif base == "enter":
            z = self.zero
            if z is not None and z.paired and not z.online:
                z.kick()
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "다시 찾아요", "重新寻找")))
        return None

    def render(self, fb, v):
        if self.draw_problem(fb, v, need_online=False):
            return
        [self._info, self._temps][self.page](fb, v)
        for i in range(self.PAGES):
            self.core.fill_rect(fb, 72 + i * 9, 113, 5, 2, v.theme.accent if i == self.page else v.theme.dim)

    def _info(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        z = self.zero
        lang = v.lang
        st = z.status if z.online else {}
        head = z.state_text(lang)
        if z.online and z.latency_ms is not None:
            head += f" · {z.latency_ms:.0f}ms"
        _text(self.core, self.fonts, fb, head, 6, 16, ui, t.accent if z.online else t.fg)
        host = z.hello.get("host") or z.store.hostname
        model = short_model(z.hello.get("model") or z.store.model)
        _text(self.core, self.fonts, fb, f"{host} · {model}"[:30], 6, 31, small, t.dim)
        if not z.online:
            tip = KO_ZH(lang, "제로 전원과 케이블(데이터 포트)을 확인하세요", "请检查 Zero 电源和数据线 (USB 数据口)")
            if z.denied:
                tip = KO_ZH(lang, "제로 연결 → 찾기 · 짝 맺기로 다시 짝을 맺어요", "在「连接 Zero → 寻找 · 配对」里重新配对")
            elif not z.enabled:
                tip = KO_ZH(lang, "제로 연결에서 켜요", "在「连接 Zero」里打开")
            draw_lines(self, fb, v, wrap(self, tip, 148), 46, t.fg, max_lines=2)
            ago = fmt.dur(max(0.0, v.now - z.since), lang) if z.since else "-"
            draw_kv(self, fb, v, [(KO_ZH(lang, "끊긴 지", "已断开"), ago),
                                  (KO_ZH(lang, "주소", "地址"), ", ".join(z.store.addrs[:2]) or "-")], 72)
            return
        temp = st.get("temp")
        cpu = st.get("cpu")
        mem = st.get("mem")
        rows = [(KO_ZH(lang, "온도 · CPU", "温度 · CPU"),
                 f"{temp:.1f}°C" if isinstance(temp, (int, float)) else "-")]
        if isinstance(cpu, (int, float)):
            rows[0] = (rows[0][0], rows[0][1] + f" · {cpu:.0f}%")
        rows.append((KO_ZH(lang, "메모리", "内存"),
                     f"{mem[0]}/{mem[1]}MB" if isinstance(mem, list) and len(mem) == 2 else "-"))
        up = st.get("up")
        rows.append((KO_ZH(lang, "켜진 지", "运行"), fmt.dur(up, lang) if isinstance(up, (int, float)) else "-"))
        rows.append((KO_ZH(lang, "전원", "电源"), throttle_text(st.get("throttled"), lang)))
        if st.get("jobs"):
            rows.append((KO_ZH(lang, "작업", "任务"), KO_ZH(lang, f"{st['jobs']}개 도는 중", f"{st['jobs']} 个运行中")))
        if st.get("rr"):
            rows.append((KO_ZH(lang, "업데이트", "更新"), KO_ZH(lang, "다시 켜야 해요", "需要重启")))
        wifi = st.get("wifi")
        if isinstance(wifi, dict):
            rows.append(("Wi-Fi", f"{wifi.get('ssid', '')[:12]} {wifi.get('dbm', '')}dBm"))
        r = z.route
        rows.append((KO_ZH(lang, "길", "线路"), f"{path_text(r.path, lang)} {r.label()}"[:24] if r else "-"))
        if st and not st.get("gpio", True):
            rows.append(("GPIO", KO_ZH(lang, "없음 (gpiozero)", "无 (gpiozero)")))
        draw_kv(self, fb, v, rows[:6], 44, 11)

    def _temps(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        z = self.zero
        pts = list(z.temps)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "제로 온도 · 5분", "Zero 温度 · 5 分钟"), 6, 16, small, t.fg)
        if len(pts) < 2:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "모으는 중…", "收集中…"), W // 2, 56, ui, t.dim, "center")
            return
        temps = [p[1] for p in pts]
        lo, hi = min(temps), max(temps)
        if hi - lo < 5:
            mid = (hi + lo) / 2
            lo, hi = mid - 2.5, mid + 2.5
        x0, x1, y0, y1 = 8, 152, 32, 96
        self.core.fill_rect(fb, x0, y1 + 1, x1 - x0, 1, t.dim)
        n = len(temps)
        prev = None
        for i, c in enumerate(temps):
            x = x0 + int(round(i * (x1 - x0 - 1) / max(1, n - 1)))
            y = y1 - int(round((c - lo) / (hi - lo) * (y1 - y0)))
            if prev is not None:
                ya, yb = sorted((prev[1], y))
                self.core.fill_rect(fb, x, ya, 1, yb - ya + 1, t.accent if c >= 70 else t.fg)
            else:
                self.core.fill_rect(fb, x, y, 1, 1, t.fg)
            prev = (x, y)
        _text(self.core, self.fonts, fb, f"{hi:.0f}°", 154, y0 - 2, small, t.dim, "right")
        _text(self.core, self.fonts, fb, f"{lo:.0f}°", 154, y1 - 10, small, t.dim, "right")
        _text(self.core, self.fonts, fb, f"{temps[-1]:.1f}°C", W // 2, 100, small, t.accent, "center")


# ── 제로 핀 ───────────────────────────────────────────────────────────

class ZPinsApp(ZeroScreen):
    app_id = "zpins"
    uses = frozenset({"up", "down", "enter", "right", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView()

    def _names(self) -> list[str]:
        hub = self.hub
        return [n for n in hub.gpio.names if self.mine(n)] if hub is not None else []

    def corner(self, v):
        z = self.zero
        if z is None or not z.paired:
            return ""
        return KO_ZH(v.lang, "연결됨", "已连接") if z.online else KO_ZH(v.lang, "끊김", "断开")

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "toggle")), ("right", KO_ZH(lang, "자세히", "详情"))]

    def key(self, cmd, v):
        hub = self.hub
        if hub is None:
            return None
        names = self._names()
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(names) + 1)
            return None
        self.list.clamp(len(names) + 1)
        from .edit_apps import PinEdit
        if self.list.sel >= len(names):                  # "+ 새 제로 핀"
            if base in ("enter", "right"):
                dev = "zero" if self.slot <= 1 else f"zero{self.slot}"
                return Outcome(push=PinEdit(self.core, self.fonts, self.svc, None, v.lang, dev=dev))
            return None
        name = names[self.list.sel]
        if base == "del":
            return delete_via(PinEdit(self.core, self.fonts, self.svc, name, v.lang), v)
        spec = hub.gpio.spec(name)
        if base == "right" or not spec.is_output:
            return Outcome(push=PinDetail(self.core, self.fonts, self.svc, name))
        if base == "enter":
            value = "0deg" if spec.mode == "servo" else "toggle"
            err = hub.gpio.set(name, value, "lcd", v.now)
            if err:
                return Outcome(toast=(spec.title, err))
            if not hub.gpio.remote_online(name):
                return Outcome(toast=(spec.title, self.zname(KO_ZH(v.lang, "제로가 끊겨 있어요 · 연결되면 맞춰요",
                                                                   "Zero 已断开 · 连上后同步"), v.lang)))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        hub = self.hub
        if hub is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "GPIO가 꺼져 있어요", "GPIO 已关闭"), W // 2, 50,
                  _faces(v.lang)[0], v.theme.accent, "center")
            return
        names = self._names()
        rows = _pin_rows(hub, v.lang, names) + [Row(KO_ZH(v.lang, "+ 새 제로 핀", "+ 新 Zero 引脚"), icon="pin")]
        self.list.draw(self.core, self.fonts, fb, rows, v)
        z = self.zero
        if not names and len(rows) <= 4:
            _, small = _faces(v.lang)
            note = (KO_ZH(v.lang, "먼저 제로 연결에서 짝을 맺어요", "请先在「连接 Zero」里配对")
                    if z is None or not z.paired else KO_ZH(v.lang, "제로 GPIO를 여기서 등록해요", "在这里登记 Zero 的 GPIO"))
            _text(self.core, self.fonts, fb, note, W // 2, 60, small, v.theme.dim, "center")


# ── 제로 핀맵 ─────────────────────────────────────────────────────────

class ZPinMapApp(ZeroBits, PinMapApp):
    """제로의 40핀. 그림은 Pi 4 핀맵과 같고, 핀 상태(pinctrl)는 제로에 물어본다 (2초마다)."""
    app_id = "zpinmap"
    wants_pinctrl = False

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.jobs = JobHolder()
        self.table: dict = {}
        self.table_at = -99.0
        self.err = ""

    def _names(self) -> dict:
        hub = self.hub
        if hub is None:
            return {}
        return {hub.gpio.spec(n).pin: n for n in hub.gpio.names if self.mine(n)}

    def _locked(self) -> dict:
        return dict(ZERO_LOCKED)

    def _table(self) -> dict:
        return self.table

    def _table_note(self, v) -> str:
        z = self.zero
        if z is None or not z.online:
            return KO_ZH(v.lang, "제로 끊김", "Zero 断开")
        return self.err

    def tick(self, dt, v):
        self.jobs.poll(v)
        z = self.zero
        if z is not None and z.online and not self.jobs.busy and v.now - self.table_at > 2.0:
            self.table_at = v.now
            self.jobs.start(lambda: z.request("pinctrl", 5.0), "", self._got)

    def _got(self, ok, data, v):
        if ok and isinstance(data, dict):
            self.table = parse_pinctrl(str(data.get("text", "")))
            self.err = "" if self.table else "pinctrl?"
        else:
            self.err = msg(str(data), v.lang)
        return None

    def render(self, fb, v):
        if self.draw_problem(fb, v, need_online=False):
            return
        super().render(fb, v)


# ── 제로 센서 (I2C·1-Wire) ────────────────────────────────────────────

I2C_KNOWN = {0x20: "MCP23017", 0x23: "BH1750", 0x27: "LCD PCF8574", 0x29: "VL53L0X", 0x38: "AHT20",
             0x3C: "OLED", 0x3D: "OLED", 0x40: "INA219·PCA9685", 0x44: "SHT3x", 0x48: "ADS1115·TMP102",
             0x5A: "MLX90614", 0x5C: "AM2320", 0x60: "Si5351", 0x68: "DS3231·MPU6050", 0x76: "BME280",
             0x77: "BME280·BMP180"}
W1_EVERY_S = 10.0


class ZSensorsApp(ListScreen):
    """제로에 꽂은 센서 찾기: I2C 버스 1 주소, 1-Wire 온도 (10초마다)."""
    app_id = "zsensors"
    need_online = True
    uses = frozenset({"up", "down", "enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.w1jobs = JobHolder()
        self.i2c: dict | None = None
        self.i2c_err = ""
        self.w1: list | None = None
        self.w1_err = ""
        self.w1_at = -99.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "다시 찾기", "重新扫描")), ("ud", "")]

    def on_show(self, v):
        self._scan(v)

    def _scan(self, v) -> None:
        z = self.zero
        if z is None or not z.online:
            return
        self.jobs.start(lambda: z.request("i2c_scan", 10.0, bus=1), "I2C…", self._got_i2c)
        self._w1(v)

    def _w1(self, v) -> None:
        z = self.zero
        if z is None or not z.online:
            return
        self.w1_at = v.now
        self.w1jobs.start(lambda: z.request("onewire", 10.0), "", self._got_w1)

    def _got_i2c(self, ok, data, v):
        if ok and isinstance(data, dict):
            self.i2c, self.i2c_err = data, ""
        else:
            self.i2c, self.i2c_err = None, msg(str(data), v.lang) or "?"
        return None

    def _got_w1(self, ok, data, v):
        if ok and isinstance(data, list):
            self.w1, self.w1_err = data, ""
        else:
            self.w1, self.w1_err = None, msg(str(data), v.lang) or "?"
        return None

    def items(self, v):
        lang = v.lang
        out = [("h:i2c", Row(KO_ZH(lang, "I2C 버스 1", "I2C 总线 1"), icon="chip", dim=True))]
        if self.i2c_err:
            out.append(("e:i2c", Row(self.i2c_err[:24], dim=True)))
        elif self.i2c is not None:
            found = [a for a in self.i2c.get("found", []) if isinstance(a, int)]
            busy = [a for a in self.i2c.get("busy", []) if isinstance(a, int)]
            for a in sorted(set(found) | set(busy)):
                right = KO_ZH(lang, "커널 사용", "内核占用") if a in busy else I2C_KNOWN.get(a, "?")
                out.append((f"a:{a}", Row(f"0x{a:02X}", right)))
            if not found and not busy:
                out.append(("e:none", Row(KO_ZH(lang, "아무것도 없어요", "什么也没有"), dim=True)))
        out.append(("h:w1", Row("1-Wire", icon="thermo", dim=True)))
        if self.w1_err:
            out.append(("e:w1", Row(self.w1_err[:24], dim=True)))
        elif self.w1 is not None:
            for s in self.w1:
                c = s.get("c") if isinstance(s, dict) else None
                sid = str(s.get("id", "?")) if isinstance(s, dict) else "?"
                out.append((f"w:{sid}", Row(sid[:15], f"{c:.1f}°C" if isinstance(c, (int, float)) else "?")))
            if not self.w1:
                out.append(("e:none1", Row(KO_ZH(lang, "센서가 없어요", "没有传感器"), dim=True)))
        return out

    def pick(self, key, v):
        self._scan(v)
        return None

    def tick(self, dt, v):
        super().tick(dt, v)
        self.w1jobs.poll(v)
        z = self.zero
        if z is not None and z.online and self.w1 is not None and v.now - self.w1_at > W1_EVERY_S \
                and not self.w1jobs.busy:
            self._w1(v)

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        if self.i2c is None and not self.i2c_err and not self.jobs.busy:
            self._scan(v)
        super().render(fb, v)


# ── 제로 네트워크 + Wi-Fi 바꾸기 ──────────────────────────────────────

NET_EVERY_S = 10.0


def _if_icon(name: str) -> str:
    if name.startswith(("wlan", "wl")):
        return "wifi"
    if name.startswith("usb"):
        return "usb"
    if name.startswith(("eth", "en")):
        return "lan"
    return "net"


class ZNetApp(ListScreen):
    app_id = "znet"
    need_online = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.info: dict | None = None
        self.err = ""
        self.at = -99.0
        self.speed = ""

    def _load(self, v) -> None:
        z = self.zero
        if z is None or not z.online:
            return
        self.at = v.now
        self.jobs.start(lambda: z.request("net", 12.0), "", self._got)

    def _got(self, ok, data, v):
        if ok and isinstance(data, dict):
            self.info, self.err = data, ""
        else:
            self.err = msg(str(data), v.lang)
        return None

    def on_show(self, v):
        self._load(v)

    def tick(self, dt, v):
        super().tick(dt, v)
        if v.now - self.at > NET_EVERY_S and not self.jobs.busy:
            self._load(v)

    def items(self, v):
        lang = v.lang
        out = []
        info = self.info or {}
        for it in info.get("ifs", []):
            if not isinstance(it, dict):
                continue
            name = str(it.get("if", "?"))
            addr = (it.get("addrs") or [""])[0].split("/")[0]
            right = (addr or KO_ZH(lang, "주소 없음", "无地址")) if it.get("up") else KO_ZH(lang, "끊김", "断开")
            out.append((f"if:{name}", Row(name, right, icon=_if_icon(name), dim=not it.get("up"))))
        wifi = info.get("wifi") if isinstance(info.get("wifi"), dict) else None
        z = self.zero
        sw = z.wifi_switch if z is not None else None
        if isinstance(sw, dict) and sw.get("state") == "testing":
            out.append(("sw", Row(KO_ZH(lang, "Wi-Fi 확인 중", "确认 Wi-Fi 中"), f"{sw.get('ssid', '')[:10]}",
                                  icon="wifi")))
        out.append(("wifi", Row(KO_ZH(lang, "Wi-Fi 바꾸기", "更换 Wi-Fi"), (wifi or {}).get("ssid", "")[:12],
                                icon="wifi", more=True)))
        routes = [r for r in info.get("routes", []) if isinstance(r, dict)]
        if routes:
            out.append(("route", Row(KO_ZH(lang, "인터넷 길", "上网线路"), str(routes[0].get("dev", ""))[:12],
                                     icon="nodes")))
        if z is not None and z.has("speed"):
            out.append(("speed", Row(KO_ZH(lang, "연결 속도 재기", "测量连接速度"), self.speed, icon="bolt")))
        if self.err:
            out.append(("err", Row(self.err[:24], dim=True)))
        out.append(("reload", Row(KO_ZH(lang, "다시 읽기", "刷新"), icon="nodes")))
        return out

    def _speed(self, v):
        z = self.zero
        title = KO_ZH(v.lang, "연결 속도", "连接速度")

        def done(ok, data, v2):
            if not ok or not isinstance(data, dict):
                return Outcome(toast=(title, msg(str(data), v2.lang)[:60]))
            self.speed = f"{data.get('rtt_ms', 0):.0f}ms · {rate_text(data.get('down', 0))}"
            return Outcome(toast=(title, KO_ZH(v2.lang, f"왕복 {data.get('rtt_ms', 0):.1f}ms · 받기 {rate_text(data.get('down', 0))}"
                                                        f" · 보내기 {rate_text(data.get('up', 0))}",
                                               f"往返 {data.get('rtt_ms', 0):.1f}ms · 下行 {rate_text(data.get('down', 0))}"
                                               f" · 上行 {rate_text(data.get('up', 0))}")))
        self.jobs.start(z.speed_test, KO_ZH(v.lang, "재는 중…", "测量中…"), done)

    def pick(self, key, v):
        if key == "speed":
            self._speed(v)
            return None
        if key == "wifi":
            return Outcome(push=ZWifiScreen(self.core, self.fonts, self.svc))
        if key == "reload":
            self._load(v)
        if key.startswith("if:") and self.info:
            it = next((x for x in self.info.get("ifs", []) if isinstance(x, dict) and x.get("if") == key[3:]), None)
            if it:
                addrs = ", ".join(a.split("/")[0] for a in it.get("addrs", [])[:2]) or "-"
                note = {"shared": KO_ZH(v.lang, "USB: 제로가 Pi 4에 주소를 줘요", "USB: Zero 给 Pi 4 分配地址"),
                        "client": KO_ZH(v.lang, "USB: Pi 4 인터넷을 받아 써요", "USB: 使用 Pi 4 的网络")
                        }.get(it.get("gadget"), it.get("conn", "") or it.get("mac", ""))
                return Outcome(toast=(key[3:], f"{addrs} · {note}"[:60]))
        return None

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        if self.info is None and not self.err:
            ui, _ = _faces(v.lang)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "읽는 중…", "读取中…"), W // 2, 56, ui, v.theme.dim,
                  "center")
            return
        super().render(fb, v)


class ZWifiScreen(ListScreen):
    """제로 Wi-Fi 목록 → 골라서 비밀번호 → 바꾸기 (2분 안에 Pi 4가 다시 닿지 않으면 제로가 되돌린다)."""
    app_id = "zwifi"
    need_online = True

    def __init__(self, core, fonts, svc, memory: logins.LoginMemory | None = None):
        super().__init__(core, fonts, svc)
        self.memory = memory or logins.shared()
        self.aps: list | None = None
        self.err = ""
        self.typed: dict[str, str] = {}           # 이번에 넣은 비밀번호 (틀렸을 때 고쳐 쓰게)

    def on_show(self, v):
        if self.aps is None and not self.jobs.busy:
            self._scan(v)

    def _scan(self, v) -> None:
        z = self.zero
        if z is None or not z.online:
            return
        self.jobs.start(lambda: z.request("wifi_scan", 35.0), KO_ZH(v.lang, "Wi-Fi 찾는 중…", "搜索 Wi-Fi…"),
                        self._got)

    def _got(self, ok, data, v):
        if ok and isinstance(data, list):
            self.aps, self.err = [a for a in data if isinstance(a, dict)], ""
        else:
            self.aps, self.err = [], msg(str(data), v.lang)
        self.list.sel = 0
        return None

    def items(self, v):
        lang = v.lang
        out = []
        for a in self.aps or []:
            ssid = str(a.get("ssid", ""))
            sec = str(a.get("security", ""))
            locked = bool(sec and sec != "--")
            label = ("● " if a.get("in_use") else "") + ssid
            out.append((f"ap:{ssid}", Row(label[:16], f"{a.get('signal', 0)}%", icon="key" if locked else "wifi")))
        if self.err:
            out.append(("err", Row(self.err[:24], dim=True)))
        out.append(("again", Row(KO_ZH(lang, "다시 찾기", "重新搜索"), icon="nodes")))
        return out

    def pick(self, key, v):
        lang = v.lang
        if key == "again":
            self._scan(v)
            return None
        if not key.startswith("ap:"):
            return None
        ssid = key[3:]
        ap = next((a for a in self.aps or [] if a.get("ssid") == ssid), {})
        if ap.get("in_use"):
            return Outcome(toast=(ssid, KO_ZH(lang, "지금 쓰는 Wi-Fi예요", "正在使用这个 Wi-Fi")))
        z = self.zero
        warn = ""
        if z is not None and z.route is not None and z.route.path == "wifi":
            warn = KO_ZH(lang, " 지금 Wi-Fi로 붙어 있어서 잠깐 끊겨요.", " 当前经 Wi-Fi 连接，会短暂断开。")
        sec = str(ap.get("security", ""))
        if sec and sec != "--":
            def done(pw, v2):
                self.typed[ssid] = pw
                self._connect(ssid, pw, v2)
                return Outcome(pop=True)
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, ssid[:14], done, secret=True,
                                          value=self.typed.get(ssid) or self.memory.wifi_password(ssid),
                                          min_len=8, max_len=63,
                                          note=KO_ZH(lang, "제로 Wi-Fi 비밀번호", "Zero Wi-Fi 密码") + warn))

        def yes(v2):
            self._connect(ssid, None, v2)
            return None
        return Outcome(push=ConfirmScreen(
            self.core, self.fonts, self.svc, ssid[:14],
            KO_ZH(lang, f"비밀번호 없는 Wi-Fi '{ssid}'로 바꿔요. 2분 안에 Pi 4가 다시 닿지 않으면 예전 Wi-Fi로 돌아가요.",
                  f"切换到无密码 Wi-Fi「{ssid}」。2 分钟内 Pi 4 连不上就恢复原来的 Wi-Fi。") + warn, yes))

    def _connect(self, ssid: str, password, v) -> None:
        z = self.zero
        if z is None:
            return
        lang = v.lang

        def done(ok, data, v2):
            title = f"Zero Wi-Fi · {ssid}"[:20]
            if not ok:
                return Outcome(toast=(title, wifi_error(str(data), v2.lang)))
            if password:
                self.memory.put_wifi(ssid, password)                  # 붙었으면 다음에도 채워 둔다
            state = data.get("state") if isinstance(data, dict) else ""
            if state == "testing":
                return Outcome(toast=(title, KO_ZH(v2.lang, "바꿨어요. Pi 4가 2분 안에 다시 닿으면 그대로 둬요",
                                                   "已切换。Pi 4 在 2 分钟内连上就保留")))
            return Outcome(toast=(title, KO_ZH(v2.lang, "연결했어요", "已连接")))
        self.jobs.start(lambda: z.request("wifi_connect", 65.0, ssid=ssid, password=password),
                        KO_ZH(lang, "연결하는 중…", "连接中…"), done)

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        if self.aps is None:
            ui, _ = _faces(v.lang)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "Wi-Fi 찾는 중…", "搜索 Wi-Fi…"), W // 2, 56, ui,
                  v.theme.dim, "center")
            return
        super().render(fb, v)


# ── 제로 전원 ─────────────────────────────────────────────────────────

POWER = (("restart", "에이전트 다시 시작", "重启代理"),
         ("reboot", "제로 다시 켜기", "重启 Zero"),
         ("poweroff", "제로 끄기", "关闭 Zero"))
POWER_BODY = {
    "restart": ("제로 프로그램만 다시 시작해요. 몇 초 끊겼다 다시 붙어요.", "只重启 Zero 程序，断开几秒后自动重连。"),
    "reboot": ("제로를 다시 켜요. 1분쯤 끊기고, 그동안 제로 핀은 꺼져요.", "重启 Zero。约断开 1 分钟，期间 Zero 引脚关闭。"),
    "poweroff": ("제로를 꺼요. 제로 핀이 모두 꺼지고, 다시 켜려면 전원을 뽑았다 꽂아야 해요.",
                 "关闭 Zero。引脚全部关闭，再开机需拔插电源。"),
}
POWER_DONE = {
    "restart": ("다시 시작해요", "正在重启程序"),
    "reboot": ("다시 켜요 · 1분쯤 걸려요", "正在重启 · 约 1 分钟"),
    "poweroff": ("꺼요 · 초록 불이 꺼지면 뽑아도 돼요", "正在关机 · 绿灯熄灭后可拔电"),
}


class ZPowerApp(ListScreen):
    app_id = "zpower"
    need_online = True
    uses = frozenset({"up", "down", "enter"})

    def items(self, v):
        return [(k, Row(KO_ZH(v.lang, ko, zh), icon="power" if k != "restart" else "zero"))
                for k, ko, zh in POWER]

    def pick(self, key, v):
        lang = v.lang
        z = self.zero
        p = self.zero_problem(lang)
        if p is not None or z is None:
            return Outcome(toast=p or (self.title(lang), ""))
        title = next(KO_ZH(lang, ko, zh) for k, ko, zh in POWER if k == key)
        body = POWER_BODY[key][1 if lang == "zh" else 0]
        done_text = POWER_DONE[key][1 if lang == "zh" else 0]

        def done(ok, data, v2):
            return Outcome(toast=(title, done_text if ok else msg(str(data), v2.lang)[:60]))

        def yes(v2):
            self.jobs.start(lambda: z.request("power", 8.0, what=key), KO_ZH(lang, "보내는 중…", "发送中…"), done)
            return None
        return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, title, body, yes,
                                          yes=KO_ZH(lang, "하기", "执行"), danger=key == "poweroff"))

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        super().render(fb, v)
        z = self.zero
        st = z.status if z is not None else {}
        _, small = _faces(v.lang)
        thr = throttle_text(st.get("throttled"), v.lang)
        up = st.get("up")
        line = KO_ZH(v.lang, f"전원 {thr}", f"电源 {thr}")
        if isinstance(up, (int, float)):
            line += " · " + fmt.dur(up, v.lang)
        _text(self.core, self.fonts, fb, line[:30], W // 2, 70, small, v.theme.dim, "center")


FACTORIES = {
    "zconnect": ZConnectApp, "zstatus": ZStatusApp, "zpins": ZPinsApp, "zpinmap": ZPinMapApp,
    "zsensors": ZSensorsApp, "znet": ZNetApp, "zpower": ZPowerApp,
}
