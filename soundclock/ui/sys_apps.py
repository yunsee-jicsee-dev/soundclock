"""시스템·기록 앱 (5단계): 시스템 정보·CPU 그래프·전원 상태·프로세스·전원 메뉴·최근 일·오늘 통계·정보.

/proc·/sys·vcgencmd만 읽는다. 바꾸는 일(프로세스 끝내기·다시 켜기·끄기)은 한 번 묻는다.
"""
from __future__ import annotations

import os
import platform
import shutil
import signal
import socket
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from .. import __version__, appids
from ..gpio.fan import read_cpu_temp
from ..net.cmd import run_cmd
from ..render.pages import W, _faces, _text
from . import fmt, gfx
from .base import ListView, Outcome, Row, Screen, tr
from .widgets import ConfirmScreen, JobHolder, draw_kv

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def _read(path: str, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def cpu_times() -> list[tuple[int, int]]:
    """CPU마다 (바쁜 시간, 전체 시간) jiffies. 첫 줄은 전체."""
    out = []
    for line in _read("/proc/stat").splitlines():
        if not line.startswith("cpu"):
            break
        f = [int(x) for x in line.split()[1:8]]
        idle = f[3] + f[4]
        out.append((sum(f) - idle, sum(f)))
    return out


def mem_info() -> dict:
    d = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, rest = line.partition(":")
        try:
            d[k] = int(rest.split()[0]) * 1024
        except (IndexError, ValueError):
            continue
    return d


def uptime_s() -> float:
    try:
        return float(_read("/proc/uptime", "0").split()[0])
    except ValueError:
        return 0.0


def cpu_freq_mhz() -> float | None:
    v = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    return int(v) / 1000 if v.isdigit() else None


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "-"


class CpuMeter:
    """두 번 읽어서 CPU 사용률(%)."""

    def __init__(self, read=cpu_times):
        self.read = read
        self.prev = read()

    def sample(self) -> list[float]:
        cur = self.read()
        out = []
        for (b0, t0), (b1, t1) in zip(self.prev, cur):
            dt = t1 - t0
            out.append(100.0 * (b1 - b0) / dt if dt > 0 else 0.0)
        self.prev = cur
        return out


THROTTLE_BITS = ((0, "전압 부족", "电压不足"), (1, "속도 제한", "频率受限"), (2, "스로틀 중", "降频中"),
                 (3, "온도 제한", "温度限制"), (16, "전압 부족 있었음", "曾电压不足"), (17, "속도 제한 있었음", "曾频率受限"),
                 (18, "스로틀 있었음", "曾降频"), (19, "온도 제한 있었음", "曾温度限制"))


def throttled(run=run_cmd) -> int | None:
    code, out, _ = run(["vcgencmd", "get_throttled"], 3.0)
    if code != 0 or "=" not in out:
        return None
    try:
        return int(out.strip().split("=")[1], 16)
    except ValueError:
        return None


def volts(run=run_cmd) -> dict:
    out = {}
    for part in ("core", "sdram_c", "sdram_i", "sdram_p"):
        code, txt, _ = run(["vcgencmd", "measure_volts", part], 3.0)
        if code == 0 and "=" in txt:
            out[part] = txt.strip().split("=")[1]
    return out


# ── 시스템 정보 ───────────────────────────────────────────────────────

class SysInfoApp(Screen):
    """모델·OS·켜진 지·CPU·온도·메모리·SD 저장 공간·IP. ←→ 2쪽."""
    app_id = "sysinfo"
    uses = frozenset({"right", "left"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.page = 0
        self.cpu = CpuMeter()
        self.usage = 0.0
        self._acc = 1.0
        self.ip = local_ip()

    def corner(self, v):
        return f"{self.page + 1}/2"

    def hints(self, lang):
        return [("lr", tr(lang, "page"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            if self.page == 0:
                return Outcome(pop=True)
            self.page = 0
        elif base == "right":
            self.page = 1
        return None

    def tick(self, dt, v):
        self._acc += dt
        if self._acc >= 1.0:
            self._acc = 0.0
            u = self.cpu.sample()
            self.usage = u[0] if u else 0.0

    def render(self, fb, v):
        t = v.theme
        if self.page == 0:
            model = _read("/proc/device-tree/model", platform.machine()).replace("\x00", "")
            model = model.replace("Raspberry Pi", "Pi").replace(" Model ", " ")
            temp = read_cpu_temp()
            m = mem_info()
            used = m.get("MemTotal", 0) - m.get("MemAvailable", 0)
            rows = [(KO_ZH(v.lang, "모델", "型号"), model[:22]),
                    (KO_ZH(v.lang, "켜진 지", "运行"), fmt.dur(uptime_s(), v.lang)),
                    ("CPU", f"{self.usage:.0f}% · {cpu_freq_mhz() or 0:.0f}MHz"),
                    (KO_ZH(v.lang, "온도", "温度"), f"{temp:.1f}°C" if temp is not None else "-"),
                    (KO_ZH(v.lang, "메모리", "内存"), f"{used >> 20}/{m.get('MemTotal', 0) >> 20}MB"),
                    ("IP", self.ip)]
            draw_kv(self, fb, v, rows, 17, 15)
            pct = used / m["MemTotal"] if m.get("MemTotal") else 0
            self.core.fill_rect(fb, 6, 108, 148, 3, t.dim)
            self.core.fill_rect(fb, 6, 108, int(148 * pct), 3, t.accent)
        else:
            du = shutil.disk_usage("/")
            load = os.getloadavg()
            os_name = "-"
            for line in _read("/etc/os-release").splitlines():
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip('"')
            rows = [("OS", os_name[:24]), (KO_ZH(v.lang, "커널", "内核"), platform.release()[:22]),
                    ("Python", platform.python_version()),
                    (KO_ZH(v.lang, "부하", "负载"), f"{load[0]:.2f} {load[1]:.2f} {load[2]:.2f}"),
                    (KO_ZH(v.lang, "SD 카드", "SD 卡"), f"{du.used >> 30}/{du.total >> 30}GB"),
                    (KO_ZH(v.lang, "이름", "主机名"), socket.gethostname()[:22])]
            draw_kv(self, fb, v, rows, 17, 15)
            pct = du.used / du.total if du.total else 0
            self.core.fill_rect(fb, 6, 108, 148, 3, t.dim)
            self.core.fill_rect(fb, 6, 108, int(148 * pct), 3, t.accent if pct > 0.9 else t.fg)


# ── CPU 그래프 ────────────────────────────────────────────────────────

class CpuGraphApp(Screen):
    """CPU 사용률·온도 2분 그래프 (1초마다) + 코어별 막대. Enter = 온도/사용률 바꾸기."""
    app_id = "cpugraph"
    uses = frozenset({"enter"})
    N = 120

    def __init__(self, core, fonts, svc, read_temp=read_cpu_temp):
        super().__init__(core, fonts, svc)
        self.cpu = CpuMeter()
        self.read_temp = read_temp
        self.usage: deque = deque(maxlen=self.N)
        self.temps: deque = deque(maxlen=self.N)
        self.cores: list[float] = []
        self.show = "cpu"
        self._acc = 1.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "온도/CPU", "温度/CPU"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter":
            self.show = "temp" if self.show == "cpu" else "cpu"
        return None

    def tick(self, dt, v):
        self._acc += dt
        if self._acc >= 1.0:
            self._acc = 0.0
            u = self.cpu.sample()
            if u:
                self.usage.append(u[0])
                self.cores = u[1:]
            tmp = self.read_temp()
            if tmp is not None:
                self.temps.append(tmp)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        data = list(self.usage if self.show == "cpu" else self.temps)
        cur = data[-1] if data else 0.0
        label = "CPU" if self.show == "cpu" else KO_ZH(v.lang, "온도", "温度")
        unit = "%" if self.show == "cpu" else "°C"
        gfx.big(self, fb, v, f"{cur:.0f}", 6, 15, t.accent, "left", 22)
        _text(self.core, self.fonts, fb, f"{unit} {label}", 6 + self.measure(f"{cur:.0f}") * 2 + 4, 24, small, t.dim)
        lo, hi = (0.0, 100.0) if self.show == "cpu" else (min(data + [40.0]) - 2, max(data + [60.0]) + 2)
        x0, y0, h = 6, 42, 50
        self.core.fill_rect(fb, x0, y0 + h, self.N, 1, t.dim)
        for gy in (0.25, 0.5, 0.75):
            self.core.fill_rect(fb, x0, y0 + int(h * gy), self.N, 1, t.dim)
        for i, val in enumerate(data):
            bh = int((val - lo) / (hi - lo) * h) if hi > lo else 0
            bh = max(0, min(h, bh))
            if bh:
                self.core.fill_rect(fb, x0 + self.N - len(data) + i, y0 + h - bh, 1, bh,
                                    t.accent if (self.show == "temp" and val > 70) or (self.show == "cpu" and val > 80) else t.fg)
        _text(self.core, self.fonts, fb, f"{hi:.0f}", 154, y0 - 2, small, t.dim, "right")
        _text(self.core, self.fonts, fb, f"{lo:.0f}", 154, y0 + h - 10, small, t.dim, "right")
        for i, c in enumerate(self.cores[:4]):
            x = 130 + i * 7
            bh = int(min(100.0, c) / 100 * 26)
            self.core.fill_rect(fb, x, 14, 5, 26, t.dim)
            if bh:
                self.core.fill_rect(fb, x, 40 - bh, 5, bh, t.fg)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "2분", "2 分钟"), x0, 96, small, t.dim)


# ── 전원 상태 ─────────────────────────────────────────────────────────

class PowerApp(Screen):
    """vcgencmd get_throttled 뜻 풀이 (지금·켠 뒤로 있었던 일)와 전압. Enter = 다시 읽기."""
    app_id = "power"
    uses = frozenset({"enter"})

    def __init__(self, core, fonts, svc, run=run_cmd):
        super().__init__(core, fonts, svc)
        self.run = run
        self.jobs = JobHolder()
        self.bits: int | None = None
        self.v: dict = {}
        self.at = -99.0

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "다시 읽기", "刷新"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter":
            self.at = -99.0
        return None

    def tick(self, dt, v):
        if v.now - self.at > 5.0 and not self.jobs.busy:
            self.at = v.now

            def done(ok, data, v2):
                if ok:
                    self.bits, self.v = data
                return None
            self.jobs.start(lambda: (True, (throttled(self.run), volts(self.run))), "", done)
        self.jobs.poll(v)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.bits is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "vcgencmd를 못 읽었어요", "无法读取 vcgencmd") if self.at > 0
                  else KO_ZH(v.lang, "읽는 중…", "读取中…"), W // 2, 50, ui, t.dim, "center")
            return
        now_bad = [KO_ZH(v.lang, ko, zh) for b, ko, zh in THROTTLE_BITS if b < 16 and self.bits & (1 << b)]
        past = [KO_ZH(v.lang, ko, zh) for b, ko, zh in THROTTLE_BITS if b >= 16 and self.bits & (1 << b)]
        ok = not now_bad
        self.icon(fb, "volt", 6, 17, t.fg if ok else t.accent)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "전원 좋아요" if ok else "전원 문제!", "电源正常" if ok else "电源问题!"),
              22, 16, ui, t.fg if ok else t.accent)
        _text(self.core, self.fonts, fb, f"0x{self.bits:X}", 154, 18, small, t.dim, "right")
        y = 34
        for s in now_bad[:3]:
            _text(self.core, self.fonts, fb, "● " + s, 6, y, small, t.accent)
            y += 12
        if past:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "켠 뒤로: ", "开机以来: ") + ", ".join(past)[:30], 6, y, small, t.dim)
            y += 12
        rows = [(k, val) for k, val in self.v.items()]
        draw_kv(self, fb, v, rows, max(y + 2, 60), 12)


