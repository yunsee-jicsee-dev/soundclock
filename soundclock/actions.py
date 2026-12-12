"""음 명령에 연결한 프로그램 실행."""
from __future__ import annotations

import logging
import subprocess

log = logging.getLogger(__name__)


def run_detached(argv: list[str]) -> bool:
    """프로그램을 SOUND CLOCK과 분리해서 띄운다. 실행 자체를 못 하면 False."""
    if not argv:
        return False
    try:
        subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log.warning("명령 실행 실패 %s: %s", argv, e)
        return False
    return True
