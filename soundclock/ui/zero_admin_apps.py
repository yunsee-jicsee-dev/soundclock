"""제로 관리 화면 (2.0): 패키지·명령·작업·서비스·로그·SSH·파일·카메라·업데이트, SSH 설치, Pi 4 시스템 업데이트.

모두 LCD 키만으로 쓴다. 오래 걸리는 일(설치·업그레이드·명령)은 제로에서 "작업"으로 돌고, 작업 보기
화면(ZJobView)이 출력 줄과 진행률을 보여 준다. 화면을 나가도 작업은 계속 돌고, 끝나면 알림이 뜬다.
제로 에이전트가 예전 것(1.0)이면 "제로 업데이트"로 안내하고, 제로에서 관리 기능을 꺼 뒀으면
(--admin off) 바꾸는 일은 막히고 읽기만 된다.
"""
from __future__ import annotations

import getpass
import hashlib
import io
import posixpath
import re
import time
from collections import deque
from pathlib import Path

import numpy as np

from ..net.cmd import run_cmd
from ..net.text import msg
from ..render.pages import W, _faces, _text
from ..sysjob import LocalJob
from ..zero import logins, sshinstall
from . import fmt
from .base import Outcome, Row, Screen, tr
from .widgets import SPINNER, ConfirmScreen, JobHolder, TextEntry
from .zero_apps import KO_ZH, ListScreen, ZeroBits, ZeroScreen, _on_off

PULL_DIR = Path.home() / "SoundClock" / "zero"         # 제로에서 가져온 파일·사진


def pull_dir() -> Path:
    return PULL_DIR


def size_text(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}" if unit == "B" or n >= 100 else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def saved_text(path) -> str:
    """저장한 곳 → 알림 글: 이름 먼저 (길면 폴더 쪽이 잘린다)."""
    p = Path(str(path))
    home = str(Path.home())
    folder = str(p.parent)
    if folder == home or folder.startswith(home + "/"):
        folder = "~" + folder[len(home):]
    return f"{p.name} · {folder}"


def free_name(folder: Path, name: str) -> Path:
    """겹치지 않는 파일 이름 (있으면 이름-1.확장자 …)."""
    p = folder / name
    stem, suf = p.stem, p.suffix
    i = 1
    while p.exists():
        p = folder / f"{stem}-{i}{suf}"
        i += 1
    return p


# ── 긴 글 나누기 (로그·작업 출력) ─────────────────────────────────────

_CW: dict = {}


def _cw(fonts, face: str, size: int, ch: str) -> int:
    key = (face, size, ch)
    w = _CW.get(key)
    if w is None:
        w = _CW[key] = fonts.width(ch, face, size) if hasattr(fonts, "width") else fonts.measure(ch, face, size)[0]
    return w


def fast_wrap(fonts, font, text: str, width: int, cont: int | None = None) -> list[str]:
    """글자 너비를 더해 가며 width 픽셀로 나눈다 (빈칸에서, 없으면 글자에서). 뒤 줄은 cont 픽셀.
    widgets.wrap보다 훨씬 빨라서 수백 줄 로그에 쓴다."""
    face, size = font
    cont = width if cont is None else cont
    out: list[str] = []
    for para in str(text).replace("\t", "  ").split("\n"):
        start, w, space, limit, i, n = 0, 0, -1, width, 0, len(para)
        while i < n:
            ch = para[i]
            cw = _cw(fonts, face, size, ch)
            if w + cw > limit and i > start:
                if space > start:
                    out.append(para[start:space])
                    start = space + 1
                else:
                    out.append(para[start:i])
                    start = i
                w = sum(_cw(fonts, face, size, c) for c in para[start:i])
                space, limit = -1, cont
                continue
            if ch == " ":
                space = i
            w += cw
            i += 1
        out.append(para[start:])
    return out


def tone(line: str) -> str:
    s = line.lstrip()
    if s.startswith("→"):
        return "hint"
    if s.startswith("$ "):
        return "cmd"
    low = s[:70].lower()
    if low.startswith(("e:", "err:", "error", "fatal", "traceback", "✗")) or " error" in low or "failed" in low \
            or "실패" in s[:40] or "오류" in s[:40]:
        return "bad"
    return ""


def show_line(line: str, lang: str) -> str:
    """도움말 줄(→ …)은 화면 언어로."""
    if line.startswith("→ "):
        return "→ " + msg(line[2:], lang)
    return line


def since_text(stamp) -> str:
    """systemd 시각('Sun 2026-12-13 09:12:44 KST') → '12-13 09:12' (모르면 '-')."""
    m = re.search(r"\d{4}-(\d{2}-\d{2})[ T](\d{2}:\d{2})", str(stamp or ""))
    return f"{m.group(1)} {m.group(2)}" if m else "-"


def layout(fonts, lang: str, lines, width: int = 150, indent: int = 6) -> list[tuple]:
    """줄들 → 화면 줄 [(글, 들여쓰기, 색 이름)]."""
    _, small = _faces(lang)
    rows = []
    for line in lines:
        text = show_line(str(line), lang)
        tn = tone(text)
        parts = fast_wrap(fonts, small, text, width, width - indent)
        rows.append((parts[0], 0, tn))
        rows.extend((p, indent, tn) for p in parts[1:])
    return rows


def draw_rows(scr: Screen, fb, v, rows: list, top: int, n: int, y0: int, step: int, x0: int = 4) -> None:
    t = v.theme
    _, small = _faces(v.lang)
    colors = {"hint": t.accent, "bad": t.accent, "cmd": t.accent}
    y = y0
    for text, ind, tn in rows[top:top + n]:
        if text:
            _text(scr.core, scr.fonts, fb, text, x0 + ind, y, small, colors.get(tn, t.fg))
        y += step
    if len(rows) > n:
        track = n * step
        scr.core.fill_rect(fb, 157, y0, 2, track, t.dim)
        h = max(4, track * n // len(rows))
        yy = y0 + (track - h) * top // max(1, len(rows) - n)
        scr.core.fill_rect(fb, 157, yy, 2, h, t.fg)


def _center(scr: Screen, fb, v, text: str, y: int, color=None, small: bool = False) -> None:
    ui, sm = _faces(v.lang)
    _text(scr.core, scr.fonts, fb, text, W // 2, y, sm if small else ui, v.theme.fg if color is None else color,
          "center")


# ── 쓸 수 있는지 (에이전트 버전·관리 기능) ────────────────────────────

class AdminBits(ZeroBits):
    cap = ""                  # 필요한 에이전트 기능 (hello caps)
    needs_admin = False       # 바꾸는 일이 중심인 화면 (제로에서 --admin off면 못 쓴다)

    def zero_problem(self, lang: str, need_online: bool = True):
        p = super().zero_problem(lang, need_online)
        if p is not None or not need_online:
            return p
        z = self.zero
        if self.cap and not z.has(self.cap):
            return (KO_ZH(lang, "에이전트가 예전 것이에요", "Zero 代理版本太旧"),
                    KO_ZH(lang, "제로 → 제로 업데이트에서 새로 넣어요", "在 Zero → Zero 更新 里升级"))
        if self.needs_admin and not z.admin:
            return (KO_ZH(lang, "관리 기능이 꺼져 있어요", "管理功能已关闭"),
                    KO_ZH(lang, "제로에서 켜기: soundclock_zero.py --admin on", "在 Zero 上开启: soundclock_zero.py --admin on"))
        return None


# ── 작업 (제로 · Pi 4) ────────────────────────────────────────────────

class RemoteJob:
    """제로에서 도는 작업 하나 (job_poll로 읽고 job_cancel로 멈춘다)."""
    remote = True
    retry_label = ""

    def __init__(self, zero, jid: str, title: str = ""):
        self.zero, self.jid, self.title = zero, jid, title

    def fetch(self, since: int) -> tuple:
        return self.zero.request("job_poll", 8.0, jid=self.jid, since=since)

    def cancel(self) -> tuple:
        return self.zero.request("job_cancel", 8.0, jid=self.jid)

    def retry(self):
        return None


STATES = {"running": ("도는 중", "运行中", ""), "done": ("끝났어요", "完成", "✓"),
          "failed": ("실패", "失败", "✗"), "cancelled": ("멈췄어요", "已停止", "■"),
          "lost": ("작업을 잃었어요", "任务丢失", "?")}


def state_word(state: str, lang: str) -> str:
    ko, zh, _ = STATES.get(state, (state, state, ""))
    return KO_ZH(lang, ko, zh)


class ZJobView(ZeroScreen):
    """작업 하나의 출력. 돌고 있으면 끝 줄을 따라간다 (↑로 멈춤, 0으로 다시 따라가기).
    Enter: 돌고 있으면 멈추기(묻고), 끝났으면 닫기 · 다시 할 수 있으면 다시."""
    app_id = "zjob"
    uses = frozenset({"up", "down", "right", "enter", "zero", "del"})
    repeat = True
    Y0, STEP, ROWS = 31, 10, 8
    POLL_S = 0.7
    MAX_LINES = 500

    def __init__(self, core, fonts, svc, source, on_end=None):
        super().__init__(core, fonts, svc)
        self.src = source
        self.on_end = on_end
        self.jobs = JobHolder()           # 읽기 (말 없이)
        self.ctl = JobHolder()            # 멈추기
        self._reset()

    def _reset(self) -> None:
        self.lines: list[str] = []
        self.since = 0
        self.info = {"title": getattr(self.src, "title", ""), "state": "running"}
        self.at = -99.0
        self.top = 0
        self.follow = True
        self.err = ""
        self.ended = False
        self.version = 0
        self._rows = None
        self._key = None

    @property
    def state(self) -> str:
        return str(self.info.get("state") or "running")

    @property
    def running(self) -> bool:
        return self.state == "running"

    def title(self, lang):
        return msg(str(self.info.get("title") or getattr(self.src, "title", "")), lang)[:22] or \
            KO_ZH(lang, "작업", "任务")

    def corner(self, v):
        secs = self.info.get("secs")
        return fmt.short_dur(secs) if isinstance(secs, (int, float)) else ""

    def hints(self, lang):
        if self.running:
            return [("ud", KO_ZH(lang, "줄", "行")), ("OK", KO_ZH(lang, "멈추기", "停止")), ("0", KO_ZH(lang, "끝", "末尾"))]
        if getattr(self.src, "retry_label", ""):
            return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "다시", "重试")), ("ud", "")]
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "닫기", "关闭")), ("ud", "")]

    def on_show(self, v):
        self.at = -99.0

    # 읽기
    def tick(self, dt, v):
        out = self.ctl.poll(v)
        if out is not None:
            self.pending = out
        out = self.jobs.poll(v)
        if out is not None and self.pending is None:
            self.pending = out
        if self.jobs.busy:
            return
        more = bool(self.info.get("more"))
        if self.ended and not more:
            return
        wait = 0.0 if more else (2.0 if self.err else self.POLL_S)
        if v.now - self.at >= wait:
            self.at = v.now
            src, since = self.src, self.since
            self.jobs.start(lambda: src.fetch(since), "", lambda ok, data, v2: self._got(src, ok, data, v2))

    def _got(self, src, ok, data, v):
        if src is not self.src:                  # 그새 "다시"로 바뀜
            return None
        if not ok or not isinstance(data, dict):
            text = str(data)
            self.err = msg(text, v.lang)
            if "그 작업이 없어요" in text:
                self.info["state"] = "lost"
                self.info["more"] = False
                if not self.ended:
                    self.ended = True
                    return self._finished(v)
            return None
        self.err = ""
        new = data.get("lines") or []
        for item in new:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                self.lines.append(str(item[1]))
        if len(self.lines) > self.MAX_LINES + 100:
            del self.lines[:len(self.lines) - self.MAX_LINES]
        if new:
            self.version += 1
        try:
            self.since = int(data.get("next", self.since))
        except (TypeError, ValueError):
            pass
        for k in ("title", "state", "code", "progress", "phase", "secs", "more"):
            if k in data:
                self.info[k] = data[k]
        if not self.running and not data.get("more") and not self.ended:
            self.ended = True
            return self._finished(v)
        return None

    def _finished(self, v):
        if self.on_end is not None:
            try:
                self.on_end(self.state, v)
            except Exception:
                pass
        if not getattr(self.src, "remote", False):      # 제로 작업은 링크가 이미 알린다
            return Outcome(toast=(self.title(v.lang), state_word(self.state, v.lang)))
        return None

    def rows(self, v) -> list:
        key = (v.lang, self.version, len(self.lines))
        if self._rows is None or self._key != key:
            self._rows, self._key = layout(self.fonts, v.lang, self.lines), key
        return self._rows

    # 키
    def key(self, cmd, v):
        base = cmd.split(":")[0]
        rows = self.rows(v)
        last = max(0, len(rows) - self.ROWS)
        if self.follow:
            self.top = last
        if base == "up":
            self.follow = False
            self.top = max(0, self.top - 1)
        elif base == "down":
            self.top = min(last, self.top + 1)
            self.follow = self.top >= last
        elif base == "right":
            self.top = min(last, self.top + self.ROWS - 1)
            self.follow = self.top >= last
        elif base == "zero":
            if self.follow:
                self.follow, self.top = False, 0
            else:
                self.follow = True
        elif base in ("enter", "del"):
            if self.running:
                return self._ask_cancel(v)
            if base == "enter":
                if getattr(self.src, "retry_label", ""):
                    new = self.src.retry()
                    if new is not None:
                        self.src = new
                        self._reset()
                        return None
                return Outcome(pop=True)
        return None

    def _ask_cancel(self, v):
        lang = v.lang
        title = KO_ZH(lang, "작업 멈추기", "停止任务")
        src = self.src

        def yes(v2):
            def done(ok, data, v3):
                self.at = -99.0
                return None if ok else Outcome(toast=(title, msg(str(data), v3.lang)[:60]))
            self.ctl.start(src.cancel, KO_ZH(lang, "멈추는 중…", "停止中…"), done)
            return None
        return Outcome(push=ConfirmScreen(
            self.core, self.fonts, self.svc, title,
            KO_ZH(lang, "이 작업을 멈춰요. 설치하다 멈추면 나중에 '설치 고치기'가 필요할 수 있어요.",
                  "停止这个任务。安装途中停止，之后可能需要「修复安装」。"),
            yes, yes=KO_ZH(lang, "멈추기", "停止"), danger=True))

    # 그리기
    def render(self, fb, v):
        t = v.theme
        lang = v.lang
        _, small = _faces(lang)
        st = self.state
        prog = self.info.get("progress")
        if st == "running":
            phase = msg(str(self.info.get("phase") or ""), lang)
            head = SPINNER[int(v.now * 8) % len(SPINNER)] + " " + (phase or state_word(st, lang))
            color = t.accent
        else:
            mark = STATES.get(st, ("", "", ""))[2]
            word = state_word(st, lang)
            if st == "failed" and self.info.get("code") not in (None, 0):
                word += KO_ZH(lang, f" (코드 {self.info.get('code')})", f" (代码 {self.info.get('code')})")
            head = f"{mark} {word}".strip()
            color = t.fg if st == "done" else t.accent
        right = f"{int(prog * 100)}%" if isinstance(prog, (int, float)) and st == "running" else ""
        room = 150 - (self.measure(right, True) + 6 if right else 0)
        if hasattr(self.fonts, "fit"):
            head = self.fonts.fit(head, *small, room)
        _text(self.core, self.fonts, fb, head, 4, 15, small, color)
        if right:
            _text(self.core, self.fonts, fb, right, 155, 15, small, t.fg, "right")
        self.core.fill_rect(fb, 4, 27, 152, 2, t.dim)
        if isinstance(prog, (int, float)):
            self.core.fill_rect(fb, 4, 27, int(152 * max(0.0, min(1.0, prog))), 2, t.accent)
        rows = self.rows(v)
        last = max(0, len(rows) - self.ROWS)
        if self.follow:
            self.top = last
        self.top = max(0, min(self.top, last))
        n = self.ROWS
        bottom = ""
        if self.err:
            bottom = self.err
        elif not self.running and getattr(self.src, "retry_label", ""):
            bottom = "Enter = " + msg(self.src.retry_label, lang)
        if bottom:
            n -= 1
        if not rows:
            _center(self, fb, v, KO_ZH(lang, "출력을 기다리는 중…", "等待输出…"), 60, t.dim, small=True)
        draw_rows(self, fb, v, rows, self.top if not bottom or not self.follow else max(0, len(rows) - n), n,
                  self.Y0, self.STEP)
        if bottom:
            y = self.Y0 + n * self.STEP
            self.core.fill_rect(fb, 0, y - 1, W, 1, t.dim)
            _text(self.core, self.fonts, fb, bottom[:40], 4, y + 1, small, t.accent)
        self.ctl.draw(self, fb, v)