# ── 프로세스 ──────────────────────────────────────────────────────────

def list_procs(proc: str = "/proc") -> list[dict]:
    out = []
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return out
    page = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
    for pid in pids:
        try:
            stat = Path(f"{proc}/{pid}/stat").read_text()
            name = stat[stat.index("(") + 1:stat.rindex(")")]
            f = stat[stat.rindex(")") + 2:].split()
            ticks = int(f[11]) + int(f[12])
            rss = int(f[21]) * page
            uid = os.stat(f"{proc}/{pid}").st_uid
        except (OSError, ValueError, IndexError):
            continue
        out.append({"pid": int(pid), "name": name, "ticks": ticks, "rss": rss, "uid": uid})
    return out


class ProcsApp(Screen):
    """CPU를 많이 쓰는 프로세스 (2초마다). Enter = 메모리순/CPU순, Del = 끝내기 (내 것만, 한 번 묻고)."""
    app_id = "procs"
    uses = frozenset({"up", "down", "enter", "del"})
    repeat = True

    def __init__(self, core, fonts, svc, read=list_procs):
        super().__init__(core, fonts, svc)
        self.read = read
        self.list = ListView()
        self.rows: list[dict] = []
        self.prev: dict[int, int] = {}
        self.prev_t = time.monotonic()
        self.by = "cpu"
        self._acc = 99.0

    def corner(self, v):
        return "CPU" if self.by == "cpu" else "MEM"

    def hints(self, lang):
        return [("ud", tr(lang, "pick")), ("OK", KO_ZH(lang, "정렬", "排序")), ("Del", KO_ZH(lang, "끝내기", "结束"))]

    def _refresh(self):
        now = time.monotonic()
        dt = max(0.1, now - self.prev_t)
        hz = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        procs = self.read()
        for p in procs:
            p["cpu"] = 100.0 * (p["ticks"] - self.prev.get(p["pid"], p["ticks"])) / hz / dt
        self.prev = {p["pid"]: p["ticks"] for p in procs}
        self.prev_t = now
        key = (lambda p: -p["cpu"]) if self.by == "cpu" else (lambda p: -p["rss"])
        self.rows = sorted(procs, key=key)[:40]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(self.rows))
        elif base == "enter":
            self.by = "mem" if self.by == "cpu" else "cpu"
            self._refresh()
        elif base == "del" and self.rows:
            self.list.clamp(len(self.rows))
            p = self.rows[self.list.sel]
            if p["uid"] != os.getuid():
                return Outcome(toast=(p["name"], KO_ZH(v.lang, "내 프로세스가 아니에요", "不是我的进程")))
            if p["pid"] == os.getpid():
                return Outcome(toast=(p["name"], KO_ZH(v.lang, "SOUND CLOCK 자신이에요", "这是 SOUND CLOCK 本身")))

            def yes(v2, pid=p["pid"], name=p["name"]):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError as e:
                    return Outcome(toast=(name, str(e)[:40]))
                return Outcome(toast=(name, KO_ZH(v2.lang, "끝내라고 했어요", "已发送结束信号")))
            return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, KO_ZH(v.lang, "끝내기", "结束进程"),
                                              KO_ZH(v.lang, f"{p['name']} (PID {p['pid']})를 끝낼까요?",
                                                    f"结束 {p['name']} (PID {p['pid']})?"), yes, danger=True))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)
        self._acc += dt
        if self._acc >= 2.0:
            self._acc = 0.0
            self._refresh()

    def render(self, fb, v):
        rows = [Row(p["name"][:14], f"{p['cpu']:.0f}% · {p['rss'] >> 20}M") for p in self.rows]
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 전원 메뉴 ─────────────────────────────────────────────────────────

