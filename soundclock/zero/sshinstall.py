"""Pi 4 LCD에서 제로에 SSH로 들어가 에이전트를 설치(또는 다시 설치)하고 짝까지 맺는다.

push_to_zero.sh를 LCD로 옮긴 것: 연결 확인 → Pi 4 열쇠 넣기 → 파일 보내기 → install_zero.sh → 짝 맺기.

비밀번호는 디스크에 남기지 않는다. ssh는 SSH_ASKPASS(0700 임시 폴더의 작은 스크립트)가 환경 변수에서
읽어 주고, 제로의 sudo는 SUDO_ASKPASS로 같은 비밀번호를 쓴다 (Pi OS 첫 사용자처럼 묻지 않으면 안 쓴다).
처음 보는 제로의 호스트 열쇠는 받아들이고(accept-new) 따로 둔 known_hosts에 적는다. 열쇠가 바뀌었으면
멈추고, 화면에서 Enter로 "예전 열쇠 잊고 다시"를 할 수 있다.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import socket
import tarfile
import tempfile
import time
from pathlib import Path

from ..config import default_config_path
from ..net.cmd import run_cmd
from ..sysjob import HINTS, LocalJob

ROOT = Path(__file__).resolve().parents[2]
ZERO_DIR = ROOT / "zero"
AGENT_FILE = ZERO_DIR / "soundclock_zero.py"
FILES = ("soundclock_zero.py", "install_zero.sh", "uninstall_zero.sh")
REMOTE_DIR = "soundclock-zero-setup"            # push_to_zero.sh와 같은 곳
CODE_RE = re.compile(r"짝 맺기 코드: (\d{6})")
VER_RE = re.compile(r'^VERSION = "([^"]+)"', re.M)
HOST_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._:\-]{0,252}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_\-]{0,31}$")
PAIR_WAIT_S = 40.0                              # 설치가 에이전트를 다시 띄운 뒤 찾을 때까지 기다림

SSH_HINTS = (
    (("Permission denied",), "이름이나 비밀번호가 틀렸어요"),
    (("Could not resolve hostname", "Name or service not known"),
     "주소를 못 찾았어요 (이름.local 대신 IP로 해 봐요)"),
    (("Connection timed out", "No route to host", "Operation timed out"),
     "제로에 닿지 않아요 (전원·같은 네트워크인지 확인)"),
    (("Connection refused",), "제로에서 SSH가 꺼져 있어요 (Imager 설정 → 서비스 → SSH 켜기)"),
    (("REMOTE HOST IDENTIFICATION HAS CHANGED", "Host key verification failed"),
     "제로의 SSH 열쇠가 바뀌었어요 (SD를 새로 구웠나요?) · Enter = 예전 열쇠 잊고 다시"),
    (("incorrect password attempt", "Sorry, try again", "no askpass program"),
     "제로의 sudo 비밀번호가 틀렸거나 필요해요"),
)


def bundled_version(path: Path = AGENT_FILE) -> str:
    """이 Pi 4에 들어 있는 제로 에이전트 파일의 VERSION ("" = 없음)."""
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(16384)
    except OSError:
        return ""
    m = VER_RE.search(head)
    return m.group(1) if m else ""


def ver_tuple(s: str) -> tuple:
    out = []
    for part in str(s or "").split("."):
        m = re.match(r"\d+", part)
        out.append(int(m.group()) if m else 0)
    return tuple(out) if out else (0,)


def newer(a: str, b: str) -> bool:
    """a가 b보다 새 버전인지."""
    return ver_tuple(a) > ver_tuple(b)


def known_hosts_path() -> Path:
    return default_config_path().parent / "zero_known_hosts"


def pi_pubkey(run=run_cmd, home: Path | None = None, make: bool = True) -> tuple:
    """이 Pi 4의 SSH 공개 열쇠 한 줄. 없으면 ed25519로 만든다 (비밀번호 없는 열쇠, 이 사용자만 읽음)."""
    ssh = (home or Path.home()) / ".ssh"
    for name in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        try:
            text = (ssh / name).read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return True, text.splitlines()[0]
    if not make:
        return False, "이 Pi 4에 SSH 열쇠가 없어요"
    try:
        ssh.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as e:
        return False, f"~/.ssh를 못 만들었어요: {e.strerror or e}"[:80]
    key = ssh / "id_ed25519"
    code, out, err = run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                          f"soundclock@{socket.gethostname()}", "-f", str(key)], 30.0)
    if code != 0:
        return False, (err or out or "ssh-keygen이 실패했어요").strip().splitlines()[-1][:80]
    try:
        return True, (ssh / "id_ed25519.pub").read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        return False, "만든 열쇠를 못 읽었어요"


def bundle(files_dir: Path, names=FILES) -> bytes:
    """보낼 파일들을 tar 하나로 (ssh 한 번에 보낸다)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name in names:
            p = Path(files_dir) / name
            if not p.is_file():
                continue
            data = p.read_bytes()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def check_target(host: str, user: str) -> str:
    """주소·사용자 이름이 ssh에 넘겨도 되는 모양인지 ("" = 괜찮음)."""
    if not HOST_RE.match(host or ""):
        return "주소가 이상해요 (예: zero.local, 192.168.0.42)"
    if not USER_RE.match(user or ""):
        return "사용자 이름이 이상해요 (영문 소문자로 시작)"
    return ""