# ── 긴 글 보기 ────────────────────────────────────────────────────────

class TextView(ZeroScreen):
    """로그·정보 보기. ↑↓ 한 줄, → 한 쪽, 0 처음·끝, Enter 새로 읽기 (읽을 곳이 있으면)."""
    app_id = "ztext"
    uses = frozenset({"up", "down", "right", "enter", "zero"})
    repeat = True
    Y0, STEP, ROWS = 15, 11, 9

    def __init__(self, core, fonts, svc, title: str, lines=(), load=None, tail: bool = False):
        super().__init__(core, fonts, svc)
        self._title = title
        self.lines = [str(x) for x in lines]
        self.load = load                    # () → (ok, [줄] 또는 글)
        self.tail = tail                    # 처음에 끝(최신)을 보인다 (로그)
        self.jobs = JobHolder()
        self.top = 0
        self.err = ""
        self.loaded = load is None
        self.at_end = tail
        self.version = 0
        self._rows = None
        self._key = None

    def title(self, lang):
        return self._title

    def corner(self, v):
        rows = self.rows(v)
        if len(rows) <= self.ROWS:
            return ""
        return f"{min(100, (self.top + self.ROWS) * 100 // len(rows))}%"

    def hints(self, lang):
        h = [("ud", KO_ZH(lang, "줄", "行")), ("right", KO_ZH(lang, "쪽", "翻页"))]
        if self.load is not None:
            h.append(("OK", KO_ZH(lang, "새로", "刷新")))
        return h

    def on_show(self, v):
        if not self.loaded and not self.jobs.busy:
            self.reload(v)

    def reload(self, v) -> None:
        if self.load is None or self.jobs.busy:
            return
        self.jobs.start(self.load, KO_ZH(v.lang, "읽는 중…", "读取中…"), self._got)

    def _got(self, ok, data, v):
        self.loaded = True
        if ok:
            self.lines = data.splitlines() if isinstance(data, str) else [str(x) for x in (data or [])]
            if not self.lines:
                self.lines = [KO_ZH(v.lang, "(비어 있어요)", "(空)")]
            self.err = ""
        else:
            self.err = msg(str(data), v.lang)
        self.version += 1
        if self.tail:
            self.at_end = True
        return None

    def rows(self, v) -> list:
        key = (v.lang, self.version)
        if self._rows is None or self._key != key:
            self._rows, self._key = layout(self.fonts, v.lang, self.lines), key
        return self._rows

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        last = max(0, len(self.rows(v)) - self.ROWS)
        if self.at_end:
            self.top = last
        if base == "up":
            self.top = max(0, self.top - 1)
        elif base == "down":
            self.top = min(last, self.top + 1)
        elif base == "right":
            self.top = 0 if self.top >= last else min(last, self.top + self.ROWS - 1)
        elif base == "zero":
            self.top = 0 if self.top >= last else last
        elif base == "enter":
            self.reload(v)
        self.at_end = self.top >= last and self.tail
        return None

    def tick(self, dt, v):
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        t = v.theme
        rows = self.rows(v)
        last = max(0, len(rows) - self.ROWS)
        if self.at_end:
            self.top = last
        self.top = max(0, min(self.top, last))
        if not self.loaded and not rows:
            _center(self, fb, v, KO_ZH(v.lang, "읽는 중…", "读取中…"), 56, t.dim)
        n = self.ROWS - (1 if self.err else 0)
        draw_rows(self, fb, v, rows, self.top, n, self.Y0, self.STEP)
        if self.err:
            _, small = _faces(v.lang)
            y = self.Y0 + n * self.STEP
            self.core.fill_rect(fb, 0, y, W, 1, t.dim)
            _text(self.core, self.fonts, fb, self.err[:40], 4, y + 1, small, t.accent)
        self.jobs.draw(self, fb, v)


# ── 목록 화면 바탕 ────────────────────────────────────────────────────

class AdminList(AdminBits, ListScreen):
    """제로에서 읽어 온 것(data)을 줄로 보이고, 고르면 바꾸는 일(act)을 한다.
    data가 없으면 화면이 맨 위에 있을 때 읽는다. reload_s마다 몰래 다시 읽는다."""
    need_online = True
    reload_s = 0.0

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.data = None
        self.err = ""
        self.loaded_at = -99.0
        self.stale = False
        self.act = JobHolder()

    # 읽기
    def fetch(self) -> tuple:
        return True, {}

    def loaded(self, data, v) -> None:
        pass

    def load(self, v, quiet: bool = False) -> None:
        self.loaded_at = v.now
        label = "" if quiet or self.data is not None else KO_ZH(v.lang, "읽는 중…", "读取中…")
        self.jobs.start(self.fetch, label, self._got)

    def _got(self, ok, data, v):
        if ok:
            self.data, self.err = data, ""
            self.loaded(data, v)
        else:
            self.err = msg(str(data), v.lang)
        return None

    def job_ended(self, state, v) -> None:
        self.stale = True

    def tick(self, dt, v):
        super().tick(dt, v)
        if self.pending is None:
            out = self.act.poll(v)
            if out is not None:
                self.pending = out
        if self.jobs.busy or self.zero_problem(v.lang) is not None:
            return
        age = v.now - self.loaded_at
        if self.data is None:
            if not self.err or age > 5.0:
                self.load(v)
        elif self.stale or (self.reload_s and age > self.reload_s):
            self.stale = False
            self.load(v, quiet=True)

    # 키
    def key(self, cmd, v):
        base = cmd.split(":")[0]
        p = self.zero_problem(v.lang)
        items = self.items(v) if p is None and self.data is not None else []
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(items))
            return None
        if base in ("enter", "right"):
            if p is not None:
                return Outcome(toast=p)
            if self.data is None:
                if self.err and not self.jobs.busy:
                    self.load(v)
                return None
            if not items:
                return None
            self.list.clamp(len(items))
            if self.act.busy:
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "하는 중이에요. 잠시만요", "处理中，请稍候")))
            return self.pick(items[self.list.sel][0], v)
        return self.other_key(base, v)

    def other_key(self, base: str, v):
        return None

    def corner(self, v):
        if self.zero_problem(v.lang) is not None or self.data is None:
            return ""
        return super().corner(v)

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        if self.data is None:
            t = v.theme
            if self.err:
                _center(self, fb, v, self.err[:26], 48, t.accent, small=True)
                _center(self, fb, v, KO_ZH(v.lang, "OK = 다시", "OK = 重试"), 66, t.dim, small=True)
            else:
                _center(self, fb, v, KO_ZH(v.lang, "읽는 중…", "读取中…"), 56, t.dim)
            return
        super().render(fb, v)
        self.act.draw(self, fb, v)

    # 도우미
    def confirm(self, title: str, body: str, on_yes, yes: str = "", danger: bool = False) -> Outcome:
        return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, title, body, on_yes, yes=yes,
                                          danger=danger))

    def start_job(self, v, label: str, on_end=None, **args) -> None:
        """제로에 작업을 시작하고 작업 보기 화면을 연다."""
        z = self.zero

        def go():
            ok, res = z.request("job_start", 15.0, **args)
            if not ok:
                return False, res
            if not isinstance(res, dict) or not res.get("jid"):
                return False, "제로의 답이 이상해요"
            return True, RemoteJob(z, str(res["jid"]), str(res.get("title", "")))

        def done(ok, data, v2):
            if not ok:
                return Outcome(toast=(label, msg(str(data), v2.lang)[:60]))
            return Outcome(push=ZJobView(self.core, self.fonts, self.svc, data, on_end=on_end or self.job_ended))
        self.act.start(go, KO_ZH(v.lang, "시작하는 중…", "启动中…"), done)

    def call(self, v, label: str, op: str, timeout: float = 30.0, ok_text: str = "", after=None, **args) -> None:
        """요청 하나 → 알림 (after(data, v)가 Outcome을 주면 그것)."""
        z = self.zero

        def done(ok, data, v2):
            if ok and after is not None:
                r = after(data, v2)
                if r is not None:
                    return r
            text = (ok_text or KO_ZH(v2.lang, "됐어요", "完成")) if ok else msg(str(data), v2.lang)
            return Outcome(toast=(label, text[:60]))
        self.act.start(lambda: z.request(op, timeout, **args), KO_ZH(v.lang, "보내는 중…", "发送中…"), done)


