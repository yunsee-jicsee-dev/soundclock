"""연결 묶음 화면 (4단계): 네트워크 한눈에, Wi-Fi, 랜선(인터페이스 자세히), USB 장치(꺼내기), 블루투스.

읽기는 네트워크 감시(NetMonitor)가 모아 둔 것을 그리기만 하고, 바꾸기(연결·끊기·꺼내기)는
백그라운드 일(JobHolder)로 돌린 뒤 알림으로 알려 준다. 제로가 그 길을 쓰고 있으면 미리 알려 준다.
"""
from __future__ import annotations

from datetime import datetime

from ..net import bt as btmod
from ..net import nm
from ..net import usb as usbmod
from ..net.cmd import run_cmd
from ..net.monitor import signal_bars
from ..net.sysnet import ZERO_SHARED_NET
from ..net.text import event_toast, msg
from ..render.pages import W, _faces, _text
from .base import Outcome, Row, Screen, tr
from .gpio_apps import _setting
from .widgets import ConfirmScreen, JobHolder, TextEntry, draw_kv
from .zero_apps import ListScreen, ZeroBits, wifi_error

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731

USB_ICONS = {"storage": "eject", "net": "nodes", "audio": "wave", "video": "eye", "bt": "bt", "wifi": "wifi",
             "keyboard": "grid", "mouse": "pin", "hid": "grid"}


def _run(screen):
    net = screen.net
    return net.run if net is not None else run_cmd


def _links(screen) -> list:
    """붙어 있을 수 있는 제로 연결들 (제로가 여럿이면 모두)."""
    zs = getattr(screen, "zeros", None)
    return zs.links() if zs is not None else [screen.zero]


def zero_iface(screen) -> str:
    """제로 연결이 지금 쓰는 인터페이스 이름 (없으면 ""). 여러 대면 첫 제로의 것."""
    names = zero_ifaces(screen)
    return names[0] if names else ""


def zero_ifaces(screen) -> list[str]:
    """붙은 제로들이 지금 쓰는 인터페이스 이름들 (USB 두 개에 제로 두 대: ["usb0", "usb1"])."""
    out = []
    for z in _links(screen):
        if z is not None and z.online and z.route is not None and z.route.ifname and z.route.ifname not in out:
            out.append(z.route.ifname)
    return out


def is_zero_usb(screen, dev) -> bool:
    """이 USB 장치가 제로인지 (제로 연결이 그 인터페이스를 쓰거나, 제로 USB 주소 대역)."""
    if set(zero_ifaces(screen)) & set(dev.ifnames):
        return True
    net = screen.net
    for f in net.ifaces if net is not None else []:
        if f.name in dev.ifnames and any(_in_zero_net(ip) for ip, _, _ in f.v4):
            return True
    return False


def _in_zero_net(ip: str) -> bool:
    import ipaddress
    try:
        return ipaddress.ip_address(ip) in ZERO_SHARED_NET
    except ValueError:
        return False


def _bars(n: int) -> str:
    return "▂▄▆█"[:n] if n else "-"


class NetList(ListScreen):
    """네트워크 감시가 없으면 안내를 그린다."""

    def draw_no_net(self, fb, v) -> bool:
        if self.net is not None:
            return False
        ui, small = _faces(v.lang)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "네트워크 감시를 못 써요", "无法使用网络监视"), W // 2, 48, ui,
              v.theme.accent, "center")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "프로그램을 다시 켜 보세요", "请重启程序"), W // 2, 66, small,
              v.theme.fg, "center")
        return True

    def render(self, fb, v):
        if self.draw_no_net(fb, v):
            return
        super().render(fb, v)


# ── 네트워크 한눈에 ───────────────────────────────────────────────────

def online_text(net, lang: str) -> str:
    c = net.connectivity
    if c == "portal":
        return KO_ZH(lang, "로그인 필요", "需要登录")
    if c == "limited":
        return KO_ZH(lang, "제한됨", "受限")
    if net.online is None:
        return KO_ZH(lang, "확인 중", "检查中")
    return KO_ZH(lang, "연결됨", "已连接") if net.online else KO_ZH(lang, "끊김", "断开")


