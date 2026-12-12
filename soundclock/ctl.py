"""제어 소켓: 실행 중인 SOUND CLOCK에 터미널이 한 줄 JSON으로 묻고 답을 받는다.

$XDG_RUNTIME_DIR/soundclock.sock (권한 600, 나만 쓸 수 있음). 요청 하나 = 연결 하나.
"""
from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path
from typing import Callable

MAX_LINE = 64 * 1024


def socket_path() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base and Path(base).is_dir():
        return Path(base) / "soundclock.sock"
    return Path("/tmp") / f"soundclock-{os.getuid()}.sock"


def _read_line(conn: socket.socket) -> bytes:
    buf = b""
    while b"\n" not in buf and len(buf) < MAX_LINE:
        chunk = conn.recv(4096)
        if not chunk:
            break
        buf += chunk
    return buf.split(b"\n", 1)[0]


class CtlServer:
    def __init__(self, path: Path, handler: Callable[[dict], dict]):
        self.path = Path(path)
        self.handler = handler
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self.path.exists():
            try:                         # 살아 있는 서버가 있으면 건드리지 않는다
                request(self.path, {"cmd": "ping"}, timeout=0.5)
                raise OSError(f"이미 다른 SOUND CLOCK이 {self.path}를 쓰고 있어요")
            except (OSError, ValueError) as e:
                if "이미" in str(e):
                    raise
                self.path.unlink(missing_ok=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            s.bind(str(self.path))
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)
        s.listen(4)
        s.settimeout(0.5)
        self._sock = s
        self._thread = threading.Thread(target=self._run, name="soundclock-ctl", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                try:
                    line = _read_line(conn)
                    msg = json.loads(line.decode("utf-8"))
                    if not isinstance(msg, dict):
                        raise ValueError("요청은 JSON 객체여야 해요")
                    reply = {"ok": True} if msg.get("cmd") == "ping" else self.handler(msg)
                except (ValueError, UnicodeDecodeError) as e:
                    reply = {"ok": False, "error": f"잘못된 요청: {e}"}
                except Exception as e:      # 처리 중 오류도 터미널에 알려 준다
                    reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
                try:
                    conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
                except OSError:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


def request(path: Path, msg: dict, timeout: float = 3.0) -> dict:
    """서버에 묻는다. 실행 중이 아니면 OSError."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(path))
        s.sendall((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        line = _read_line(s)
    return json.loads(line.decode("utf-8"))