# ── 패키지 ────────────────────────────────────────────────────────────

APT_PICKS = (
    ("htop", "프로세스 보기 (터미널)", "进程查看 (终端)"),
    ("tmux", "끊겨도 계속 도는 터미널", "断线也继续运行的终端"),
    ("git", "코드 받기·버전 관리", "代码下载与版本管理"),
    ("vim", "글 편집기", "文本编辑器"),
    ("i2c-tools", "I2C 장치 찾기 (i2cdetect)", "I2C 设备扫描 (i2cdetect)"),
    ("python3-smbus", "파이썬 I2C", "Python I2C"),
    ("python3-serial", "파이썬 시리얼 (UART)", "Python 串口 (UART)"),
    ("minicom", "시리얼 터미널", "串口终端"),
    ("mosquitto", "MQTT 브로커 (IoT 메시지 서버)", "MQTT 服务器 (IoT 消息)"),
    ("mosquitto-clients", "MQTT 보내기·받기 명령", "MQTT 收发命令"),
    ("python3-paho-mqtt", "파이썬 MQTT", "Python MQTT"),
    ("fail2ban", "SSH 무차별 로그인 막기", "阻止 SSH 暴力登录"),
    ("ufw", "쉬운 방화벽", "简易防火墙"),
    ("nmap", "네트워크 스캐너", "网络扫描"),
    ("iperf3", "네트워크 속도 재기", "网络测速"),
    ("avahi-utils", "이름.local 찾기 도구", ".local 名称查找"),
    ("rpicam-apps", "카메라 명령 (rpicam-still)", "摄像头命令 (rpicam-still)"),
    ("python3-picamera2", "파이썬 카메라", "Python 摄像头"),
    ("sqlite3", "작은 데이터베이스", "小型数据库"),
    ("jq", "JSON 다루기", "处理 JSON"),
    ("python3-flask", "작은 웹 서버 (파이썬)", "小型 Web 服务器 (Python)"),
    ("python3-requests", "파이썬 HTTP", "Python HTTP"),
    ("python3-venv", "파이썬 가상환경 (pip용)", "Python 虚拟环境 (pip 用)"),
    ("wireguard-tools", "WireGuard VPN", "WireGuard VPN"),
    ("rpi-connect-lite", "Raspberry Pi Connect (원격 셸)", "Raspberry Pi Connect (远程终端)"),
)
PIP_PICKS = (
    ("paho-mqtt", "MQTT 클라이언트", "MQTT 客户端"),
    ("adafruit-blinka", "Adafruit CircuitPython 바탕", "Adafruit CircuitPython 基础"),
    ("adafruit-circuitpython-dht", "DHT11·DHT22 온습도", "DHT11·DHT22 温湿度"),
    ("adafruit-circuitpython-bme280", "BME280 온도·습도·기압", "BME280 温湿度气压"),
    ("adafruit-circuitpython-ssd1306", "SSD1306 OLED 화면", "SSD1306 OLED 屏幕"),
    ("adafruit-circuitpython-neopixel", "네오픽셀 LED", "NeoPixel LED"),
    ("smbus2", "I2C (순수 파이썬)", "I2C (纯 Python)"),
    ("w1thermsensor", "DS18B20 온도", "DS18B20 温度"),
    ("pyserial", "시리얼 (UART)", "串口 (UART)"),
    ("flask", "작은 웹 서버", "小型 Web 服务器"),
    ("bleak", "블루투스 LE", "蓝牙 LE"),
    ("schedule", "정해진 시각에 함수 돌리기", "定时执行函数"),
    ("requests", "HTTP", "HTTP"),
)


def _pip_key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


class ZPkgApp(AdminList):
    app_id = "zpkg"
    cap = "pkg"

    def fetch(self):
        return self.zero.request("apt_upgradable", 45.0)

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        n = d.get("count")
        up = (f"{n}" + ("?" if d.get("old") else "")) if isinstance(n, int) else ""
        return [
            ("search", Row(KO_ZH(lang, "찾아서 설치 (apt)", "搜索安装 (apt)"), icon="box", more=True)),
            ("apt", Row(KO_ZH(lang, "추천 apt 패키지", "推荐 apt 软件包"), str(len(APT_PICKS)), icon="box", more=True)),
            ("pip", Row(KO_ZH(lang, "추천 pip 패키지", "推荐 pip 包"), str(len(PIP_PICKS)), icon="box", more=True)),
            ("pipname", Row(KO_ZH(lang, "pip 이름으로 설치", "按名称 pip 安装"), icon="term", more=True)),
            ("piplist", Row(KO_ZH(lang, "pip 설치된 것", "已装 pip 包"), icon="list", more=True)),
            ("upgrade", Row(KO_ZH(lang, "모두 업그레이드", "全部升级"), up, icon="update")),
            ("update", Row(KO_ZH(lang, "목록 새로 받기", "刷新软件源"), icon="nodes")),
            ("autoremove", Row(KO_ZH(lang, "안 쓰는 것 정리", "清理无用软件包"), icon="box")),
            ("fix", Row(KO_ZH(lang, "설치 고치기", "修复安装"), icon="tool")),
        ]

    def pick(self, key, v):
        lang = v.lang
        if key == "search":
            def done(q, v2):
                return Outcome(push=ZPkgFind(self.core, self.fonts, self.svc, q.strip().lower()))
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, KO_ZH(lang, "apt 찾기", "搜索 apt"), done,
                                          min_len=2, max_len=40,
                                          note=KO_ZH(lang, "영문 소문자 (예: mqtt, sensor)", "英文小写 (例: mqtt, sensor)")))
        if key in ("apt", "pip"):
            return Outcome(push=ZPkgPick(self.core, self.fonts, self.svc, key))
        if key == "piplist":
            return Outcome(push=ZPipList(self.core, self.fonts, self.svc))
        if key == "pipname":
            def done(name, v2):
                name = name.strip()
                if name:
                    self.start_job(v2, "pip", kind="pip", action="install", pkgs=[name])
                return Outcome(pop=True)
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, KO_ZH(lang, "pip 패키지 이름", "pip 包名"),
                                          done, min_len=2, max_len=60,
                                          note=KO_ZH(lang, "예: adafruit-circuitpython-dht", "例: adafruit-circuitpython-dht")))
        if key == "upgrade":
            d = self.data if isinstance(self.data, dict) else {}
            n = d.get("count", "?")
            title = KO_ZH(lang, "모두 업그레이드", "全部升级")
            return self.confirm(title, KO_ZH(lang, f"제로의 패키지 {n}개를 새것으로 바꿔요 (목록부터 새로 받아요). "
                                                   "몇 분~수십 분 걸리고, 그동안 제로가 느려요.",
                                             f"把 Zero 的 {n} 个软件包升级到最新 (先刷新软件源)。需要几分钟到几十分钟，期间 Zero 较慢。"),
                                lambda v2: self.start_job(v2, title, kind="apt", action="upgrade"),
                                yes=KO_ZH(lang, "업그레이드", "升级"))
        if key in ("update", "autoremove", "fix"):
            self.start_job(v, key, kind="apt", action=key)
        return None


def _pkg_confirm(scr: AdminList, v, kind: str, name: str, desc: str, installed: str) -> Outcome:
    lang = v.lang
    if installed:
        body = KO_ZH(lang, f"{name} {installed} 설치돼 있어요. {desc}\n지울까요?",
                     f"{name} {installed} 已安装。{desc}\n要删除吗?")
        action = "remove" if kind == "apt" else "uninstall"
        return scr.confirm(name[:16], body, lambda v2: scr.start_job(v2, name, kind=kind, action=action, pkgs=[name]),
                           yes=KO_ZH(lang, "지우기", "删除"), danger=True)
    body = (f"{desc}\n" if desc else "") + KO_ZH(lang, f"{name}을(를) 제로에 설치할까요?", f"要在 Zero 上安装 {name} 吗?")
    return scr.confirm(name[:16], body, lambda v2: scr.start_job(v2, name, kind=kind, action="install", pkgs=[name]),
                       yes=KO_ZH(lang, "설치", "安装"))


class ZPkgPick(AdminList):
    """추천 패키지 (apt·pip). 설치된 것은 ✓."""
    app_id = "zpkgpick"
    cap = "pkg"

    def __init__(self, core, fonts, svc, kind: str):
        super().__init__(core, fonts, svc)
        self.kind = kind

    @property
    def picks(self):
        return APT_PICKS if self.kind == "apt" else PIP_PICKS

    def title(self, lang):
        return KO_ZH(lang, "추천 apt", "推荐 apt") if self.kind == "apt" else KO_ZH(lang, "추천 pip", "推荐 pip")

    def fetch(self):
        if self.kind == "apt":
            return self.zero.request("apt_search", 30.0, names=[n for n, _, _ in APT_PICKS])
        return self.zero.request("pip_list", 45.0)

    def installed(self) -> dict:
        d = self.data if isinstance(self.data, dict) else {}
        out = {}
        for it in d.get("items", []):
            if self.kind == "apt" and isinstance(it, list) and len(it) == 3 and it[2]:
                out[it[0]] = str(it[2])
            elif self.kind == "pip" and isinstance(it, list) and len(it) == 2:
                out[_pip_key(str(it[0]))] = str(it[1])
        return out

    def items(self, v):
        inst = self.installed()
        out = []
        for name, ko, zh in self.picks:
            have = inst.get(name if self.kind == "apt" else _pip_key(name), "")
            out.append((name, Row(name, "✓" if have else "", icon="box")))
        return out

    def pick(self, key, v):
        desc = next((KO_ZH(v.lang, ko, zh) for n, ko, zh in self.picks if n == key), "")
        have = self.installed().get(key if self.kind == "apt" else _pip_key(key), "")
        return _pkg_confirm(self, v, self.kind, key, desc, have)


