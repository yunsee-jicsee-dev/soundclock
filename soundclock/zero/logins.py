"""제로 입력 칸 기억 (~/.local/state/soundclock/zero_login.json, 권한 600).

SSH로 설치 화면의 주소·사용자·비밀번호·USB 켜기, 제로 찾기의 "주소로 찾기", 제로 Wi-Fi 비밀번호를
제로 칸마다 남겨 둔다. 다시 열어도 zero.local·빈 비밀번호로 돌아가지 않게.
비밀번호가 들어 있어서 짝 파일(zero.json)처럼 나만 읽게 둔다. "비밀번호 기억"을 끄면 파일에서 지우고,
이번 실행 동안만 메모리에 둔다.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

LIMITS = {"host": 64, "user": 32, "password": 128, "find": 64}     # 글자 칸과 최대 길이
SHARED = ("user", "password", "usb")      # 새 칸은 마지막에 쓴 값을 물려받는다 (제로마다 같은 계정일 때가 많다)
MAX_WIFI = 8


def default_login_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "zero_login.json"


def _clean(rec) -> dict:
    out = {}
    if not isinstance(rec, dict):
        return out
    for k, n in LIMITS.items():
        v = rec.get(k)
        if isinstance(v, str) and v and len(v) <= n:
            out[k] = v
    if isinstance(rec.get("usb"), bool):
        out["usb"] = rec["usb"]
    return out


class LoginMemory:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_login_path()
        self._lock = threading.Lock()
        self.session: dict[str, str] = {}      # "비밀번호 기억"을 껐을 때: 칸 → 비밀번호 (이번 실행만)
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        slots = d.get("slots") if isinstance(d.get("slots"), dict) else {}
        wifi = d.get("wifi") if isinstance(d.get("wifi"), dict) else {}
        self.data = {"keep_pw": d.get("keep_pw", True) is not False,
                     "slots": {str(k): _clean(v) for k, v in slots.items() if str(k).isdigit()},
                     "last": _clean(d.get("last")),
                     "wifi": {str(s)[:32]: p for s, p in list(wifi.items())[-MAX_WIFI:]
                              if isinstance(p, str) and 8 <= len(p) <= 63}}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            pass

    @property
    def keep_pw(self) -> bool:
        return bool(self.data.get("keep_pw", True))

    def get(self, slot: int) -> dict:
        """그 칸의 값. 없는 사용자·비밀번호·USB는 마지막에 쓴 값으로."""
        with self._lock:
            own = dict(self.data["slots"].get(str(int(slot)), {}))
            for k in SHARED:
                if k not in own and k in self.data["last"]:
                    own[k] = self.data["last"][k]
            pw = self.session.get(str(int(slot))) or self.session.get("last")
            if pw and "password" not in own:
                own["password"] = pw
            return own

    def put(self, slot: int, **fields) -> None:
        """바뀐 칸만 넣는다. 빈 글자는 그 칸을 지운다."""
        with self._lock:
            rec = self.data["slots"].setdefault(str(int(slot)), {})
            for k, v in fields.items():
                if k == "usb":
                    rec["usb"] = self.data["last"]["usb"] = bool(v)
                    continue
                if k not in LIMITS:
                    continue
                v = str(v or "")[:LIMITS[k]]
                if k == "password" and not self.keep_pw:
                    for key in (str(int(slot)), "last"):
                        if v:
                            self.session[key] = v
                        else:
                            self.session.pop(key, None)
                    continue
                if v:
                    rec[k] = v
                    if k in SHARED:
                        self.data["last"][k] = v
                else:
                    rec.pop(k, None)
                    if k in SHARED:
                        self.data["last"].pop(k, None)
            self.save()

    def set_keep_pw(self, on: bool) -> None:
        """끄면 저장한 비밀번호(SSH·Wi-Fi)를 파일에서 지우고, 이번 실행 동안만 기억한다."""
        with self._lock:
            self.data["keep_pw"] = bool(on)
            if not on:
                for key, rec in [*self.data["slots"].items(), ("last", self.data["last"])]:
                    if "password" in rec:
                        self.session[key] = rec.pop("password")
                self.data["wifi"] = {}
            else:
                for key, pw in self.session.items():
                    target = self.data["last"] if key == "last" else self.data["slots"].setdefault(key, {})
                    target.setdefault("password", pw)
                self.session.clear()
            self.save()

    def wifi_password(self, ssid: str) -> str:
        return self.data["wifi"].get(str(ssid)[:32], "") if self.keep_pw else ""

    def put_wifi(self, ssid: str, password: str) -> None:
        if not self.keep_pw or not password or not 8 <= len(password) <= 63:
            return
        with self._lock:
            w = self.data["wifi"]
            w.pop(str(ssid)[:32], None)
            w[str(ssid)[:32]] = password
            while len(w) > MAX_WIFI:
                w.pop(next(iter(w)))
            self.save()


_shared: dict[str, LoginMemory] = {}
_shared_lock = threading.Lock()


def shared(path: Path | None = None) -> LoginMemory:
    """화면들이 같이 쓰는 기억 (파일마다 하나: 이번 실행만의 비밀번호도 화면을 닫아도 남는다)."""
    p = Path(path) if path else default_login_path()
    with _shared_lock:
        m = _shared.get(str(p))
        if m is None:
            m = _shared[str(p)] = LoginMemory(p)
        return m