POWER_ITEMS = (("restart_app", "SOUND CLOCK 다시 켜기", "重启 SOUND CLOCK", "update", False),
               ("lock", "화면 잠그기 (데스크톱)", "锁定桌面", "lock", False),
               ("logout", "로그아웃", "注销", "back", True),
               ("reboot", "Pi 다시 켜기", "重启 Pi", "power", True),
               ("poweroff", "Pi 끄기", "关闭 Pi", "power", True))
POWER_CMDS = {"reboot": ["systemctl", "reboot"], "poweroff": ["systemctl", "poweroff"],
              "logout": ["loginctl", "terminate-user", str(os.getuid())],
              "lock": ["loginctl", "lock-session"]}


def restart_self(spawn=None) -> None:
    """2초 뒤 새로 켜지는 프로세스를 따로 띄우고 나는 끝난다 (한 번에 하나만 돌아서 기다린다)."""
    import shlex
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    argv = ["sh", "-c", "sleep 2; exec " + shlex.join([sys.executable, "-m", "soundclock", *sys.argv[1:]])]
    (spawn or subprocess.Popen)(argv, cwd=str(root), start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.kill(os.getpid(), signal.SIGTERM)


class PowerMenuApp(Screen):
    """다시 켜기·끄기 등. 모두 한 번 묻는다."""
    app_id = "powermenu"
    uses = frozenset({"up", "down", "enter", "right"})

    def __init__(self, core, fonts, svc, run=run_cmd):
        super().__init__(core, fonts, svc)
        self.run = run
        self.list = ListView()

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "run")), ("ud", tr(lang, "pick"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(POWER_ITEMS))
            return None
        if base not in ("enter", "right"):
            return None
        key, ko, zh, _, danger = POWER_ITEMS[self.list.sel]

        def yes(v2):
            if key == "restart_app":
                restart_self()
                return Outcome(toast=(KO_ZH(v2.lang, ko, zh), KO_ZH(v2.lang, "다시 켜는 중…", "正在重启…")))
            code, _, err = self.run(POWER_CMDS[key], 10.0)
            if code != 0:
                return Outcome(toast=(KO_ZH(v2.lang, ko, zh), (err or f"code {code}")[:50]))
            return Outcome(toast=(KO_ZH(v2.lang, ko, zh), KO_ZH(v2.lang, "했어요", "完成")))
        body = KO_ZH(v.lang, f"정말 '{ko}' 할까요?", f"确定要{zh}吗?")
        if key == "restart_app":
            body = KO_ZH(v.lang, "SOUND CLOCK을 끄고 2초 뒤 다시 켜요.", "关闭 SOUND CLOCK, 2 秒后重新启动。")
        return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, KO_ZH(v.lang, ko, zh), body, yes,
                                          danger=danger))

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        rows = [Row(KO_ZH(v.lang, ko, zh), icon=ic) for _, ko, zh, ic, _ in POWER_ITEMS]
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 최근 일 ───────────────────────────────────────────────────────────