class SshInstall(LocalJob):
    """제로에 SSH로 설치하고 짝 맺기. 작업 보기 화면(ZJobView)이 줄과 진행을 보여 준다."""

    hints = SSH_HINTS + tuple(h for h in HINTS if "Network is unreachable" not in h[0])

    def __init__(self, zero, host: str, user: str, password: str = "", *, usb: bool = False,
                 files_dir: Path = ZERO_DIR, known_hosts: Path | None = None, home: Path | None = None,
                 forget: bool = False, pair: bool = True, popen=None, run=run_cmd, clock=time.monotonic,
                 sleep=time.sleep, start: bool = True):
        self.zero = zero
        self.host, self.user, self.password = host.strip(), user.strip(), password
        self.usb, self.files_dir, self.home, self.forget, self.do_pair = usb, Path(files_dir), home, forget, pair
        self.known_hosts = Path(known_hosts) if known_hosts else known_hosts_path()
        self.run_cmd, self.sleep = run, sleep
        self.code_found = ""
        self.paired = False
        self.key_changed = False
        self._tmp: str | None = None
        self._env: dict | None = None
        steps = [self._prep, self._check, self._key, self._send, self._install, self._pair]
        super().__init__(f"제로에 설치 · {self.user}@{self.host}"[:40], steps, popen=popen, clock=clock, start=start)

    # ── 도우미 ──
    def _ssh(self, remote: str) -> list:
        argv = ["ssh", "-o", "ConnectTimeout=10", "-o", f"UserKnownHostsFile={self.known_hosts}",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=15",
                "-o", "ServerAliveCountMax=4", "-o", "NumberOfPasswordPrompts=1", "-o", "LogLevel=ERROR"]
        if not self.password:
            argv += ["-o", "BatchMode=yes"]
        return argv + [f"{self.user}@{self.host}", remote]

    def feed(self, line: str) -> None:
        if "REMOTE HOST IDENTIFICATION HAS CHANGED" in line or "Host key verification failed" in line:
            self.key_changed = True
            self.retry_label = "예전 열쇠 잊고 다시"
        m = CODE_RE.search(line)
        if m:
            self.code_found = m.group(1)
        super().feed(line)

    # ── 단계 ──
    def _prep(self, job) -> bool:
        why = check_target(self.host, self.user)
        if why:
            self.add("→ " + why)
            return False
        if not (self.files_dir / "soundclock_zero.py").is_file() or not (self.files_dir / "install_zero.sh").is_file():
            self.add(f"→ 보낼 파일이 없어요: {self.files_dir}")
            return False
        env = dict(os.environ)
        if self.password:
            self._tmp = tempfile.mkdtemp(prefix="soundclock-ssh-")
            ask = Path(self._tmp) / "askpass"
            fd = os.open(str(ask), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
            with os.fdopen(fd, "w") as f:
                f.write('#!/bin/sh\nprintf \'%s\\n\' "$SOUNDCLOCK_SSH_PW"\n')
            env.update(SSH_ASKPASS=str(ask), SSH_ASKPASS_REQUIRE="force", SOUNDCLOCK_SSH_PW=self.password)
            env.setdefault("DISPLAY", ":0")
        self._env = env
        try:
            self.known_hosts.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if self.forget:
            self.phase = "예전 열쇠 잊기"
            self.sh(["ssh-keygen", "-R", self.host, "-f", str(self.known_hosts)])
        return True

    def _check(self, job) -> bool:
        self.phase = "연결 확인"
        self.progress = 0.05
        seen: list = []
        code = self.sh(self._ssh("echo SOUNDCLOCK-OK; tr -d '\\0' </proc/device-tree/model 2>/dev/null; echo; "
                                 "uname -m"), env=self._env, on_line=seen.append, show=f"ssh {self.user}@{self.host}")
        if code != 0 or "SOUNDCLOCK-OK" not in seen:
            if code == 255 and not any("→" in t for _, t in list(self.lines)[-3:]):
                self.add("→ SSH로 들어가지 못했어요 (주소·이름·비밀번호, 제로에서 SSH가 켜져 있는지)")
            return False
        return True

    def _key(self, job) -> bool:
        self.phase = "Pi 4 열쇠 넣기"
        self.progress = 0.15
        ok, key = pi_pubkey(self.run_cmd, self.home)
        if not ok:
            self.add(f"→ Pi 4 열쇠를 못 만들어서 건너뛰어요 ({key})")
            return True
        remote = ("umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && IFS= read -r k && "
                  "{ grep -qxF \"$k\" ~/.ssh/authorized_keys || printf '%s\\n' \"$k\" >> ~/.ssh/authorized_keys; } "
                  "&& echo '이 Pi 4의 열쇠를 넣었어요 (다음부터 비밀번호 없이)'")
        code = self.sh(self._ssh(remote), env=self._env, stdin=(key + "\n").encode(), show="Pi 4 열쇠 → ~/.ssh/authorized_keys")
        if code != 0:
            self.add("→ 열쇠는 못 넣었지만 계속해요")
        return True

    def _send(self, job) -> bool:
        self.phase = "파일 보내기"
        self.progress = 0.25
        blob = bundle(self.files_dir)
        remote = f"mkdir -p ~/{REMOTE_DIR} && tar -C ~/{REMOTE_DIR} -xf - && ls ~/{REMOTE_DIR}"
        code = self.sh(self._ssh(remote), env=self._env, stdin=blob,
                       show=f"파일 보내기 → ~/{REMOTE_DIR} ({len(blob) // 1024}KB)")
        return code == 0

    def _install(self, job) -> bool:
        self.phase = "설치"
        self.progress = 0.4
        args = "--yes " + ("--usb" if self.usb else "--no-usb")
        if self.password:
            remote = (r"umask 077; d=$(mktemp -d) || exit 1; IFS= read -r SC_PW; export SC_PW; "
                      r"""printf '%s\n' '#!/bin/sh' 'printf "%s\n" "$SC_PW"' > "$d/ap"; chmod 700 "$d/ap"; """
                      f'SUDO_ASKPASS="$d/ap" bash ~/{REMOTE_DIR}/install_zero.sh {args} </dev/null; '
                      r'rc=$?; rm -rf "$d"; exit $rc')
            stdin = (self.password + "\n").encode()
        else:
            remote = f"bash ~/{REMOTE_DIR}/install_zero.sh {args} </dev/null"
            stdin = None
        code = self.sh(self._ssh(remote), env=self._env, stdin=stdin, timeout=1800.0,
                       show=f"bash ~/{REMOTE_DIR}/install_zero.sh {args}")
        return code == 0

    def _pick(self, found: list):
        short = self.host.split(".")[0].lower()
        for f in found:
            if (f.host or "").lower() == short:
                return f
        for f in found:
            if any(r.host == self.host for r in f.routes):
                return f
        return found[0] if len(found) == 1 else None

    def _pair(self, job) -> bool:
        self.progress = 0.9
        if not self.code_found:
            self.add("→ 설치는 됐는데 짝 맺기 코드가 안 보여요 (제로 연결 → 찾기 · 짝 맺기)")
            return False
        z = self.zero
        if z is None or not self.do_pair:
            return True
        self.phase = "짝 맺기"
        self.add(f"$ 짝 맺기 (코드 {self.code_found})")
        deadline = self.clock() + PAIR_WAIT_S
        while not self.cancelled:
            f = self._pick(list(z.discover(timeout=2.0, targets=[self.host])))
            if f is not None:
                if f.paired and f.id == z.store.id and z.store.token:
                    z.kick()
                    self.add("이미 이 Pi 4와 짝이에요 · 곧 다시 붙어요")
                    self.paired = True
                    return True
                ok, res = z.pair(f, self.code_found)
                self.add(str(res))
                if ok:
                    self.paired = True
                    return True
                if "코드가 달라요" in str(res) or "잠겨" in str(res):
                    return False
            if self.clock() >= deadline:
                break
            self.sleep(2.0)
        self.add(f"→ 제로를 못 찾았어요. 제로 연결 → 찾기 · 짝 맺기에서 코드 {self.code_found}")
        return False

    def after(self) -> None:
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def retry(self):
        if not self.key_changed:
            return None
        return SshInstall(self.zero, self.host, self.user, self.password, usb=self.usb, files_dir=self.files_dir,
                          known_hosts=self.known_hosts, home=self.home, forget=True, pair=self.do_pair,
                          popen=self.popen, run=self.run_cmd, clock=self.clock, sleep=self.sleep)
