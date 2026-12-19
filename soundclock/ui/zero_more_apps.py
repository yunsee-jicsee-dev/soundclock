"""제로 더 쓰기: Pi 4 → 제로 파일 보내기 · 가져온 파일 · 폴더 맞추기 · 진단 도구 · 길 속도 · 백업.

파일은 에이전트 2.0의 file_put(조각 + sha256)으로 보낸다. 제로에서 받을 수 있는 곳은 집 폴더와 /tmp,
한 파일 16MB까지다. 진단 도구는 제로에서 짧은 bash 작업을 돌려 출력 줄을 읽어 온다.
"""
from __future__ import annotations

import json
import os
import posixpath
import time
from datetime import datetime
from pathlib import Path

from ..net.text import msg
from ..render.pages import W, _faces, _text
from .base import ListView, Outcome, Row, Screen, tr
from .widgets import JobHolder
from .zero_admin_apps import (AdminBits, AdminList, TextView, free_name, pull_dir, saved_text, size_text)
from .zero_apps import KO_ZH, ListScreen, slot_svc

SEND_MAX = 16 << 20
OUTBOX = Path.home() / "SoundClock" / "to-zero"         # 여기 넣은 파일은 "폴더 맞추기"로 한 번에
REMOTE_INBOX = "~/inbox"


def outbox_dir() -> Path:
    return OUTBOX