class RecentApp(Screen):
    """알림·핀·연결 사건을 시간 순으로 한 줄씩. ↑↓ 넘기기, Enter = 거르기 (전체·알림·핀·연결)."""
    app_id = "recent"
    uses = frozenset({"up", "down", "enter"})
    repeat = True
    KINDS = ("all", "toast", "pin", "net")

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.top = 0
        self.kind = "all"

    def corner(self, v):
        return {"all": KO_ZH(v.lang, "전체", "全部"), "toast": KO_ZH(v.lang, "알림", "通知"), "pin": KO_ZH(v.lang, "핀", "引脚"),
                "net": KO_ZH(v.lang, "연결", "连接")}[self.kind]

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "넘기기", "滚动")), ("OK", tr(lang, "filter"))]

    def events(self, lang) -> list[tuple[float, str, str, str]]:
        out = []
        svc = self.svc
        if self.kind in ("all", "toast"):
            for wall, title, body in list(getattr(svc, "activity", None) or []):
                out.append((wall, "toast", title, body))
        hub = getattr(svc, "hub", None)
        if self.kind in ("all", "pin") and hub is not None:
            for e in list(hub.log.recent)[-60:]:
                spec = hub.gpio.spec(e.name)
                out.append((e.wall, "pin", spec.title if spec else e.name,
                            f"{e.old}→{e.new} · {fmt.source_name(e.source, lang)}"))
        net = getattr(svc, "net", None)
        if self.kind in ("all", "net") and net is not None:
            for wall, ev in list(getattr(net, "history", [])):
                out.append((wall, "net", f"{ev.kind} {ev.what}", ev.name or ev.detail))
        return sorted(out, key=lambda r: -r[0])

    def key(self, cmd, v):
        base, _, rep = cmd.partition(":")
        if base in ("up", "down"):
            n = len(self.events(v.lang))
            step = 3 if rep else 1
            self.top = max(0, min(max(0, n - 7), self.top + (-step if base == "up" else step)))
        elif base == "enter":
            self.kind = self.KINDS[(self.KINDS.index(self.kind) + 1) % len(self.KINDS)]
            self.top = 0
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        evs = self.events(v.lang)
        if not evs:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "아직 없어요", "还没有"), W // 2, 50, ui, t.dim, "center")
            return
        icons = {"toast": "info", "pin": "pin", "net": "nodes"}
        for i, (wall, kind, title, body) in enumerate(evs[self.top:self.top + 7]):
            y = 15 + i * 14
            self.icon(fb, icons[kind], 2, y, t.dim)
            _text(self.core, self.fonts, fb, datetime.fromtimestamp(wall).strftime("%H:%M"), 16, y, small, t.dim)
            line = f"{title} · {body}" if body else title
            if hasattr(self.fonts, "fit"):
                line = self.fonts.fit(line, *small, 110)
            _text(self.core, self.fonts, fb, line, 46, y, small, t.accent if kind == "pin" else t.fg)


