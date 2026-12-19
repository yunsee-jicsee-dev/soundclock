"""MQTT 설정 (~/.local/state/soundclock/mqtt.json, 권한 600).

브로커 비밀번호가 들어 있어서 상태 파일(state.json)과 따로, 나만 읽게 둔다.
published: Home Assistant에 알린 설정 주제 목록 (없어진 핀·장면을 HA에서 지울 때 쓴다).
"""
from __future__ import annotations

import json
import os
import re
import socket
from pathlib import Path

HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$|^[0-9A-Fa-f:]{2,45}(%[A-Za-z0-9_.-]{1,16})?$")
USER_RE = re.compile(r"^[^\s:]{1,64}$")
BASE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
NODE_RE = BASE_RE
DEFAULTS = {"on": False, "host": "", "port": 1883, "tls": False, "user": "", "password": "", "discovery": True,
            "base": "soundclock", "node": "", "made": ""}
MADE = ("", "zero", "pi4")         # 이 앱이 만든 브로커 (제로 · 이 Pi 4)
MAX_PUBLISHED = 400


def default_mqtt_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "mqtt.json"


def slug(text, fallback: str = "pi4") -> str:
    """주제·HA id에 쓸 짧은 이름 (영문 소문자·숫자·_·-)."""
    s = re.sub(r"[^a-z0-9_-]+", "_", str(text).lower()).strip("_-")[:32]
    return s or fallback


def host_ok(host: str) -> bool:
    return bool(HOST_RE.match(host or ""))


class MqttStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_mqtt_path()
        self.data: dict = {}
        self.published: list[str] = []
        self.load()

    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        out = dict(DEFAULTS)
        for k, dv in DEFAULTS.items():
            v = d.get(k, dv)
            if isinstance(dv, bool):
                out[k] = bool(v) if isinstance(v, bool) else dv
            elif isinstance(dv, int):
                out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 65536 else dv
            else:
                out[k] = str(v)[:128] if isinstance(v, str) else dv
        if out["host"] and not host_ok(out["host"]):
            out["host"] = ""
        if not BASE_RE.match(out["base"]):
            out["base"] = DEFAULTS["base"]
        if out["node"] and not NODE_RE.match(out["node"]):
            out["node"] = ""
        if out["made"] not in MADE:
            out["made"] = ""
        pub = d.get("published", [])
        self.published = [t for t in pub if isinstance(t, str) and len(t) <= 200][:MAX_PUBLISHED] \
            if isinstance(pub, list) else []
        self.data = out

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dict(self.data, published=self.published[:MAX_PUBLISHED]), f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def update(self, **kw) -> None:
        """값 바꾸고 저장 (모르는 이름은 ValueError)."""
        for k, v in kw.items():
            if k not in DEFAULTS:
                raise ValueError(k)
            self.data[k] = v
        self.save()

    # 읽기
    def __getattr__(self, name):
        if name in DEFAULTS:
            return self.__dict__["data"].get(name, DEFAULTS[name])
        raise AttributeError(name)

    @property
    def ready(self) -> bool:
        """켜 뒀고 브로커 주소가 있다."""
        return bool(self.data.get("on")) and bool(self.data.get("host"))

    def node_id(self) -> str:
        """이 Pi 4의 이름 (주제 soundclock/<이름>/…, HA 장치 id)."""
        return self.data.get("node") or slug(socket.gethostname())

    def root(self) -> str:
        return f"{self.data.get('base') or DEFAULTS['base']}/{self.node_id()}"
