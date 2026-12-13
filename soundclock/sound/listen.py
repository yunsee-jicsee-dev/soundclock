"""소리 명령 듣기: 분석 프레임과 새 샘플을 받아 박수·비밀 박자·멜로디·모스를 찾고 연결을 부른다.

분석 스레드에서 프레임마다 step()을 부른다. 화면(앱)은 여기 담긴 기록을 읽기만 하고,
녹음·배우기 시작/끝은 화면 스레드에서 부른다 (잠금 하나).

자기 소리 무시: blocked=True인 동안(우리가 소리를 내는 중과 그 뒤 0.3초, 입력이 Pi 소리일 때)은
아무것도 세지 않는다. 화면 표시용 소리 크기만 기록한다.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from .melody import RESET_S, MelodyLine, NoteSegmenter
from .morse import MorseDecoder
from .onset import (ClapCounter, KnockLine, OnsetDetector, average_ratios, knock_match, knock_ratios)

MAX_KNOCKS = 3
FOCUS_S = 0.6                  # 앱이 이만큼 tick하지 않으면 집중이 풀린다
LEVEL_HISTORY = 160            # 프레임 (약 3.4초)


@dataclass
class KnockRecording:
    slot: int
    stage: int = 1                     # 1 첫 번째, 2 확인
    first: list = field(default_factory=list)
    result: str = ""                   # saved · mismatch · ""
    line: list = field(default_factory=list)    # 지금 듣는 줄 (화면용)


@dataclass
class MelodyLearning:
    stage: int = 1
    first: tuple = ()
    notes: list = field(default_factory=list)
    last_t: float = 0.0
    result: tuple = ()                 # 두 번 같으면 여기에
    mismatch: bool = False


class SoundCommands:
    def __init__(self, state, *, fire: Callable[[str], int] | None = None,
                 melodies: Callable[[], list] | None = None,
                 morse_wanted: Callable[[], bool] | None = None,
                 on_save: Callable[[str, object], None] | None = None,
                 on_letter: Callable[[str], None] | None = None,
                 a4: float = 440.0):
        self.state = state
        self.fire = fire or (lambda trig: 0)
        self.melodies = melodies or (lambda: [])
        self.morse_wanted = morse_wanted or (lambda: False)
        self.on_save = on_save or (lambda key, value: None)
        self.on_letter = on_letter or (lambda ch: None)
        self._lock = threading.RLock()
        self.clap_det = OnsetDetector(state.clap_db)
        self.knock_det = OnsetDetector(state.knock_db)
        self.claps = ClapCounter()
        self.knock_line = KnockLine()
        self.seg = NoteSegmenter(a4)
        self.line = MelodyLine()
        self.morse = MorseDecoder(unit=1.2 / max(5, min(25, getattr(state, "morse_wpm", 12))))
        self.levels: deque = deque(maxlen=LEVEL_HISTORY)     # (시각, dB)
        self.clap_marks: deque = deque(maxlen=24)
        self.knock_marks: deque = deque(maxlen=24)
        self.last_clap: tuple[int, float] | None = None
        self.last_knock: tuple[int, float] | None = None    # (맞은 칸 1~3 또는 0=틀림, 시각)
        self.last_melody: tuple[tuple, float] | None = None
        self.recent: deque = deque(maxlen=8)                 # 화면용 최근 음 줄
        self.recording: KnockRecording | None = None
        self.learning: MelodyLearning | None = None
        self._focus: dict[str, float] = {}
        self.blocked = False

    # ── 화면에서 ──
    def focus(self, kind: str, now: float) -> None:
        """앱이 열려 있는 동안 tick마다 부른다 (morse: 다른 소리 명령을 멈춤)."""
        self._focus[kind] = now + FOCUS_S

    def focused(self, kind: str, now: float) -> bool:
        return self._focus.get(kind, -1.0) > now

    def start_knock(self, slot: int) -> None:
        with self._lock:
            self.recording = KnockRecording(slot)
            self.knock_line.times = []

    def cancel_knock(self) -> None:
        with self._lock:
            self.recording = None

    def start_learning(self) -> None:
        with self._lock:
            self.learning = MelodyLearning()
            self.line.notes = []

    def cancel_learning(self) -> None:
        with self._lock:
            self.learning = None

    def set_sensitivity(self, clap_db: float | None = None, knock_db: float | None = None) -> None:
        if clap_db is not None:
            self.clap_det.sens_db = clap_db
        if knock_db is not None:
            self.knock_det.sens_db = knock_db

    def knocks(self) -> list:
        return list(getattr(self.state, "knocks", []) or [])

    # ── 분석 스레드 ──
    def step(self, frame, samples, now: float, blocked: bool = False) -> None:
        level = frame.level_db if frame is not None else -120.0
        self.levels.append((now, level))
        with self._lock:
            self.blocked = blocked
            if blocked or frame is None or getattr(frame, "stale", False):
                self.clap_det.reset()
                self.knock_det.reset()
                self.claps.times = []
                self.knock_line.times = []
                self.seg.reset()
                self.morse.feed(False, now)
                return
            self._onsets(samples, now)
            self._melody(frame, now)
            self._morse(frame, now)

    def _onsets(self, samples, now: float) -> None:
        if samples is not None and len(samples):
            for t in self.clap_det.feed(samples, now):
                self.claps.add(t)
                self.clap_marks.append(t)
            for t in self.knock_det.feed(samples, now):
                self.knock_line.add(t)
                self.knock_marks.append(t)
        morse_focus = self.focused("morse", now)
        self.claps.wait_s = 1.2 if any(self.knocks()) else 0.6
        n = self.claps.poll(now)
        if n and self.recording is None and self.learning is None and not morse_focus:
            self.last_clap = (n, now)
            if getattr(self.state, "clap_on", True):
                self.fire(f"clap:{n}")
        if self.recording is not None:
            self.recording.line = list(self.knock_line.times)
        line = self.knock_line.poll(now)
        if line is None:
            return
        ratios = knock_ratios(line)
        if self.recording is not None:
            self._record_line(ratios, len(line))
            return
        if morse_focus or self.learning is not None:
            return
        for i, k in enumerate(self.knocks()):
            if isinstance(k, dict) and knock_match(ratios, k.get("ratios", [])):
                self.last_knock = (i + 1, now)
                self.fire(f"knock:{i + 1}")
                return
        self.last_knock = (0, now)

    def _record_line(self, ratios: list, n: int) -> None:
        rec = self.recording
        if rec.stage == 1:
            rec.first, rec.stage, rec.result = ratios, 2, ""
            return
        if knock_match(ratios, rec.first):
            lst = self.knocks()
            while len(lst) < MAX_KNOCKS:
                lst.append(None)
            lst[rec.slot] = {"n": n, "ratios": average_ratios(rec.first, ratios)}
            rec.result = "saved"
            self.on_save("knocks", lst[:MAX_KNOCKS])
            self.recording = None
            self.last_knock = (rec.slot + 1, 0.0)
        else:
            rec.result, rec.stage, rec.first = "mismatch", 1, []

    def _melody(self, frame, now: float) -> None:
        note = self.seg.feed(frame.voiced, frame.f0, now)
        lrn = self.learning
        if lrn is not None and not lrn.result:
            if note is not None:
                lrn.notes = (lrn.notes + [note])[-5:]
                lrn.last_t = now
            elif len(lrn.notes) >= 2 and now - lrn.last_t > RESET_S:
                take = tuple(lrn.notes)
                lrn.notes = []
                if lrn.stage == 1:
                    lrn.first, lrn.stage, lrn.mismatch = take, 2, False
                elif take == lrn.first:
                    lrn.result = take
                else:
                    lrn.first, lrn.stage, lrn.mismatch = (), 1, True
            return
        if note is None:
            self.line.expire(now)
            return
        self.line.add(note, now)
        self.recent.append((note, now))
        if self.focused("morse", now) or self.recording is not None:
            return
        mel = self.line.match(self.melodies())
        if mel:
            self.last_melody = (mel, now)
            self.fire("melody:" + " ".join(mel))

    def _morse(self, frame, now: float) -> None:
        focus = self.focused("morse", now)
        if not focus and not self.morse_wanted():
            self.morse.feed(False, now)
            return
        letters, words = self.morse.feed(bool(frame.voiced), now)
        for ch in letters:
            self.on_letter(ch)
        for w in words:
            self.fire(f"morse:{w}")