class ZPkgFind(AdminList):
    """apt 찾기 결과."""
    app_id = "zpkgfind"
    cap = "pkg"

    def __init__(self, core, fonts, svc, q: str):
        super().__init__(core, fonts, svc)
        self.q = q

    def title(self, lang):
        return f"apt · {self.q}"[:20]

    def fetch(self):
        return self.zero.request("apt_search", 30.0, q=self.q)

    def items(self, v):
        d = self.data if isinstance(self.data, dict) else {}
        out = []
        for it in d.get("items", []):
            if isinstance(it, list) and len(it) == 3:
                out.append((str(it[0]), Row(str(it[0]), "✓" if it[2] else "", icon="box")))
        if not out:
            out.append(("none", Row(KO_ZH(v.lang, "못 찾았어요", "没找到"), dim=True)))
        elif d.get("total", 0) > len(out):
            out.append(("more", Row(KO_ZH(v.lang, f"… {d['total']}개 중 {len(out)}개", f"… 共 {d['total']} 个, 显示 {len(out)}"),
                                    dim=True)))
        return out

    def pick(self, key, v):
        if key in ("none", "more"):
            return None
        d = self.data if isinstance(self.data, dict) else {}
        it = next((x for x in d.get("items", []) if isinstance(x, list) and len(x) == 3 and x[0] == key), None)
        if it is None:
            return None
        return _pkg_confirm(self, v, "apt", key, str(it[1]), str(it[2]))


class ZPipList(AdminList):
    app_id = "zpiplist"
    cap = "pkg"

    def fetch(self):
        return self.zero.request("pip_list", 45.0)

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        if not d.get("venv"):
            return [("none", Row(KO_ZH(lang, "pip 환경이 아직 없어요", "还没有 pip 环境"), dim=True)),
                    ("note", Row(KO_ZH(lang, "처음 설치할 때 만들어요", "首次安装时创建"), dim=True))]
        out = [(f"p:{it[0]}", Row(str(it[0]), str(it[1])[:10], icon="box"))
               for it in d.get("items", []) if isinstance(it, list) and len(it) == 2]
        out.append(("upip", Row(KO_ZH(lang, "pip 자체 업그레이드", "升级 pip 本身"), icon="update")))
        return out

    def pick(self, key, v):
        if key == "upip":
            self.start_job(v, "pip", kind="pip", action="upgrade_pip")
            return None
        if key.startswith("p:"):
            name = key[2:]
            d = self.data if isinstance(self.data, dict) else {}
            ver = next((str(x[1]) for x in d.get("items", []) if isinstance(x, list) and x and x[0] == name), "?")
            return _pkg_confirm(self, v, "pip", name, "", ver)
        return None


# ── 명령 ──────────────────────────────────────────────────────────────

SHELL_PRESETS = (
    ("disk", "저장 공간", "存储空间", "df -h -x tmpfs -x devtmpfs"),
    ("mem", "메모리", "内存", "free -h"),
    ("temp", "온도·전압·클럭", "温度·电压·频率",
     "vcgencmd measure_temp; vcgencmd measure_volts; vcgencmd measure_clock arm; vcgencmd get_throttled"),
    ("top", "CPU 많이 쓰는 것", "CPU 占用排行", "ps -eo pid,pcpu,pmem,comm --sort=-pcpu | head -15"),
    ("ip", "IP 주소", "IP 地址", "ip -br addr"),
    ("neigh", "주변 기기 (ARP)", "邻近设备 (ARP)", "ip neigh"),
    ("ping", "인터넷 확인", "网络检测", "ping -c 4 -W 2 1.1.1.1 && getent hosts raspberrypi.com"),
    ("usb", "USB 장치", "USB 设备", "lsusb"),
    ("i2c", "I2C 스캔 (버스 1)", "I2C 扫描 (总线 1)", "i2cdetect -y 1"),
    ("ports", "열린 포트", "开放端口", "ss -tuln"),
    ("boot", "부팅 시간", "启动耗时", "systemd-analyze; systemd-analyze blame | head -12"),
    ("dmesg", "커널 메시지 (끝)", "内核消息 (末尾)", "sudo -n dmesg 2>/dev/null | tail -40 || dmesg | tail -40"),
    ("os", "OS·커널·켜진 시간", "系统·内核·运行时间", "head -4 /etc/os-release; uname -a; uptime"),
    ("time", "시각·동기화", "时间·同步", "timedatectl"),
    ("cron", "예약 작업 (cron·타이머)", "计划任务 (cron·timer)",
     "crontab -l 2>&1; systemctl list-timers --no-pager | head -15"),
)
DANGER_RE = re.compile(r"(^|[;&|(\s])(sudo\s+)?(rm|dd|mkfs\S*|shutdown|reboot|poweroff|halt|wipefs|fdisk|parted|"
                       r"chmod\s+-R|chown\s+-R)\b")


class ZShellApp(AdminList):
    """제로에서 명령 돌리기: 넣기 · 최근 · 자주 쓰는 것. 출력은 작업 보기로."""
    app_id = "zshell"
    cap = "jobs"
    needs_admin = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.data = {}
        self.recent: deque = deque(maxlen=6)

    def items(self, v):
        lang = v.lang
        out = [("new", Row(KO_ZH(lang, "명령 넣기", "输入命令"), icon="term", more=True))]
        out += [(f"r:{i}", Row(c, icon="list")) for i, c in enumerate(self.recent)]
        out += [(f"p:{k}", Row(KO_ZH(lang, ko, zh), icon="term")) for k, ko, zh, _ in SHELL_PRESETS]
        return out

    def run(self, cmd: str, v, extra_pop: int = 0) -> Outcome | None:
        """명령을 돌린다. 위험해 보이면 한 번 묻는다."""
        cmd = cmd.strip()
        if not cmd:
            return Outcome(pop=extra_pop) if extra_pop else None
        if cmd in self.recent:
            self.recent.remove(cmd)
        self.recent.appendleft(cmd)
        lang = v.lang
        if DANGER_RE.search(cmd):
            def yes(v2):
                self.start_job(v2, cmd[:20], kind="sh", cmd=cmd)
                return Outcome(pop=extra_pop) if extra_pop else None
            return self.confirm(KO_ZH(lang, "조심!", "注意!"),
                                KO_ZH(lang, f"지우거나 끄는 명령 같아요:\n{cmd[:80]}\n정말 돌릴까요?",
                                      f"看起来是删除或关机命令:\n{cmd[:80]}\n确定执行吗?"),
                                yes, yes=KO_ZH(lang, "돌리기", "执行"), danger=True)
        self.start_job(v, cmd[:20], kind="sh", cmd=cmd)
        return Outcome(pop=extra_pop) if extra_pop else None

    def pick(self, key, v):
        lang = v.lang
        if key == "new":
            def done(text, v2):
                return self.run(text, v2, extra_pop=1) or Outcome(pop=True)
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, KO_ZH(lang, "제로 명령", "Zero 命令"), done,
                                          value=self.recent[0] if self.recent else "", min_len=1, max_len=200,
                                          note=KO_ZH(lang, "bash로 돌려요 (출력이 화면에 나와요)", "用 bash 执行 (输出显示在屏幕上)")))
        if key.startswith("r:"):
            i = int(key[2:])
            if i < len(self.recent):
                return self.run(self.recent[i], v)
            return None
        if key.startswith("p:"):
            p = next((x for x in SHELL_PRESETS if x[0] == key[2:]), None)
            if p is not None:
                self.start_job(v, KO_ZH(lang, p[1], p[2]), kind="sh", cmd=p[3], limit=120)
        return None


# ── 작업 목록 ─────────────────────────────────────────────────────────

class ZJobsApp(AdminList):
    app_id = "zjobs"
    cap = "jobs"
    reload_s = 2.0

    def fetch(self):
        return self.zero.request("job_list", 8.0)

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        out = []
        for j in d.get("jobs", []):
            if not isinstance(j, dict):
                continue
            st = str(j.get("state", ""))
            if st == "running":
                prog = j.get("progress")
                right = f"{int(prog * 100)}%" if isinstance(prog, (int, float)) else SPINNER[int(v.now * 8) % 4]
            else:
                right = STATES.get(st, ("", "", "?"))[2]
            secs = j.get("secs")
            if isinstance(secs, (int, float)):
                right += " " + fmt.short_dur(secs)
            out.append((f"j:{j.get('jid')}", Row(msg(str(j.get("title", "")), lang), right.strip(), icon="term",
                                                 dim=st not in ("running", "failed"))))
        if not out:
            out.append(("none", Row(KO_ZH(lang, "작업이 없어요", "没有任务"), dim=True)))
        return out

    def pick(self, key, v):
        if not key.startswith("j:"):
            return None
        d = self.data if isinstance(self.data, dict) else {}
        j = next((x for x in d.get("jobs", []) if isinstance(x, dict) and f"j:{x.get('jid')}" == key), None)
        if j is None:
            return None
        src = RemoteJob(self.zero, str(j.get("jid")), str(j.get("title", "")))
        return Outcome(push=ZJobView(self.core, self.fonts, self.svc, src, on_end=self.job_ended))


# ── 서비스 ────────────────────────────────────────────────────────────

def _svc_state(active: str, lang: str) -> str:
    return {"active": KO_ZH(lang, "켜짐", "运行"), "failed": KO_ZH(lang, "실패!", "失败!"),
            "inactive": KO_ZH(lang, "꺼짐", "停止"), "activating": KO_ZH(lang, "켜는 중", "启动中"),
            "deactivating": KO_ZH(lang, "끄는 중", "停止中"), "reloading": KO_ZH(lang, "다시 읽는 중", "重载中")
            }.get(active, active)


class ZSvcApp(AdminList):
    """제로 서비스 (systemd). 실패한 것이 맨 위. 0 = 꺼진 것도 모두 보기."""
    app_id = "zsvc"
    cap = "svc"
    reload_s = 15.0
    uses = frozenset({"up", "down", "enter", "right", "zero"})

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.show_all = False

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "open")),
                ("0", KO_ZH(lang, "줄이기", "精简") if self.show_all else KO_ZH(lang, "모두", "全部"))]

    def fetch(self):
        return self.zero.request("svc_list", 25.0)

    def units(self) -> list:
        d = self.data if isinstance(self.data, dict) else {}
        out = [u for u in d.get("units", []) if isinstance(u, list) and len(u) >= 4]
        if not self.show_all:
            out = [u for u in out if u[1] in ("active", "failed", "activating", "reloading") or u[3] == "enabled"]
        return out

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        out = []
        if d.get("failed"):
            out.append(("failed", Row(KO_ZH(lang, f"실패한 서비스 {d['failed']}개", f"失败的服务 {d['failed']} 个"),
                                      icon="info")))
        for u in self.units():
            name = str(u[0])
            out.append((f"u:{name}", Row(name[:-8] if name.endswith(".service") else name, _svc_state(u[1], lang),
                                         dim=u[1] not in ("active", "failed", "activating"))))
        return out

    def pick(self, key, v):
        if key == "failed":
            return None
        if key.startswith("u:"):
            return Outcome(push=ZSvcInfo(self.core, self.fonts, self.svc, key[2:], self))
        return None

    def other_key(self, base, v):
        if base == "zero":
            self.show_all = not self.show_all
            self.list.sel = 0
        return None


