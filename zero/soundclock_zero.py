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

명령:
  python3 soundclock_zero.py              # 서비스로 돌기
  python3 soundclock_zero.py --show-code  # 짝 맺기 코드 보기
  python3 soundclock_zero.py --new-code   # 코드 새로 만들기 (예전 코드는 못 씀)
  python3 soundclock_zero.py --unpair     # 짝 풀기 (Pi 4가 다시 코드로 맺어야 함)
  python3 soundclock_zero.py --fake       # GPIO 없이 시험
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

VERSION = "1.0"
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
                 power=None):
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
                "gpio": bool(self.gpio.ok), "gpio_error": getattr(self.gpio, "error", "")}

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
        return None, "모르는 명령"

    # 전원
    def _power_req(self, what: str) -> tuple:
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
                        "wifi_switch": self._switch_public()})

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
        try:
            while not self.stop_evt.is_set():
                self.step()
        finally:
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
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--dir", default=None, help="설정 폴더 (기본 ~/.config/soundclock-zero)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(message)s")
    store = Store(Path(args.dir) if args.dir else default_dir())
    if args.unpair:
        store.unpair()
        print("짝을 풀었어요. Pi 4에서 코드로 다시 맺으세요.")
    if args.new_code:
        store.renew_code()
        print("코드를 새로 만들었어요.")
    if args.show_code or args.unpair or args.new_code:
        print(f"짝 맺기 코드: {store.code}")
        print("짝: " + (f"맺음 ({store.data.get('paired_with') or 'Pi 4'})" if store.paired else "없음"))
        return 0
    agent = Agent(store, FakeGpio() if args.fake else Gpio(), port=args.port)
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