# ── 오늘 통계 ─────────────────────────────────────────────────────────

class TodayApp(Screen):
    """오늘 한눈에: 핀 바뀜·켜진 시간·전력, 연결이 몇 번 움직였나, 알람·타이머, 알림 수, 켜진 지."""
    app_id = "today"

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        svc = self.svc
        wall = v.wall.timestamp() if isinstance(v.wall, datetime) else float(v.wall)
        midnight = datetime.fromtimestamp(wall).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        hub = getattr(svc, "hub", None)
        changes = on_s = wh = 0.0
        if hub is not None:
            for n in hub.gpio.names:
                d = hub.stats.sum_days(n, wall, 1)
                changes += d["changes"]
                on_s += d["on_s"]
                wh += d["duty_s"] * hub.gpio.spec(n).watts / 3600.0
            fired = sum(1 for b in hub.binds.binds if b.last_wall and b.last_wall >= midnight)
            fires = sum(b.count for b in hub.binds.binds)
        else:
            fired = fires = 0
        toasts = sum(1 for w, _, _ in (getattr(svc, "activity", None) or []) if w >= midnight)
        net = getattr(svc, "net", None)
        net_n = sum(1 for w, _ in getattr(net, "history", []) if w >= midnight) if net is not None else 0
        z = getattr(svc, "zero", None)
        zs = getattr(svc, "zeros", None)
        if zs is not None and zs.multi:                     # 제로 여러 대: 붙은 수/개수
            zero = f"{zs.online_count}/{zs.count}" if zs.paired_count else "-"
        else:
            zero = "-" if z is None or not getattr(z, "paired", False) else (
                KO_ZH(v.lang, "붙음", "在线") if z.online else KO_ZH(v.lang, "끊김", "离线"))
        m = getattr(svc, "mqtt", None)
        mst = getattr(m, "state", "off") if m is not None else "off"
        mqtt_val = {"off": "-", "connected": KO_ZH(v.lang, "붙음", "已连"),
                    "connecting": KO_ZH(v.lang, "연결중", "连接中"),
                    "waiting": KO_ZH(v.lang, "대기", "等待"),
                    "problem": KO_ZH(v.lang, "설정", "设置")}.get(mst, mst)
        if mst == "connected" and getattr(m, "commands", 0) > 0:
            mqtt_val = f"{mqtt_val}·{m.commands}"
        day = datetime.fromtimestamp(wall)
        _text(self.core, self.fonts, fb, day.strftime("%Y-%m-%d"), 6, 15, small, t.dim)
        _text(self.core, self.fonts, fb, f"{(wall - midnight) / 86400 * 100:.0f}%", 154, 15, small, t.accent, "right")
        self.core.fill_rect(fb, 6, 26, 148, 2, t.dim)
        self.core.fill_rect(fb, 6, 26, int(148 * (wall - midnight) / 86400), 2, t.accent)
        cells = [(KO_ZH(v.lang, "핀 바뀜", "引脚变化"), fmt.compact(changes)),
                 (KO_ZH(v.lang, "켜진 시간", "开启时长"), fmt.short_dur(on_s)),
                 (KO_ZH(v.lang, "전력", "电量"), f"{wh:.0f}Wh"),
                 (KO_ZH(v.lang, "연결 동작", "绑定触发"), f"{fired}/{fires}"),
                 (KO_ZH(v.lang, "알림", "通知"), str(toasts)),
                 (KO_ZH(v.lang, "네트워크", "网络"), str(net_n)),
                 (KO_ZH(v.lang, "제로", "Zero"), zero),
                 (KO_ZH(v.lang, "켜진 지", "运行"), fmt.short_dur(uptime_s())),
                 ("MQTT", mqtt_val)]
        for i, (lab, val) in enumerate(cells[:9]):
            x = 4 + (i % 3) * 51
            y = 32 + (i // 3) * 28
            self.core.fill_rect(fb, x, y, 49, 26, t.dim)
            self.core.fill_rect(fb, x + 1, y + 1, 47, 24, t.bg)
            _text(self.core, self.fonts, fb, val[:7], x + 24, y + 1, ui, t.accent if i == 0 else t.fg, "center")
            _text(self.core, self.fonts, fb, lab, x + 24, y + 14, small, t.dim, "center")


# ── 정보 ──────────────────────────────────────────────────────────────

def _board_model() -> str:
    raw = _read("/proc/device-tree/model").replace("\x00", "").strip()
    if raw:
        return raw[:30]
    return "Raspberry Pi 4 + ST7735S 160×128"


class AboutApp(Screen):
    """버전·앱 수·만든 것들·글꼴 라이선스. ↑↓ 넘기기."""
    app_id = "about"
    uses = frozenset({"up", "down"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.top = 0

    def lines(self, v) -> list[str]:
        from .registry import Registry
        made = sum(1 for a in appids.APPS if a.app_id in Registry.all_factories() or a.app_id in
                   ("freq", "spectrum", "eye", "settings"))
        hub = getattr(self.svc, "hub", None)
        z = getattr(self.svc, "zero", None)
        m = getattr(self.svc, "mqtt", None)
        mst = getattr(m, "state", "off") if m is not None else "off"
        mqtt_txt = {"off": KO_ZH(v.lang, "꺼짐", "关闭"), "connected": KO_ZH(v.lang, "붙음", "已连接"),
                    "connecting": KO_ZH(v.lang, "연결중", "连接中"),
                    "waiting": KO_ZH(v.lang, "대기", "等待"),
                    "problem": KO_ZH(v.lang, "설정 필요", "需要设置")}.get(mst, mst)
        return [f"SOUND CLOCK {__version__}",
                KO_ZH(v.lang, f"앱 {made}/{len(appids.APPS)}개 · 묶음 {len(appids.CATEGORIES)}개",
                      f"应用 {made}/{len(appids.APPS)} · 分类 {len(appids.CATEGORIES)}"),
                KO_ZH(v.lang, f"핀 {len(hub.gpio.names) if hub else 0}개 · 연결 {len(hub.binds.binds) if hub else 0}개",
                      f"引脚 {len(hub.gpio.names) if hub else 0} · 绑定 {len(hub.binds.binds) if hub else 0}"),
                *zero_lines(self.svc, z, v.lang),
                f"MQTT: {mqtt_txt}",
                "",
                _board_model(),
                "ST7735S 160×128 SPI LCD",
                KO_ZH(v.lang, "소리·GPIO·제로·MQTT 멀티툴", "声音·GPIO·Zero·MQTT 多功能工具"),
                "",
                KO_ZH(v.lang, "글꼴 (SIL OFL 1.1):", "字体 (SIL OFL 1.1):"),
                "Nixie One · Galmuri9/11",
                "Fusion Pixel 10/12px",
                "",
                "~/.config/soundclock/config.toml",
                "~/.local/state/soundclock/"]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.top = max(0, min(len(self.lines(v)) - 6, self.top + (1 if base == "down" else -1)))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.top == 0:
            self.icon(fb, "star", W - 30, 44, t.accent, scale=2)
        for i, line in enumerate(self.lines(v)[self.top:self.top + 7]):
            _text(self.core, self.fonts, fb, line, 6, 16 + i * 14, ui if i == 0 and self.top == 0 else small,
                  t.accent if i == 0 and self.top == 0 else t.fg)


FACTORIES = {"sysinfo": SysInfoApp, "cpugraph": CpuGraphApp, "power": PowerApp, "procs": ProcsApp,
             "powermenu": PowerMenuApp, "recent": RecentApp, "today": TodayApp, "about": AboutApp}


def zero_lines(svc, z, lang: str) -> list[str]:
    """정보 화면의 제로 줄: 한 대면 "제로: 상태", 여러 대면 제로마다 한 줄."""
    zs = getattr(svc, "zeros", None)
    if zs is not None and zs.multi:
        return [KO_ZH(lang, f"제로 {s}: ", f"Zero {s}: ") + link.state_text(lang)[:18] for s, link in zs.items()]
    return [KO_ZH(lang, "제로: ", "Zero: ") + ((z.state_text(lang) if z is not None else "-")[:20])]