SVC_DONE = {"start": ("켰어요", "已启动"), "stop": ("멈췄어요", "已停止"), "restart": ("다시 시작했어요", "已重启"),
            "enable": ("부팅 때 켜요", "开机自启"), "disable": ("부팅 때 안 켜요", "取消开机自启")}


class ZSvcInfo(AdminList):
    app_id = "zsvcinfo"
    cap = "svc"

    def __init__(self, core, fonts, svc, unit: str, parent=None):
        super().__init__(core, fonts, svc)
        self.unit = unit
        self.parent = parent

    def title(self, lang):
        return (self.unit[:-8] if self.unit.endswith(".service") else self.unit)[:20]

    def fetch(self):
        return self.zero.request("svc_info", 20.0, unit=self.unit)

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        active = str(d.get("active", ""))
        on = active in ("active", "activating", "reloading")
        mem = d.get("mem")
        out = [("i:state", Row(KO_ZH(lang, "상태", "状态"), f"{_svc_state(active, lang)} · {d.get('sub', '')}"[:20])),
               ("i:boot", Row(KO_ZH(lang, "부팅 때", "开机"), str(d.get("enabled", "")))),
               ("i:mem", Row(KO_ZH(lang, "메모리", "内存"), size_text(mem) if isinstance(mem, int) else "-")),
               ("i:since", Row(KO_ZH(lang, "켠 때", "启动于"), since_text(d.get("since")))),
               ("a:restart", Row(KO_ZH(lang, "다시 시작", "重启"), icon="nodes", dim=bool(d.get("protected")))),
               ("a:stop" if on else "a:start", Row(KO_ZH(lang, "멈추기", "停止") if on else KO_ZH(lang, "켜기", "启动"),
                                                    icon="power", dim=on and bool(d.get("protected")))),
               ("a:disable" if d.get("enabled") == "enabled" else "a:enable",
                Row(KO_ZH(lang, "부팅 때 안 켜기", "取消开机自启") if d.get("enabled") == "enabled"
                    else KO_ZH(lang, "부팅 때 켜기", "开机自启"), icon="gear",
                    dim=d.get("enabled") == "enabled" and bool(d.get("protected")))),
               ("log", Row(KO_ZH(lang, "로그", "日志"), str(len(d.get("log") or [])), icon="scroll", more=True))]
        return out

    def pick(self, key, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        if key.startswith("i:"):
            text = str(d.get("desc") or "") or self.unit
            if key == "i:state" and d.get("pid") not in (None, "", "0"):
                text += f" · PID {d.get('pid')}"
            if key == "i:boot" and d.get("restarts"):
                text = KO_ZH(lang, f"다시 시작 {d.get('restarts')}번 · ", f"重启 {d.get('restarts')} 次 · ") + text
            return Outcome(toast=(self.title(lang), text[:60]))
        if key == "log":
            unit = self.unit
            z = self.zero

            def load():
                ok, res = z.request("logs", 25.0, what="unit", unit=unit, n=200)
                return (True, res.get("lines", [])) if ok and isinstance(res, dict) else (False, res)
            return Outcome(push=TextView(self.core, self.fonts, self.svc, self.title(lang), d.get("log") or [],
                                         load=load, tail=True))
        if key.startswith("a:"):
            action = key[2:]
            if d.get("protected") and action in ("stop", "disable", "restart"):
                return Outcome(toast=(self.title(lang), KO_ZH(lang, "이건 제로가 쓰는 서비스라 여기서 못 멈춰요",
                                                             "这是 Zero 必需的服务，这里不能停止")))
            ko, zh = SVC_DONE[action]

            def after(data, v2):
                if isinstance(data, dict):
                    self.data = data
                if self.parent is not None:
                    self.parent.stale = True
                return None

            def go(v2):
                self.call(v2, self.title(lang), "svc_do", 70.0, KO_ZH(lang, ko, zh), after, unit=self.unit,
                          action=action)
                return None
            if action in ("stop", "disable"):
                words = {"stop": ("멈춰요", "停止"), "disable": ("부팅 때 안 켜게 해요", "取消开机自启")}[action]
                return self.confirm(self.title(lang), KO_ZH(lang, f"{self.unit}을(를) {words[0]}.",
                                                            f"{words[1]} {self.unit}。"), go,
                                    yes=KO_ZH(lang, "하기", "执行"), danger=True)
            go(v)
        return None


# ── 로그 ──────────────────────────────────────────────────────────────

LOGS = (("warn", "경고·오류 (이번 부팅)", "警告·错误 (本次启动)"), ("all", "전체 (이번 부팅)", "全部 (本次启动)"),
        ("kernel", "커널", "内核"), ("agent", "제로 에이전트", "Zero 代理"), ("ssh", "SSH 로그인", "SSH 登录"))


class ZLogsApp(AdminList):
    app_id = "zlogs"
    cap = "logs"

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.data = {}

    def items(self, v):
        return [(k, Row(KO_ZH(v.lang, ko, zh), icon="scroll", more=True)) for k, ko, zh in LOGS]

    def pick(self, key, v):
        z = self.zero
        title = next(KO_ZH(v.lang, ko, zh) for k, ko, zh in LOGS if k == key)

        def load():
            ok, res = z.request("logs", 25.0, what=key, n=200)
            return (True, res.get("lines", [])) if ok and isinstance(res, dict) else (False, res)
        return Outcome(push=TextView(self.core, self.fonts, self.svc, title.split(" (")[0], load=load, tail=True))


# ── SSH ───────────────────────────────────────────────────────────────

class ZSshApp(AdminList):
    app_id = "zssh"
    cap = "ssh"

    def fetch(self):
        return self.zero.request("ssh_info", 25.0)

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        pw = d.get("pw")
        keys = d.get("keys") or []
        logins = d.get("logins") or []
        failed = d.get("failed") or 0
        return [
            ("on", Row(KO_ZH(lang, "SSH 서버", "SSH 服务"), _on_off(bool(d.get("active")), lang), icon="lock")),
            ("pw", Row(KO_ZH(lang, "비밀번호 로그인", "密码登录"), "?" if pw is None else _on_off(pw, lang), icon="key")),
            ("keys", Row(KO_ZH(lang, "로그인 열쇠", "登录密钥"), str(len(keys)), icon="key", more=True)),
            ("addkey", Row(KO_ZH(lang, "이 Pi 4 열쇠 넣기", "加入本机 Pi 4 密钥"), icon="key")),
            ("logins", Row(KO_ZH(lang, "최근 로그인", "最近登录"),
                           KO_ZH(lang, f"실패 {failed}", f"失败 {failed}") if failed else str(len(logins)),
                           icon="list", more=True)),
            ("how", Row(KO_ZH(lang, "접속 방법", "连接方法"), icon="info", more=True)),
        ]

    def _set(self, v, label: str, ok_text: str, **args) -> None:
        def after(data, v2):
            if isinstance(data, dict):
                self.data = data
            return None
        self.call(v, label, "ssh_set", 60.0, ok_text, after, **args)

    def pick(self, key, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        if key == "on":
            on = not d.get("active")
            title = KO_ZH(lang, "SSH 서버", "SSH 服务")
            body = (KO_ZH(lang, "SSH를 켜요. 같은 네트워크에서 터미널로 들어올 수 있어요.", "开启 SSH，同一网络可用终端登录。")
                    if on else KO_ZH(lang, "SSH를 꺼요. 터미널로는 못 들어가요 (이 LCD 연결은 그대로예요).",
                                     "关闭 SSH，无法用终端登录 (这个 LCD 连接不受影响)。"))
            return self.confirm(title, body, lambda v2: self._set(v2, title, _on_off(on, v2.lang), on=on),
                                yes=_on_off(on, lang), danger=not on)
        if key == "pw":
            pw = d.get("pw")
            turn_on = pw is False
            title = KO_ZH(lang, "비밀번호 로그인", "密码登录")
            if not turn_on and not d.get("keys"):
                return Outcome(toast=(title, KO_ZH(lang, "먼저 열쇠를 넣어요 (이 Pi 4 열쇠 넣기)", "请先加入密钥 (加入本机 Pi 4 密钥)")))
            body = (KO_ZH(lang, "비밀번호로도 SSH에 들어오게 해요.", "允许用密码登录 SSH。") if turn_on else
                    KO_ZH(lang, "비밀번호 로그인을 막고 열쇠로만 들어오게 해요 (무차별 대입을 막아요). "
                                "설정은 시험해 보고, 틀리면 되돌려요.",
                          "禁止密码登录，只允许密钥 (防暴力破解)。设置会先测试，失败则恢复。"))
            return self.confirm(title, body, lambda v2: self._set(v2, title, _on_off(turn_on, v2.lang), pw=turn_on),
                                yes=_on_off(turn_on, lang))
        if key == "keys":
            return Outcome(push=ZSshKeys(self.core, self.fonts, self.svc, self))
        if key == "addkey":
            z = self.zero
            title = KO_ZH(lang, "Pi 4 열쇠", "Pi 4 密钥")

            def go():
                ok, key_line = sshinstall.pi_pubkey(run_cmd)
                if not ok:
                    return False, key_line
                return z.request("ssh_key_add", 20.0, key=key_line)

            def done(ok, data, v2):
                if ok and isinstance(data, dict):
                    self.data = dict(self.data or {}, keys=data.get("keys", []))
                    text = KO_ZH(v2.lang, "넣었어요 · 이제 비밀번호 없이 ssh", "已加入 · 现在可免密 ssh") if data.get("added") \
                        else KO_ZH(v2.lang, "이미 들어 있어요", "已经存在")
                    return Outcome(toast=(title, text))
                return Outcome(toast=(title, msg(str(data), v2.lang)[:60]))
            self.act.start(go, KO_ZH(lang, "넣는 중…", "加入中…"), done)
            return None
        if key == "logins":
            lines = []
            for x in reversed(d.get("logins") or []):
                if isinstance(x, dict):
                    mark = "✓" if x.get("ok") else "✗"
                    lines.append(f"{str(x.get('t', ''))[5:16].replace('T', ' ')} {mark} {x.get('user', '')} "
                                 f"{x.get('how', '')} {x.get('from', '')}")
            if not lines:
                lines = [KO_ZH(lang, "기록이 없어요", "没有记录")]
            return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(lang, "최근 로그인", "最近登录"), lines))
        if key == "how":
            return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(lang, "접속 방법", "连接方法"),
                                         self._how(lang, d)))
        return None

    def _how(self, lang: str, d: dict) -> list:
        z = self.zero
        user = str(d.get("user") or "pi")
        host = str(z.hello.get("host") or z.store.hostname or "zero")
        ips = []
        st = z.status if isinstance(z.status, dict) else {}
        for ip in (st.get("ips") or {}).values():
            if ip and ip not in ips:
                ips.append(str(ip))
        if z.route is not None and z.route.host not in ips:
            ips.insert(0, z.route.host)
        out = [KO_ZH(lang, "Pi 4·PC 터미널에서:", "在 Pi 4·电脑终端:"), f"  ssh {user}@{host}.local"]
        out += [f"  ssh {user}@{ip}" for ip in ips[:3]]
        if d.get("host_fp"):
            out += [KO_ZH(lang, "처음 접속할 때 보이는 지문:", "首次连接显示的指纹:"), "  " + str(d["host_fp"])]
        out += [KO_ZH(lang, "'이 Pi 4 열쇠 넣기'를 하면 Pi 4에서는 비밀번호 없이 들어가요.",
                      "执行「加入本机 Pi 4 密钥」后，Pi 4 可免密登录。"),
                KO_ZH(lang, "밖에서 쓰려면 비밀번호 로그인을 끄고 열쇠만 쓰세요.", "若要从外网访问，请关闭密码登录，只用密钥。")]
        return out