def _sync_state_path(slot: int = 1) -> Path:
    """폴더 맞추기 기록 (제로 1 zsync.json, 제로 2 zsync2.json …: 제로마다 따로 보낸다)."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / ("zsync.json" if slot <= 1 else f"zsync{int(slot)}.json")


def run_remote_sh(zero, cmd: str, timeout: float = 30.0, limit: int = 60) -> tuple:
    """제로에서 bash 명령 하나를 작업으로 돌리고 끝날 때까지 기다린다. (ok, [줄]) 또는 (False, 오류)."""
    ok, res = zero.request("job_start", 15.0, kind="sh", cmd=cmd, limit=limit)
    if not ok:
        return False, res
    if not isinstance(res, dict) or not res.get("jid"):
        return False, "제로의 답이 이상해요"
    jid = str(res["jid"])
    lines: list[str] = []
    since = 0
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ok, d = zero.request("job_poll", 8.0, jid=jid, since=since)
        if not ok:
            return False, d
        if not isinstance(d, dict):
            return False, "제로의 답이 이상해요"
        for item in d.get("lines", []):
            if isinstance(item, list) and len(item) == 2:
                lines.append(str(item[1]))
        since = int(d.get("next", since) or since)
        if d.get("state") != "running" and not d.get("more"):
            if d.get("state") in ("failed", "lost") and not lines:
                return False, f"실패했어요 (코드 {d.get('code')})"
            return True, lines
        if not d.get("more"):
            time.sleep(0.25)
    zero.request("job_cancel", 5.0, jid=jid)
    return False, "시간이 너무 걸려요"


def _clean_lines(lines: list[str]) -> list[str]:
    """작업 보기의 머리줄($ 명령 …)·끝줄을 빼고 출력만."""
    out = [ln for ln in lines if not ln.startswith("$ ") and not ln.startswith("[")]
    return out or lines


# ── 파일 보내기 (Pi 4 → 제로) ────────────────────────────────────────

def local_items(path: Path) -> tuple[list, str]:
    """(항목 [(이름, 폴더?, 크기)], 오류)."""
    try:
        ents = []
        with os.scandir(path) as it:
            for e in it:
                try:
                    isdir = e.is_dir()
                    size = 0 if isdir else e.stat().st_size
                except OSError:
                    continue
                ents.append((e.name, isdir, size))
    except OSError as e:
        return [], (e.strerror or "못 열었어요")[:40]
    ents.sort(key=lambda x: (not x[1], x[0].startswith("."), x[0].lower()))
    return ents[:300], ""


class ZSendApp(AdminBits, ListScreen):
    """Pi 4 파일 고르기 → 제로로 보내기. 0 = 이 폴더의 파일을 모두 보내기 (하위 폴더 빼고)."""
    app_id = "zsend"
    cap = "files"
    needs_admin = True
    need_online = True
    uses = frozenset({"up", "down", "enter", "right", "zero"})

    def __init__(self, core, fonts, svc, start: Path | None = None):
        super().__init__(core, fonts, svc)
        self.path = Path(start) if start else Path.home()
        self.sels: list[int] = []
        self.hidden = False

    def title(self, lang):
        p = str(self.path)
        home = str(Path.home())
        if p.startswith(home):
            p = "~" + p[len(home):]
        tag = f"Z{self.slot} " if self.multi else ""     # 제로가 여럿이면 어느 제로로 보내는지 ("Z2 ~/음악")
        room = 16 - len(tag)
        return tag + (("…" + p[-(room - 1):]) if len(p) > room else p)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "보내기", "发送")), ("0", KO_ZH(lang, "모두", "全部"))]

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        super().render(fb, v)

    def items(self, v):
        lang = v.lang
        out = []
        if self.path != Path("/"):
            out.append(("up", Row(KO_ZH(lang, ".. 위로", ".. 上级"), icon="back")))
        if self.path == Path.home():
            for key, p, ko, zh in (("q:out", OUTBOX, "보낼 폴더 (to-zero)", "发送文件夹"),
                                   ("q:rec", Path.home() / "SoundClock" / "rec", "녹음", "录音"),
                                   ("q:paint", Path.home() / "SoundClock" / "paint", "그림", "画")):
                out.append((key, Row(KO_ZH(lang, ko, zh), icon="star", more=True, dim=not p.exists())))
        ents, err = local_items(self.path)
        if err:
            out.append(("err", Row(err, dim=True)))
        for name, isdir, size in ents:
            if name.startswith(".") and not self.hidden:
                continue
            if isdir:
                out.append((f"d:{name}", Row(name + "/", icon="file", more=True)))
            else:
                out.append((f"f:{name}", Row(name, size_text(size), icon="file", dim=size > SEND_MAX)))
        return out

    def _go(self, path: Path, sel: int = 0) -> None:
        self.path = path
        self.list.sel, self.list.top = sel, 0

    def pick(self, key, v):
        if key == "up":
            self._go(self.path.parent, self.sels.pop() if self.sels else 0)
            return None
        if key.startswith("q:"):
            p = {"q:out": OUTBOX, "q:rec": Path.home() / "SoundClock" / "rec",
                 "q:paint": Path.home() / "SoundClock" / "paint"}[key]
            p.mkdir(parents=True, exist_ok=True)
            self.sels.append(self.list.sel)
            self._go(p)
            return None
        if key.startswith("d:"):
            self.sels.append(self.list.sel)
            self._go(self.path / key[2:])
            return None
        if key.startswith("f:"):
            return Outcome(push=ZSendTarget(self.core, self.fonts, self.svc, [self.path / key[2:]]))
        return None

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "zero":
            if self.zero_problem(v.lang) is not None:
                return Outcome(toast=self.zero_problem(v.lang))
            ents, _ = local_items(self.path)
            files = [self.path / n for n, isdir, size in ents if not isdir and size <= SEND_MAX
                     and (self.hidden or not n.startswith("."))]
            if not files:
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "보낼 파일이 없어요", "没有可发送的文件")))
            return Outcome(push=ZSendTarget(self.core, self.fonts, self.svc, files))
        if base in ("up", "down", "enter", "right") and self.zero_problem(v.lang) is not None:
            if base in ("enter", "right"):
                return Outcome(toast=self.zero_problem(v.lang))
            return None
        return super().key(cmd, v)


DESTS = (("~/inbox", "받은 편지함 ~/inbox", "收件箱 ~/inbox"), ("~", "집 폴더 ~", "主目录 ~"),
         ("/tmp", "임시 /tmp", "临时 /tmp"), ("~/bin", "명령 폴더 ~/bin", "命令目录 ~/bin"))
RUNNABLE = {".sh": "bash", ".py": "python3"}


class ZSendTarget(AdminBits, Screen):
    """어디로 보낼지 고르고 (↑↓), 보내는 동안 진행 막대. 한 파일이 .sh·.py면 "보내고 실행"도 된다."""
    app_id = "zsend"
    cap = "files"
    needs_admin = True
    uses = frozenset({"up", "down", "enter", "zero"})

    def __init__(self, core, fonts, svc, files: list[Path]):
        super().__init__(core, fonts, svc)
        self.files = list(files)
        self.list = ListView(visible=4, y0=44)
        self.jobs = JobHolder()
        self.done_n = 0
        self.part = (0, 1)
        self.result: list[str] = []

    def title(self, lang):
        return self.zname(KO_ZH(lang, "제로로 보내기", "发送到 Zero"), lang)      # 여러 대면 "제로 2로 보내기"

    def _opts(self) -> list[tuple[str, str, str, bool]]:
        out = [(d, ko, zh, False) for d, ko, zh in DESTS]
        if len(self.files) == 1 and self.files[0].suffix in RUNNABLE:
            out.append(("~/bin", "보내고 실행하기", "发送并运行", True))
        return out

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("ud", KO_ZH(lang, "보낼 곳", "目标")), ("OK", KO_ZH(lang, "보내기", "发送"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if self.jobs.busy:
            return None
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(self._opts()))
            return None
        if base == "enter":
            p = self.zero_problem(v.lang)
            if p is not None:
                return Outcome(toast=p)
            dest, ko, zh, run = self._opts()[self.list.sel]
            self._start(dest, run, v)
        return None

    def _start(self, dest: str, run: bool, v) -> None:
        z = self.zero
        files = list(self.files)
        self.done_n = 0
        self.result = []

        def prog(n, total):
            self.part = (n, max(1, total))

        def go():
            sent = []
            for f in files:
                try:
                    data = f.read_bytes()
                except OSError as e:
                    return False, f"{f.name}: {(e.strerror or '못 읽었어요')}"
                if len(data) > SEND_MAX:
                    return False, f"{f.name}: 16MB가 넘어요"
                mode = 0o755 if (f.suffix in RUNNABLE or os.access(f, os.X_OK)) else 0o644
                remote = posixpath.join(dest, f.name)
                self.part = (0, max(1, len(data)))
                ok, res = z.send_file(data, remote, prog, mode=mode)
                if not ok:
                    return False, f"{f.name}: {res}"
                sent.append(str(res.get("path", remote)) if isinstance(res, dict) else remote)
                self.done_n += 1
            if run and sent:
                runner = RUNNABLE.get(Path(sent[0]).suffix, "bash")
                ok, res = z.request("job_start", 15.0, kind="sh", cmd=f"{runner} {sent[0]!s}", limit=600)
                if not ok:
                    return False, f"보냈지만 실행을 못 했어요: {res}"
                return True, {"sent": sent, "jid": res.get("jid") if isinstance(res, dict) else None}
            return True, {"sent": sent}

        def done(ok, data, v2):
            if not ok:
                return Outcome(toast=(KO_ZH(v2.lang, "보내기 실패", "发送失败"), msg(str(data), v2.lang)[:60]))
            sent = data.get("sent", [])
            if data.get("jid"):
                from .zero_admin_apps import RemoteJob, ZJobView
                return Outcome(pop=True, push=ZJobView(self.core, self.fonts, self.svc,
                                                       RemoteJob(z, str(data["jid"]), Path(sent[0]).name)))
            body = (KO_ZH(v2.lang, f"{len(sent)}개 → {dest}", f"{len(sent)} 个 → {dest}") if len(sent) > 1
                    else (sent[0] if sent else dest))
            return Outcome(pop=True, toast=(self.zname(KO_ZH(v2.lang, "제로로 보냈어요", "已发送到 Zero"), v2.lang),
                                            body[:60]))
        self.jobs.start(go, KO_ZH(v.lang, "보내는 중…", "发送中…"), done)

    def tick(self, dt, v):
        self.list.tick(dt)
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        total = sum((f.stat().st_size if f.exists() else 0) for f in self.files)
        name = self.files[0].name if len(self.files) == 1 else KO_ZH(v.lang, f"파일 {len(self.files)}개",
                                                                     f"{len(self.files)} 个文件")
        self.icon(fb, "send", 6, 17, t.accent)
        _text(self.core, self.fonts, fb, name[:22], 22, 16, ui, t.fg)
        _text(self.core, self.fonts, fb, size_text(total), 154, 30, small, t.dim, "right")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "보낼 곳", "目标位置"), 6, 30, small, t.dim)
        if self.jobs.busy:
            n, tot = self.part
            frac = n / tot if tot else 0.0
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"{self.done_n + 1}/{len(self.files)}번째 보내는 중",
                                                   f"正在发送 {self.done_n + 1}/{len(self.files)}"), W // 2, 52, small,
                  t.fg, "center")
            self.core.fill_rect(fb, 10, 70, 140, 10, t.dim)
            self.core.fill_rect(fb, 11, 71, int(138 * min(1.0, frac)), 8, t.accent)
            _text(self.core, self.fonts, fb, f"{size_text(n)} / {size_text(tot)} · {frac * 100:.0f}%", W // 2, 86,
                  small, t.fg, "center")
            self.jobs.draw(self, fb, v)
            return
        rows = [Row(KO_ZH(v.lang, ko, zh), icon="term" if run else "file") for _, ko, zh, run in self._opts()]
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 가져온 파일 (Pi 4의 ~/SoundClock/zero) ────────────────────────────

TEXT_EXT = {".txt", ".log", ".csv", ".json", ".py", ".sh", ".md", ".conf", ".cfg", ".ini", ".toml", ".yaml", ".yml"}


class ZInboxApp(Screen):
    """제로에서 가져온 파일·사진·백업 (~/SoundClock/zero). Enter 보기, → 다시 보내기, Del 지우기."""
    app_id = "zinbox"
    uses = frozenset({"up", "down", "enter", "right", "del"})
    repeat = True

    def __init__(self, core, fonts, svc, folder: Path | None = None):
        super().__init__(core, fonts, svc)
        self.folder = Path(folder) if folder else pull_dir()
        self.list = ListView()
        self._armed: str | None = None

    def _files(self) -> list[Path]:
        try:
            fs = [p for p in self.folder.iterdir() if p.is_file()]
        except OSError:
            return []
        return sorted(fs, key=lambda p: -p.stat().st_mtime)

    def corner(self, v):
        n = len(self._files())
        return f"{self.list.sel + 1}/{n}" if n else ""

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "보기", "查看")), ("right", KO_ZH(lang, "보내기", "发送")), ("Del", KO_ZH(lang, "지우기", "删除"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        files = self._files()
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(files))
            self._armed = None
            return None
        if not files:
            return None
        self.list.clamp(len(files))
        f = files[self.list.sel]
        if base == "enter":
            if f.suffix.lower() in TEXT_EXT or f.stat().st_size < 64 * 1024:
                try:
                    text = f.read_bytes()[:64 * 1024].decode("utf-8", "replace")
                except OSError as e:
                    return Outcome(toast=(f.name, str(e)[:40]))
                return Outcome(push=TextView(self.core, self.fonts, self.svc, f.name[:18], text.splitlines()))
            return Outcome(toast=(f.name[:20], f"{size_text(f.stat().st_size)} · "
                                  + datetime.fromtimestamp(f.stat().st_mtime).strftime("%m-%d %H:%M")))
        if base == "right":
            zs = getattr(self.svc, "zeros", None)
            if zs is not None and zs.multi:                  # 제로가 여럿이면 어느 제로로 보낼지 먼저 고른다
                from .zero_fleet_apps import ZeroPick
                core, fonts, svc = self.core, self.fonts, self.svc
                return Outcome(push=ZeroPick(core, fonts, svc, "zsend",
                                             make=lambda s: ZSendTarget(core, fonts, slot_svc(svc, s), [f])))
            return Outcome(push=ZSendTarget(self.core, self.fonts, self.svc, [f]))
        if base == "del":
            if self._armed != f.name:
                self._armed = f.name
                return Outcome(toast=(KO_ZH(v.lang, "지우기", "删除"), KO_ZH(v.lang, "Del을 한 번 더 누르면 지워요",
                                                                          "再按一次 Del 删除")))
            self._armed = None
            try:
                f.unlink()
            except OSError as e:
                return Outcome(toast=(f.name[:20], (e.strerror or "못 지웠어요")[:40]))
            return Outcome(toast=(KO_ZH(v.lang, "지웠어요", "已删除"), f.name[:40]))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        files = self._files()
        if not files:
            ui, small = _faces(v.lang)
            self.icon(fb, "inbox", W // 2 - 18, 26, v.theme.dim, scale=3)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "가져온 파일이 없어요", "还没有文件"), W // 2, 70, ui, v.theme.fg,
                  "center")
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "제로 파일 → 가져오기", "Zero 文件 → 下载"), W // 2, 88, small,
                  v.theme.dim, "center")
            return
        rows = [Row(f.name, size_text(f.stat().st_size), icon="file") for f in files]
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 폴더 맞추기 (~/SoundClock/to-zero → 제로 ~/inbox) ─────────────────

class ZSyncApp(AdminList):
    """보낼 폴더에서 새로 생기거나 바뀐 파일만 제로 ~/inbox로. 맨 위 줄 = 모두 보내기."""
    app_id = "zsync"
    cap = "files"
    needs_admin = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.data = {}
        self.sent = self._load()
        self.prog = (0, 0)

    def title(self, lang):
        t = super().title(lang)
        return f"{t} · {self.zname(KO_ZH(lang, '제로', 'Zero'), lang)}" if self.multi else t

    def _load(self) -> dict:
        try:
            d = json.loads(_sync_state_path(self.slot).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        p = _sync_state_path(self.slot)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self.sent), encoding="utf-8")
        except OSError:
            pass

    def _pending(self) -> list[Path]:
        try:
            OUTBOX.mkdir(parents=True, exist_ok=True)
            fs = sorted(p for p in OUTBOX.iterdir() if p.is_file() and p.stat().st_size <= SEND_MAX)
        except OSError:
            return []
        return [p for p in fs if self.sent.get(p.name) != [p.stat().st_size, int(p.stat().st_mtime)]]

    def items(self, v):
        lang = v.lang
        pend = self._pending()
        out = [("all", Row(KO_ZH(lang, f"모두 보내기 ({len(pend)}개)", f"全部发送 ({len(pend)})"), icon="send",
                           dim=not pend))]
        for p in pend:
            out.append((f"f:{p.name}", Row(p.name, size_text(p.stat().st_size), icon="file")))
        try:
            same = [p for p in OUTBOX.iterdir() if p.is_file() and p not in pend]
        except OSError:
            same = []
        for p in sorted(same):
            out.append((f"s:{p.name}", Row("✓ " + p.name, KO_ZH(lang, "보냄", "已发送"), dim=True)))
        out.append(("reset", Row(KO_ZH(lang, "기록 지우고 다시 보내기", "清除记录全部重发"), icon="update")))
        return out

    def _send(self, files: list[Path], v) -> None:
        z = self.zero

        def prog(n, total):
            self.prog = (n, total)

        def go():
            for f in files:
                try:
                    data = f.read_bytes()
                except OSError as e:
                    return False, f"{f.name}: {e.strerror}"
                ok, res = z.send_file(data, posixpath.join(REMOTE_INBOX, f.name), prog)
                if not ok:
                    return False, f"{f.name}: {res}"
                st = f.stat()
                self.sent[f.name] = [st.st_size, int(st.st_mtime)]
            self._save()
            return True, KO_ZH(v.lang, f"{len(files)}개를 ~/inbox로 보냈어요", f"已发送 {len(files)} 个到 ~/inbox")
        self.act.start(go, KO_ZH(v.lang, "보내는 중…", "发送中…"))

    def pick(self, key, v):
        if key == "all":
            pend = self._pending()
            if pend:
                self._send(pend, v)
            return None
        if key.startswith("f:"):
            self._send([OUTBOX / key[2:]], v)
            return None
        if key == "reset":
            self.sent = {}
            self._save()
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "다음에 모두 다시 보내요", "下次全部重发")))
        return None

    def render(self, fb, v):
        super().render(fb, v)
        if self.act.busy and self.prog[1]:
            n, tot = self.prog
            self.core.fill_rect(fb, 0, 96, W, 3, v.theme.dim)
            self.core.fill_rect(fb, 0, 96, int(W * n / tot), 3, v.theme.accent)


# ── 진단 도구 (제로에서 짧은 명령) ────────────────────────────────────

ZTOOLS = (
    ("disk", "저장 공간", "存储空间", "df -h -x tmpfs -x devtmpfs"),
    ("mem", "메모리", "内存", "free -h; echo; cat /proc/meminfo | head -5"),
    ("clock", "CPU 속도·온도", "CPU 频率与温度",
     "vcgencmd measure_temp; vcgencmd measure_clock arm; cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor; uptime"),
    ("volt", "전압·스로틀", "电压与降频", "vcgencmd get_throttled; vcgencmd measure_volts core; vcgencmd measure_volts sdram_c"),
    ("top", "CPU 많이 쓰는 것", "CPU 占用前列", "ps -eo pid,pcpu,pmem,comm --sort=-pcpu | head -15"),
    ("ip", "네트워크 주소", "网络地址", "ip -br addr; echo; ip route"),
    ("wifi", "Wi-Fi 신호", "Wi-Fi 信号", "iw dev wlan0 link 2>/dev/null || nmcli -f IN-USE,SSID,SIGNAL,CHAN dev wifi"),
    ("ping", "인터넷 핑", "互联网 Ping", "ping -c 4 -W 2 1.1.1.1; echo; getent hosts raspberrypi.com || echo DNS 실패"),
    ("usb", "USB 장치", "USB 设备", "lsusb 2>/dev/null || ls /sys/bus/usb/devices"),
    ("i2c", "I2C 지도", "I2C 地图", "i2cdetect -y 1 2>&1 || ls /dev/i2c*"),
    ("pins", "40핀 지금 상태", "40 针状态", "pinctrl get 2>/dev/null | head -28"),
    ("err", "최근 오류 로그", "最近错误日志", "journalctl -p err -b -n 30 --no-pager -o short"),
    ("boot", "부팅 시간", "启动耗时", "systemd-analyze; echo; systemd-analyze blame | head -12"),
    ("du", "큰 폴더 (집)", "大文件夹 (主目录)", "du -xh --max-depth=1 ~ 2>/dev/null | sort -h | tail -12"),
    ("os", "OS·커널", "系统与内核", "uname -a; echo; head -4 /etc/os-release; echo; cat /proc/device-tree/model; echo"),
    ("time", "시각 맞춤", "时间同步", "date '+%F %T %Z'; timedatectl 2>/dev/null | head -8"),
    ("users", "로그인한 사람", "登录用户", "who; echo; last -n 8 2>/dev/null"),
    ("svcfail", "실패한 서비스", "失败的服务", "systemctl --failed --no-legend --plain || true"),
)


class ZToolsApp(AdminList):
    """제로 진단 도구 18가지. 고르면 제로에서 돌리고 출력을 글로 보인다 (Enter = 다시)."""
    app_id = "ztools"
    cap = "jobs"
    needs_admin = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.data = {}

    def items(self, v):
        return [(k, Row(KO_ZH(v.lang, ko, zh), icon="term", more=True)) for k, ko, zh, _ in ZTOOLS]

    def pick(self, key, v):
        tool = next((x for x in ZTOOLS if x[0] == key), None)
        if tool is None:
            return None
        z = self.zero
        cmd = tool[3]

        def load():
            ok, res = run_remote_sh(z, cmd, 40.0)
            return (True, _clean_lines(res)) if ok else (False, res)
        return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(v.lang, tool[1], tool[2]), load=load))


# ── 길 속도 ───────────────────────────────────────────────────────────

class ZSpeedApp(AdminBits, Screen):
    """Pi 4 ↔ 제로 길 재기: 왕복 시간(ms)·받기·보내기 속도. Enter = 다시 재기. 최근 5번을 남긴다."""
    app_id = "zspeed"
    cap = "speed"
    uses = frozenset({"enter"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.jobs = JobHolder()
        self.history: list[dict] = []
        self.err = ""

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "재기", "测速"))]

    def key(self, cmd, v):
        if cmd.split(":")[0] != "enter" or self.jobs.busy:
            return None
        p = self.zero_problem(v.lang)
        if p is not None:
            return Outcome(toast=p)
        z = self.zero

        def done(ok, data, v2):
            if ok and isinstance(data, dict):
                self.history = ([data] + self.history)[:5]
                self.err = ""
            else:
                self.err = msg(str(data), v2.lang)
            return None
        self.jobs.start(lambda: z.speed_test(), KO_ZH(v.lang, "재는 중…", "测速中…"), done)
        return None

    def tick(self, dt, v):
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        t = v.theme
        ui, small = _faces(v.lang)
        if not self.history:
            self.icon(fb, "bolt", W // 2 - 18, 22, t.dim, scale=3)
            _text(self.core, self.fonts, fb, self.err[:26] or KO_ZH(v.lang, "OK를 누르면 재요", "按 OK 开始测速"), W // 2,
                  68, small if self.err else ui, t.accent if self.err else t.fg, "center")
            self.jobs.draw(self, fb, v)
            return
        d = self.history[0]
        path = str(d.get("path") or "?").upper()
        _text(self.core, self.fonts, fb, f"{d.get('rtt_ms', 0):.1f}", 6, 15, ("nixie", 22), t.accent)
        _text(self.core, self.fonts, fb, "ms", 64, 26, small, t.dim)
        _text(self.core, self.fonts, fb, path, 154, 17, ui, t.fg, "right")
        top = max([max(h.get("down", 0), h.get("up", 0)) for h in self.history] + [1])
        for i, (lab, k) in enumerate(((KO_ZH(v.lang, "받기", "下载"), "down"), (KO_ZH(v.lang, "보내기", "上传"), "up"))):
            y = 46 + i * 16
            val = d.get(k, 0)
            _text(self.core, self.fonts, fb, lab, 6, y, small, t.dim)
            self.core.fill_rect(fb, 44, y + 3, 72, 6, t.dim)
            self.core.fill_rect(fb, 44, y + 3, max(1, int(72 * val / top)), 6, t.fg)
            _text(self.core, self.fonts, fb, size_text(val) + "/s", 156, y, small, t.fg, "right")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "최근", "最近"), 6, 82, small, t.dim)
        for i, h in enumerate(self.history[:5]):
            _text(self.core, self.fonts, fb, f"{h.get('rtt_ms', 0):.0f}", 44 + i * 23, 82, small,
                  t.accent if i == 0 else t.fg)
        if self.err:
            _text(self.core, self.fonts, fb, self.err[:28], W // 2, 96, small, t.accent, "center")
        self.jobs.draw(self, fb, v)


# ── 백업 ─────────────────────────────────────────────────────────────

BACKUPS = (
    ("agent", "에이전트 설정·짝 정보", "代理设置与配对", ".local/share/soundclock-zero .config/soundclock-zero"),
    ("ssh", "SSH 열쇠 목록", "SSH 密钥", ".ssh/authorized_keys"),
    ("inbox", "받은 편지함 ~/inbox", "收件箱 ~/inbox", "inbox"),
    ("home", "집 폴더 (숨은 것 빼고, 16MB까지)", "主目录 (不含隐藏, 16MB 内)", "--exclude=.* ."),
)


class ZBackupApp(AdminList):
    """제로 파일을 묶어(tar.gz) Pi 4로 가져온다 → ~/SoundClock/zero/zero-이름-날짜.tgz"""
    app_id = "zbackup"
    cap = "files"
    needs_admin = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.data = {}

    def items(self, v):
        out = [(k, Row(KO_ZH(v.lang, ko, zh), icon="box")) for k, ko, zh, _ in BACKUPS]
        out.append(("open", Row(KO_ZH(v.lang, "가져온 파일 보기", "查看已下载"), icon="inbox", more=True)))
        return out

    def pick(self, key, v):
        if key == "open":
            return Outcome(push=ZInboxApp(self.core, self.fonts, self.svc))
        item = next((x for x in BACKUPS if x[0] == key), None)
        if item is None:
            return None
        z = self.zero
        remote = "/tmp/soundclock-backup.tgz"
        what = item[3]
        cmd = (f"cd ~ && tar czf {remote} --ignore-failed-read {what} 2>/dev/null; "
               f"ls -l {remote} >/dev/null 2>&1 && echo OK")

        def go():
            ok, lines = run_remote_sh(z, cmd, 120.0, limit=180)
            if not ok:
                return False, lines
            if not any("OK" in ln for ln in lines):
                return False, "묶지 못했어요 (파일이 없어요?)"
            ok, data = z.get_file(remote)
            if not ok:
                return False, data
            folder = pull_dir()
            folder.mkdir(parents=True, exist_ok=True)
            host = str(getattr(z, "hello", {}).get("host", "zero") or "zero")[:16]
            dst = free_name(folder, f"{host}-{key}-{datetime.now():%Y%m%d-%H%M}.tgz")
            dst.write_bytes(data)
            return True, saved_text(dst)
        self.act.start(go, KO_ZH(v.lang, "백업하는 중…", "备份中…"))
        return None


def _folder_app(app_id: str, folder: Path):
    def make(core, fonts, svc):
        scr = ZInboxApp(core, fonts, svc, folder)
        scr.app_id = app_id
        return scr
    return make


FACTORIES = {"recfiles": _folder_app("recfiles", Path.home() / "SoundClock" / "rec"),
             "paintfiles": _folder_app("paintfiles", Path.home() / "SoundClock" / "paint"),
             "zsend": ZSendApp, "zinbox": ZInboxApp, "zsync": ZSyncApp, "ztools": ZToolsApp, "zspeed": ZSpeedApp,
             "zbackup": ZBackupApp}
