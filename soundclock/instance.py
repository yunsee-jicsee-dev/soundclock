"""한 번에 하나만 실행한다.

자동 실행된 SOUND CLOCK이 도는 중에 터미널에서 또 켜면, 휘파람 한 번에 함수키가 두 번 눌리고
두 프로세스가 SPI·GPIO를 두고 다툰다. 그래서 잠금 파일(flock)로 두 번째 실행을 막는다.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path


def lock_path() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "soundclock.lock"


def acquire_single_instance(path: Path):
    """잠금을 잡으면 열린 파일(프로세스가 끝날 때까지 들고 있을 것)을, 이미 누가 잡았으면 None."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f