class ZSshKeys(AdminList):
    app_id = "zsshkeys"
    cap = "ssh"

    def __init__(self, core, fonts, svc, parent):
        super().__init__(core, fonts, svc)
        self.parent = parent
        self.data = {"keys": list((parent.data or {}).get("keys") or [])}

    def items(self, v):
        keys = [k for k in self.data.get("keys", []) if isinstance(k, dict)]
        out = [(f"k:{k.get('fp')}", Row(str(k.get("comment") or k.get("type") or "?"), str(k.get("fp", ""))[7:15],
                                        icon="key")) for k in keys]
        if not out:
            out.append(("none", Row(KO_ZH(v.lang, "열쇠가 없어요", "没有密钥"), dim=True)))
        return out

    def pick(self, key, v):
        if not key.startswith("k:"):
            return None
        fp = key[2:]
        lang = v.lang
        title = KO_ZH(lang, "열쇠 지우기", "删除密钥")

        def after(data, v2):
            if isinstance(data, dict):
                self.data = {"keys": data.get("keys", [])}
                self.parent.data = dict(self.parent.data or {}, keys=data.get("keys", []))
            return None

        def go(v2):
            self.call(v2, title, "ssh_key_del", 20.0, KO_ZH(lang, "지웠어요", "已删除"), after, fp=fp)
            return None
        return self.confirm(title, KO_ZH(lang, f"이 열쇠로는 더 못 들어와요.\n{fp[:30]}", f"此密钥将无法再登录。\n{fp[:30]}"),
                            go, yes=KO_ZH(lang, "지우기", "删除"), danger=True)


# ── 파일 ──────────────────────────────────────────────────────────────

class ZFilesApp(AdminList):
    """제로 파일 둘러보기 (집 폴더부터). 글 파일은 바로 보고, 무엇이든 Pi 4로 가져온다 (~/SoundClock/zero)."""
    app_id = "zfiles"
    cap = "files"
    needs_admin = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.path = "~"
        self.sels: list = []

    def title(self, lang):
        d = self.data if isinstance(self.data, dict) else {}
        p = str(d.get("path") or self.path)
        return ("…" + p[-17:]) if len(p) > 18 else p

    def fetch(self):
        return self.zero.request("ls", 20.0, path=self.path)

    def loaded(self, data, v):
        if isinstance(data, dict) and data.get("path"):
            self.path = str(data["path"])

    def _go(self, path: str, sel: int = 0) -> None:
        self.path = path
        self.data = None
        self.err = ""
        self.list.sel, self.list.top = sel, 0

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        out = []
        if self.path != "/":
            out.append(("up", Row(KO_ZH(lang, ".. 위로", ".. 上级"), icon="back")))
        for it in d.get("items", []):
            if not (isinstance(it, list) and len(it) == 4):
                continue
            name, isdir, size = str(it[0]), bool(it[1]), it[2]
            if isdir:
                out.append((f"d:{name}", Row(name + "/", icon="file", more=True)))
            else:
                out.append((f"f:{name}", Row(name, size_text(size), icon="file")))
        if d.get("total", 0) > len(d.get("items", [])):
            out.append(("more", Row(KO_ZH(lang, f"… {d['total']}개 중 일부", f"… 共 {d['total']} 项"), dim=True)))
        return out

    def pick(self, key, v):
        if key == "up":
            sel = self.sels.pop() if self.sels else 0
            self._go(posixpath.dirname(self.path.rstrip("/")) or "/", sel)
            return None
        if key.startswith("d:"):
            self.sels.append(self.list.sel)
            self._go(posixpath.join(self.path, key[2:]))
            return None
        if key.startswith("f:"):
            name = key[2:]
            d = self.data if isinstance(self.data, dict) else {}
            size = next((x[2] for x in d.get("items", []) if isinstance(x, list) and x and x[0] == name), 0)
            return Outcome(push=ZFileView(self.core, self.fonts, self.svc, posixpath.join(self.path, name), size))
        return None


def fetch_to_pi(zero, remote: str, name: str, progress=None) -> tuple:
    """제로 파일 → ~/SoundClock/zero/이름 (겹치면 -1, -2 …). (ok, 저장한 곳 또는 오류)."""
    ok, data = zero.get_file(remote, progress)
    if not ok:
        return False, data
    try:
        folder = pull_dir()
        folder.mkdir(parents=True, exist_ok=True)
        dest = free_name(folder, Path(name).name or "file")
        dest.write_bytes(data)
    except OSError as e:
        return False, f"Pi 4에 저장하지 못했어요: {e.strerror or e}"[:80]
    return True, str(dest)


class ZFileView(TextView):
    """제로 파일 앞부분 (32KB까지) 보기. Enter = Pi 4로 가져오기."""
    app_id = "zfile"

    def __init__(self, core, fonts, svc, path: str, size: int = 0):
        self.path, self.size = path, size
        super().__init__(core, fonts, svc, posixpath.basename(path)[:20], load=self._load)
        self.act = JobHolder()

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "줄", "行")), ("right", KO_ZH(lang, "쪽", "翻页")), ("OK", KO_ZH(lang, "가져오기", "取回"))]

    def corner(self, v):
        return size_text(self.size)

    def _load(self):
        z = self.zero
        ok, res = z.request("file_get", 20.0, path=self.path, offset=0, n=32768)
        if not ok:
            return False, res
        if not isinstance(res, dict):
            return False, "제로의 답이 이상해요"
        import base64
        raw = base64.b64decode(str(res.get("data", "")))
        self.size = res.get("size", self.size)
        if b"\x00" in raw[:4096]:
            lines = [f"(글이 아닌 파일 · {size_text(self.size)}) Enter = Pi 4로 가져오기", ""]
            for i in range(0, min(len(raw), 256), 8):
                chunk = raw[i:i + 8]
                lines.append(f"{i:04x} " + " ".join(f"{b:02x}" for b in chunk))
            return True, lines
        text = raw.decode("utf-8", "replace")
        lines = text.splitlines()
        if not res.get("eof"):
            lines.append(f"… ({size_text(self.size)} 중 앞 32KB)")
        return True, lines

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter":
            return self._pull(v)
        return super().key(cmd, v)

    def _pull(self, v):
        if self.act.busy:
            return None
        z = self.zero
        lang = v.lang
        title = KO_ZH(lang, "가져오기", "取回")

        def progress(got, total):
            if total:
                self.act.label = KO_ZH(lang, f"가져오는 중 {got * 100 // total}%", f"取回中 {got * 100 // total}%")

        def done(ok, data, v2):
            return Outcome(toast=(title, (saved_text(data) if ok else msg(str(data), v2.lang))[:60]))
        self.act.start(lambda: fetch_to_pi(z, self.path, posixpath.basename(self.path), progress),
                       KO_ZH(lang, "가져오는 중…", "取回中…"), done)
        return None

    def tick(self, dt, v):
        super().tick(dt, v)
        out = self.act.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        super().render(fb, v)
        self.act.draw(self, fb, v)


# ── 카메라 ────────────────────────────────────────────────────────────

CAM_W, CAM_H = 136, 102


def jpeg_to_565(data: bytes, w: int = CAM_W, h: int = CAM_H) -> np.ndarray:
    """JPEG → (h, w) RGB565 (화면 버퍼와 같은 모양)."""
    from PIL import Image, ImageOps
    im = ImageOps.fit(Image.open(io.BytesIO(data)).convert("RGB"), (w, h))
    a = np.asarray(im, dtype=np.uint16)
    return ((a[..., 0] & 0xF8) << 8) | ((a[..., 1] & 0xFC) << 3) | (a[..., 2] >> 3)