def fix_hijack(screen, v) -> Outcome:
    """제로 USB가 인터넷 길을 가져갔을 때: USB 연결은 제로와 이야기만 하게 (확인 창)."""
    lang = v.lang
    net = screen.net
    dev = (net.hijack or {}).get("dev", "") if net is not None else ""
    run = _run(screen)
    title = KO_ZH(lang, "인터넷 길 되찾기", "恢复上网线路")

    def done(ok, data, v2):
        if screen.net is not None:
            screen.net.refresh()
        return Outcome(toast=(title, msg(str(data), v2.lang)[:60]))

    def yes(v2):
        screen.jobs.start(lambda: nm.never_default(run, dev), KO_ZH(lang, "바꾸는 중…", "更改中…"), done)
        return None
    return Outcome(push=ConfirmScreen(
        screen.core, screen.fonts, screen.svc, title,
        KO_ZH(lang, f"인터넷이 USB({dev})로 가고 있어요 (제로 USB 연결 때문). USB는 제로와 이야기만 하게 바꿔요.",
              f"网络走了 USB ({dev}) (因为 Zero USB 连接)。把 USB 改为只和 Zero 通信。"), yes))


class NetworkApp(NetList):
    app_id = "network"

    def items(self, v):
        lang = v.lang
        net = self.net
        if net is None:
            return []
        out = [("inet", Row(KO_ZH(lang, "인터넷", "互联网"), online_text(net, lang), icon="nodes"))]
        if net.hijack:
            out.append(("hijack", Row(KO_ZH(lang, "인터넷이 USB로!", "网络走了 USB!"), net.hijack.get("dev", ""),
                                      icon="usb")))
        zi = zero_ifaces(self)
        for f in sorted((f for f in net.ifaces if f.kind in ("wifi", "lan", "usb") and not f.master),
                        key=lambda f: ("wifi", "lan", "usb").index(f.kind)):
            # 이름은 인터페이스만 (종류는 아이콘이 말해 준다), 오른쪽은 지금 무엇에 붙어 있는지
            if f.kind == "wifi":
                right = net.ssid if (f.up and net.ssid) else (f.ip or KO_ZH(lang, "끊김", "断开"))
                out.append((f"if:{f.name}", Row(f.name, right, icon="wifi", more=True, dim=not f.up)))
            elif f.kind == "lan":
                right = f.ip if f.up else KO_ZH(lang, "케이블 없음", "未接网线")
                if f.name in zi:
                    right = KO_ZH(lang, "제로 · ", "Zero · ") + right
                out.append((f"if:{f.name}", Row(f.name, right, icon="lan", more=True, dim=not f.up)))
            else:
                right = KO_ZH(lang, "제로", "Zero") if f.name in zi else (f.ip or "-")
                out.append((f"if:{f.name}", Row(f.name, right, icon="usb", more=True, dim=not f.up)))
        if net.routes:
            r = net.routes[0]
            out.append(("route", Row(KO_ZH(lang, "인터넷 길", "上网线路"), f"{r.get('dev', '')}", icon="nodes")))
        out.append(("notify", Row(KO_ZH(lang, "연결 알림", "连接提醒"),
                                  KO_ZH(lang, "켬", "开") if v.state.net_notify else KO_ZH(lang, "끔", "关"),
                                  icon="info")))
        out.append(("hist", Row(KO_ZH(lang, "최근 일", "最近事件"), str(len(net.history)), icon="list", more=True)))
        return out

    def pick(self, key, v):
        lang = v.lang
        if key == "hijack":
            return fix_hijack(self, v)
        if key.startswith("if:"):
            name = key[3:]
            f = next((x for x in self.net.ifaces if x.name == name), None)
            if f is not None and f.kind == "wifi":
                return Outcome(push="wifi")
            return Outcome(push=IfaceScreen(self.core, self.fonts, self.svc, name))
        if key == "notify":
            on = not v.state.net_notify
            return Outcome(setting=_setting("net_notify", on),
                           toast=(KO_ZH(lang, "연결 알림", "连接提醒"),
                                  KO_ZH(lang, "켰어요 (USB·랜선·Wi-Fi·인터넷)", "已打开") if on
                                  else KO_ZH(lang, "껐어요 (인터넷 길 문제는 그래도 알려요)", "已关闭 (线路问题仍会提醒)")))
        if key == "hist":
            return Outcome(push=NetHistoryScreen(self.core, self.fonts, self.svc))
        if key == "inet":
            self.net.refresh("conn", "nm")
            return Outcome(toast=(KO_ZH(lang, "인터넷", "互联网"), KO_ZH(lang, "다시 확인해요", "重新检查")))
        return None


