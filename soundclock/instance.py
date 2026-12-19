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


def lock_paths() -> list[Path]:
    """잠글 곳 모두. 자동 실행(labwc)과 터미널은 환경 변수가 달라 lock_path()가 다를 수 있어서,
    /run/user/<uid>와 ~/.local/state도 함께 잠근다. 하나라도 누가 잡고 있으면 이미 실행 중이다."""
    cands = [lock_path()]
    run = Path(f"/run/user/{os.getuid()}")
    if run.is_dir():
        cands.append(run / "soundclock.lock")
    cands.append(Path.home() / ".local" / "state" / "soundclock.lock")
    out: list[Path] = []
    for c in cands:
        if c not in out:
            out.append(c)
    return out


def acquire_all(paths) -> list | None:
    """모두 잠그면 열린 파일 목록, 하나라도 이미 잡혀 있으면 (잡은 것은 풀고) None."""
    held = []
    for p in paths:
        f = acquire_single_instance(p)
        if f is None:
            for h in held:
                h.close()
            return None
        held.append(f)
    return held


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