class ZCamApp(AdminBits, ZeroScreen):
    """제로 카메라 (rpicam-still). Enter = 찍기, → = 크게 찍어 Pi 4에 저장, 0 = 계속 찍기."""
    app_id = "zcam"
    cap = "camera"
    needs_admin = True
    uses = frozenset({"enter", "right", "zero"})
    LIVE_S = 0.5

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.jobs = JobHolder()
        self.save = JobHolder()
        self.img: np.ndarray | None = None
        self.err = ""
        self.live = False
        self.shot_at = -99.0
        self.note = ""

    def hints(self, lang):
        return [("OK", KO_ZH(lang, "찍기", "拍照")), ("right", KO_ZH(lang, "저장", "保存")),
                ("0", KO_ZH(lang, "멈춤", "暂停") if self.live else KO_ZH(lang, "계속", "连拍"))]

    def corner(self, v):
        return "LIVE" if self.live else ""

    def _shoot(self, v) -> None:
        z = self.zero
        self.shot_at = v.now

        def go():
            ok, res = z.request("camera", 40.0, w=CAM_W * 2, h=CAM_H * 2)
            if not ok:
                return False, res
            if not isinstance(res, dict) or not res.get("data"):
                return False, "사진이 너무 커요"
            import base64
            try:
                return True, jpeg_to_565(base64.b64decode(res["data"]))
            except Exception as e:                # 깨진 JPEG
                return False, f"사진을 못 읽었어요 ({type(e).__name__})"

        def done(ok, data, v2):
            if ok:
                self.img, self.err = data, ""
            else:
                self.err = msg(str(data), v2.lang)
                self.live = False
            return None
        self.jobs.start(go, "" if self.live else KO_ZH(v.lang, "찍는 중…", "拍摄中…"), done)

    def _save(self, v):
        z = self.zero
        lang = v.lang
        title = KO_ZH(lang, "사진 저장", "保存照片")

        def go():
            ok, res = z.request("camera", 60.0, w=1640, h=1232)
            if not ok:
                return False, res
            name = time.strftime("cam-%Y%m%d-%H%M%S.jpg")
            return fetch_to_pi(z, str(res.get("path", "")), name)

        def done(ok, data, v2):
            text = saved_text(data) if ok else msg(str(data), v2.lang)
            self.note = text if ok else ""
            return Outcome(toast=(title, text[:60]))
        self.save.start(go, KO_ZH(lang, "크게 찍어 가져오는 중…", "拍大图并取回中…"), done)

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        p = self.zero_problem(v.lang)
        if p is not None:
            return Outcome(toast=p)
        if base == "enter" and not self.jobs.busy:
            self._shoot(v)
        elif base == "right" and not self.save.busy:
            self._save(v)
        elif base == "zero":
            self.live = not self.live
        return None

    def tick(self, dt, v):
        for h in (self.jobs, self.save):
            out = h.poll(v)
            if out is not None and self.pending is None:
                self.pending = out
        if self.live and not self.jobs.busy and not self.save.busy and v.now - self.shot_at > self.LIVE_S \
                and self.zero_problem(v.lang) is None:
            self._shoot(v)

    def render(self, fb, v):
        if self.draw_problem(fb, v):
            return
        t = v.theme
        x0, y0 = (W - CAM_W) // 2, 14
        if self.img is not None and self.img.shape == (CAM_H, CAM_W):
            fb[y0:y0 + CAM_H, x0:x0 + CAM_W] = self.img
        else:
            self.core.fill_rect(fb, x0, y0, CAM_W, CAM_H, t.dim)
            self.core.fill_rect(fb, x0 + 1, y0 + 1, CAM_W - 2, CAM_H - 2, t.bg)
            self.icon(fb, "camera", W // 2 - 18, 34, t.dim, 3)
            _center(self, fb, v, KO_ZH(v.lang, "Enter = 사진 찍기", "Enter = 拍照"), 80, t.fg, small=True)
        if self.err:
            self.core.fill_rect(fb, 0, 100, W, 13, t.bg)
            _center(self, fb, v, self.err[:30], 101, t.accent, small=True)
        self.jobs.draw(self, fb, v)
        self.save.draw(self, fb, v)


# ── 제로 업데이트 ─────────────────────────────────────────────────────

def _bundled() -> tuple:
    """(버전, sha256, 바이트) — 이 Pi 4에 들어 있는 제로 에이전트."""
    try:
        data = sshinstall.AGENT_FILE.read_bytes()
    except OSError:
        return "", "", b""
    return sshinstall.bundled_version(), hashlib.sha256(data).hexdigest(), data


class ZUpdateApp(AdminList):
    """제로 에이전트 바꾸기 (링크로, 2.0부터) · 예전 에이전트는 SSH로 · 시스템 업그레이드 · 제로 정보."""
    app_id = "zupdate"

    def fetch(self):
        z = self.zero
        if not z.has("about"):
            return True, {"v1": True}
        ok, about = z.request("about", 20.0)
        if not ok:
            return False, about
        d = dict(about) if isinstance(about, dict) else {}
        if z.has("pkg"):
            ok2, up = z.request("apt_upgradable", 45.0)
            if ok2 and isinstance(up, dict):
                d["up"] = up
        return True, d

    def items(self, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        z = self.zero
        cur = z.agent_ver or "1.x"
        ver, sha, _ = _bundled()
        if not ver:
            agent = KO_ZH(lang, "새 파일 없음", "无新文件")
        elif d.get("v1") or sshinstall.newer(ver, cur):
            agent = f"{cur} → {ver}"
        elif d.get("sha") and sha and d["sha"] != sha:
            agent = KO_ZH(lang, f"{cur} 바뀜", f"{cur} 有改动")
        else:
            agent = KO_ZH(lang, f"{cur} 최신", f"{cur} 最新")
        out = [("agent", Row(KO_ZH(lang, "에이전트", "代理"), agent, icon="update"))]
        if d.get("v1"):
            out.append(("ssh", Row(KO_ZH(lang, "SSH로 새로 설치", "通过 SSH 重新安装"), icon="lock", more=True)))
            return out
        up = d.get("up") if isinstance(d.get("up"), dict) else {}
        n = up.get("count")
        out.append(("sys", Row(KO_ZH(lang, "시스템 업그레이드", "系统升级"), str(n) if isinstance(n, int) else "", icon="box")))
        if d.get("rr"):
            out.append(("reboot", Row(KO_ZH(lang, "다시 켜야 해요", "需要重启"), "!", icon="power")))
        out += [("update", Row(KO_ZH(lang, "목록 새로 받기", "刷新软件源"), icon="nodes")),
                ("fix", Row(KO_ZH(lang, "설치 고치기", "修复安装"), icon="tool")),
                ("about", Row(KO_ZH(lang, "제로 정보", "Zero 信息"), icon="info", more=True))]
        return out

    def pick(self, key, v):
        lang = v.lang
        d = self.data if isinstance(self.data, dict) else {}
        z = self.zero
        if key == "agent":
            ver, sha, blob = _bundled()
            if not blob:
                return Outcome(toast=(KO_ZH(lang, "에이전트", "代理"),
                                      KO_ZH(lang, "Pi 4에 zero/soundclock_zero.py가 없어요", "Pi 4 上没有 zero/soundclock_zero.py")))
            if d.get("v1") or not z.has("update"):
                return self._ssh_way(v)
            cur = z.agent_ver
            same = not sshinstall.newer(ver, cur) and (not d.get("sha") or d.get("sha") == sha)
            title = KO_ZH(lang, "에이전트 바꾸기", "更新代理")
            body = (KO_ZH(lang, f"이미 같은 에이전트예요 ({cur}). 그래도 다시 보낼까요?", f"已是同样的代理 ({cur})。仍要重新发送吗?")
                    if same else
                    KO_ZH(lang, f"에이전트를 {cur} → {ver}로 바꿔요. 제로가 새 파일을 먼저 시험해 보고 바꾸고, "
                                "몇 초 끊겼다 다시 붙어요. 새 것이 자꾸 멈추면 예전 것으로 저절로 돌아가요.",
                          f"把代理从 {cur} 更新到 {ver}。Zero 会先测试新文件再替换，断开几秒后重连。新版本反复崩溃时会自动回退。"))
            return self.confirm(title, body, lambda v2: self._push(v2, blob, title), yes=KO_ZH(lang, "바꾸기", "更新"))
        if key == "ssh":
            return self._ssh_way(v)
        if key == "sys":
            title = KO_ZH(lang, "시스템 업그레이드", "系统升级")
            return self.confirm(title, KO_ZH(lang, "제로의 패키지를 모두 새것으로 바꿔요. 몇 분~수십 분 걸려요.",
                                             "把 Zero 的软件包全部升级。需要几分钟到几十分钟。"),
                                lambda v2: self.start_job(v2, title, kind="apt", action="upgrade"),
                                yes=KO_ZH(lang, "업그레이드", "升级"))
        if key == "reboot":
            title = KO_ZH(lang, "제로 다시 켜기", "重启 Zero")
            return self.confirm(title, KO_ZH(lang, "업데이트를 마치려면 제로를 다시 켜야 해요. 1분쯤 끊겨요.",
                                             "需要重启 Zero 完成更新。约断开 1 分钟。"),
                                lambda v2: self.call(v2, title, "power", 10.0, KO_ZH(lang, "다시 켜요 · 1분쯤", "正在重启 · 约 1 分钟"),
                                                     what="reboot"),
                                yes=KO_ZH(lang, "다시 켜기", "重启"))
        if key in ("update", "fix"):
            self.start_job(v, key, kind="apt", action=key)
            return None
        if key == "about":
            return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(lang, "제로 정보", "Zero 信息"),
                                         self._about(lang, d)))
        return None

    def _push(self, v, blob: bytes, title: str):
        z = self.zero
        lang = v.lang

        def progress(got, total):
            self.act.label = KO_ZH(lang, f"보내는 중 {got * 100 // max(1, total)}%", f"发送中 {got * 100 // max(1, total)}%")

        def done(ok, data, v2):
            self.data = None
            if ok and isinstance(data, dict):
                return Outcome(toast=(title, KO_ZH(v2.lang, f"{data.get('from')} → {data.get('to')} · 다시 붙는 중",
                                                   f"{data.get('from')} → {data.get('to')} · 正在重连")))
            return Outcome(toast=(title, msg(str(data), v2.lang)[:60]))
        self.act.start(lambda: z.update_agent(blob, progress), KO_ZH(lang, "보내는 중…", "发送中…"), done)
        return None

    def _ssh_way(self, v):
        lang = v.lang
        title = KO_ZH(lang, "SSH로 설치", "通过 SSH 安装")
        return self.confirm(title, KO_ZH(lang, "지금 제로 에이전트는 링크로 바꿀 수 없는 예전 것이에요. "
                                               "SSH로 한 번 새로 설치하면 다음부터는 여기서 바로 바꿔요.",
                                         "当前 Zero 代理太旧，不能经连接更新。用 SSH 重新安装一次后，以后可在这里直接更新。"),
                            lambda v2: Outcome(push=SshWizard(self.core, self.fonts, self.svc)),
                            yes=KO_ZH(lang, "SSH로", "用 SSH"))

    def _about(self, lang: str, d: dict) -> list:
        disk = d.get("disk")
        disk_t = f"{size_text(disk[1])} / {size_text(disk[0])}" if isinstance(disk, list) and len(disk) == 2 else "-"
        ver, sha, _ = _bundled()
        rows = [(KO_ZH(lang, "에이전트", "代理"), f"{d.get('ver', '?')} (Pi 4: {ver or '-'})"),
                ("OS", str(d.get("os", ""))), (KO_ZH(lang, "커널", "内核"), str(d.get("kernel", ""))),
                ("Python", str(d.get("py", ""))), (KO_ZH(lang, "남은 공간", "剩余空间"), disk_t),
                ("sudo", KO_ZH(lang, "됨", "可用") if d.get("sudo") else KO_ZH(lang, "비밀번호 필요", "需要密码")),
                (KO_ZH(lang, "관리 기능", "管理功能"), _on_off(bool(d.get("admin")), lang)),
                (KO_ZH(lang, "pip 환경", "pip 环境"), _on_off(bool(d.get("venv")), lang)),
                (KO_ZH(lang, "도는 작업", "运行中任务"), str(d.get("jobs", 0))),
                (KO_ZH(lang, "다시 켜야 함", "需要重启"), _on_off(bool(d.get("rr")), lang))]
        return [f"{k}: {val}" for k, val in rows]


# ── SSH로 제로에 설치 (마법사) ────────────────────────────────────────

def _me() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "pi"


