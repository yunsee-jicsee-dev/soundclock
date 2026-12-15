"""Pi 4에서 도는 오래 걸리는 명령 (시스템 업그레이드·펌웨어·SSH 설치): 줄마다 모아 화면이 읽는다.

제로 에이전트의 Job과 같은 모양으로 poll(since)에 답해서, 같은 "작업 보기" 화면이 둘 다 보여 준다.
단계는 함수 (job) → bool 이고, 그 안에서 job.sh(argv)로 명령을 돌린다.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from collections import deque

LINES = 500
POLL_LINES = 60
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
HINTS = (
    (("a password is required", "a terminal is required"), "sudo가 비밀번호를 물어요 (Pi OS 첫 사용자는 원래 묻지 않아요)"),
    (("Could not get lock", "is held by process"), "다른 설치가 돌고 있어요 (잠시 뒤에 다시)"),
    (("dpkg was interrupted",), "'설치 고치기'를 먼저 해요"),
    (("Temporary failure resolving", "Could not resolve", "Network is unreachable"), "인터넷에 닿지 않아요"),
    (("No space left on device",), "저장 공간이 모자라요"),
)


class LocalJob:
    remote = False
    retry_label = ""                      # 실패했을 때 Enter로 다시 할 수 있으면 그 말
    hints = HINTS

    def __init__(self, title: str, steps=(), *, popen=None, clock=time.monotonic, start: bool = True):
        self.title = title
        self.steps = list(steps)
        self.popen = popen or subprocess.Popen
        self.clock = clock
        self.state = "running"            # running · done · failed · cancelled
        self.code: int | None = None
        self.lines: deque = deque(maxlen=LINES)
        self.seq = 0
        self.progress: float | None = None
        self.phase = ""
        self.started = clock()
        self.ended: float | None = None
        self.cancelled = False
        self.proc = None
        self._hinted: set = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        if start:
            self.start()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="soundclock-sysjob", daemon=True)
        self._thread.start()

    def wait(self, timeout: float = 10.0) -> bool:
        if self._thread is not None:
            self._thread.join(timeout)
        return self.state != "running"

    # 줄
    def add(self, text: str) -> None:
        with self._lock:
            self.seq += 1
            self.lines.append((self.seq, str(text)[:300]))

    def feed(self, line: str) -> None:
        line = ANSI_RE.sub("", line.rstrip("\r\n"))
        if "\r" in line:
            line = line.split("\r")[-1]
        if line.startswith(("pmstatus:", "dlstatus:")):
            parts = line.split(":", 3)
            if len(parts) == 4:
                try:
                    self.progress = max(0.0, min(1.0, float(parts[2]) / 100.0))
                except ValueError:
                    pass
                self.phase = parts[3][:60]
            return
        if not line.strip():
            return
        self.add(line)
        for i, (needles, hint) in enumerate(self.hints):
            if i not in self._hinted and any(n in line for n in needles):
                self._hinted.add(i)
                self.add("→ " + hint)

    # 명령
    def sh(self, argv: list, *, env: dict | None = None, stdin: bytes | None = None, timeout: float = 3600.0,
           show: str | None = None, on_line=None) -> int:
        """명령 하나를 돌리고 출력을 줄로 모은다. 돌아온 코드 (없는 명령 127, 멈춤 -15)."""
        if self.cancelled:
            return -15
        self.add("$ " + (show if show is not None else " ".join(argv))[:200])
        try:
            p = self.popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                           start_new_session=True, env=env)
        except FileNotFoundError:
            self.add(f"{argv[0]}이(가) 없어요")
            return 127
        except OSError as e:
            self.add(str(e)[:120])
            return 126
        self.proc = p
        if stdin is not None:
            def feed_in():
                try:
                    p.stdin.write(stdin)
                    p.stdin.close()
                except (OSError, ValueError):
                    pass
            threading.Thread(target=feed_in, name="soundclock-sysjob-in", daemon=True).start()
        killer = threading.Timer(timeout, self.cancel)
        killer.daemon = True
        killer.start()
        try:
            for raw in iter(p.stdout.readline, b""):
                line = raw.decode("utf-8", "replace")
                self.feed(line)
                if on_line is not None:
                    on_line(line.rstrip("\r\n"))
            code = p.wait()
        finally:
            killer.cancel()
            self.proc = None
        self.code = code
        return code

    def _run(self) -> None:
        ok = True
        try:
            for step in self.steps:
                if self.cancelled:
                    break
                if not step(self):
                    ok = False
                    break
        except Exception as e:             # 작업 하나가 앱을 멈추지 않게
            self.add(f"{type(e).__name__}: {e}"[:120])
            ok = False
        finally:
            try:
                self.after()
            except Exception:
                pass
        self.state = "cancelled" if self.cancelled else ("done" if ok else "failed")
        if self.state == "done":
            self.progress = 1.0
        self.ended = self.clock()

    def after(self) -> None:
        """단계가 다 끝난 뒤 (실패해도) 치울 것."""

    def cancel(self) -> tuple:
        """멈추기: 지금 명령과 그 자식들에 SIGTERM, 3초 뒤에도 살아 있으면 SIGKILL."""
        self.cancelled = True
        p = self.proc
        if p is None or p.poll() is not None:
            return True, ""
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            try:
                p.terminate()
            except OSError:
                pass

        def hard():
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
        t = threading.Timer(3.0, hard)
        t.daemon = True
        t.start()
        return True, ""

    def poll(self, since: int) -> dict:
        with self._lock:
            new = [[s, t] for s, t in self.lines if s > since][:POLL_LINES]
            nxt = new[-1][0] if new else since
            more = bool(new) and nxt < self.seq
        end = self.ended if self.ended is not None else self.clock()
        return {"title": self.title, "state": self.state, "code": self.code, "lines": new, "next": nxt,
                "more": more, "progress": self.progress, "phase": self.phase, "secs": int(end - self.started)}

    # "작업 보기" 화면이 쓰는 모양
    def fetch(self, since: int) -> tuple:
        return True, self.poll(since)

    def retry(self):
        """retry_label이 있을 때 Enter로 다시: 새 작업 (없으면 None)."""
        return None


def run_steps(title: str, cmds: list, **kw) -> LocalJob:
    """명령 목록을 차례로 (하나라도 실패하면 멈춘다)."""
    def make(argv):
        return lambda job: job.sh(argv) == 0
    return LocalJob(title, [make(a) for a in cmds], **kw)
