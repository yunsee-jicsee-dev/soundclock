"""브로커 도우미: mosquitto 설치 스크립트(제로·Pi 4), 비밀번호, 브로커 찾기.

비밀번호는 명령줄에 절대 넣지 않는다: 0600 파일("soundclock:<비밀번호>")로 건네고,
스크립트가 mosquitto_passwd -U로 해시로 바꾼 뒤 /etc/mosquitto로 옮기고 원본은 지운다.
"""
from __future__ import annotations

import ipaddress
import os
import secrets
import socket
import tempfile
from concurrent.futures import ThreadPoolExecutor

from .mqtt import CONNACK, DISCONNECT, Reader, connect_packet, packet

USER = "soundclock"
PORT = 1883
PASSWD = "/etc/mosquitto/soundclock.passwd"
CONF = "/etc/mosquitto/conf.d/soundclock.conf"
ZERO_PW = "~/.soundclock-mqtt.pw"
ZERO_SH = "~/.soundclock-mqtt.sh"

# $1 = 비밀번호 파일 (끝나면 지운다). 출력의 "→" 줄은 작업 화면에 그대로 보인다.
SETUP_SCRIPT = r"""#!/bin/bash
# SOUND CLOCK: mosquitto(MQTT 브로커) 준비 — 사용자 soundclock, 익명 접속 막기
set -eu
pw="$1"
trap 'rm -f "$pw"' EXIT
trap 'echo "→ 실패했어요 (바로 위 줄을 봐 주세요)"' ERR
S="sudo -n"
if ! $S true 2>/dev/null; then
  echo "→ 실패했어요. 까닭: sudo가 비밀번호를 물어요 (Pi OS 첫 사용자는 원래 묻지 않아요)"
  exit 1
fi
APT="$S env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a apt-get -o DPkg::Lock::Timeout=120"
if ! command -v mosquitto_passwd >/dev/null 2>&1; then
  echo "→ mosquitto 설치"
  $APT update
  $APT -y -o APT::Status-Fd=1 -o Dpkg::Options::=--force-confold install mosquitto mosquitto-clients
fi
echo "→ 사용자 만들기 (soundclock)"
mosquitto_passwd -U "$pw"
$S install -m 0600 -o mosquitto -g mosquitto "$pw" /etc/mosquitto/soundclock.passwd
echo "→ 설정 쓰기 (/etc/mosquitto/conf.d/soundclock.conf)"
printf '%s\n' '# SOUND CLOCK' 'listener 1883' 'allow_anonymous false' \
  'password_file /etc/mosquitto/soundclock.passwd' | $S tee /etc/mosquitto/conf.d/soundclock.conf >/dev/null
echo "→ 다시 시작"
$S systemctl enable mosquitto
$S systemctl restart mosquitto
sleep 1
if ! systemctl is-active --quiet mosquitto; then
  echo "→ 실패했어요. 까닭: journalctl -u mosquitto -n 20"
  exit 1
fi
echo "→ 브로커가 준비됐어요 (포트 1883)"
"""


def new_password() -> str:
    """24자 (영문·숫자·_-): 키로 칠 일이 없다 (HA에는 화면을 보고 넣는다)."""
    return secrets.token_urlsafe(18)


def pw_line(password: str, user: str = USER) -> bytes:
    return f"{user}:{password}\n".encode()


def write_pw_file(password: str, folder: str | None = None) -> str:
    """Pi 4용: 나만 읽는 임시 파일에 'soundclock:<비밀번호>'를 쓴다 → 경로."""
    folder = folder or os.environ.get("XDG_RUNTIME_DIR") or None
    fd, path = tempfile.mkstemp(prefix="soundclock-mqtt-", suffix=".pw", dir=folder)
    with os.fdopen(fd, "wb") as f:
        f.write(pw_line(password))
    os.chmod(path, 0o600)
    return path


# ── 브로커 찾기 ───────────────────────────────────────────────────────

def probe(host: str, port: int = PORT, timeout: float = 0.4) -> str | None:
    """MQTT 브로커인지: "open"(익명 접속 됨) · "auth"(사용자·비밀번호 필요) · "mqtt"(다른 답) · None(아님)."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(max(timeout, 1.0))
            s.sendall(connect_packet("soundclock-probe", 10))
            rd = Reader(limit=64)
            pkts: list = []
            while not pkts:
                data = s.recv(64)
                if not data:
                    return None
                pkts = rd.feed(data)
            ptype, _, body = pkts[0]
            if ptype != CONNACK or len(body) < 2:
                return None
            if body[1] == 0:
                try:
                    s.sendall(packet(DISCONNECT, 0))
                except OSError:
                    pass
                return "open"
            return "auth" if body[1] in (4, 5) else "mqtt"
    except Exception:
        return None


def scan_hosts(ifaces, limit: int = 254) -> list[str]:
    """이 기기의 IPv4 망(최대 /24)에서 물어볼 주소들. ifaces: [(주소, 접두 길이)]."""
    out: list[str] = []
    for addr, plen in ifaces:
        try:
            ip = ipaddress.ip_address(addr)
            net = ipaddress.ip_network(f"{addr}/{max(int(plen), 24)}", strict=False)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local:
            continue
        for h in net.hosts():
            s = str(h)
            if s != addr and s not in out:
                out.append(s)
            if len(out) >= limit * 2:
                break
    return out


def find_brokers(first=(), ifaces=(), port: int = PORT, timeout: float = 0.35, workers: int = 48,
                 probe_fn=probe) -> list[tuple[str, str]]:
    """먼저 볼 이름들(first, 조금 더 기다린다)과 같은 망을 한꺼번에 묻는다.
    → [(주소, 종류)]: 먼저 볼 것이 앞, 그다음 망 순서. 같은 주소는 한 번."""
    firsts = list(dict.fromkeys(h for h in first if h))
    jobs = [(h, max(timeout, 0.8)) for h in firsts]
    jobs += [(h, timeout) for h in scan_hosts(ifaces) if h not in firsts]
    if not jobs:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as ex:
        kinds = list(ex.map(lambda j: probe_fn(j[0], port, j[1]), jobs))   # 이름 찾기(mDNS)가 느려도 함께 기다린다
    return [(h, k) for (h, _), k in zip(jobs, kinds) if k]