class SshWizard(ListScreen):
    """주소·사용자·비밀번호를 넣고 Enter: 제로에 SSH로 들어가 에이전트를 설치(다시 설치)하고 짝까지.
    넣은 칸은 제로 칸마다 기억한다 (logins: 다시 열어도 zero.local·빈 비밀번호로 돌아가지 않게)."""
    app_id = "zsshinst"

    def __init__(self, core, fonts, svc, memory: logins.LoginMemory | None = None):
        super().__init__(core, fonts, svc)
        self.memory = memory or logins.shared()
        saved = self.memory.get(self.slot)
        z = self.zero
        name = (z.store.hostname if z is not None and z.store.hostname else "") or "zero"
        self.host = saved.get("host") or (name if "." in name else f"{name}.local")
        self.user = saved.get("user") or _me()
        self.password = saved.get("password", "")
        self.usb = bool(saved.get("usb", False))
        self.job: sshinstall.SshInstall | None = None

    def items(self, v):
        lang = v.lang
        out = [("host", Row(KO_ZH(lang, "주소", "地址"), self.host[:18], icon="net", more=True)),
               ("user", Row(KO_ZH(lang, "사용자", "用户"), self.user[:14], icon="key", more=True)),
               ("pw", Row(KO_ZH(lang, "비밀번호", "密码"), "••••" if self.password else KO_ZH(lang, "없음 (열쇠)", "无 (密钥)"),
                          icon="lock", more=True)),
               ("keep", Row(KO_ZH(lang, "비밀번호 기억", "记住密码"), _on_off(self.memory.keep_pw, lang), icon="star")),
               ("usb", Row(KO_ZH(lang, "USB 연결도 켜기", "同时开启 USB 连接"), _on_off(self.usb, lang), icon="usb")),
               ("go", Row(KO_ZH(lang, "설치 시작", "开始安装"), icon="update"))]
        if self.job is not None:
            out.append(("view", Row(KO_ZH(lang, "진행 보기", "查看进度"), state_word(self.job.state, lang), icon="term",
                                    more=True)))
        out.append(("help", Row(KO_ZH(lang, "도움말", "帮助"), icon="info", more=True)))
        return out

    def pick(self, key, v):
        lang = v.lang
        if key in ("host", "user", "pw"):
            def done(text, v2, key=key):
                field = {"host": "host", "user": "user", "pw": "password"}[key]
                setattr(self, field, text if key == "pw" else text.strip())
                self.memory.put(self.slot, **{field: getattr(self, field)})      # 다음에 열어도 그대로
                return Outcome(pop=True)
            title = {"host": KO_ZH(lang, "제로 주소", "Zero 地址"), "user": KO_ZH(lang, "제로 사용자", "Zero 用户"),
                     "pw": KO_ZH(lang, "제로 비밀번호", "Zero 密码")}[key]
            note = {"host": KO_ZH(lang, "이름.local 또는 IP", "名称.local 或 IP"),
                    "user": KO_ZH(lang, "Imager에서 만든 사용자", "Imager 里创建的用户"),
                    "pw": (KO_ZH(lang, "SSH·sudo 비밀번호 · 비우고 OK = 지우기", "SSH·sudo 密码 · 留空按 OK = 清除")
                           if self.memory.keep_pw else
                           KO_ZH(lang, "SSH·sudo 비밀번호 (이번 실행만 기억)", "SSH·sudo 密码 (仅本次运行记住)"))}[key]
            value = {"host": self.host, "user": self.user, "pw": self.password}[key]
            return Outcome(push=TextEntry(self.core, self.fonts, self.svc, title, done, value=value,
                                          secret=key == "pw", min_len=0 if key == "pw" else 1, max_len=63, note=note))
        if key == "usb":
            self.usb = not self.usb
            self.memory.put(self.slot, usb=self.usb)
            return None
        if key == "keep":
            on = not self.memory.keep_pw
            self.memory.set_keep_pw(on)
            return Outcome(toast=(KO_ZH(lang, "비밀번호 기억", "记住密码"),
                                  KO_ZH(lang, "이 Pi 4에 저장해요 (나만 읽는 파일)", "保存在本机 Pi 4 (仅自己可读)") if on else
                                  KO_ZH(lang, "파일에서 지웠어요 · 끌 때까지만 기억", "已从文件删除 · 仅本次运行记住")))
        if key == "go":
            if self.job is not None and self.job.state == "running":
                return Outcome(push=ZJobView(self.core, self.fonts, self.svc, self.job))
            why = sshinstall.check_target(self.host, self.user)
            if why:
                return Outcome(toast=(KO_ZH(lang, "SSH로 설치", "通过 SSH 安装"), msg(why, lang)))
            title = KO_ZH(lang, "SSH로 설치", "通过 SSH 安装")
            body = KO_ZH(lang, f"{self.user}@{self.host}에 SSH로 들어가 에이전트를 설치하고 짝을 맺어요. "
                               "이 Pi 4의 SSH 열쇠도 넣어서 다음부터는 비밀번호 없이 들어가요. 몇 분 걸려요.",
                         f"经 SSH 登录 {self.user}@{self.host}，安装代理并配对。同时加入本机 Pi 4 的 SSH 密钥，"
                         "以后无需密码。需要几分钟。")
            return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, title, body, self._start,
                                              yes=KO_ZH(lang, "설치", "安装")))
        if key == "view" and self.job is not None:
            return Outcome(push=ZJobView(self.core, self.fonts, self.svc, self.job))
        if key == "help":
            return Outcome(push=TextView(self.core, self.fonts, self.svc, KO_ZH(lang, "SSH로 설치", "通过 SSH 安装"),
                                         SSH_HELP["zh" if lang == "zh" else "ko"]))
        return None

    def _start(self, v):
        self.job = sshinstall.SshInstall(self.zero, self.host, self.user, self.password, usb=self.usb)
        return Outcome(push=ZJobView(self.core, self.fonts, self.svc, self.job))


SSH_HELP = {
    "ko": ["제로에서 SSH가 켜져 있어야 해요 (Raspberry Pi Imager → 설정 → 서비스 → SSH 켜기).",
           "주소: 제로 이름.local (예: zero.local) 또는 IP. 안 되면 IP로 해 봐요.",
           "사용자·비밀번호: Imager에서 만든 것. 넣은 칸은 제로마다 기억해요 (비밀번호는 나만 읽는 파일에).",
           "비밀번호를 남기기 싫으면 '비밀번호 기억'을 꺼요 (파일에서 지우고 끌 때까지만 기억).",
           "이 Pi 4의 SSH 열쇠를 제로에 넣어서, 다음부터는 비밀번호 없이 다시 설치·업데이트해요.",
           "설치가 끝나면 짝 맺기 코드를 읽어서 저절로 짝을 맺어요.",
           "USB 연결도 켜기: 제로 데이터 포트를 Pi 4 USB에 꽂아 쓰려면 켜요 (다시 켜야 적용).",
           "SD를 새로 구워서 호스트 열쇠가 바뀌면 멈춰요 → Enter로 예전 열쇠를 잊고 다시."],
    "zh": ["Zero 需要开启 SSH (Raspberry Pi Imager → 设置 → 服务 → 开启 SSH)。",
           "地址: Zero 名称.local (例: zero.local) 或 IP。不行就用 IP。",
           "用户·密码: Imager 里创建的。填写的内容按每台 Zero 记住 (密码存于仅自己可读的文件)。",
           "不想保存密码时关闭「记住密码」(从文件删除，只在本次运行中记住)。",
           "会把本机 Pi 4 的 SSH 密钥加入 Zero，以后重装·更新无需密码。",
           "安装完成后自动读取配对码并配对。",
           "同时开启 USB 连接: 要用 Zero 数据口接 Pi 4 USB 时开启 (重启后生效)。",
           "重新烧录 SD 导致主机密钥变化时会停止 → 按 Enter 忘记旧密钥并重试。"],
}


# ── Pi 4 시스템 업데이트 · 펌웨어 ─────────────────────────────────────

APT_ENV = ["env", "DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=a", "APT_LISTCHANGES_FRONTEND=none"]
APT_LOCK = ["-o", "DPkg::Lock::Timeout=120"]
APT_OPTS = ["-y", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"] + APT_LOCK + [
    "-o", "APT::Status-Fd=1"]
SUDO_APT = ["sudo", "-n"] + APT_ENV + ["apt-get"]
REBOOT_FLAG = Path("/run/reboot-required")


def pi_job(kind: str, popen=None) -> LocalJob:
    """Pi 4 시스템 작업 (이 앱의 사용자 sudo로, 비밀번호를 묻지 않는다)."""
    def cmd(argv, ok=(0,)):
        return lambda job: job.sh(argv) in ok

    def note(text):
        def step(job):
            job.add("→ " + text)
            return True
        return step
    update = SUDO_APT + APT_LOCK + ["update"]
    if kind == "upgrade":
        title, steps = "Pi 4 업그레이드", [cmd(update), cmd(SUDO_APT + APT_OPTS + ["full-upgrade"]),
                                          lambda job: (job.add("→ 다시 켜야 해요" if REBOOT_FLAG.exists()
                                                               else "→ 다 됐어요") or True)]
    elif kind == "list":
        title, steps = "업그레이드 목록", [cmd(update), cmd(["apt", "list", "--upgradable"])]
    elif kind == "fw":
        def check(job):                   # 0 = 최신, 1 = 새 것이 있음, 그 밖 = 못 읽음
            code = job.sh(["sudo", "-n", "rpi-eeprom-update"])
            if code == 1:
                job.add("→ 새 펌웨어가 있어요 · '펌웨어 업데이트'로 넣어요")
            elif code == 0:
                job.add("→ 펌웨어가 최신이에요")
            return code in (0, 1)
        title, steps = "펌웨어 확인", [check]
    elif kind == "fwapply":
        title, steps = "펌웨어 업데이트", [cmd(["sudo", "-n", "rpi-eeprom-update", "-a"]),
                                         note("다시 켜면 새 펌웨어가 들어가요")]
    elif kind == "autoremove":
        title, steps = "안 쓰는 패키지 정리", [cmd(SUDO_APT + APT_OPTS + ["autoremove", "--purge"])]
    elif kind == "fix":
        title, steps = "설치 고치기", [cmd(["sudo", "-n"] + APT_ENV + ["dpkg", "--configure", "-a"]),
                                     cmd(SUDO_APT + APT_OPTS + ["-f", "install"])]
    elif kind == "reboot":
        title, steps = "Pi 4 다시 켜기", [cmd(["sudo", "-n", "systemctl", "reboot"])]
    else:
        raise ValueError(kind)
    return LocalJob(title, steps, popen=popen)


SYS_ROWS = (("upgrade", "시스템 업그레이드", "系统升级", "update"),
            ("list", "업그레이드 목록 보기", "查看可升级列表", "list"),
            ("fw", "펌웨어(EEPROM) 확인", "检查固件 (EEPROM)", "chip"),
            ("fwapply", "펌웨어 업데이트", "更新固件", "chip"),
            ("autoremove", "안 쓰는 것 정리", "清理无用软件包", "box"),
            ("fix", "설치 고치기", "修复安装", "tool"))
SYS_ASK = {
    "upgrade": ("Pi 4의 패키지를 모두 새것으로 바꿔요. 몇 분~수십 분 걸리고, 그동안 소리·화면이 느릴 수 있어요.",
                "把 Pi 4 的软件包全部升级。需要几分钟到几十分钟，期间声音·画面可能变慢。"),
    "fwapply": ("새 부트로더 펌웨어(EEPROM)가 있으면 넣어요. 다시 켤 때 적용돼요. 넣는 동안 전원을 끄지 마세요.",
                "如有新的引导固件 (EEPROM) 就写入，重启后生效。写入时请勿断电。"),
    "reboot": ("Pi 4를 다시 켜요. 1분쯤 걸려요.", "重启 Pi 4。约需 1 分钟。"),
}


class SysUpdateApp(ListScreen):
    """Pi 4 자신의 업데이트: apt 업그레이드 · 펌웨어(rpi-eeprom-update) · 정리 · 고치기 · 다시 켜기."""
    app_id = "sysupdate"

    def __init__(self, core, fonts, svc, popen=None):
        super().__init__(core, fonts, svc)
        self.popen = popen
        self.job: LocalJob | None = None

    def items(self, v):
        lang = v.lang
        busy = self.job is not None and self.job.state == "running"
        out = []
        if self.job is not None:
            out.append(("view", Row(msg(self.job.title, lang), state_word(self.job.state, lang), icon="term", more=True)))
        out += [(k, Row(KO_ZH(lang, ko, zh), icon=icon, dim=busy)) for k, ko, zh, icon in SYS_ROWS]
        if REBOOT_FLAG.exists():
            out.append(("reboot", Row(KO_ZH(lang, "다시 켜야 해요", "需要重启"), "!", icon="power")))
        return out

    def _open(self, kind: str) -> Outcome:
        self.job = pi_job(kind, self.popen)
        self.list.sel = 0
        return Outcome(push=ZJobView(self.core, self.fonts, self.svc, self.job))

    def pick(self, key, v):
        lang = v.lang
        if key == "view" and self.job is not None:
            return Outcome(push=ZJobView(self.core, self.fonts, self.svc, self.job))
        if self.job is not None and self.job.state == "running":
            return Outcome(toast=(self.title(lang), KO_ZH(lang, "작업이 도는 중이에요", "有任务在运行")))
        if key in SYS_ASK:
            title = next((KO_ZH(lang, ko, zh) for k, ko, zh, _ in SYS_ROWS if k == key),
                         KO_ZH(lang, "다시 켜기", "重启"))
            ko, zh = SYS_ASK[key]
            return Outcome(push=ConfirmScreen(self.core, self.fonts, self.svc, title, KO_ZH(lang, ko, zh),
                                              lambda v2: self._open(key), yes=KO_ZH(lang, "하기", "执行"),
                                              danger=key in ("fwapply", "reboot")))
        if any(k == key for k, *_ in SYS_ROWS):
            return self._open(key)
        return None


FACTORIES = {
    "zpkg": ZPkgApp, "zshell": ZShellApp, "zjobs": ZJobsApp, "zsvc": ZSvcApp, "zlogs": ZLogsApp, "zssh": ZSshApp,
    "zfiles": ZFilesApp, "zcam": ZCamApp, "zupdate": ZUpdateApp, "sysupdate": SysUpdateApp,
}