class NetHistoryScreen(NetList):
    app_id = "network"
    uses = frozenset({"up", "down"})

    def title(self, lang):
        return KO_ZH(lang, "최근 연결 일", "最近连接事件")

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("ud", "")]

    def items(self, v):
        net = self.net
        out = []
        for i, (wall, ev) in enumerate(reversed(net.history if net is not None else [])):
            t = event_toast(ev, v.lang)
            label = t[0] if t else f"{ev.kind} {ev.what}"
            out.append((f"h:{i}", Row(label[:12], datetime.fromtimestamp(wall).strftime("%H:%M:%S"), icon="list")))
        return out


# ── 인터페이스 자세히 (랜선·USB 네트워크) ──────────────────────────────

class IfaceScreen(ZeroBits, Screen):
    """인터페이스 하나: 주소·게이트웨이·DNS·속도. Enter로 연결/끊기 (끊기 전에 무엇이 끊기는지 알려 준다)."""
    app_id = "lanif"
    uses = frozenset({"enter"})

    def __init__(self, core, fonts, svc, name: str):
        super().__init__(core, fonts, svc)
        self.name = name
        self.jobs = JobHolder()
        self.extra: dict | None = None
        self.loading = JobHolder()

    def title(self, lang):
        return self.name

    def _iface(self):
        net = self.net
        return next((f for f in net.ifaces if f.name == self.name), None) if net is not None else None

    def _connected(self) -> bool:
        net = self.net
        d = net.nmdev.get(self.name, {}) if net is not None else {}
        return str(d.get("state", "")).startswith("connected") or (self._iface() is not None and self._iface().up
                                                                   and bool(self._iface().v4))

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "끊기", "断开") if self._connected()
                                            else KO_ZH(lang, "연결", "连接"))]

    def on_show(self, v):
        run = _run(self)
        name = self.name
        self.loading.start(lambda: (True, nm.dev_show(run, name)), "", self._got)

    def _got(self, ok, data, v):
        self.extra = data if ok and isinstance(data, dict) else {}
        return None

    def key(self, cmd, v):
        if cmd.split(":")[0] != "enter" or self.jobs.busy:
            return None
        lang = v.lang
        run = _run(self)
        name = self.name
        net = self.net
        title = self.name

        def done(ok, data, v2):
            if self.net is not None:
                self.net.refresh()
            self.on_show(v2)
            return Outcome(toast=(title, msg(str(data), v2.lang)[:60]))
        if not self._connected():
            self.jobs.start(lambda: nm.dev_connect(run, name), KO_ZH(lang, "연결하는 중…", "连接中…"), done)
            return None
        warn = []
        if net is not None and net.routes and net.routes[0].get("dev") == name:
            warn.append(KO_ZH(lang, "인터넷이 이 길로 가요. 끊으면 인터넷이 끊길 수 있어요.", "网络走这条线路，断开可能会断网。"))
        if name in zero_ifaces(self):
            warn.append(KO_ZH(lang, "제로가 이 길로 붙어 있어요. 제로와도 끊겨요.", "Zero 经这条线路连接，也会断开。"))

        def yes(v2):
            self.jobs.start(lambda: nm.dev_disconnect(run, name), KO_ZH(lang, "끊는 중…", "断开中…"), done)
            return None
        return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, KO_ZH(lang, f"{name} 끊기", f"断开 {name}"),
                                          " ".join(warn) or KO_ZH(lang, f"{name} 연결을 끊어요.", f"断开 {name}。"),
                                          yes, yes=KO_ZH(lang, "끊기", "断开"), danger=bool(warn)))

    def tick(self, dt, v):
        self.loading.poll(v)
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        lang = v.lang
        f = self._iface()
        if f is None:
            ui, _ = _faces(lang)
            _text(self.core, self.fonts, fb, KO_ZH(lang, "없는 장치예요", "设备不存在"), W // 2, 50, ui, v.theme.accent,
                  "center")
            return
        kind = {"lan": KO_ZH(lang, "랜선", "网线"), "usb": "USB", "wifi": "Wi-Fi"}.get(f.kind, f.kind)
        state = (KO_ZH(lang, "연결됨", "已连接") if f.up and f.v4 else
                 KO_ZH(lang, "케이블 없음", "未接网线") if not f.up and f.kind == "lan" else
                 KO_ZH(lang, "꺼짐", "关闭") if not f.admin_up else KO_ZH(lang, "주소 없음", "无地址"))
        rows = [(KO_ZH(lang, "종류 · 상태", "类型 · 状态"), f"{kind} · {state}")]
        if f.speed > 0:
            rows.append((KO_ZH(lang, "속도", "速度"), f"{f.speed}Mb/s"))
        rows.append(("IPv4", ", ".join(f"{ip}/{p}" for ip, p, _ in f.v4[:1]) or "-"))
        ex = self.extra or {}
        if ex.get("gateway"):
            rows.append((KO_ZH(lang, "게이트웨이", "网关"), ex["gateway"]))
        if ex.get("dns"):
            rows.append(("DNS", ex["dns"][0]))
        conn = ex.get("conn") or (self.net.nmdev.get(self.name, {}).get("conn", "") if self.net else "")
        if conn:
            rows.append((KO_ZH(lang, "연결 이름", "连接名"), conn[:18]))
        rows.append(("MAC", f.mac or "-"))
        if f.driver:
            rows.append((KO_ZH(lang, "드라이버", "驱动"), f.driver))
        zero_here = self.name in zero_ifaces(self)
        draw_kv(self, fb, v, rows[:6 if zero_here else 7], 16, 13)
        if zero_here:
            _, small = _faces(lang)
            _text(self.core, self.fonts, fb, KO_ZH(lang, "제로가 이 길로 붙어 있어요", "Zero 经此线路连接"), W // 2, 104,
                  small, v.theme.accent, "center")
        self.jobs.draw(self, fb, v)


