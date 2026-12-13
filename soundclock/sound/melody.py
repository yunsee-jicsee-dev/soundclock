"""휘파람 멜로디: 음 하나씩 끊어 읽고, 최근 음 줄의 끝이 등록한 멜로디와 같으면 알린다.

- 같은 음(12음, ±40센트)이 0.12초 넘게 이어지면 음 하나. 음이 바뀌거나 60ms 넘게 끊기면 그 음이 끝.
- 음 사이가 1.2초 넘게 비면 처음부터 다시 센다.
"""
from __future__ import annotations

import math

from ..binds import NOTE_NAMES

MIN_NOTE_S = 0.12
GAP_END_S = 0.06
RESET_S = 1.2
CENTS_TOL = 40
MAX_LINE = 8


def pitch_class(f0: float, a4: float = 440.0) -> int | None:
    """f0 → 음 이름 번호(0=C … 11=B). 음과 음 사이(±40센트 밖)면 None."""
    if not f0 or f0 <= 0:
        return None
    m = 69 + 12 * math.log2(f0 / a4)
    r = round(m)
    if abs(m - r) * 100 > CENTS_TOL:
        return None
    return r % 12


class NoteSegmenter:
    """프레임(유성음 여부, f0)을 받아 끝난 음을 낸다."""

    def __init__(self, a4: float = 440.0):
        self.a4 = a4
        self.cur: int | None = None        # 지금 이어지는 음
        self.start = 0.0
        self.last_seen = 0.0
        self.counted = False               # 0.12초를 넘었는지

    def reset(self) -> None:
        self.cur = None
        self.counted = False

    def feed(self, voiced: bool, f0: float | None, t: float) -> str | None:
        """음 하나가 확정되는 순간(0.12초를 넘을 때) 그 이름을 돌려준다."""
        pc = pitch_class(f0, self.a4) if voiced and f0 else None
        if pc is not None and pc == self.cur:
            self.last_seen = t
            if not self.counted and t - self.start >= MIN_NOTE_S:
                self.counted = True
                return NOTE_NAMES[pc]
            return None
        if self.cur is not None and pc is None and t - self.last_seen <= GAP_END_S:
            return None                                   # 잠깐 끊김은 같은 음
        if pc is None:
            self.cur = None
            self.counted = False
            return None
        self.cur, self.start, self.last_seen, self.counted = pc, t, t, False
        return None


class MelodyLine:
    """확정된 음들의 줄. 등록한 멜로디(음 튜플)들과 끝을 맞춰 본다."""

    def __init__(self):
        self.notes: list[str] = []
        self.last_t = -1e9

    def add(self, note: str, t: float) -> None:
        if t - self.last_t > RESET_S:
            self.notes = []
        self.notes.append(note)
        self.notes = self.notes[-MAX_LINE:]
        self.last_t = t

    def expire(self, t: float) -> None:
        if self.notes and t - self.last_t > RESET_S:
            self.notes = []

    def match(self, melodies) -> tuple | None:
        """줄 끝과 같은 멜로디 (긴 것 먼저). 맞으면 줄을 비운다."""
        for mel in sorted(melodies, key=len, reverse=True):
            n = len(mel)
            if n and len(self.notes) >= n and tuple(self.notes[-n:]) == tuple(mel):
                self.notes = []
                return tuple(mel)
        return None
