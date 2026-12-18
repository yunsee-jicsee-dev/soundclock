#!/usr/bin/env python3
"""SOUND CLOCK 제로 에이전트: 라즈베리파이 제로 2W를 Pi 4(SOUND CLOCK)의 "위성"으로 쓴다.

제로에서 서비스(soundclock-zero)로 돈다. Pi 4가 TCP로 붙어서 제로의 핀을 켜고 끄고, 입력 변화와
상태(온도·메모리·전압·Wi-Fi)를 받는다. 연결 길은 무엇이든 된다: USB 케이블(rpi-usb-gadget),
랜선, 같은 Wi-Fi.

- 파일 하나, 파이썬 표준 라이브러리 + gpiozero(없으면 핀만 빼고 돈다). 파이썬 3.9 이상.
- 짝 맺기: 처음 설치할 때 만든 6자리 코드를 Pi 4 LCD에 넣으면 Pi 4가 만든 비밀 열쇠(토큰)를
  받아 둔다. 그 뒤로는 서로 열쇠를 아는지 HMAC으로 확인한다 (열쇠는 다시 오가지 않는다).
  코드는 남아 있어서, Pi 4를 새로 깔아도 같은 코드로 다시 짝을 맺을 수 있다 (틀리면 잠깐 잠김).
- 찾기: UDP 47812에 "probe"가 오면 "here"로 답한다 (IPv4 방송, IPv6 링크 로컬 멀티캐스트).
- 프로토콜: 한 줄에 JSON 하나. 자세한 것은 Pi 4 쪽 soundclock/zero/proto.py.
- 2.0 관리 기능 (Pi 4 LCD에서): 원격 설치(apt·pip), 명령 실행(작업), 서비스·로그, SSH(켜기·열쇠·
  비밀번호 로그인), 파일, 카메라, 자체 업데이트(시험해 보고 바꾸고, 시작하자마자 멈추면 예전 것으로).
  관리 요청은 요청마다 HMAC 서명이 붙어야 한다. 제로에서 --admin off로 끌 수 있다.

명령:
  python3 soundclock_zero.py              # 서비스로 돌기
  python3 soundclock_zero.py --show-code  # 짝 맺기 코드 보기
  python3 soundclock_zero.py --new-code   # 코드 새로 만들기 (예전 코드는 못 씀)
  python3 soundclock_zero.py --unpair     # 짝 풀기 (Pi 4가 다시 코드로 맺어야 함)
  python3 soundclock_zero.py --fake       # GPIO 없이 시험
  python3 soundclock_zero.py --admin off  # 관리 기능 끄기 (on으로 다시 켜기)
  python3 soundclock_zero.py --self-test  # 이 파일이 제대로 도는지만 보기
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

VERSION = "2.1"
PORT = 47811
DISCO_PORT = 47812
MCAST6 = "ff02::114"              # IANA "실험용" 링크 로컬 그룹
MAX_LINE = 65536
AUTH_WAIT_S = 8.0
IDLE_S = 15.0                     # 짝 맺은 Pi 4에게서 이만큼 아무것도 안 오면 끊긴 것으로 본다
GRACE_S = 10.0                    # 끊긴 뒤 이만큼 다시 안 붙으면 "끊기면 끄기"를 한다
MAX_OUT = 1 << 20                 # 보낼 것이 이만큼 쌓이면 (Pi 4가 안 읽음) 끊는다
STATUS_EVERY_S = 2.0
NET_EVERY_S = 15.0
JOIN_EVERY_S = 10.0
PAIR_TRIES = 5
PAIR_LOCK_S = 60.0
ROLLBACK_S = 120.0                # Wi-Fi를 바꾼 뒤 Pi 4가 이 안에 다시 붙지 않으면 되돌린다
LOCKED = {0: "ID EEPROM", 1: "ID EEPROM"}
MODES = ("out", "pwm", "in", "count", "servo", "buzzer")
OUTPUTS = ("out", "pwm", "servo", "buzzer")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,15}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

log = logging.getLogger("soundclock-zero")


# ── 저장 (~/.config/soundclock-zero/agent.json, 권한 600) ─────────────────

def default_dir() -> Path:
    env = os.environ.get("SOUNDCLOCK_ZERO_DIR")
    if env:
        return Path(env)
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "soundclock-zero"


def new_code() -> str:
    return f"{secrets.randbelow(10 ** 6):06d}"


class Store:
    """에이전트 id, 짝 맺기 코드, 짝 맺은 Pi 4의 열쇠(토큰)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "agent.json"
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            self.data = {}
        changed = False
        if not re.match(r"^[0-9a-f]{16}$", str(self.data.get("id", ""))):
            self.data["id"] = secrets.token_hex(8)
            changed = True
        if not re.match(r"^\d{6}$", str(self.data.get("code", ""))):
            self.data["code"] = new_code()
            changed = True
        if self.data.get("token") is not None and not HEX64_RE.match(str(self.data["token"])):
            self.data["token"] = None
            changed = True
        if changed:
            self.save()

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.folder, 0o700)
        except OSError:
            pass
        tmp = self.path.with_name("agent.json.tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def code(self) -> str:
        return self.data["code"]

    @property
    def token(self):
        return self.data.get("token")

    @property
    def paired(self) -> bool:
        return bool(self.token)

    def pair(self, token: str, name: str) -> None:
        self.data["token"] = token
        self.data["paired_with"] = str(name)[:40]
        self.data["paired_at"] = int(time.time())
        self.save()

    def unpair(self) -> None:
        self.data["token"] = None
        self.data.pop("paired_with", None)
        self.save()

    def renew_code(self) -> str:
        self.data["code"] = new_code()
        self.save()
        return self.code

    @property
    def admin(self) -> bool:
        """관리 기능 (설치·명령·서비스·SSH·파일·업데이트). 기본 켬."""
        return self.data.get("admin", True) is not False

    def set_admin(self, on: bool) -> None:
        self.data["admin"] = bool(on)
        self.save()


def auth_mac(token_hex: str, zero_nonce: str, pi_nonce: str) -> str:
    """Pi 4 → 제로: 열쇠를 안다는 증명."""
    key = bytes.fromhex(token_hex)
    return hmac.new(key, b"pi:" + bytes.fromhex(zero_nonce) + b":" + bytes.fromhex(pi_nonce),
                    hashlib.sha256).hexdigest()


def welcome_mac(token_hex: str, zero_nonce: str, pi_nonce: str) -> str:
    """제로 → Pi 4: 제로도 같은 열쇠를 안다는 증명."""
    key = bytes.fromhex(token_hex)
    return hmac.new(key, b"zero:" + bytes.fromhex(pi_nonce) + b":" + bytes.fromhex(zero_nonce),
                    hashlib.sha256).hexdigest()


# ── GPIO (gpiozero) ───────────────────────────────────────────────────

def _pull_args(pull: str) -> dict:
    if pull == "up":
        return {"pull_up": True}
    if pull == "down":
        return {"pull_up": False}
    return {"pull_up": None, "active_state": True}


class _Out:
    def __init__(self, dev, pwm: bool):
        self.dev, self.pwm = dev, pwm

    def write(self, level: float) -> None:
        if self.pwm:
            self.dev.value = max(0.0, min(1.0, level))
        elif level >= 0.5:
            self.dev.on()
        else:
            self.dev.off()

    def write_angle(self, deg) -> None:
        pass

    def read(self) -> float:
        return float(self.dev.value or 0.0)

    def close(self) -> None:
        self.dev.close()


class _Tonal:
    def __init__(self, dev, tone_cls):
        self.dev, self.tone_cls, self.on = dev, tone_cls, False

    def write(self, level: float) -> None:
        self.on = level >= 0.5
        if self.on:
            self.dev.play(self.tone_cls(880.0))
        else:
            self.dev.stop()

    def write_angle(self, deg) -> None:
        pass

    def read(self) -> float:
        return 1.0 if self.on else 0.0

    def close(self) -> None:
        self.dev.close()


class _Servo:
    def __init__(self, dev):
        self.dev = dev

    def write(self, level: float) -> None:
        pass

    def write_angle(self, deg) -> None:
        if deg is None:
            self.dev.detach()
        else:
            self.dev.angle = deg

    def read(self) -> float:
        return 0.0 if self.dev.value is None else 1.0

    def close(self) -> None:
        self.dev.close()


class _In:
    def __init__(self, dev):
        self.dev = dev

    def write(self, level: float) -> None:
        pass

    def write_angle(self, deg) -> None:
        pass

    def read(self) -> float:
        return 1.0 if self.dev.is_active else 0.0

    def close(self) -> None:
        self.dev.close()


class Gpio:
    """gpiozero로 핀을 연다. gpiozero가 없거나 Pi가 아니면 ok=False (나머지 기능은 그대로)."""

    def __init__(self):
        self.ok, self.error = False, ""
        try:
            import gpiozero
            self.gz = gpiozero
            if gpiozero.Device.pin_factory is None:
                gpiozero.Device.pin_factory = gpiozero.Device._default_pin_factory()
            self.ok = True
        except Exception as e:     # gpiozero 없음, Pi가 아님, 권한 없음
            self.error = (str(e).splitlines()[0][:60] if str(e) else type(e).__name__)

    def open(self, s: dict, on_edge):
        if not self.ok:
            raise OSError("gpiozero를 쓸 수 없어요: " + self.error)
        gz = self.gz
        mode = s["mode"]
        level = float(s.get("level", 0.0))
        if mode == "out":
            return _Out(gz.DigitalOutputDevice(s["pin"], active_high=s["active_high"],
                                               initial_value=level >= 0.5), pwm=False)
        if mode == "pwm":
            return _Out(gz.PWMOutputDevice(s["pin"], active_high=s["active_high"], initial_value=level,
                                           frequency=500), pwm=True)
        if mode == "buzzer":
            if s["passive"]:
                dev = _Tonal(gz.TonalBuzzer(s["pin"]), gz.tones.Tone)
                if level >= 0.5:
                    dev.write(1.0)
                return dev
            return _Out(gz.Buzzer(s["pin"], active_high=s["active_high"], initial_value=level >= 0.5), pwm=False)
        if mode == "servo":
            dev = _Servo(gz.AngularServo(s["pin"], initial_angle=None, min_angle=-90, max_angle=90,
                                         min_pulse_width=s["min_us"] / 1e6, max_pulse_width=s["max_us"] / 1e6))
            if s.get("angle") is not None:
                dev.write_angle(float(s["angle"]))
            return dev
        if mode == "in":
            dev = gz.DigitalInputDevice(s["pin"], bounce_time=(s["bounce_ms"] / 1000) or None,
                                        **_pull_args(s["pull"]))
            dev.when_activated = lambda: on_edge(True)
            dev.when_deactivated = lambda: on_edge(False)
            return _In(dev)
        if mode == "count":
            dev = gz.DigitalInputDevice(s["pin"], bounce_time=None, **_pull_args(s["pull"]))
            active_is_high = s["pull"] != "up"
            want_high = s["edge"] in ("rising", "both")
            want_low = s["edge"] in ("falling", "both")
            if (want_high and active_is_high) or (want_low and not active_is_high):
                dev.when_activated = lambda: on_edge(True)
            if (want_high and not active_is_high) or (want_low and active_is_high):
                dev.when_deactivated = lambda: on_edge(False)
            return _In(dev)
        raise ValueError(mode)


class FakeDev:
    def __init__(self, s: dict, on_edge):
        self.spec, self.on_edge = s, on_edge
        self.level = float(s.get("level", 0.0)) if s["mode"] in OUTPUTS else 0.0
        self.angle = s.get("angle")
        self.closed = False

    def write(self, level: float) -> None:
        self.level = level

    def write_angle(self, deg) -> None:
        self.angle = deg

    def read(self) -> float:
        return self.level

    def close(self) -> None:
        self.closed = True


class FakeGpio:
    """시험용 (--fake, 테스트). drive(핀 번호, 활성)로 입력을 흉내 낸다."""

    def __init__(self, fail_pins=()):
        self.ok, self.error = True, ""
        self.fail_pins = set(fail_pins)
        self.devs: dict = {}

    def open(self, s: dict, on_edge):
        if s["pin"] in self.fail_pins:
            raise OSError(f"GPIO{s['pin']} busy")
        d = FakeDev(s, on_edge)
        self.devs[s["pin"]] = d
        return d

    def drive(self, pin: int, active: bool) -> None:
        d = self.devs[pin]
        d.level = 1.0 if active else 0.0
        d.on_edge(active)


_SPEC_DEFAULTS = {"active_high": True, "pull": "up", "bounce_ms": 30, "passive": True, "min_us": 500,
                  "max_us": 2500, "edge": "rising", "level": 0.0, "angle": None}


def check_spec(raw, used: dict, locked: dict) -> tuple:
    """Pi 4가 보낸 핀 하나 → (깨끗한 dict, None) 또는 (None, 까닭)."""
    if not isinstance(raw, dict):
        return None, "핀 설정이 표가 아니에요"
    name = raw.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        return None, f"이름이 잘못됐어요: {name!r}"
    pin = raw.get("pin")
    if not isinstance(pin, int) or isinstance(pin, bool) or not 2 <= pin <= 27:
        return None, f"{name}: 핀 번호는 2~27이에요"
    if pin in locked:
        return None, f"{name}: GPIO{pin}은 {locked[pin]}에 쓰여서 잠겨 있어요"
    if pin in used:
        return None, f"{name}: GPIO{pin}은 이미 '{used[pin]}'가 써요"
    mode = raw.get("mode")
    if mode not in MODES:
        return None, f"{name}: 모르는 모드 {mode!r}"
    s = dict(_SPEC_DEFAULTS)
    for k in _SPEC_DEFAULTS:
        if k in raw:
            s[k] = raw[k]
    s.update(name=name, pin=pin, mode=mode)
    try:
        s["level"] = max(0.0, min(1.0, float(s["level"])))
        s["bounce_ms"] = max(0, min(1000, int(s["bounce_ms"])))
        s["min_us"] = max(300, min(3000, int(s["min_us"])))
        s["max_us"] = max(300, min(3000, int(s["max_us"])))
        s["angle"] = None if s["angle"] is None else max(-90.0, min(90.0, float(s["angle"])))
    except (TypeError, ValueError):
        return None, f"{name}: 값이 잘못됐어요"
    s["active_high"] = bool(s["active_high"])
    s["passive"] = bool(s["passive"])
    if s["pull"] not in ("up", "down", "none"):
        s["pull"] = "up"
    if s["edge"] not in ("rising", "falling", "both"):
        s["edge"] = "rising"
    if s["min_us"] >= s["max_us"]:
        s["min_us"], s["max_us"] = 500, 2500
    used[pin] = name
    return s, None


class Pins:
    """Pi 4가 보낸 핀 목록을 열고 값을 바꾼다. 입력 변화는 queue로 (gpiozero 스레드 → 주 루프)."""

    def __init__(self, gpio, locked: dict | None = None):
        self.gpio = gpio
        self.locked = dict(LOCKED)
        self.locked.update(locked or {})
        self.lock = threading.Lock()
        self.specs: dict = {}
        self.devs: dict = {}
        self.levels: dict = {}
        self.angles: dict = {}
        self.errors: dict = {}
        self.counts: dict = {}
        self.queue: deque = deque()

    def _edge(self, name: str, mode: str):
        def cb(active: bool) -> None:
            if mode == "count":
                with self.lock:
                    self.counts[name] = self.counts.get(name, 0) + 1
            else:
                self.queue.append((name, bool(active)))
        return cb

    def _close(self, name: str) -> None:
        dev = self.devs.pop(name, None)
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass

    def setup(self, raw_list) -> tuple:
        """핀 목록을 맞춘다. (핀별 {"level","error"}, 경고들)."""
        warns, used, want = [], {}, {}
        for raw in list(raw_list or [])[:40]:
            s, why = check_spec(raw, used, self.locked)
            if s is None:
                warns.append(why)
            else:
                want[s["name"]] = s
        with self.lock:
            for name in list(self.devs):
                old = self.specs.get(name)
                new = want.get(name)
                same = new is not None and old is not None and all(
                    old.get(k) == new.get(k) for k in ("pin", "mode", "active_high", "pull", "bounce_ms",
                                                       "passive", "min_us", "max_us", "edge"))
                if not same:
                    self._close(name)
                    self.specs.pop(name, None)
            self.errors = {}
            for name, s in want.items():
                if name in self.devs:              # 그대로 둔 핀: 원하는 값만 맞춘다
                    self.specs[name] = s
                    if s["mode"] in OUTPUTS:
                        self._write(name, s["level"], s["angle"])
                    continue
                try:
                    dev = self.gpio.open(s, self._edge(name, s["mode"]))
                except Exception as e:
                    self.errors[name] = (str(e).splitlines()[0][:50] if str(e) else type(e).__name__)
                    continue
                self.devs[name] = dev
                self.specs[name] = s
                if s["mode"] in OUTPUTS:
                    self.levels[name] = s["level"] if s["mode"] != "servo" else (0.0 if s["angle"] is None else 1.0)
                    self.angles[name] = s["angle"]
                else:
                    try:
                        self.levels[name] = 1.0 if dev.read() >= 0.5 else 0.0
                    except Exception:
                        self.levels[name] = 0.0
            for name in list(self.levels):
                if name not in self.devs:
                    self.levels.pop(name, None)
                    self.angles.pop(name, None)
            result = {n: {"level": self.levels.get(n, 0.0), "error": self.errors.get(n, "")}
                      for n in want}
        return result, warns

    def _write(self, name: str, level, angle) -> None:
        s, dev = self.specs[name], self.devs[name]
        if s["mode"] == "servo":
            dev.write_angle(angle)
            self.angles[name] = angle
            self.levels[name] = 0.0 if angle is None else 1.0
        else:
            lv = max(0.0, min(1.0, float(level)))
            dev.write(lv)
            self.levels[name] = lv

    def set(self, name: str, level=None, angle=None, servo_off: bool = False) -> str | None:
        with self.lock:
            s = self.specs.get(name)
            if s is None or name not in self.devs:
                return f"'{name}' 핀이 열려 있지 않아요" + (f" ({self.errors[name]})" if name in self.errors else "")
            if s["mode"] not in OUTPUTS:
                return "입력 핀은 바꿀 수 없어요"
            try:
                if s["mode"] == "servo":
                    self._write(name, 0.0, None if servo_off else angle)
                else:
                    self._write(name, 0.0 if level is None else level, None)
            except Exception as e:
                return str(e).splitlines()[0][:50] if str(e) else type(e).__name__
        return None

    def all_off(self) -> list:
        """출력을 모두 끈다. 바뀐 핀 이름 목록."""
        changed = []
        with self.lock:
            for name, s in self.specs.items():
                if s["mode"] not in OUTPUTS or name not in self.devs:
                    continue
                try:
                    if s["mode"] == "servo":
                        if self.angles.get(name) is not None:
                            self._write(name, 0.0, None)
                            changed.append(name)
                    elif self.levels.get(name, 0.0) > 0:
                        self._write(name, 0.0, None)
                        changed.append(name)
                except Exception:
                    pass
        return changed

    def take_counts(self) -> dict:
        with self.lock:
            out, self.counts = {k: v for k, v in self.counts.items() if v}, {}
        return out

    def take_inputs(self) -> list:
        out = []
        while self.queue:
            name, active = self.queue.popleft()
            with self.lock:
                if name not in self.devs:
                    continue
                lv = 1.0 if active else 0.0
                if self.levels.get(name) == lv:
                    continue
                self.levels[name] = lv
            out.append((name, active))
        return out

    def snapshot(self) -> dict:
        with self.lock:
            return {n: {"level": self.levels.get(n, 0.0), "angle": self.angles.get(n)} for n in self.devs}

    def close(self) -> None:
        self.all_off()
        with self.lock:
            for name in list(self.devs):
                self._close(name)
            self.specs.clear()


# ── 명령 실행 도우미 ─────────────────────────────────────────────────

def run_cmd(argv: list, timeout: float = 10.0) -> tuple:
    """(돌아온 코드, 출력, 오류 글). 명령이 없으면 코드 127."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"{argv[0]}이(가) 없어요"
    except subprocess.TimeoutExpired:
        return 124, "", "시간이 너무 걸려요"
    except OSError as e:
        return 126, "", str(e)


def _perm_error(err: str) -> bool:
    e = err.lower()
    return "not authorized" in e or "permission" in e or "insufficient privileges" in e or "권한" in err


def run_nm(run, argv: list, timeout: float = 15.0) -> tuple:
    """nmcli를 그대로, 권한이 없으면 sudo -n으로 한 번 더."""
    code, out, err = run(argv, timeout)
    if code != 0 and _perm_error(err):
        code, out, err = run(["sudo", "-n"] + argv, timeout)
    return code, out, err


def split_t(line: str) -> list:
    """nmcli -t 한 줄 → 칸들 (\\: 와 \\\\ 풀기)."""
    out, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def _read(path: str, default: str = "") -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return default


class SysInfo:
    """제로 상태 (2초마다 Pi 4로). /proc·/sys만 읽어서 가볍다."""

    def __init__(self, root: str = "", run=run_cmd):
        self.root = root
        self.run = run
        self._cpu_prev = None
        self.throttled = None
        self._thr_at = 0.0
        self._core_prev: dict = {}
        self._disk_prev = None          # (시각, 읽은 섹터, 쓴 섹터, 바쁜 ms)
        self._net_prev = None           # (시각, {이름: (받은, 보낸)})

    def p(self, path: str) -> str:
        return self.root + path

    def model(self) -> str:
        return _read(self.p("/proc/device-tree/model")).replace("\x00", "").strip() or "Linux"

    def temp(self):
        t = _read(self.p("/sys/class/thermal/thermal_zone0/temp")).strip()
        try:
            return round(int(t) / 1000.0, 1)
        except ValueError:
            return None

    def cpu(self):
        line = _read(self.p("/proc/stat")).splitlines()[:1]
        if not line or not line[0].startswith("cpu "):
            return None
        vals = [int(x) for x in line[0].split()[1:]]
        idle, total = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)
        prev, self._cpu_prev = self._cpu_prev, (idle, total)
        if prev is None or total <= prev[1]:
            return None
        return round(100.0 * (1.0 - (idle - prev[0]) / (total - prev[1])), 1)

    def mem(self):
        info = {}
        for line in _read(self.p("/proc/meminfo")).splitlines():
            k, _, v = line.partition(":")
            if v.strip():
                try:
                    info[k] = int(v.split()[0])
                except ValueError:
                    pass
        total, avail = info.get("MemTotal"), info.get("MemAvailable")
        if not total or avail is None:
            return None
        return [round((total - avail) / 1024), round(total / 1024)]

    def uptime(self):
        try:
            return int(float(_read(self.p("/proc/uptime")).split()[0]))
        except (ValueError, IndexError):
            return None

    def load(self):
        try:
            return float(_read(self.p("/proc/loadavg")).split()[0])
        except (ValueError, IndexError):
            return None

    def get_throttled(self, now: float):
        """전압 부족·과열 비트 (10초에 한 번만 읽는다)."""
        if now - self._thr_at < 10.0 and self._thr_at:
            return self.throttled
        self._thr_at = now
        raw = _read(self.p("/sys/devices/platform/soc/soc:firmware/get_throttled")).strip()
        if not raw and not self.root:
            code, out, _ = self.run(["vcgencmd", "get_throttled"], 2.0)
            raw = out.strip().partition("=")[2] if code == 0 else ""
        try:
            self.throttled = int(raw, 16) if raw else None
        except ValueError:
            self.throttled = None
        return self.throttled

    # ── 성능 창 (2.1): 코어별 CPU·클럭·메모리·디스크·네트워크·프로세스 ──
    def perf(self, now: float) -> dict:
        out: dict = {}
        cores = self.cores()
        if cores:
            out["cores"] = cores
        cur = _read(self.p("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")).strip()
        top = _read(self.p("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq")).strip()
        if cur.isdigit():
            out["mhz"] = int(cur) // 1000
            if top.isdigit():
                out["max_mhz"] = int(top) // 1000
        mem = self.mem_detail()
        if mem:
            out["mem"] = mem
        disk = self.disk(now)
        if disk:
            out["disk"] = disk
        net = self.net_rates(now)
        if net is not None:
            out["net"] = net
        la = _read(self.p("/proc/loadavg")).split()
        if len(la) >= 4 and "/" in la[3]:
            try:
                out["threads"] = int(la[3].split("/")[1])
            except ValueError:
                pass
        try:
            out["procs"] = sum(1 for n in os.listdir(self.p("/proc")) if n.isdigit())
        except OSError:
            pass
        return out

    def cores(self):
        """코어마다 CPU % (지난번 읽은 뒤로). 처음 한 번은 None."""
        cur = {}
        for line in _read(self.p("/proc/stat")).splitlines():
            if line.startswith("cpu") and line[3:4].isdigit():
                name, *vals = line.split()
                try:
                    v = [int(x) for x in vals]
                except ValueError:
                    continue
                if len(v) >= 4:
                    cur[name] = (v[3] + (v[4] if len(v) > 4 else 0), sum(v))
        prev, self._core_prev = self._core_prev, cur
        if not prev or not cur:
            return None
        out = []
        for name in sorted(cur, key=lambda n: int(n[3:]))[:16]:
            a, b = prev.get(name), cur[name]
            if a is None or b[1] <= a[1]:
                out.append(0.0)
            else:
                out.append(round(max(0.0, min(100.0, 100.0 * (1.0 - (b[0] - a[0]) / (b[1] - a[1])))), 1))
        return out

    def mem_detail(self):
        info = {}
        for line in _read(self.p("/proc/meminfo")).splitlines():
            k, _, v = line.partition(":")
            if v.strip():
                try:
                    info[k] = int(v.split()[0])
                except ValueError:
                    pass
        if not info.get("MemTotal") or "MemAvailable" not in info:
            return None
        mb = lambda k: round(info.get(k, 0) / 1024)          # noqa: E731
        return {"total": mb("MemTotal"), "avail": mb("MemAvailable"),
                "cached": mb("Cached") + mb("Buffers"), "swap": [mb("SwapTotal") - mb("SwapFree"), mb("SwapTotal")]}

    def disk(self, now: float):
        """/ 의 크기(GB)와 SD 카드 읽기·쓰기 속도(바이트/초)·바쁜 시간(%)."""
        out = {}
        try:
            st = os.statvfs(self.p("/") if self.root else "/")
            total = st.f_blocks * st.f_frsize
            out["total"] = round(total / 1e9, 1)
            out["used"] = round((total - st.f_bfree * st.f_frsize) / 1e9, 1)
        except OSError:
            pass
        rows = {}
        for line in _read(self.p("/proc/diskstats")).splitlines():
            f = line.split()
            if len(f) >= 13:
                rows[f[2]] = f
        name = next((n for n in ("mmcblk0", "sda", "nvme0n1") if n in rows), "")
        if name:
            f = rows[name]
            try:
                cur = (now, int(f[5]), int(f[9]), int(f[12]))
            except ValueError:
                cur = None
            prev, self._disk_prev = self._disk_prev, cur
            if cur is not None and prev is not None and cur[0] > prev[0]:
                dt = cur[0] - prev[0]
                out["r"] = max(0, int((cur[1] - prev[1]) * 512 / dt))
                out["w"] = max(0, int((cur[2] - prev[2]) * 512 / dt))
                out["busy"] = round(max(0.0, min(100.0, (cur[3] - prev[3]) / (dt * 10.0))), 1)
            out["dev"] = name
        return out or None

    def net_rates(self, now: float):
        """인터페이스마다 [받기, 보내기] 바이트/초 (lo 빼고)."""
        cur = {}
        for line in _read(self.p("/proc/net/dev")).splitlines()[2:]:
            name, _, rest = line.partition(":")
            name, f = name.strip(), rest.split()
            if name and name != "lo" and len(f) >= 9:
                try:
                    cur[name] = (int(f[0]), int(f[8]))
                except ValueError:
                    continue
        prev, self._net_prev = self._net_prev, (now, cur)
        if prev is None or now <= prev[0]:
            return None
        dt = now - prev[0]
        out = {}
        for name in sorted(cur)[:6]:
            a = prev[1].get(name)
            if a is not None:
                out[name] = [max(0, int((cur[name][0] - a[0]) / dt)), max(0, int((cur[name][1] - a[1]) / dt))]
        return out

    def wifi(self):
        """/proc/net/wireless: (인터페이스, 품질 0~70, dBm)."""
        for line in _read(self.p("/proc/net/wireless")).splitlines()[2:]:
            name, _, rest = line.partition(":")
            parts = rest.split()
            if len(parts) >= 3:
                try:
                    return {"if": name.strip(), "q": int(float(parts[1])), "dbm": int(float(parts[2]))}
                except ValueError:
                    continue
        return None


def ip_json(run, args: list) -> list:
    code, out, _ = run(["ip", "-j"] + args, 3.0)
    if code != 0:
        return []
    try:
        d = json.loads(out or "[]")
        return d if isinstance(d, list) else []
    except ValueError:
        return []


def net_info(run) -> dict:
    """제로의 네트워크: 인터페이스·주소·기본 경로·NetworkManager 연결·Wi-Fi."""
    ifs = []
    for it in ip_json(run, ["addr", "show"]):
        name = it.get("ifname", "")
        if not name or name == "lo" or it.get("master"):     # 브리지 안쪽 (usbrndis0·usbecm0)은 빼고
            continue
        addrs = [f"{a.get('local')}/{a.get('prefixlen')}" for a in it.get("addr_info", [])
                 if a.get("family") == "inet" or (a.get("family") == "inet6" and a.get("scope") == "global")]
        ifs.append({"if": name, "up": "UP" in it.get("flags", []) and "LOWER_UP" in it.get("flags", []),
                    "mac": it.get("address", ""), "addrs": addrs})
    routes = [{"dev": r.get("dev", ""), "via": r.get("gateway", "")} for r in ip_json(run, ["route", "show", "default"])]
    conns = {}
    code, out, _ = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"], 5.0)
    if code == 0:
        for line in out.splitlines():
            f = split_t(line)
            if len(f) >= 4:
                conns[f[0]] = {"type": f[1], "state": f[2], "conn": f[3]}
    for it in ifs:
        c = conns.get(it["if"])
        if c:
            it.update(conn=c["conn"], state=c["state"], type=c["type"])
        if it["if"] == "usb0" and c:
            it["gadget"] = "client" if "client" in c["conn"].lower() else (
                "shared" if "shared" in c["conn"].lower() else "")
    wifi = None
    code, out, _ = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,CHAN,SECURITY", "device", "wifi", "list",
                        "--rescan", "no"], 8.0)
    if code == 0:
        for line in out.splitlines():
            f = split_t(line)
            if len(f) >= 5 and f[0] == "*":
                wifi = {"ssid": f[1], "signal": int(f[2]) if f[2].isdigit() else None, "chan": f[3],
                        "security": f[4]}
                break
    return {"ifs": ifs, "routes": routes, "wifi": wifi, "nm": code != 127}


def wifi_scan(run) -> tuple:
    code, out, err = run_nm(run, ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,CHAN", "device", "wifi",
                                  "list", "--rescan", "yes"], 20.0)
    if code != 0:
        return None, err or "Wi-Fi 목록을 못 읽었어요"
    best = {}
    for line in out.splitlines():
        f = split_t(line)
        if len(f) < 5 or not f[1]:
            continue
        sig = int(f[2]) if f[2].isdigit() else 0
        ap = {"ssid": f[1], "signal": sig, "security": f[3], "chan": f[4], "in_use": f[0] == "*"}
        old = best.get(f[1])
        if old is None or sig > old["signal"] or ap["in_use"]:
            ap["in_use"] = ap["in_use"] or bool(old and old["in_use"])
            best[f[1]] = ap
    return sorted(best.values(), key=lambda a: (not a["in_use"], -a["signal"]))[:20], None


def active_wifi_conn(run) -> str:
    code, out, _ = run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"], 5.0)
    if code != 0:
        return ""
    for line in out.splitlines():
        f = split_t(line)
        if len(f) >= 3 and f[1] in ("802-11-wireless", "wifi"):
            return f[0]
    return ""


def saved_conns(run) -> set:
    code, out, _ = run(["nmcli", "-t", "-f", "NAME", "connection", "show"], 5.0)
    return {split_t(x)[0] for x in out.splitlines()} if code == 0 else set()


# ── I2C · 1-Wire ─────────────────────────────────────────────────────

I2C_SLAVE = 0x0703


def i2c_scan(bus: int = 1, dev_root: str = "/dev") -> tuple:
    """i2cdetect -r처럼 0x03~0x77을 읽어 본다 (읽기 1바이트).
    ({"found": [주소], "busy": [커널 드라이버가 쓰는 주소]}, 오류)."""
    path = f"{dev_root}/i2c-{bus}"
    if not os.path.exists(path):
        return None, "I2C가 꺼져 있어요 (raspi-config → Interface → I2C)"
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError as e:
        return None, f"I2C를 열지 못했어요: {e.strerror or e}"
    found, busy = [], []
    try:
        import errno
        import fcntl
        for addr in range(0x03, 0x78):
            try:
                fcntl.ioctl(fd, I2C_SLAVE, addr)
            except OSError as e:
                if e.errno == errno.EBUSY:
                    busy.append(addr)
                continue
            try:
                os.read(fd, 1)
                found.append(addr)
            except OSError:
                continue
    finally:
        os.close(fd)
    return {"found": found, "busy": busy}, None


def onewire(root: str = "/sys/bus/w1/devices") -> tuple:
    try:
        names = sorted(n for n in os.listdir(root) if re.match(r"^[0-9a-f]{2}-", n))
    except OSError:
        return None, "1-Wire가 꺼져 있어요 (raspi-config → Interface → 1-Wire)"
    out = []
    for n in names:
        if not n.startswith("28-"):
            continue
        t = _read(f"{root}/{n}/temperature").strip()
        c = None
        if t.lstrip("-").isdigit():
            c = int(t) / 1000.0
        else:
            raw = _read(f"{root}/{n}/w1_slave")
            m = re.search(r"t=(-?\d+)", raw)
            if "YES" in raw and m:
                c = int(m.group(1)) / 1000.0
        out.append({"id": n, "c": None if c is None else round(c, 2)})
    return out, None


# ── 관리 (2.0): 작업·패키지·서비스·로그·SSH·파일·자체 업데이트·카메라 ─────────────
#
# 2.0에서 더한 요청은 모두 서명이 있어야 한다: HMAC(열쇠, "req:" + 요청 내용(sig 빼고 키 정렬) + 이 연결의
# nonce 둘). 요청 번호(id)는 한 연결 안에서 늘 커져야 해서, 엿들은 요청을 다시 보내도 안 된다.
# 제로에서 --admin off로 끄면 읽기(목록·상태·로그)만 되고, 바꾸는 일(설치·명령·서비스·SSH·파일·업데이트)은 막힌다.

CAPS = ("sign", "jobs", "pkg", "svc", "logs", "ssh", "files", "update", "camera", "speed", "about", "perf")
SIGNED_OPS = ("job_start", "job_poll", "job_cancel", "job_list", "apt_search", "apt_upgradable", "pip_list",
              "svc_list", "svc_info", "svc_do", "logs", "ssh_info", "ssh_set", "ssh_key_add", "ssh_key_del", "ls",
              "file_get", "file_put", "update_begin", "update_chunk", "update_commit", "camera", "speed", "about")
ADMIN_OPS = ("job_start", "job_cancel", "svc_do", "ssh_set", "ssh_key_add", "ssh_key_del", "ls", "file_get",
             "file_put", "update_begin", "update_chunk", "update_commit", "camera")
QUICK_OPS = ("job_start", "job_poll", "job_cancel", "job_list", "update_begin", "update_chunk", "file_put", "speed")
ADMIN_OFF = "제로에서 관리 기능을 꺼 뒀어요 (켜기: soundclock_zero.py --admin on)"
MAX_JOBS = 2
KEEP_JOBS = 12
JOB_LINES = 500
POLL_LINES = 60
CHUNK = 32768
MAX_PUT = 16 << 20
MAX_AGENT_SIZE = 2 << 20
CAM_INLINE = 40000
BOOT_OK_S = 30.0                  # 새 에이전트가 이만큼 멈추지 않고 돌면 "잘 뜸"
BOOT_FAILS = 3                    # 잘 뜨기 전에 이만큼 거듭 멈추면 예전 에이전트(.bak)로 되돌린다
PROTECTED_UNITS = {"soundclock-zero.service", "dbus.service", "systemd-journald.service",
                   "systemd-logind.service", "systemd-udevd.service", "NetworkManager.service"}
SVC_ACTIONS = ("start", "stop", "restart", "enable", "disable")
LOG_WHAT = {"warn": ["-b", "-p", "warning"], "all": ["-b"], "kernel": ["-b", "-k"],
            "agent": ["-u", "soundclock-zero"], "ssh": ["-u", "ssh", "-u", "sshd"]}
APT_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,62}$")
PIP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,79}(\[[A-Za-z0-9,._\-]{1,40}\])?"
                    r"((==|>=|<=|~=|!=|>|<)[A-Za-z0-9.*+!\-]{1,30})?$")
UNIT_RE = re.compile(r"^[A-Za-z0-9@._:\-]{1,80}\.service$")
SSHKEY_RE = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)|sk-ssh-ed25519@openssh\.com|"
                       r"sk-ecdsa-sha2-nistp256@openssh\.com) ([A-Za-z0-9+/]+={0,3})( [ -~]{0,100})?$")
SSHD_DROPIN = "/etc/ssh/sshd_config.d/01-soundclock.conf"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
APT_ENV = ["env", "DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=a", "APT_LISTCHANGES_FRONTEND=none"]
APT_LOCK = ["-o", "DPkg::Lock::Timeout=120"]
APT_OPTS = ["-y", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"] + APT_LOCK + [
    "-o", "APT::Status-Fd=1"]
SUDO_HINT = "제로에서 sudo가 비밀번호를 물어요 (Raspberry Pi OS 첫 사용자는 원래 묻지 않아요)"
HINTS = (
    (("a password is required", "a terminal is required"), SUDO_HINT),
    (("Could not get lock", "is held by process"), "다른 설치가 돌고 있어요 (잠시 뒤에 다시)"),
    (("dpkg was interrupted",), "'설치 고치기'를 먼저 해요"),
    (("Temporary failure resolving", "Could not resolve", "Network is unreachable",
      "Failed to establish a new connection"), "제로가 인터넷에 닿지 않아요"),
    (("No space left on device",), "제로 저장 공간이 모자라요"),
    (("Unable to locate package", "No matching distribution found"), "그런 패키지가 없어요 (이름을 확인해요)"),
    (("ensurepip is not available",), "apt로 python3-venv를 먼저 설치해요"),
)


def req_sig(token_hex: str, zero_nonce: str, pi_nonce: str, msg: dict) -> str:
    """관리 요청 서명: 요청 내용(sig 빼고, 키 정렬) + 이 연결의 nonce 둘."""
    body = json.dumps({k: v for k, v in msg.items() if k != "sig"}, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))
    return hmac.new(bytes.fromhex(token_hex), b"req:" + body.encode("utf-8") + b":" + bytes.fromhex(zero_nonce)
                    + b":" + bytes.fromhex(pi_nonce), hashlib.sha256).hexdigest()


def venv_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "soundclock-zero" / "venv"


def pretty(argv: list) -> str:
    """작업 줄에 보일 명령 (sudo·env·-o 옵션은 뺀다)."""
    if argv[:2] == ["bash", "-lc"] and len(argv) > 2:
        return argv[2][:200]
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a == "-o":
            skip = True
        elif a not in ("sudo", "-n", "env", "-y") and not re.match(r"^[A-Z_]+=", a):
            out.append(a)
    if out[1:3] == ["-m", "pip"]:
        out = ["pip"] + [a for a in out[3:] if not a.startswith("--") and a != "off"]
    elif out[1:3] == ["-m", "venv"]:
        out = ["python3 -m venv", Path(out[-1]).name]
    return " ".join(out)[:200]


class Job:
    """오래 걸리는 명령 (설치·업그레이드·사용자 명령). 단계(argv 목록)를 차례로 돌리고 출력을 줄마다 모은다.
    프로세스는 새 세션으로 띄워서, 멈출 때 자식까지 한꺼번에 끈다."""

    def __init__(self, jid: str, kind: str, title: str, steps: list, *, popen=None, clock=time.monotonic,
                 env: dict | None = None, timeout: float = 3600.0):
        self.jid, self.kind, self.title = jid, kind, title
        self.steps = steps
        self.popen = popen or subprocess.Popen
        self.clock = clock
        self.env = env
        self.timeout = timeout
        self.state = "running"                 # running · done · failed · cancelled
        self.code: int | None = None
        self.lines: deque = deque(maxlen=JOB_LINES)
        self.seq = 0
        self.progress: float | None = None
        self.phase = ""
        self.started = clock()
        self.ended: float | None = None
        self.proc = None
        self.cancelled = False
        self.timed_out = False
        self._hinted: set = set()
        self._lock = threading.Lock()

    def add(self, text: str) -> None:
        with self._lock:
            self.seq += 1
            self.lines.append((self.seq, text[:300]))

    def feed(self, line: str) -> None:
        """출력 한 줄. apt의 상태 줄(pmstatus·dlstatus)은 진행률로만 쓴다."""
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
        for i, (needles, hint) in enumerate(HINTS):
            if i not in self._hinted and any(n in line for n in needles):
                self._hinted.add(i)
                self.add("→ " + hint)

    def run(self) -> None:
        code = 0
        try:
            for argv in self.steps:
                if self.cancelled:
                    break
                self.add("$ " + pretty(argv))
                try:
                    p = self.popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   start_new_session=True, env=self.env, text=True, errors="replace", bufsize=1)
                except FileNotFoundError:
                    self.add(f"{argv[0]}이(가) 없어요")
                    code = 127
                    break
                except OSError as e:
                    self.add(str(e)[:120])
                    code = 126
                    break
                self.proc = p
                killer = threading.Timer(self.timeout, self._too_long)
                killer.daemon = True
                killer.start()
                try:
                    for line in p.stdout:
                        self.feed(line)
                    code = p.wait()
                finally:
                    killer.cancel()
                    self.proc = None
                if code != 0:
                    break
        except Exception as e:                   # 작업 하나가 에이전트를 멈추지 않게
            self.add(f"{type(e).__name__}: {e}"[:120])
            code = 1
        self.code = code
        if self.timed_out:
            self.add("→ 시간이 너무 걸려서 멈췄어요")
        self.state = "cancelled" if self.cancelled else ("done" if code == 0 else "failed")
        if self.state == "done":
            self.progress = 1.0
        self.ended = self.clock()

    def _too_long(self) -> None:
        self.timed_out = True
        self.cancel()

    def cancel(self) -> None:
        self.cancelled = True
        p = self.proc
        if p is None or p.poll() is not None:
            return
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

    def poll(self, since: int) -> dict:
        with self._lock:
            new = [[s, t] for s, t in self.lines if s > since][:POLL_LINES]
            nxt = new[-1][0] if new else since
            more = bool(new) and nxt < self.seq
        end = self.ended if self.ended is not None else self.clock()
        return {"jid": self.jid, "kind": self.kind, "title": self.title, "state": self.state, "code": self.code,
                "lines": new, "next": nxt, "more": more, "progress": self.progress, "phase": self.phase,
                "secs": int(end - self.started)}

    def brief(self) -> dict:
        with self._lock:
            tail = [t for _, t in list(self.lines)[-2:]]
        end = self.ended if self.ended is not None else self.clock()
        return {"jid": self.jid, "kind": self.kind, "title": self.title, "state": self.state, "code": self.code,
                "progress": self.progress, "secs": int(end - self.started), "tail": tail}


def _names(raw, rx, limit: int = 8) -> list:
    if isinstance(raw, str):
        raw = raw.split()
    if not isinstance(raw, list) or not 1 <= len(raw) <= limit:
        raise ValueError(f"이름은 1~{limit}개예요")
    out = []
    for n in raw:
        n = str(n).strip()
        if not rx.match(n):
            raise ValueError(f"이름이 잘못됐어요: {n[:30]}")
        out.append(n)
    return out


def apt_lists_old(root: str = "/var/lib/apt/lists", max_age: float = 86400.0) -> bool:
    try:
        ages = [time.time() - e.stat().st_mtime for e in os.scandir(root) if e.name.endswith("Packages")]
    except OSError:
        return True
    return not ages or min(ages) > max_age


def job_steps(kind: str, msg: dict, *, lists_old=apt_lists_old) -> dict:
    """{title, steps, env, timeout}. 틀리면 ValueError."""
    sudo_apt = ["sudo", "-n"] + APT_ENV + ["apt-get"]
    if kind == "sh":
        cmd = msg.get("cmd")
        if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 500 or "\x00" in cmd:
            raise ValueError("명령이 비었거나 너무 길어요")
        env = dict(os.environ, PYTHONUNBUFFERED="1", TERM="dumb")
        vbin = venv_dir() / "bin"
        if vbin.is_dir():
            env["PATH"] = f"{vbin}:{env.get('PATH', '/usr/bin:/bin')}"
            env["VIRTUAL_ENV"] = str(vbin.parent)
        try:
            timeout = max(5.0, min(float(msg.get("limit", 600)), 3600.0))       # 초 (최대 1시간)
        except (TypeError, ValueError):
            timeout = 600.0
        title = msg.get("title")                                                # 작업 이름 (없으면 명령)
        if not isinstance(title, str) or not title.strip():
            title = cmd
        return {"title": title.strip()[:40], "steps": [["bash", "-lc", cmd]], "env": env, "timeout": timeout}
    if kind == "apt":
        act = msg.get("action")
        update = sudo_apt + APT_LOCK + ["update"]
        if act == "update":
            title, steps = "apt update", [update]
        elif act == "upgrade":
            title, steps = "시스템 업그레이드", [update, sudo_apt + APT_OPTS + ["full-upgrade"]]
        elif act == "autoremove":
            title, steps = "안 쓰는 패키지 정리", [sudo_apt + APT_OPTS + ["autoremove", "--purge"]]
        elif act == "fix":
            title = "설치 고치기"
            steps = [["sudo", "-n"] + APT_ENV + ["dpkg", "--configure", "-a"], sudo_apt + APT_OPTS + ["-f", "install"]]
        elif act in ("install", "remove"):
            pkgs = _names(msg.get("pkgs"), APT_RE)
            steps = [update] if act == "install" and lists_old() else []
            steps.append(sudo_apt + APT_OPTS + [act] + pkgs)
            title = ("설치 " if act == "install" else "지우기 ") + " ".join(pkgs)
        else:
            raise ValueError("apt: update·upgrade·autoremove·fix·install·remove 중 하나예요")
        return {"title": title[:40], "steps": steps, "env": None, "timeout": 3600.0}
    if kind == "pip":
        act = msg.get("action")
        venv = venv_dir()
        pip = [str(venv / "bin" / "python"), "-m", "pip", "--disable-pip-version-check"]
        steps = []
        if not (venv / "bin" / "python").exists():
            steps.append([sys.executable, "-m", "venv", "--system-site-packages", str(venv)])
        if act == "install":
            pkgs = _names(msg.get("pkgs"), PIP_RE)
            steps.append(pip + ["install", "--progress-bar", "off", "--no-input"] + pkgs)
            title = "pip " + " ".join(pkgs)
        elif act == "uninstall":
            pkgs = _names(msg.get("pkgs"), PIP_RE)
            steps.append(pip + ["uninstall", "-y"] + pkgs)
            title = "pip 지우기 " + " ".join(pkgs)
        elif act == "upgrade_pip":
            steps.append(pip + ["install", "--upgrade", "--progress-bar", "off", "--no-input", "pip"])
            title = "pip 업그레이드"
        else:
            raise ValueError("pip: install·uninstall·upgrade_pip 중 하나예요")
        return {"title": title[:40], "steps": steps, "env": dict(os.environ, PIP_NO_INPUT="1"), "timeout": 1800.0}
    raise ValueError(f"모르는 작업: {kind}")


def _installed(run, names: list) -> dict:
    if not names:
        return {}
    code, out, _ = run(["dpkg-query", "-W", "-f=${Package}\t${Status}\t${Version}\n"] + names, 10.0)
    got = {}
    for line in out.splitlines():
        p = line.split("\t")
        if len(p) == 3 and p[1].endswith(" installed"):
            got[p[0]] = p[2]
    return got


def apt_search(run, q, names=None) -> tuple:
    """찾기 (q) 또는 정해 둔 이름들(names)의 설치 상태. items: [이름, 설명, 설치된 버전 또는 ""]."""
    if names is not None:
        try:
            names = _names(names, APT_RE, 60)
        except ValueError as e:
            return None, str(e)
        inst = _installed(run, names)
        return {"items": [[n, "", inst.get(n, "")] for n in names], "total": len(names)}, None
    q = str(q or "").strip().lower()
    if not re.match(r"^[a-z0-9+.\-]{2,40}$", q):
        return None, "찾을 말은 영문 소문자·숫자 2~40자예요"
    code, out, err = run(["apt-cache", "search", "--names-only", q], 20.0)
    if code != 0:
        return None, (err or "찾지 못했어요")[-80:]
    items = []
    for line in out.splitlines():
        name, _, desc = line.partition(" - ")
        if name.strip():
            items.append([name.strip(), desc.strip()[:60]])
    total = len(items)
    items.sort(key=lambda x: (x[0] != q, not x[0].startswith(q), len(x[0]), x[0]))
    items = items[:60]
    inst = _installed(run, [x[0] for x in items])
    return {"items": [[n, d, inst.get(n, "")] for n, d in items], "total": total}, None


def apt_upgradable(run, lists_old=apt_lists_old) -> tuple:
    code, out, err = run(["apt", "list", "--upgradable"], 30.0)
    if code != 0:
        return None, (err or "목록을 못 읽었어요")[-80:]
    names = [line.split("/", 1)[0] for line in out.splitlines() if "/" in line and "upgradable" in line]
    return {"count": len(names), "names": names[:60], "old": lists_old()}, None


def pip_list(run) -> tuple:
    py = venv_dir() / "bin" / "python"
    if not py.exists():
        return {"venv": False, "path": str(venv_dir()), "items": []}, None
    code, out, err = run([str(py), "-m", "pip", "--disable-pip-version-check", "list", "--format=json",
                          "--local"], 30.0)
    if code != 0:
        return None, (err or "pip을 못 읽었어요")[-80:]
    try:
        items = [[d["name"], d["version"]] for d in json.loads(out or "[]")]
    except (ValueError, KeyError, TypeError):
        items = []
    return {"venv": True, "path": str(venv_dir()), "items": items[:200]}, None


def svc_list(run) -> tuple:
    code, out, err = run(["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--no-pager",
                          "--plain"], 15.0)
    if code != 0 and not out:
        return None, (err or "systemctl을 못 읽었어요")[-80:]
    units: dict = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4 or not parts[0].endswith(".service") or parts[1] == "not-found":
            continue
        units[parts[0]] = [parts[0], parts[2], parts[3], "", (parts[4] if len(parts) > 4 else "")[:50]]
    code, out, _ = run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"], 15.0)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0].endswith(".service"):
            continue
        if parts[0] in units:
            units[parts[0]][3] = parts[1]
        elif "@" not in parts[0] and parts[1] in ("enabled", "disabled"):
            units[parts[0]] = [parts[0], "inactive", "dead", parts[1], ""]
    rank = {"failed": 0, "active": 1, "activating": 1, "deactivating": 1, "reloading": 1}

    def key(u):
        return (rank.get(u[1], 2), 0 if u[3] == "enabled" else 1, u[0])
    lst = sorted(units.values(), key=key)
    return {"units": lst[:200], "failed": sum(1 for u in lst if u[1] == "failed")}, None


def journal(run, args: list, n: int = 80) -> list:
    argv = ["journalctl", "--no-pager", "-q", "-o", "short-iso", "-n", str(max(5, min(int(n), 300)))] + args
    code, out, err = run(argv, 20.0)
    blob = (out + err).lower()
    if code != 0 or "insufficient permissions" in blob or "not seeing messages" in blob:
        code2, out2, _ = run(["sudo", "-n"] + argv, 20.0)
        if code2 == 0:
            out = out2
    return [line[:240] for line in out.splitlines() if line.strip() and not line.startswith("-- ")]


def svc_info(run, unit) -> tuple:
    unit = str(unit)
    if not UNIT_RE.match(unit):
        return None, "서비스 이름이 잘못됐어요"
    code, out, err = run(["systemctl", "show", unit, "--no-pager", "-p",
                          "Id,Description,ActiveState,SubState,UnitFileState,MainPID,ActiveEnterTimestamp,"
                          "MemoryCurrent,NRestarts,FragmentPath"], 10.0)
    if code != 0:
        return None, (err or "못 읽었어요")[-80:]
    d = {}
    for line in out.splitlines():
        k, _, val = line.partition("=")
        d[k] = val
    mem = d.get("MemoryCurrent", "")
    return {"unit": unit, "desc": d.get("Description", "")[:80], "active": d.get("ActiveState", ""),
            "sub": d.get("SubState", ""), "enabled": d.get("UnitFileState", ""), "pid": d.get("MainPID", "0"),
            "since": d.get("ActiveEnterTimestamp", "")[:30], "mem": int(mem) if mem.isdigit() else None,
            "restarts": d.get("NRestarts", ""), "path": d.get("FragmentPath", "")[:80],
            "protected": unit in PROTECTED_UNITS, "log": journal(run, ["-u", unit], 25)}, None


def _last_err(err: str, out: str = "") -> str:
    e = (err or out or "").strip()
    if "password is required" in e or "terminal is required" in e:
        return SUDO_HINT
    return e.splitlines()[-1][-80:] if e else "실패했어요"


def svc_do(run, unit, action) -> tuple:
    unit = str(unit)
    if not UNIT_RE.match(unit):
        return None, "서비스 이름이 잘못됐어요"
    if action not in SVC_ACTIONS:
        return None, "start·stop·restart·enable·disable 중 하나예요"
    if unit in PROTECTED_UNITS and action in ("stop", "disable", "restart"):
        return None, "이 서비스를 멈추면 제로가 망가지거나 연결이 끊겨서 여기서는 못 해요"
    code, out, err = run(["sudo", "-n", "systemctl", action, unit], 60.0)
    if code != 0:
        return None, _last_err(err, out)
    return svc_info(run, unit)


def key_blob_ok(kind: str, b64: str) -> bool:
    """공개 열쇠 base64 안의 첫 칸이 열쇠 종류와 같은지 (SSH 형식: 길이 4바이트 + 이름)."""
    try:
        raw = base64.b64decode(b64.encode(), validate=True)
    except (ValueError, TypeError):
        return False
    if len(raw) < 20:
        return False
    n = struct.unpack(">I", raw[:4])[0]
    return raw[4:4 + n] == kind.encode()


def key_fp(b64: str) -> str:
    try:
        raw = base64.b64decode(b64.encode(), validate=True)
    except (ValueError, TypeError):
        return ""
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def ssh_keys(home: Path) -> list:
    out = []
    for line in _read(str(home / ".ssh" / "authorized_keys")).splitlines():
        m = SSHKEY_RE.match(line.strip())
        if m:
            out.append({"type": m.group(1), "comment": (m.group(3) or "").strip()[:40], "fp": key_fp(m.group(2))})
    return out


_LOGIN_RE = re.compile(r"^(\S+) \S+ \S+: (Accepted|Failed) (\S+) for (invalid user )?(\S+) from (\S+)")


def ssh_info(run, home: Path) -> tuple:
    active = run(["systemctl", "is-active", "ssh"], 5.0)[1].strip()
    enabled = run(["systemctl", "is-enabled", "ssh"], 5.0)[1].strip()
    fp = ""
    for kt in ("ed25519", "ecdsa", "rsa"):
        code, out, _ = run(["ssh-keygen", "-lf", f"/etc/ssh/ssh_host_{kt}_key.pub"], 5.0)
        if code == 0 and len(out.split()) > 1:
            fp = f"{out.split()[1]} ({kt.upper()})"
            break
    pw = None
    code, out, _ = run(["sudo", "-n", "sshd", "-T"], 10.0)
    if code == 0:
        for line in out.splitlines():
            if line.lower().startswith("passwordauthentication "):
                pw = line.split()[1].lower() == "yes"
    logins = []
    for line in journal(run, LOG_WHAT["ssh"], 300):
        m = _LOGIN_RE.match(line)
        if m:
            logins.append({"t": m.group(1)[:19], "ok": m.group(2) == "Accepted", "how": m.group(3)[:12],
                           "user": m.group(5)[:20], "from": m.group(6)[:45]})
    return {"active": active == "active", "enabled": enabled == "enabled", "state": active or "?",
            "host_fp": fp, "pw": pw, "keys": ssh_keys(home), "logins": logins[-12:],
            "failed": sum(1 for x in logins if not x["ok"]), "user": home.name}, None


def ssh_set(run, home: Path, msg: dict) -> tuple:
    if "on" in msg:
        on = bool(msg.get("on"))
        code, out, err = run(["sudo", "-n", "systemctl", "enable" if on else "disable", "--now", "ssh"], 30.0)
        if code != 0:
            return None, _last_err(err, out)
    if "pw" in msg:
        pw = bool(msg.get("pw"))
        if not pw and not ssh_keys(home):
            return None, "SSH 열쇠가 하나도 없어서 비밀번호 로그인을 끌 수 없어요"
        if pw:
            code, out, err = run(["sudo", "-n", "rm", "-f", SSHD_DROPIN], 10.0)
        else:
            code, out, err = run(["sudo", "-n", "sh", "-c", "printf '%s\\n' '# SOUND CLOCK: password login off' "
                                  "'PasswordAuthentication no' 'KbdInteractiveAuthentication no' > " + SSHD_DROPIN],
                                 10.0)
        if code != 0:
            return None, _last_err(err, out)
        code, out, err = run(["sudo", "-n", "sshd", "-t"], 10.0)
        if code != 0:
            run(["sudo", "-n", "rm", "-f", SSHD_DROPIN], 10.0)
            return None, "SSH 설정 시험에 실패해서 되돌렸어요: " + _last_err(err, out)
        run(["sudo", "-n", "systemctl", "reload", "ssh"], 15.0)
    return ssh_info(run, home)


def ssh_key_add(home: Path, key) -> tuple:
    key = str(key or "").strip()
    m = SSHKEY_RE.match(key)
    if not m or not key_blob_ok(m.group(1), m.group(2)):
        return None, "SSH 공개 열쇠 모양이 아니에요"
    path = home / ".ssh" / "authorized_keys"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    old = _read(str(path))
    if any(m.group(2) in line.split() for line in old.splitlines()):
        return {"added": False, "fp": key_fp(m.group(2)), "keys": ssh_keys(home)}, None
    with open(path, "a", encoding="utf-8") as f:
        if old and not old.endswith("\n"):
            f.write("\n")
        f.write(key + "\n")
    os.chmod(path, 0o600)
    return {"added": True, "fp": key_fp(m.group(2)), "keys": ssh_keys(home)}, None


def ssh_key_del(home: Path, fp) -> tuple:
    path = home / ".ssh" / "authorized_keys"
    keep, gone = [], 0
    for line in _read(str(path)).splitlines():
        m = SSHKEY_RE.match(line.strip())
        if m and key_fp(m.group(2)) == fp:
            gone += 1
            continue
        keep.append(line)
    if not gone:
        return None, "그 열쇠가 없어요"
    tmp = path.with_name("authorized_keys.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(keep) + ("\n" if keep else ""))
    os.replace(tmp, path)
    return {"removed": gone, "keys": ssh_keys(home)}, None


def _in_roots(path: Path, roots) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for r in roots:
        try:
            rp.relative_to(Path(r).resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def _abs(path, home: Path):
    s = str(path or "")
    if s == "~" or s.startswith("~/"):
        s = str(home) + s[1:]
    p = Path(s)
    return p if p.is_absolute() else None


def list_dir(path, home: Path) -> tuple:
    p = _abs(path or "~", home)
    if p is None:
        return None, "절대 경로를 써요"
    ents = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    isdir = e.is_dir()
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                ents.append([e.name, isdir, 0 if isdir else st.st_size, int(st.st_mtime)])
    except OSError as e:
        return None, (e.strerror or "못 열었어요")[:60]
    ents.sort(key=lambda x: (not x[1], x[0].startswith("."), x[0].lower()))
    return {"path": str(p), "items": ents[:300], "total": len(ents)}, None


def file_get(path, offset, n, home: Path) -> tuple:
    p = _abs(path, home)
    if p is None:
        return None, "절대 경로를 써요"
    try:
        off = max(0, int(offset or 0))
        size = p.stat().st_size
        with open(p, "rb") as f:
            f.seek(off)
            data = f.read(max(1, min(int(n or CHUNK), CHUNK)))
    except (OSError, ValueError, TypeError) as e:
        return None, (getattr(e, "strerror", None) or "못 읽었어요")[:60]
    return {"path": str(p), "size": size, "offset": off, "data": base64.b64encode(data).decode(),
            "eof": off + len(data) >= size}, None


def file_put(msg: dict, home: Path) -> tuple:
    p = _abs(msg.get("path"), home)
    if p is None or not _in_roots(p.parent, (home, "/tmp")):
        return None, "보낼 수 있는 곳은 집 폴더와 /tmp예요"
    part = p.with_name(p.name + ".part")
    try:
        off = int(msg.get("offset", 0))
        data = base64.b64decode(str(msg.get("data") or "").encode(), validate=True)
        if off + len(data) > MAX_PUT:
            return None, "파일이 너무 커요 (16MB까지)"
        if off == 0:
            p.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(str(part), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        elif not part.exists():
            return None, "조각 순서가 맞지 않아요"
        if part.stat().st_size != off:
            return None, "조각 순서가 맞지 않아요"
        with open(part, "ab") as f:
            f.write(data)
        if msg.get("final"):
            h = hashlib.sha256()
            with open(part, "rb") as f:
                for blk in iter(lambda: f.read(65536), b""):
                    h.update(blk)
            sha = msg.get("sha")
            if sha and h.hexdigest() != sha:
                part.unlink()
                return None, "받은 파일이 깨졌어요 (sha256)"
            os.replace(part, p)
            mode = msg.get("mode")
            os.chmod(p, mode if mode in (0o600, 0o644, 0o700, 0o755) else 0o644)
            return {"path": str(p), "size": p.stat().st_size, "done": True}, None
        return {"path": str(p), "got": part.stat().st_size, "done": False}, None
    except (OSError, ValueError, TypeError) as e:
        return None, (getattr(e, "strerror", None) or str(e) or "못 썼어요")[:60]


def camera_shot(run, w, h, path: str = "/tmp/soundclock-zero-cam.jpg") -> tuple:
    try:
        w = max(64, min(int(w), 2592))
        h = max(48, min(int(h), 1944))
    except (TypeError, ValueError):
        w, h = 320, 240
    for exe in ("rpicam-still", "libcamera-still"):
        code, out, err = run([exe, "-n", "-t", "800", "--width", str(w), "--height", str(h), "-q", "80",
                              "-o", path], 30.0)
        if code == 127:
            continue
        if code != 0:
            blob = (err + out).lower()
            if "no cameras" in blob or "no camera" in blob:
                return None, "카메라가 없어요 (선 방향·꽂힘 확인)"
            return None, _last_err(err, out)
        try:
            size = os.path.getsize(path)
        except OSError:
            return None, "사진 파일이 없어요"
        d = {"path": path, "size": size, "w": w, "h": h}
        if size <= CAM_INLINE:
            with open(path, "rb") as f:
                d["data"] = base64.b64encode(f.read()).decode()
        return d, None
    return None, "rpicam-still이 없어요 (apt 패키지 rpicam-apps)"


def file_sha(path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, TypeError):
        return ""


def about_info(run, store, sysinfo, jobs_running: int, me=None) -> tuple:
    import platform
    osr = {}
    for line in _read(sysinfo.p("/etc/os-release")).splitlines():
        k, _, val = line.partition("=")
        osr[k] = val.strip().strip('"')
    try:
        du = shutil.disk_usage("/")
        disk = [du.total, du.free]
    except OSError:
        disk = None
    return {"ver": VERSION, "os": osr.get("PRETTY_NAME", "")[:60], "kernel": platform.release()[:40],
            "py": platform.python_version(), "disk": disk, "rr": os.path.exists(sysinfo.p("/run/reboot-required")),
            "sudo": run(["sudo", "-n", "true"], 5.0)[0] == 0, "admin": store.admin,
            "venv": (venv_dir() / "bin" / "python").exists(), "jobs": jobs_running, "caps": list(CAPS),
            "sha": file_sha(me) if me is not None else ""}, None


# ── 자체 업데이트 안전장치 ──

def _write_boot(f: Path, d: dict) -> None:
    """통째로 바꾼다 (임시 파일 → os.replace): 읽는 쪽이나 전원이 꺼진 뒤에 반쯤 쓴 파일이 보이지 않게."""
    tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def boot_guard(me: Path, folder: Path, execv=os.execv) -> bool:
    """새 에이전트가 "잘 뜸" 전에 거듭 멈추면 (systemd가 다시 띄움) 예전 에이전트(.bak)로 되돌린다.
    한 번 잘 뜬 버전은 되돌리지 않는다. 되돌렸으면 True (execv가 돌아오면)."""
    f = folder / "boot.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    if d.get("ver") != VERSION:
        d = {"ver": VERSION, "fails": 0, "proven": False}
    if not d.get("proven"):
        if d.get("phase") == "starting":
            d["fails"] = int(d.get("fails", 0)) + 1
        bak = me.with_name(me.name + ".bak")
        if d["fails"] >= BOOT_FAILS and bak.exists():
            log.error("에이전트 %s가 시작하자마자 %d번 멈춰서 예전 에이전트로 되돌려요", VERSION, d["fails"])
            os.replace(bak, me)
            _write_boot(f, {"ver": "", "rolled_back": VERSION})
            execv(sys.executable, [sys.executable, str(me)] + sys.argv[1:])
            return True
    d["phase"] = "starting"
    _write_boot(f, d)
    return False


def boot_ok(folder: Path) -> None:
    _write_boot(folder / "boot.json", {"ver": VERSION, "phase": "ok", "fails": 0, "proven": True})


def boot_clean(folder: Path) -> None:
    """멈추라고 해서 멈춤 (시작하다 멈춘 것으로 세지 않는다)."""
    f = folder / "boot.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(d, dict) and d.get("ver") == VERSION and d.get("phase") == "starting":
        d["phase"] = "clean"
        _write_boot(f, d)


def self_test() -> int:
    """자체 업데이트 전에 새 파일로 돌려 본다: 만들고, 소켓 열고, 몇 번 돌고, 닫는다."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d))
        agent = Agent(store, FakeGpio(), port=0, disco_port=0, bind="127.0.0.1",
                      run=lambda argv, timeout=10.0: (127, "", ""), sysinfo=SysInfo(root=d), home=Path(d))
        agent.open_sockets()
        try:
            for _ in range(3):
                agent.step(0.01)
            job_steps("sh", {"cmd": "true"})
            req_sig("00" * 32, "00" * 16, "00" * 16, {"op": "ping", "id": 1})
        finally:
            agent.pins.close()
            agent.close_sockets()
    print(f"ok {VERSION}")
    return 0


# ── 연결 하나 ────────────────────────────────────────────────────────

class Conn:
    def __init__(self, sock, addr, now: float):
        self.sock, self.addr = sock, addr
        self.buf = b""
        self.out = b""
        self.authed = False
        self.nonce = secrets.token_hex(16)
        self.deadline = now + AUTH_WAIT_S
        self.last_rx = now
        self.name = ""
        self.closing_at = None
        self.pi_nonce = ""                     # 인증 때 Pi 4가 준 nonce (관리 요청 서명에 쓴다)
        self.last_sig_id = 0                   # 서명된 요청 번호는 늘 커져야 한다

    def send(self, msg: dict) -> None:
        self.out += (json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

    def flush(self) -> bool:
        """보낼 것을 보낸다. 연결이 끊겼으면 False."""
        while self.out:
            try:
                n = self.sock.send(self.out)
            except BlockingIOError:
                return True
            except OSError:
                return False
            if n <= 0:
                return False
            self.out = self.out[n:]
        return True

    def peer(self) -> str:
        a = self.addr
        return str(a[0]) if isinstance(a, tuple) and a else str(a)


# ── 에이전트 ─────────────────────────────────────────────────────────

class Agent:
    def __init__(self, store: Store, gpio, *, port: int = PORT, disco_port: int = DISCO_PORT, bind: str = "",
                 run=run_cmd, sysinfo: SysInfo | None = None, clock=time.monotonic, locked=None,
                 power=None, home: Path | None = None, popen=None, me: Path | None = None,
                 boot_dir: Path | None = None):
        self.store, self.gpio = store, gpio
        self.port, self.disco_port, self.bind = port, disco_port, bind
        self.run = run
        self.sys = sysinfo or SysInfo(run=run)
        self.clock = clock
        self.pins = Pins(gpio, locked)
        self.power = power or self._power
        self.conns: list = []
        self.ctrl: Conn | None = None          # 짝 맺은 Pi 4 (하나만)
        self.on_disconnect = "keep"
        self.lost_at = None                    # Pi 4가 끊긴 때 (끊기면 끄기 대기)
        self.listeners: list = []
        self.udp: list = []
        self.joined: set = set()
        self.wake_r, self.wake_w = socket.socketpair()
        self.wake_r.setblocking(False)
        self.outbox: deque = deque()           # 일꾼 스레드 → 주 루프 (conn, msg) 또는 함수
        self.workers = threading.Semaphore(3)
        self.stop_evt = threading.Event()
        self.pair_fail = 0
        self.pair_lock_until = 0.0
        self.lock_level = 0
        self.next_status = 0.0
        self.next_pulse = 0.0
        self.next_join = 0.0
        self.next_net = 0.0
        self.net_cache: dict = {}
        self.wifi_switch: dict | None = None   # {"state","ssid","prev","new","deadline","made"}
        self.started = clock()
        self.model = self.sys.model()
        self.host = socket.gethostname()
        self.home = Path(home) if home is not None else Path.home()
        self.popen = popen
        self.me = me                           # 이 에이전트 파일 (자체 업데이트)
        self.boot_dir = boot_dir               # boot.json 폴더 (None이면 안전장치 없음)
        self.boot_marked = False
        self.jobs: dict = {}                   # jid → Job (넣은 차례)
        self.job_n = 0
        self.upd: dict | None = None           # 받는 중인 새 에이전트

    # 소켓
    def open_sockets(self) -> None:
        self.listeners = []
        s = None
        try:
            s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            s.bind((self.bind or "::", self.port))
            s.listen(4)
            s.setblocking(False)
            self.listeners.append(s)
        except OSError:
            if s is not None:
                s.close()
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((self.bind or "0.0.0.0", self.port))
            s.listen(4)
            s.setblocking(False)
            self.listeners.append(s)
        self.port = self.listeners[0].getsockname()[1]
        self.udp = []
        u4 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        u4.bind(("0.0.0.0", self.disco_port))
        u4.setblocking(False)
        self.udp.append(u4)
        self.disco_port = u4.getsockname()[1]
        try:
            u6 = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            u6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            u6.bind(("::", self.disco_port))
            u6.setblocking(False)
            self.udp.append(u6)
            self._join_groups()
        except OSError:
            pass

    def _join_groups(self) -> None:
        """모든 인터페이스에서 ff02::114에 들어간다 (USB 연결이 새로 생기면 다음 번에)."""
        u6 = next((u for u in self.udp if u.family == socket.AF_INET6), None)
        if u6 is None:
            return
        try:
            idx = [i for i, n in socket.if_nameindex() if n != "lo"]
        except OSError:
            return
        group = socket.inet_pton(socket.AF_INET6, MCAST6)
        for i in idx:
            if i in self.joined:
                continue
            try:
                u6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, group + struct.pack("@I", i))
                self.joined.add(i)
            except OSError:
                pass
        self.joined &= set(idx)

    def close_sockets(self) -> None:
        for s in self.listeners + self.udp + [c.sock for c in self.conns]:
            try:
                s.close()
            except OSError:
                pass
        self.conns, self.ctrl = [], None

    # 보내기
    def post(self, item) -> None:
        """일꾼 스레드에서: 주 루프가 처리할 것 (함수)을 넣고 깨운다."""
        self.outbox.append(item)
        try:
            self.wake_w.send(b"!")
        except OSError:
            pass

    def to_ctrl(self, msg: dict) -> None:
        if self.ctrl is not None:
            self.ctrl.send(msg)

    def hello(self, c: Conn) -> dict:
        return {"op": "hello", "app": "soundclock-zero", "v": 1, "ver": VERSION, "id": self.store.id,
                "host": self.host, "model": self.model, "paired": self.store.paired, "nonce": c.nonce,
                "gpio": bool(self.gpio.ok), "gpio_error": getattr(self.gpio, "error", ""),
                "caps": list(CAPS), "admin": self.store.admin}

    # 찾기
    def _disco(self, u) -> None:
        for _ in range(16):
            try:
                data, addr = u.recvfrom(2048)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            try:
                msg = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(msg, dict) or msg.get("op") != "probe" or msg.get("app") != "soundclock":
                continue
            reply = {"op": "here", "app": "soundclock-zero", "v": 1, "id": self.store.id, "host": self.host,
                     "model": self.model, "paired": self.store.paired, "port": self.port, "ver": VERSION}
            try:
                u.sendto(json.dumps(reply, separators=(",", ":")).encode("utf-8"), addr)
            except OSError:
                pass

    # 받기
    def _accept(self, ls, now: float) -> None:
        try:
            sock, addr = ls.accept()
        except OSError:
            return
        sock.setblocking(False)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        if len(self.conns) >= 8:                    # 너무 많은 연결: 가장 오래된 미인증부터 닫는다
            for c in self.conns:
                if not c.authed:
                    self._drop(c, "busy")
                    break
        c = Conn(sock, addr, now)
        c.send(self.hello(c))
        self.conns.append(c)

    def _drop(self, c: Conn, why: str = "") -> None:
        try:
            c.flush()
            c.sock.close()
        except OSError:
            pass
        if c in self.conns:
            self.conns.remove(c)
        if c is self.ctrl:
            self.ctrl = None
            self.lost_at = self.clock()
            log.info("Pi 4 연결 끊김 (%s)", why or "-")

    def _read(self, c: Conn, now: float) -> None:
        try:
            data = c.sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self._drop(c, "error")
            return
        if not data:
            self._drop(c, "closed")
            return
        c.buf += data
        c.last_rx = now
        while b"\n" in c.buf:
            line, c.buf = c.buf.split(b"\n", 1)
            if not line.strip():
                continue
            try:
                msg = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._drop(c, "bad json")
                return
            if not isinstance(msg, dict):
                continue
            self._handle(c, msg, now)
            if c not in self.conns:
                return
        if len(c.buf) > MAX_LINE:
            self._drop(c, "line too long")

    def _make_ctrl(self, c: Conn) -> None:
        if self.ctrl is not None and self.ctrl is not c:
            old = self.ctrl
            old.send({"op": "bye", "why": "replaced"})
            self.ctrl = None
            self._drop(old, "replaced")
        self.ctrl = c
        c.authed = True
        self.lost_at = None
        log.info("Pi 4 연결됨: %s (%s)", c.name or "?", c.peer())

    def _handle(self, c: Conn, msg: dict, now: float) -> None:
        op = msg.get("op")
        if not c.authed:
            if op == "auth":
                self._auth(c, msg)
            elif op == "pair":
                self._pair(c, msg, now)
            elif op == "ping":
                c.send({"op": "pong", "id": msg.get("id"), "t": msg.get("t")})
            else:
                c.send({"op": "denied", "why": "auth"})
                c.closing_at = now + 0.2
            return
        if op == "ping":
            c.send({"op": "pong", "id": msg.get("id"), "t": msg.get("t")})
        elif op == "setup":
            self.on_disconnect = "off" if msg.get("on_disconnect") == "off" else "keep"
            result, warns = self.pins.setup(msg.get("pins"))
            c.send({"op": "setup_ok", "pins": result, "warn": warns[:10]})
        elif op == "set":
            name = str(msg.get("pin", ""))
            if "angle" in msg:
                err = self.pins.set(name, angle=msg.get("angle"), servo_off=msg.get("angle") is None)
            else:
                try:
                    err = self.pins.set(name, level=float(msg.get("level", 0.0)))
                except (TypeError, ValueError):
                    err = "값이 잘못됐어요"
            if err:
                snap = self.pins.snapshot().get(name)
                c.send({"op": "pin_error", "pin": name, "error": err,
                        "level": snap["level"] if snap else None})
        elif op == "status":
            self._status(now)
        elif op in ("pinctrl", "i2c_scan", "onewire", "net", "wifi_scan", "wifi_connect", "power"):
            self._work(c, msg)
        elif op == "wifi_confirm":
            self._wifi_confirm(c, msg)
        elif op in SIGNED_OPS:
            self._admin(c, msg)
        elif op == "unpair":
            self.store.unpair()
            c.send({"op": "reply", "id": msg.get("id"), "ok": True})
            c.send({"op": "bye", "why": "unpaired"})
            c.closing_at = now + 0.2
        else:
            if msg.get("id") is not None:
                c.send({"op": "reply", "id": msg.get("id"), "ok": False, "error": f"모르는 명령: {op}"})

    def _auth(self, c: Conn, msg: dict) -> None:
        token = self.store.token
        pi_nonce = str(msg.get("nonce", ""))
        mac = str(msg.get("mac", ""))
        if not token:
            c.send({"op": "denied", "why": "unpaired"})
            c.closing_at = self.clock() + 0.2
            return
        if not re.match(r"^[0-9a-f]{32}$", pi_nonce) or not hmac.compare_digest(
                mac, auth_mac(token, c.nonce, pi_nonce)):
            c.send({"op": "denied", "why": "auth"})
            c.closing_at = self.clock() + 0.2
            return
        c.name = str(msg.get("name", ""))[:40]
        c.pi_nonce = pi_nonce
        self._make_ctrl(c)
        c.send({"op": "welcome", "mac": welcome_mac(token, c.nonce, pi_nonce), "pins": self.pins.snapshot(),
                "wifi_switch": self._switch_public()})

    def _pair(self, c: Conn, msg: dict, now: float) -> None:
        if now < self.pair_lock_until:
            c.send({"op": "denied", "why": "wait", "secs": int(self.pair_lock_until - now) + 1})
            c.closing_at = now + 0.2
            return
        code = str(msg.get("code", ""))
        token = str(msg.get("token", ""))
        pi_nonce = str(msg.get("nonce", ""))
        if not hmac.compare_digest(code.encode(), self.store.code.encode()):
            self.pair_fail += 1
            left = PAIR_TRIES - self.pair_fail
            if left <= 0:
                self.lock_level = min(self.lock_level + 1, 4)
                self.pair_lock_until = now + PAIR_LOCK_S * (2 ** (self.lock_level - 1))
                self.pair_fail = 0
                left = 0
            log.warning("짝 맺기 코드가 틀렸어요 (%s)", c.peer())
            c.send({"op": "denied", "why": "code", "left": left})
            c.closing_at = now + 0.2
            return
        if not HEX64_RE.match(token) or not re.match(r"^[0-9a-f]{32}$", pi_nonce):
            c.send({"op": "denied", "why": "token"})
            c.closing_at = now + 0.2
            return
        self.pair_fail, self.lock_level = 0, 0
        self.store.pair(token, str(msg.get("name", ""))[:40])
        c.name = str(msg.get("name", ""))[:40]
        c.pi_nonce = pi_nonce
        log.info("짝을 맺었어요: %s", c.name)
        self._make_ctrl(c)
        c.send({"op": "welcome", "paired": True, "mac": welcome_mac(token, c.nonce, pi_nonce),
                "pins": self.pins.snapshot(), "wifi_switch": self._switch_public()})

    # 오래 걸리는 일 (일꾼 스레드)
    def _work(self, c: Conn, msg: dict) -> None:
        rid = msg.get("id")

        def job():
            try:
                data, err = self._do(msg)
            except Exception as e:      # 일꾼은 절대 죽지 않는다
                data, err = None, f"{type(e).__name__}: {e}"[:80]
            reply = {"op": "reply", "id": rid, "ok": err is None}
            if err is None:
                reply["data"] = data
            else:
                reply["error"] = err
            self.post(lambda: c.send(reply) if c in self.conns else None)
            self.workers.release()

        if not self.workers.acquire(blocking=False):
            c.send({"op": "reply", "id": rid, "ok": False, "error": "바빠요, 잠시 뒤에"})
            return
        threading.Thread(target=job, name="zero-work", daemon=True).start()

    def _do(self, msg: dict) -> tuple:
        op = msg.get("op")
        if op == "pinctrl":                 # 글 그대로 보낸다 (Pi 4가 자기 파서로 읽는다)
            for argv in (["pinctrl", "get", "0-27"], ["raspi-gpio", "get"]):
                code, out, err = self.run(argv, 3.0)
                if code == 0 and out.strip():
                    return {"text": out[:8000]}, None
            return None, "pinctrl을 못 읽었어요"
        if op == "i2c_scan":
            return i2c_scan(int(msg.get("bus", 1)))
        if op == "onewire":
            return onewire()
        if op == "net":
            info = net_info(self.run)
            self.net_cache = info
            return info, None
        if op == "wifi_scan":
            return wifi_scan(self.run)
        if op == "wifi_connect":
            return self._wifi_connect(str(msg.get("ssid", "")), msg.get("password"))
        if op == "power":
            return self._power_req(str(msg.get("what", "")))
        if op == "apt_search":
            return apt_search(self.run, msg.get("q"), msg.get("names"))
        if op == "apt_upgradable":
            return apt_upgradable(self.run)
        if op == "pip_list":
            return pip_list(self.run)
        if op == "svc_list":
            return svc_list(self.run)
        if op == "svc_info":
            return svc_info(self.run, msg.get("unit"))
        if op == "svc_do":
            return svc_do(self.run, msg.get("unit"), msg.get("action"))
        if op == "logs":
            what = str(msg.get("what", "warn"))
            if what == "unit":
                unit = str(msg.get("unit", ""))
                if not UNIT_RE.match(unit):
                    return None, "서비스 이름이 잘못됐어요"
                args = ["-u", unit]
            elif what in LOG_WHAT:
                args = LOG_WHAT[what]
            else:
                return None, "warn·all·kernel·agent·ssh·unit 중 하나예요"
            try:
                n = int(msg.get("n", 80))
            except (TypeError, ValueError):
                n = 80
            return {"what": what, "lines": journal(self.run, args, n)}, None
        if op == "ssh_info":
            return ssh_info(self.run, self.home)
        if op == "ssh_set":
            return ssh_set(self.run, self.home, msg)
        if op == "ssh_key_add":
            return ssh_key_add(self.home, msg.get("key"))
        if op == "ssh_key_del":
            return ssh_key_del(self.home, msg.get("fp"))
        if op == "ls":
            return list_dir(msg.get("path"), self.home)
        if op == "file_get":
            return file_get(msg.get("path"), msg.get("offset", 0), msg.get("n", CHUNK), self.home)
        if op == "camera":
            return camera_shot(self.run, msg.get("w", 320), msg.get("h", 240))
        if op == "about":
            return about_info(self.run, self.store, self.sys, self._running(), self.me)
        if op == "update_commit":
            return self._update_commit()
        return None, "모르는 명령"

    # ── 관리 (2.0) ──
    def _signed(self, c: Conn, msg: dict) -> str:
        """서명이 맞으면 "", 아니면 까닭."""
        rid = msg.get("id")
        sig = msg.get("sig")
        token = self.store.token
        if not token or not c.pi_nonce:
            return "서명할 열쇠가 없어요"
        if not isinstance(rid, int) or isinstance(rid, bool) or rid <= c.last_sig_id:
            return "요청 번호가 이상해요 (다시 보낸 요청?)"
        if not isinstance(sig, str) or not hmac.compare_digest(sig, req_sig(token, c.nonce, c.pi_nonce, msg)):
            return "서명이 맞지 않아요"
        c.last_sig_id = rid
        return ""

    def _admin(self, c: Conn, msg: dict) -> None:
        op, rid = msg.get("op"), msg.get("id")
        why = self._signed(c, msg)
        if why:
            log.warning("서명이 맞지 않는 요청을 버렸어요: %s (%s)", op, c.peer())
            c.send({"op": "reply", "id": rid, "ok": False, "error": why})
            return
        if op in ADMIN_OPS and not self.store.admin:
            c.send({"op": "reply", "id": rid, "ok": False, "error": ADMIN_OFF})
            return
        if op not in QUICK_OPS:
            self._work(c, msg)
            return
        try:
            data, err = self._quick(msg)
        except Exception as e:                   # 요청 하나가 에이전트를 멈추지 않게
            data, err = None, f"{type(e).__name__}: {e}"[:80]
        if err is None:
            c.send({"op": "reply", "id": rid, "ok": True, "data": data})
        else:
            c.send({"op": "reply", "id": rid, "ok": False, "error": err})

    def _running(self) -> int:
        return sum(1 for j in self.jobs.values() if j.state == "running")

    def _quick(self, msg: dict) -> tuple:
        """주 루프에서 바로 하는 요청 (짧다)."""
        op = msg.get("op")
        if op == "job_start":
            return self._job_start(msg)
        if op == "job_list":
            return {"jobs": [j.brief() for j in reversed(list(self.jobs.values()))]}, None
        if op in ("job_poll", "job_cancel"):
            j = self.jobs.get(str(msg.get("jid", "")))
            if j is None:
                return None, "그 작업이 없어요 (에이전트가 다시 시작했나요?)"
            if op == "job_cancel":
                j.cancel()
                return {"jid": j.jid, "state": j.state}, None
            try:
                since = int(msg.get("since", 0) or 0)
            except (TypeError, ValueError):
                since = 0
            return j.poll(since), None
        if op == "speed":
            try:
                n = max(0, min(int(msg.get("down", 0) or 0), CHUNK))
            except (TypeError, ValueError):
                n = 0
            return {"down": base64.b64encode(os.urandom(n)).decode(), "up": len(str(msg.get("up") or ""))}, None
        if op == "file_put":
            return file_put(msg, self.home)
        if op == "update_begin":
            return self._update_begin(msg)
        if op == "update_chunk":
            return self._update_chunk(msg)
        return None, "모르는 명령"

    def _job_start(self, msg: dict) -> tuple:
        kind = str(msg.get("kind", ""))
        running = [j for j in self.jobs.values() if j.state == "running"]
        if len(running) >= MAX_JOBS:
            return None, f"작업이 이미 {len(running)}개 돌고 있어요"
        if kind in ("apt", "pip") and any(j.kind == kind for j in running):
            return None, f"{kind} 작업이 이미 돌고 있어요"
        if self.upd is not None:
            return None, "에이전트를 업데이트하는 중이에요"
        try:
            spec = job_steps(kind, msg)
        except ValueError as e:
            return None, str(e)
        self.job_n += 1
        jid = f"j{self.job_n}"
        j = Job(jid, kind, spec["title"], spec["steps"], popen=self.popen, clock=self.clock, env=spec["env"],
                timeout=spec["timeout"])
        self.jobs[jid] = j
        done = [k for k, x in self.jobs.items() if x.state != "running"]
        while len(self.jobs) > KEEP_JOBS and done:
            self.jobs.pop(done.pop(0))

        def go():
            j.run()
            log.info("작업 %s 끝: %s (%s)", jid, j.title, j.state)
            self.post(lambda: self.to_ctrl({"op": "job_done", **j.brief()}))
        threading.Thread(target=go, name=f"zero-job-{jid}", daemon=True).start()
        log.info("작업 %s 시작: %s", jid, j.title)
        return {"jid": jid, "title": j.title}, None

    # 자체 업데이트: begin(크기·sha256) → chunk(조각들) → commit(시험해 보고 바꾸고 다시 시작)
    def _update_begin(self, msg: dict) -> tuple:
        if self.me is None:
            return None, "에이전트 파일 자리를 몰라요"
        if self._running():
            return None, "돌고 있는 작업이 끝난 뒤에 해요"
        size, sha = msg.get("size"), msg.get("sha")
        if not isinstance(size, int) or isinstance(size, bool) or not 1000 <= size <= MAX_AGENT_SIZE:
            return None, "파일 크기가 이상해요"
        if not isinstance(sha, str) or not re.match(r"^[0-9a-f]{64}$", sha):
            return None, "sha256이 이상해요"
        new = self.me.with_name(self.me.name + ".new")
        os.close(os.open(str(new), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        self.upd = {"path": new, "size": size, "sha": sha, "got": 0}
        return {"chunk": CHUNK, "from": VERSION}, None

    def _update_chunk(self, msg: dict) -> tuple:
        u = self.upd
        if u is None:
            return None, "업데이트를 먼저 시작해요"
        if msg.get("offset") != u["got"]:
            return None, "조각 순서가 맞지 않아요"
        try:
            data = base64.b64decode(str(msg.get("data") or "").encode(), validate=True)
        except ValueError:
            return None, "조각이 깨졌어요"
        if not data or u["got"] + len(data) > u["size"]:
            return None, "크기가 맞지 않아요"
        with open(u["path"], "ab") as f:
            f.write(data)
        u["got"] += len(data)
        return {"got": u["got"]}, None

    def _update_commit(self) -> tuple:
        """일꾼 스레드에서: 받은 파일을 확인하고, --self-test로 돌려 보고, 바꾸고, 다시 시작한다."""
        u = self.upd
        if u is None or self.me is None:
            return None, "받은 새 에이전트가 없어요"
        path = u["path"]

        def fail(why: str) -> tuple:
            self.upd = None
            try:
                path.unlink()
            except OSError:
                pass
            return None, why
        if u["got"] != u["size"]:
            return fail("덜 받았어요")
        h = hashlib.sha256(path.read_bytes()).hexdigest()
        if h != u["sha"]:
            return fail("받은 파일이 깨졌어요 (sha256)")
        code, out, err = self.run([sys.executable, str(path), "--self-test"], 60.0)
        if code != 0 or not out.strip().startswith("ok"):
            tail = (err or out).strip().splitlines()[-1:] or [f"코드 {code}"]
            return fail("새 에이전트가 시험에서 멈췄어요: " + tail[0][-60:])
        new_ver = (out.split()[1:2] or ["?"])[0][:20]
        bak = self.me.with_name(self.me.name + ".bak")
        try:
            shutil.copy2(self.me, bak)
            os.chmod(path, 0o755)
            os.replace(path, self.me)
        except OSError as e:
            return fail(f"바꾸지 못했어요: {e.strerror or e}"[:80])
        self.upd = None
        if self.boot_dir is not None:
            _write_boot(self.boot_dir / "boot.json", {"ver": "", "phase": "new", "from": VERSION})
        log.info("에이전트를 %s → %s로 바꿨어요. 다시 시작해요", VERSION, new_ver)
        self.post(lambda: threading.Timer(0.8, self.restart).start())
        return {"from": VERSION, "to": new_ver}, None

    # 전원
    def _power_req(self, what: str) -> tuple:
        if what in ("restart", "reboot", "poweroff") and self._running():
            return None, "제로 작업이 돌고 있어요. 끝나거나 멈춘 뒤에 해요"
        if what == "restart":
            self.post(lambda: threading.Timer(0.5, self.restart).start())
            return {"what": what}, None
        if what not in ("reboot", "poweroff"):
            return None, "reboot·poweroff·restart 중 하나예요"
        code, _, err = self.run(["sudo", "-n", "-l", "systemctl", what], 3.0)
        if code != 0:
            return None, "제로에서 끌 권한이 없어요 (install_zero.sh를 다시 돌려 주세요)"
        self.post(lambda: threading.Timer(0.8, lambda: self.power(what)).start())
        return {"what": what}, None

    def _power(self, what: str) -> None:
        log.info("제로 %s", what)
        self.pins.all_off()
        self.run(["sudo", "-n", "systemctl", what], 10.0)

    def restart(self) -> None:
        """에이전트만 다시 시작 (systemd가 다시 띄운다)."""
        log.info("에이전트를 다시 시작해요")
        self.stop_evt.set()

    # Wi-Fi 바꾸기 (되돌리기 안전장치)
    def _switch_public(self):
        sw = self.wifi_switch
        if sw is None:
            return None
        left = max(0, int(sw["deadline"] - self.clock())) if sw["state"] == "testing" else 0
        return {"state": sw["state"], "ssid": sw["ssid"], "left": left, "error": sw.get("error", "")}

    def _wifi_connect(self, ssid: str, password) -> tuple:
        if not ssid or len(ssid) > 32:
            return None, "Wi-Fi 이름이 잘못됐어요"
        if password is not None and (not isinstance(password, str) or not (8 <= len(password) <= 63)):
            return None, "비밀번호는 8~63자예요"
        if self.wifi_switch is not None and self.wifi_switch["state"] == "testing":
            return None, "앞서 바꾼 Wi-Fi를 확인하는 중이에요"
        prev = active_wifi_conn(self.run)
        before = saved_conns(self.run)
        argv = ["nmcli", "--wait", "40", "device", "wifi", "connect", ssid]
        if password:
            argv += ["password", password]
        code, out, err = run_nm(self.run, argv, 50.0)
        if code != 0:
            after = saved_conns(self.run)
            for made in after - before:              # 실패하며 남긴 연결은 지운다
                run_nm(self.run, ["nmcli", "connection", "delete", "id", made], 10.0)
            msg = (err or out).strip().splitlines()[-1:] or ["연결하지 못했어요"]
            return None, msg[0][:80]
        new = active_wifi_conn(self.run) or ssid
        made = new not in before
        if prev == new:
            return {"state": "kept", "ssid": ssid}, None
        self.post(lambda: self._start_switch(ssid, prev, new, made))
        return {"state": "testing", "ssid": ssid, "left": int(ROLLBACK_S)}, None

    def _start_switch(self, ssid: str, prev: str, new: str, made: bool) -> None:
        self.wifi_switch = {"state": "testing", "ssid": ssid, "prev": prev, "new": new, "made": made,
                            "deadline": self.clock() + ROLLBACK_S}
        log.info("Wi-Fi를 %s로 바꿨어요. %d초 안에 Pi 4가 확인하지 않으면 되돌려요", ssid, ROLLBACK_S)
        self.to_ctrl({"op": "wifi_switch", **self._switch_public()})

    def _wifi_confirm(self, c: Conn, msg: dict) -> None:
        sw = self.wifi_switch
        if sw is not None and sw["state"] == "testing":
            sw["state"] = "kept"
            log.info("Wi-Fi %s 유지", sw["ssid"])
        c.send({"op": "reply", "id": msg.get("id"), "ok": True, "data": self._switch_public()})
        self.to_ctrl({"op": "wifi_switch", **(self._switch_public() or {})})

    def _rollback(self) -> None:
        sw = self.wifi_switch
        if sw is None or sw["state"] != "testing":
            return
        sw["state"] = "rolling"

        def job():
            err = ""
            if sw["prev"]:
                code, _, e = run_nm(self.run, ["nmcli", "--wait", "30", "connection", "up", "id", sw["prev"]], 40.0)
                if code != 0:
                    err = e[:80]
            if sw["made"]:
                run_nm(self.run, ["nmcli", "connection", "delete", "id", sw["new"]], 10.0)
            log.warning("Pi 4가 확인하지 않아서 Wi-Fi를 되돌렸어요 (%s → %s)", sw["ssid"], sw["prev"] or "-")

            def done():
                sw["state"] = "rolled_back" if not err else "failed"
                sw["error"] = err
                self.to_ctrl({"op": "wifi_switch", **self._switch_public()})
            self.post(done)

        threading.Thread(target=job, name="zero-rollback", daemon=True).start()

    # 상태
    def _status(self, now: float) -> None:
        if self.ctrl is None:
            return
        wifi = self.sys.wifi()
        if wifi is not None and self.net_cache.get("wifi"):
            wifi["ssid"] = self.net_cache["wifi"].get("ssid", "")
        ips = {}
        for it in self.net_cache.get("ifs", []):
            if it.get("addrs"):
                ips[it["if"]] = it["addrs"][0].split("/")[0]
        self.ctrl.send({"op": "status", "temp": self.sys.temp(), "cpu": self.sys.cpu(), "mem": self.sys.mem(),
                        "up": self.sys.uptime(), "load": self.sys.load(), "throttled": self.sys.get_throttled(now),
                        "wifi": wifi, "ips": ips, "gpio": bool(self.gpio.ok),
                        "wifi_switch": self._switch_public(), "jobs": self._running(),
                        "rr": os.path.exists(self.sys.p("/run/reboot-required")), "perf": self.sys.perf(now)})

    def _refresh_net(self) -> None:
        def job():
            try:
                info = net_info(self.run)
            except Exception:
                return
            self.post(lambda: setattr(self, "net_cache", info))
        threading.Thread(target=job, name="zero-net", daemon=True).start()

    # 주 루프
    def step(self, timeout: float = 0.25) -> None:
        now = self.clock()
        rd = list(self.listeners) + list(self.udp) + [self.wake_r] + [c.sock for c in self.conns]
        wr = [c.sock for c in self.conns if c.out]
        try:
            r, _w, _ = select.select(rd, wr, [], timeout)
        except (OSError, ValueError):
            r = []
            for c in list(self.conns):              # 닫힌 소켓 정리
                if c.sock.fileno() < 0:
                    self._drop(c, "closed")
        now = self.clock()
        for s in r:
            if s in self.listeners:
                self._accept(s, now)
            elif s in self.udp:
                self._disco(s)
            elif s is self.wake_r:
                try:
                    while self.wake_r.recv(256):
                        pass
                except OSError:
                    pass
            else:
                c = next((x for x in self.conns if x.sock is s), None)
                if c is not None:
                    self._read(c, now)
        while self.outbox:
            item = self.outbox.popleft()
            try:
                item()
            except Exception:
                log.exception("일 처리 오류")
        # 입력 변화와 1초 펄스
        for name, active in self.pins.take_inputs():
            self.to_ctrl({"op": "pin", "pin": name, "active": active})
        if now >= self.next_pulse:
            self.next_pulse = now + 1.0
            for name, n in self.pins.take_counts().items():
                self.to_ctrl({"op": "pulse", "pin": name, "n": n})
        if now >= self.next_status:
            self.next_status = now + STATUS_EVERY_S
            self._status(now)
        if now >= self.next_join:
            self.next_join = now + JOIN_EVERY_S
            self._join_groups()
        if now >= self.next_net and self.ctrl is not None:
            self.next_net = now + NET_EVERY_S
            self._refresh_net()
        sw = self.wifi_switch
        if sw is not None and sw["state"] == "testing" and now >= sw["deadline"]:
            self._rollback()
        if self.boot_dir is not None and not self.boot_marked and now - self.started >= BOOT_OK_S:
            self.boot_marked = True
            boot_ok(self.boot_dir)
        if self.ctrl is None and self.lost_at is not None and now - self.lost_at >= GRACE_S:
            self.lost_at = None
            if self.on_disconnect == "off":
                changed = self.pins.all_off()
                if changed:
                    log.info("Pi 4가 돌아오지 않아서 출력을 껐어요: %s", ", ".join(changed))
        for c in list(self.conns):
            if c.closing_at is not None and now >= c.closing_at:
                self._drop(c, "closing")
            elif not c.authed and now >= c.deadline:
                self._drop(c, "auth timeout")
            elif c.authed and now - c.last_rx > IDLE_S:
                self._drop(c, "idle")
        for c in list(self.conns):
            if len(c.out) > MAX_OUT:
                c.out = b""
                self._drop(c, "send buffer")
            elif c.out and not c.flush():
                self._drop(c, "send")

    def serve(self) -> None:
        self.open_sockets()
        log.info("SOUND CLOCK 제로 에이전트 %s: TCP %d, 찾기 UDP %d, GPIO %s", VERSION, self.port,
                 self.disco_port, "gpiozero" if self.gpio.ok else f"없음 ({self.gpio.error})")
        if not self.store.paired:
            log.info("아직 Pi 4와 짝이 없어요. 짝 맺기 코드: %s", self.store.code)
        clean = False
        try:
            while not self.stop_evt.is_set():
                self.step()
            clean = True
        finally:
            for j in self.jobs.values():
                if j.state == "running":
                    j.cancel()
            if clean and self.boot_dir is not None:
                boot_clean(self.boot_dir)
            for c in list(self.conns):
                c.send({"op": "bye", "why": "shutdown"})
                c.flush()
            self.pins.close()
            self.close_sockets()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SOUND CLOCK 제로 에이전트")
    ap.add_argument("--show-code", action="store_true", help="짝 맺기 코드 보기")
    ap.add_argument("--new-code", action="store_true", help="코드 새로 만들기")
    ap.add_argument("--unpair", action="store_true", help="짝 풀기")
    ap.add_argument("--fake", action="store_true", help="GPIO 없이 시험")
    ap.add_argument("--admin", choices=("on", "off"), help="관리 기능 (설치·명령·서비스·SSH·파일·업데이트) 켜고 끄기")
    ap.add_argument("--self-test", action="store_true", help="이 파일이 제대로 도는지만 보고 끝내기")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--dir", default=None, help="설정 폴더 (기본 ~/.config/soundclock-zero)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(message)s")
    store = Store(Path(args.dir) if args.dir else default_dir())
    if args.unpair:
        store.unpair()
        print("짝을 풀었어요. Pi 4에서 코드로 다시 맺으세요.")
    if args.new_code:
        store.renew_code()
        print("코드를 새로 만들었어요.")
    if args.admin:
        store.set_admin(args.admin == "on")
        print("관리 기능: " + ("켬" if store.admin else "끔 (읽기만 돼요)"))
        print("에이전트를 다시 시작하면 바로 적용돼요: sudo systemctl restart soundclock-zero")
    if args.show_code or args.unpair or args.new_code or args.admin:
        print(f"짝 맺기 코드: {store.code}")
        print("짝: " + (f"맺음 ({store.data.get('paired_with') or 'Pi 4'})" if store.paired else "없음"))
        return 0
    me = Path(__file__).resolve()
    boot_dir = None if args.fake else store.folder
    if boot_dir is not None:
        boot_guard(me, boot_dir)
    agent = Agent(store, FakeGpio() if args.fake else Gpio(), port=args.port, me=me, boot_dir=boot_dir)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: agent.stop_evt.set())
    try:
        agent.serve()
    except OSError as e:
        log.error("시작하지 못했어요: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