# ── 랜선 ──────────────────────────────────────────────────────────────

class LanApp(NetList):
    """유선 랜 (Pi 4의 eth0, USB 랜 어댑터)."""
    app_id = "lan"

    def items(self, v):
        lang = v.lang
        net = self.net
        out = []
        zi = zero_ifaces(self)
        for f in net.iface("lan") if net is not None else []:
            if f.up:
                right = f.ip or KO_ZH(lang, "주소 없음", "无地址")         # 속도는 자세히 화면에
            else:
                right = KO_ZH(lang, "케이블 없음", "未接网线")
            if f.name in zi:
                right = KO_ZH(lang, "제로 · ", "Zero · ") + right
            out.append((f"if:{f.name}", Row(f.name, right, icon="lan", more=True, dim=not f.up)))
        return out

    def pick(self, key, v):
        return Outcome(push=IfaceScreen(self.core, self.fonts, self.svc, key[3:]))

    def render(self, fb, v):
        if self.draw_no_net(fb, v):
            return
        if not self.items(v):
            ui, small = _faces(v.lang)
            self.icon(fb, "lan", W // 2 - 18, 24, v.theme.dim, 3)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "랜 포트가 없어요", "没有网口"), W // 2, 66, ui,
                  v.theme.fg, "center")
            return
        super().render(fb, v)


# ── Wi-Fi ─────────────────────────────────────────────────────────────

