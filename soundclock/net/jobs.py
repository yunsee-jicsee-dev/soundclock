"""오래 걸리는 일 하나를 스레드에서 (화면은 done만 보고 그린다)."""
from __future__ import annotations

import threading
import time
from typing import Callable


class Job:
    def __init__(self, fn: Callable[[], tuple], start: bool = True):
        self.fn = fn
        self.done = False
        self.ok = False
        self.data = None
        self.error = ""
        self.started_at = time.monotonic()
        if start:
            threading.Thread(target=self._run, name="soundclock-job", daemon=True).start()

    def _run(self) -> None:
        try:
            ok, data = self.fn()
        except Exception as e:          # 일은 절대 앱을 죽이지 않는다
            ok, data = False, f"{type(e).__name__}: {e}"[:80]
        self.ok = bool(ok)
        if self.ok:
            self.data = data
        else:
            self.error = str(data)
        self.done = True

    @classmethod
    def finished(cls, ok: bool, data) -> "Job":
        j = cls(lambda: (ok, data), start=False)
        j._run()
        return j

    def wait(self, timeout: float = 10.0) -> bool:
        end = time.monotonic() + timeout
        while not self.done and time.monotonic() < end:
            time.sleep(0.01)
        return self.done
