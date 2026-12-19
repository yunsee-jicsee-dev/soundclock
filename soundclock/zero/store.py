"""짝 맺은 제로 (~/.local/state/soundclock/zero.json, 권한 600).

열쇠(token)가 들어 있어서 상태 파일(state.json)과 따로, 나만 읽게 둔다.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

MAX_ADDRS = 4


def default_zero_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock" / "zero.json"


class PairStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_zero_path()
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict) or not re.match(r"^[0-9a-f]{64}$", str(d.get("token", ""))) \
                or not re.match(r"^[0-9a-f]{16}$", str(d.get("id", ""))):
            d = {}
        addrs = d.get("addrs", [])
        d["addrs"] = [a for a in addrs if isinstance(a, str) and len(a) <= 64][:MAX_ADDRS] \
            if isinstance(addrs, list) else []
        self.data = d

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    @property
    def paired(self) -> bool:
        return bool(self.data.get("token"))

    @property
    def id(self) -> str:
        return self.data.get("id", "")

    @property
    def token(self) -> str:
        return self.data.get("token", "")

    @property
    def hostname(self) -> str:
        return self.data.get("hostname", "")

    @property
    def model(self) -> str:
        return self.data.get("model", "")

    @property
    def port(self) -> int:
        p = self.data.get("port", 0)
        return p if isinstance(p, int) and 0 < p < 65536 else 0

    @property
    def addrs(self) -> list[str]:
        return list(self.data.get("addrs", []))

    def set_pair(self, zid: str, token: str, hostname: str, model: str, port: int, addr: str) -> None:
        self.data = {"id": zid, "token": token, "hostname": str(hostname)[:64], "model": str(model)[:64],
                     "port": int(port), "addrs": [addr] if addr else [], "paired_at": int(time.time())}
        self.save()

    def remember(self, addr: str, hostname: str = "", model: str = "", port: int = 0) -> None:
        """잘 붙은 주소를 맨 앞에 (다음에 먼저 해 본다)."""
        changed = False
        addrs = self.addrs
        if addr and (not addrs or addrs[0] != addr):
            addrs = [addr] + [a for a in addrs if a != addr]
            self.data["addrs"] = addrs[:MAX_ADDRS]
            changed = True
        for k, v in (("hostname", hostname), ("model", model)):
            if v and self.data.get(k) != v:
                self.data[k] = str(v)[:64]
                changed = True
        if port and self.data.get("port") != port:
            self.data["port"] = int(port)
            changed = True
        if changed and self.paired:
            try:
                self.save()
            except OSError:
                pass

    def forget(self) -> None:
        self.data = {"addrs": []}
        try:
            self.path.unlink()
        except OSError:
            pass