class WifiApp(NetList):
    app_id = "wifi"
    uses = frozenset({"up", "down", "enter", "right", "del"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.aps: list | None = None
        self.radio: bool | None = None
        self.err = ""
        self.scan = JobHolder()

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "pick")), ("Del", KO_ZH(lang, "잊기", "忘记"))]

    def on_show(self, v):
        if self.aps is None:
            self._scan(v, rescan=False)

    def _scan(self, v, rescan: bool) -> None:
        run = _run(self)

        def job():
            radio = nm.wifi_radio(run)
            aps, err = nm.wifi_list(run, rescan=rescan) if radio is not False else ([], "")
            return True, {"radio": radio, "aps": aps, "err": err}
        self.scan.start(job, KO_ZH(v.lang, "Wi-Fi 찾는 중…", "搜索 Wi-Fi…"), self._got)

    def _got(self, ok, data, v):
        if ok and isinstance(data, dict):
            self.radio, self.aps, self.err = data["radio"], data["aps"], msg(data["err"], v.lang)
        else:
            self.aps, self.err = [], msg(str(data), v.lang)
        return None

    def items(self, v):
        lang = v.lang
        net = self.net
        out = [("radio", Row("Wi-Fi", "?" if self.radio is None else (KO_ZH(lang, "켬", "开") if self.radio
                                                                      else KO_ZH(lang, "끔", "关")), icon="power"))]
        if net is not None and net.ssid:
            wl = net.iface("wifi")
            dbm = net.wifi_dbm(wl[0].name) if wl else None
            out.append(("cur", Row(KO_ZH(lang, "지금", "当前"), f"{net.ssid[:12]} {_bars(signal_bars(dbm))}",
                                   icon="wifi")))
        for ap in self.aps or []:
            label = ("● " if ap.in_use else "") + ap.ssid
            right = f"{ap.signal}%" + (KO_ZH(lang, " 저장", " 已存") if ap.saved else "")
            out.append((f"ap:{ap.ssid}", Row(label[:15], right, icon="key" if ap.locked else "wifi")))
        if self.err:
            out.append(("err", Row(self.err[:24], dim=True)))
        out.append(("again", Row(KO_ZH(lang, "다시 찾기", "重新搜索"), icon="nodes")))
        return out

    def _warn(self, lang: str) -> str:
        if any(z is not None and z.online and z.route is not None and z.route.path == "wifi" for z in _links(self)):
            return KO_ZH(lang, " 제로가 Wi-Fi로 붙어 있어요. 다른 Wi-Fi로 바꾸면 제로와 끊길 수 있어요.",
                         " Zero 经 Wi-Fi 连接，换 Wi-Fi 可能会与 Zero 断开。")
        return ""

    def _connect(self, ssid: str, password, v) -> None:
        run = _run(self)

        def done(ok, data, v2):
            if self.net is not None:
                self.net.refresh()
            self.aps = None
            self._scan(v2, rescan=False)
            text = msg(str(data), v2.lang) if ok else wifi_error(str(data), v2.lang)
            return Outcome(toast=(f"Wi-Fi · {ssid}"[:20], text[:60]))
        self.jobs.start(lambda: nm.wifi_connect(run, ssid, password), KO_ZH(v.lang, "연결하는 중…", "连接中…"), done)

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "del":
            items = self.items(v)
            self.list.clamp(len(items))
            k = items[self.list.sel][0] if items else ""
            ap = next((a for a in self.aps or [] if f"ap:{a.ssid}" == k), None)
            if ap is None or not ap.saved:
                return Outcome(toast=("Wi-Fi", KO_ZH(v.lang, "저장한 Wi-Fi만 잊을 수 있어요", "只能忘记已保存的 Wi-Fi")))
            run = _run(self)
            lang = v.lang

            def yes(v2):
                self.jobs.start(lambda: nm.wifi_forget(run, ap.ssid), KO_ZH(lang, "지우는 중…", "删除中…"),
                                self._after_forget)
                return None
            body = KO_ZH(lang, f"'{ap.ssid}' 비밀번호를 지워요. 다시 쓰려면 비밀번호를 넣어요.",
                         f"删除「{ap.ssid}」的密码。再用时需重新输入。")
            if ap.in_use:
                body += KO_ZH(lang, " 지금 쓰는 Wi-Fi라 끊겨요.", " 正在使用，会断开。") + self._warn(lang)
            return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, KO_ZH(lang, "Wi-Fi 잊기", "忘记 Wi-Fi"),
                                              body, yes, yes=KO_ZH(lang, "잊기", "忘记"), danger=ap.in_use))
        return super().key(cmd, v)

    def _after_forget(self, ok, data, v):
        self.aps = None
        self._scan(v, rescan=False)
        return Outcome(toast=("Wi-Fi", msg(str(data), v.lang)[:60]))

    def pick(self, key, v):
        lang = v.lang
        run = _run(self)
        if key == "again":
            self._scan(v, rescan=True)
            return None
        if key == "radio":
            if self.radio is None:
                return None
            on = not self.radio
            if not on:
                warn = self._warn(lang)
                net = self.net
                only = net is not None and net.routes and net.iface("wifi") and \
                    net.routes[0].get("dev") == net.iface("wifi")[0].name

                def off(v2):
                    self.jobs.start(lambda: nm.set_wifi_radio(run, False), KO_ZH(lang, "끄는 중…", "关闭中…"),
                                    self._after_radio)
                    return None
                body = KO_ZH(lang, "Pi 4 Wi-Fi를 꺼요.", "关闭 Pi 4 的 Wi-Fi。")
                if only:
                    body += KO_ZH(lang, " 인터넷이 Wi-Fi로 가고 있어서 끊겨요.", " 网络走 Wi-Fi，会断网。")
                return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, "Wi-Fi", body + warn, off,
                                                  yes=KO_ZH(lang, "끄기", "关闭"), danger=bool(only or warn)))
            self.jobs.start(lambda: nm.set_wifi_radio(run, True), KO_ZH(lang, "켜는 중…", "打开中…"), self._after_radio)
            return None
        if not key.startswith("ap:"):
            return None
        ap = next((a for a in self.aps or [] if a.ssid == key[3:]), None)
        if ap is None:
            return None
        if ap.in_use:
            return Outcome(toast=(ap.ssid, KO_ZH(lang, "지금 쓰는 Wi-Fi예요 · Del로 잊기", "正在使用 · Del 忘记")))
        warn = self._warn(lang)
        if ap.saved:
            def yes_saved(v2):
                self._connect(ap.ssid, None, v2)
                return None
            return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, ap.ssid[:14],
                                              KO_ZH(lang, f"저장한 Wi-Fi '{ap.ssid}'로 바꿔요.",
                                                    f"切换到已保存的 Wi-Fi「{ap.ssid}」。") + warn, yes_saved))
        if ap.locked:
            def done(pw, v2):
                self._connect(ap.ssid, pw, v2)
                return Outcome(pop=True)
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, ap.ssid[:14], done, secret=True,
                                          min_len=8, max_len=63,
                                          note=KO_ZH(lang, "Wi-Fi 비밀번호", "Wi-Fi 密码") + warn))

        def yes_open(v2):
            self._connect(ap.ssid, None, v2)
            return None
        return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, ap.ssid[:14],
                                          KO_ZH(lang, f"비밀번호 없는 Wi-Fi '{ap.ssid}'로 바꿔요. 남이 볼 수 있어요.",
                                                f"切换到无密码 Wi-Fi「{ap.ssid}」。他人可能看到流量。") + warn, yes_open))

    def _after_radio(self, ok, data, v):
        self.aps = None
        self._scan(v, rescan=False)
        if self.net is not None:
            self.net.refresh()
        return Outcome(toast=("Wi-Fi", msg(str(data), v.lang)[:60]))

    def tick(self, dt, v):
        super().tick(dt, v)
        out = self.scan.poll(v)
        if out is not None and self.pending is None:
            self.pending = out

    def render(self, fb, v):
        if self.draw_no_net(fb, v):
            return
        self.list.draw(self.core, self.fonts, fb, [r for _, r in self.items(v)], v)
        if self.jobs.busy:
            self.jobs.draw(self, fb, v)
        else:
            self.scan.draw(self, fb, v)


