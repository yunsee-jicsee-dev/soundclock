"""Pi 4 ↔ 제로 에이전트 프로토콜 (zero/soundclock_zero.py와 같은 값을 쓴다).

TCP 47811: 한 줄에 JSON 하나 (UTF-8, 한 줄 64KiB까지).
  제로 → hello {id, host, model, paired, nonce, gpio, gpio_error, ver}
  Pi 4 → auth {nonce, mac=HMAC(token, "pi:"+제로nonce+":"+Pi4nonce), name}
         또는 pair {code, token(64 hex), nonce, name}  (6자리 코드로 짝 맺기)
  제로 → welcome {mac=HMAC(token, "zero:"+Pi4nonce+":"+제로nonce), pins, wifi_switch}
         또는 denied {why: auth·unpaired·code(left)·wait(secs)·token}
  그 뒤 Pi 4 → setup {pins, on_disconnect} · set {pin, level|angle} · ping · 요청 {op, id, …}
       제로 → setup_ok · pin · pulse · pin_error · status · wifi_switch · reply {id, ok, data|error} · bye
UDP 47812: 찾기. probe {app:"soundclock"} → here {id, host, model, paired, port, ver}
  IPv4 방송, IPv6 ff02::114 (링크 로컬 멀티캐스트).

에이전트 2.0 (hello에 caps·admin): 관리 요청(SIGNED_OPS)은 요청마다 sig를 붙인다.
  sig = HMAC(token, "req:" + 요청 JSON(sig 빼고, 키 정렬, 빈칸 없이) + ":" + 제로nonce + ":" + Pi4nonce)
  요청 id는 한 연결 안에서 늘 커져야 한다 (다시 보낸 요청은 거절). 제로 → job_done {jid, title, state, …}
  작업(job_start·job_poll·job_cancel·job_list), 패키지(apt_search·apt_upgradable·pip_list),
  서비스(svc_list·svc_info·svc_do), 로그(logs), SSH(ssh_info·ssh_set·ssh_key_add·ssh_key_del),
  파일(ls·file_get·file_put), 자체 업데이트(update_begin·update_chunk·update_commit), camera, speed, about.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets

PORT = 47811
DISCO_PORT = 47812
MCAST6 = "ff02::114"
APP = "soundclock"
AGENT_APP = "soundclock-zero"
MAX_LINE = 65536
PING_EVERY_S = 3.0
DEAD_AFTER_S = 10.0
CODE_LEN = 6

REQUEST_OPS = ("pinctrl", "i2c_scan", "onewire", "net", "wifi_scan", "wifi_connect", "wifi_confirm", "power",
               "unpair")
SIGNED_OPS = ("job_start", "job_poll", "job_cancel", "job_list", "apt_search", "apt_upgradable", "pip_list",
              "svc_list", "svc_info", "svc_do", "logs", "ssh_info", "ssh_set", "ssh_key_add", "ssh_key_del", "ls",
              "file_get", "file_put", "update_begin", "update_chunk", "update_commit", "camera", "speed", "about")
CHUNK = 32768                     # 파일·업데이트 조각 (base64로 한 줄 64KiB 안에 들어간다)


def new_token() -> str:
    return secrets.token_hex(32)


def new_nonce() -> str:
    return secrets.token_hex(16)


def auth_mac(token_hex: str, zero_nonce: str, pi_nonce: str) -> str:
    key = bytes.fromhex(token_hex)
    return hmac.new(key, b"pi:" + bytes.fromhex(zero_nonce) + b":" + bytes.fromhex(pi_nonce),
                    hashlib.sha256).hexdigest()


def welcome_mac(token_hex: str, zero_nonce: str, pi_nonce: str) -> str:
    key = bytes.fromhex(token_hex)
    return hmac.new(key, b"zero:" + bytes.fromhex(pi_nonce) + b":" + bytes.fromhex(zero_nonce),
                    hashlib.sha256).hexdigest()


def req_sig(token_hex: str, zero_nonce: str, pi_nonce: str, msg: dict) -> str:
    """관리 요청 서명 (제로 에이전트 2.0의 req_sig와 같다)."""
    body = json.dumps({k: v for k, v in msg.items() if k != "sig"}, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))
    return hmac.new(bytes.fromhex(token_hex), b"req:" + body.encode("utf-8") + b":" + bytes.fromhex(zero_nonce)
                    + b":" + bytes.fromhex(pi_nonce), hashlib.sha256).hexdigest()


def encode(msg: dict) -> bytes:
    return (json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class LineReader:
    """받은 바이트를 모아 줄마다 dict로. 너무 긴 줄·잘못된 JSON은 ValueError."""

    def __init__(self):
        self.buf = b""

    def feed(self, data: bytes) -> list[dict]:
        self.buf += data
        out = []
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if not line.strip():
                continue
            msg = json.loads(line.decode("utf-8"))
            if isinstance(msg, dict):
                out.append(msg)
        if len(self.buf) > MAX_LINE:
            raise ValueError("line too long")
        return out


def valid_code(code: str) -> bool:
    return isinstance(code, str) and len(code) == CODE_LEN and code.isdigit()
