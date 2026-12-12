"""음 명령: 도레미파솔라시 중 한 음을 잠깐 유지하면 정해 둔 가상 함수키를 누른다."""
from __future__ import annotations

from dataclasses import dataclass

from .analysis import AnalysisFrame
from .config import NotesConfig


@dataclass(frozen=True)
class Trigger:
    letter: str
    key: str
    note_name: str
    hz: float
    solfege: str


class NoteCommandTracker:
    def __init__(self, cfg: NotesConfig):
        self.cfg = cfg
        self.hold_progress = 0.0
        self._reset()

    def _reset(self) -> None:
        self._cur: str | None = None
        self._hold_start = 0.0
        self._last_match = 0.0
        self._fired: str | None = None
        self._off_since: float | None = None
        self._cooldown_until = float("-inf")
        self._cur_note = None
        self.hold_progress = 0.0

    def _matching_letter(self, frame: AnalysisFrame) -> str | None:
        note = frame.note
        if not frame.voiced or note is None or note.solfege is None:
            return None
        if abs(note.cents) > self.cfg.cents_tol or note.letter not in self.cfg.keys:
            return None
        return note.letter

    def update(self, frame: AnalysisFrame, now: float, enabled: bool) -> Trigger | None:
        if not enabled:
            self._reset()
            return None
        letter = self._matching_letter(frame)

        if self._fired is not None:
            if letter == self._fired:
                self._off_since = None
            else:
                if self._off_since is None:
                    self._off_since = now
                if now - self._off_since >= self.cfg.rearm_s:
                    self._fired = None
                    self._off_since = None

        if letter is not None:
            if letter == self._cur:
                self._last_match = now
            else:
                self._cur = letter
                self._hold_start = self._last_match = now
            self._cur_note = frame.note
            self._cur_hz = frame.hz_display
        elif self._cur is not None and now - self._last_match > self.cfg.gap_s:
            self._cur = None

        held = self._last_match - self._hold_start
        if self._cur is not None and self._cur != self._fired:
            self.hold_progress = max(0.0, min(1.0, held / self.cfg.hold_s))
        else:
            self.hold_progress = 0.0

        if (self._cur is not None and self._cur != self._fired and held >= self.cfg.hold_s
                and now >= self._cooldown_until):
            note = self._cur_note
            trg = Trigger(letter=self._cur, key=self.cfg.keys[self._cur], note_name=note.name,
                          hz=float(self._cur_hz), solfege=note.solfege)
            self._fired = self._cur
            self._off_since = None
            self._cooldown_until = now + self.cfg.cooldown_s
            self._cur = None
            self.hold_progress = 0.0
            return trg
        return None