# ── USB 장치 ──────────────────────────────────────────────────────────

class UsbApp(NetList):
    app_id = "usb"

    def items(self, v):
        lang = v.lang
        net = self.net
        out = []
        for d in net.usb if net is not None else []:
            zero = is_zero_usb(self, d)
            right = KO_ZH(lang, "제로", "Zero") if zero else d.kind_text(lang)
            if d.kind == "storage" and d.disks:
                right = usbmod.human_size(d.disks[0].size)
            out.append((f"d:{d.key}", Row(d.name or f"{d.vid}:{d.pid}", right,
                                          icon="zero" if zero else USB_ICONS.get(d.kind, "usb"), more=True)))
        return out

    def pick(self, key, v):
        return Outcome(push=UsbDevScreen(self.core, self.fonts, self.svc, key[2:]))

    def render(self, fb, v):
        if self.draw_no_net(fb, v):
            return
        if not self.items(v):
            ui, small = _faces(v.lang)
            self.icon(fb, "usb", W // 2 - 18, 24, v.theme.dim, 3)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "꽂힌 USB 장치가 없어요", "没有插入 USB 设备"), W // 2, 66, ui,
                  v.theme.fg, "center")
            return
        super().render(fb, v)


class UsbDevScreen(ZeroBits, Screen):
    """USB 장치 하나: 종류·속도·위치·네트워크·저장 칸. 저장장치면 Enter로 안전하게 꺼내기."""
    app_id = "usbdev"
    uses = frozenset({"enter"})

    def __init__(self, core, fonts, svc, key: str):
        super().__init__(core, fonts, svc)
        self.key_ = key
        self.jobs = JobHolder()

    def _dev(self):
        net = self.net
        return next((d for d in net.usb if d.key == self.key_), None) if net is not None else None

    def title(self, lang):
        d = self._dev()
        if d is not None and is_zero_usb(self, d):
            return KO_ZH(lang, "제로 USB", "Zero USB")
        return (d.name[:14] if d and d.name else KO_ZH(lang, "USB 장치", "USB 设备"))

    def hints(self, lang):
        d = self._dev()
        if d is not None and any(x.mounted for x in d.disks):
            return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "꺼내기", "弹出"))]
        return [("left", tr(lang, "back"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] != "enter" or self.jobs.busy:
            return None
        d = self._dev()
        lang = v.lang
        if d is None or not d.disks:
            return None
        disk = d.disks[0]
        run = _run(self)
        title = KO_ZH(lang, "꺼내기", "弹出")

        def done(ok, data, v2):
            if self.net is not None:
                self.net.refresh("usb")
            return Outcome(toast=(title, msg(str(data), v2.lang)[:60]))

        def yes(v2):
            self.jobs.start(lambda: usbmod.eject(run, disk), KO_ZH(lang, "꺼내는 중…", "弹出中…"), done)
            return None
        names = ", ".join(p.label or p.dev.rsplit("/", 1)[-1] for p in disk.parts[:3]) or disk.dev
        return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, title,
                                          KO_ZH(lang, f"{names}을(를) 떼고 전원을 꺼요. 그다음 뽑아도 돼요.",
                                                f"卸载 {names} 并断电，之后可以拔出。"), yes,
                                          yes=KO_ZH(lang, "꺼내기", "弹出")))

    def tick(self, dt, v):
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        lang = v.lang
        d = self._dev()
        t = v.theme
        ui, small = _faces(lang)
        if d is None:
            _text(self.core, self.fonts, fb, KO_ZH(lang, "뽑혔어요", "已拔出"), W // 2, 50, ui, t.accent, "center")
            return
        zero = is_zero_usb(self, d)
        rows = [(KO_ZH(lang, "종류", "类型"), KO_ZH(lang, "제로 (USB 연결)", "Zero (USB 连接)") if zero else d.kind_text(lang)),
                (KO_ZH(lang, "속도", "速度"), d.speed_text or "-"),
                ("ID", f"{d.vid}:{d.pid}"),
                (KO_ZH(lang, "위치", "位置"), f"{d.bus}-{d.port}")]
        if d.ifnames:
            rows.append((KO_ZH(lang, "네트워크", "网络"), ", ".join(d.ifnames)))
        for disk in d.disks[:1]:
            rows.append((disk.dev.rsplit("/", 1)[-1], usbmod.human_size(disk.size)))
            for p in disk.parts[:2]:
                free = f" · {KO_ZH(lang, '남음', '剩')} {usbmod.human_size(p.free)}" if p.mount and p.free >= 0 else ""
                rows.append(((p.label or p.dev.rsplit('/', 1)[-1])[:10],
                             (KO_ZH(lang, "붙음", "已挂载") if p.mount else KO_ZH(lang, "안 붙음", "未挂载")) + free))
        draw_kv(self, fb, v, rows[:7], 16, 13)
        if zero:
            _text(self.core, self.fonts, fb, KO_ZH(lang, "뽑으면 제로와 USB 연결이 끊겨요", "拔出会断开与 Zero 的 USB 连接"),
                  W // 2, 104, small, t.accent, "center")
        self.jobs.draw(self, fb, v)


# ── 블루투스 ──────────────────────────────────────────────────────────

class BluetoothApp(NetList):
    """블루투스 켜고 끄기와 짝 맺은 기기 연결·끊기 (새 기기 짝 맺기는 바탕 화면에서)."""
    app_id = "bluetooth"

    def items(self, v):
        lang = v.lang
        net = self.net
        if net is None:
            return []
        info = net.bt
        if not info:
            return [("wait", Row(KO_ZH(lang, "읽는 중…", "读取中…"), dim=True))]
        if not info.get("ok"):
            return [("err", Row(msg(info.get("error", ""), lang)[:24], dim=True))]
        out = [("power", Row(KO_ZH(lang, "블루투스", "蓝牙"), KO_ZH(lang, "켬", "开") if info.get("powered")
                             else KO_ZH(lang, "끔", "关"), icon="power"))]
        for d in net.bt_devs:
            out.append((f"d:{d.mac}", Row(d.name[:16] or d.mac, KO_ZH(lang, "연결됨", "已连接") if d.connected
                                          else KO_ZH(lang, "끊김", "未连接"), icon="bt", dim=not info.get("powered"))))
        if not net.bt_devs:
            out.append(("none", Row(KO_ZH(lang, "짝 맺은 기기 없음", "没有已配对设备"), dim=True)))
        return out

    def pick(self, key, v):
        lang = v.lang
        net = self.net
        run = _run(self)

        def done(ok, data, v2):
            if self.net is not None:
                self.net.refresh("bt")
            return Outcome(toast=(KO_ZH(v2.lang, "블루투스", "蓝牙"), msg(str(data), v2.lang)[:60]))
        if key == "power":
            on = not net.bt.get("powered")
            self.jobs.start(lambda: btmod.power(run, on), KO_ZH(lang, "바꾸는 중…", "更改中…"), done)
            return None
        if key.startswith("d:"):
            d = next((x for x in net.bt_devs if x.mac == key[2:]), None)
            if d is None:
                return None
            if not net.bt.get("powered"):
                return Outcome(toast=(d.name, KO_ZH(lang, "블루투스를 먼저 켜요", "请先打开蓝牙")))
            fn = (lambda: btmod.disconnect(run, d.mac)) if d.connected else (lambda: btmod.connect(run, d.mac))
            self.jobs.start(fn, KO_ZH(lang, "끊는 중…", "断开中…") if d.connected else KO_ZH(lang, "연결하는 중…", "连接中…"),
                            done)
        return None

    def render(self, fb, v):
        if self.net is not None:
            self.net.want("bt")                    # 볼 때만 bluetoothctl을 읽는다
        if self.draw_no_net(fb, v):
            return
        super().render(fb, v)
        if len(self.items(v)) <= 4:
            _, small = _faces(v.lang)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "새 기기 짝 맺기는 바탕 화면에서", "新设备配对请在桌面进行"),
                  W // 2, 96, small, v.theme.dim, "center")


FACTORIES = {
    "network": NetworkApp, "wifi": WifiApp, "lan": LanApp, "usb": UsbApp, "bluetooth": BluetoothApp,
}
