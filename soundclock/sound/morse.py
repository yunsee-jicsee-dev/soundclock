"""모스 부호: 휘파람 길이로 점·선을 가리고 글자로 바꾼다. 글자를 점·선 시간표로 바꾼다.

- 점 길이(unit)는 처음 0.1초(12WPM)에서 시작해 신호마다 따라간다 (5~25 WPM).
- 신호 사이 쉼이 점 3개 길이를 넘으면 글자 끝, 7개를 넘으면 단어 끝.
"""
from __future__ import annotations

CODE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
    "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
    "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.", ".": ".-.-.-", ",": "--..--",
    "?": "..--..", "/": "-..-.",
}
DECODE = {v: k for k, v in CODE.items()}
UNIT_MIN, UNIT_MAX = 1.2 / 25, 1.2 / 5


def wpm_unit(wpm: float) -> float:
    return 1.2 / wpm


def timings(text: str, wpm: float = 12.0) -> list[tuple[bool, float]]:
    """글자 → [(켜짐?, 초), …]. 모르는 글자는 건너뛴다."""
    u = wpm_unit(wpm)
    out: list[tuple[bool, float]] = []
    words = [w for w in text.upper().split(" ") if w]
    for wi, word in enumerate(words):
        letters = [c for c in word if c in CODE]
        for li, ch in enumerate(letters):
            code = CODE[ch]
            for si, sym in enumerate(code):
                out.append((True, u if sym == "." else 3 * u))
                if si < len(code) - 1:
                    out.append((False, u))
            if li < len(letters) - 1:
                out.append((False, 3 * u))
        if wi < len(words) - 1:
            out.append((False, 7 * u))
    return out


class MorseDecoder:
    def __init__(self, unit: float = 0.1):
        self.unit = unit
        self.symbols = ""              # 지금 글자의 점·선
        self.word = ""                 # 지금 단어
        self.text = ""                 # 받은 글자 흐름 (화면용)
        self._on_since: float | None = None
        self._off_since: float | None = None

    @property
    def wpm(self) -> float:
        return 1.2 / self.unit

    def reset(self) -> None:
        self.symbols = ""
        self.word = ""
        self._on_since = None
        self._off_since = None

    def clear_text(self) -> None:
        self.text = ""

    def feed(self, tone: bool, t: float) -> tuple[list[str], list[str]]:
        """한 프레임. (새로 끝난 글자들, 새로 끝난 단어들)을 돌려준다."""
        letters: list[str] = []
        words: list[str] = []
        if tone:
            if self._on_since is None:
                self._on_since = t
                self._off_since = None
            return letters, words
        if self._on_since is not None:                     # 신호 하나가 끝남
            d = t - self._on_since
            self._on_since = None
            self._off_since = t
            if d < 0.02:
                return letters, words
            if d < 2 * self.unit:
                self.symbols += "."
                self.unit = min(UNIT_MAX, max(UNIT_MIN, 0.8 * self.unit + 0.2 * d))
            else:
                self.symbols += "-"
                self.unit = min(UNIT_MAX, max(UNIT_MIN, 0.8 * self.unit + 0.2 * d / 3))
            self.symbols = self.symbols[-7:]
            return letters, words
        if self._off_since is None:
            return letters, words
        gap = t - self._off_since
        if self.symbols and gap > 2.5 * self.unit:
            ch = DECODE.get(self.symbols, "?")
            self.symbols = ""
            self.word += ch
            self.text = (self.text + ch)[-60:]
            letters.append(ch)
        if self.word and gap > 6 * self.unit:
            words.append(self.word)
            self.word = ""
            self.text = (self.text + " ")[-60:]
            self._off_since = None
        return letters, words


def morse_audio(steps, hz: float = 700.0) -> "np.ndarray":
    """시간표 → 스피커 소리 (700Hz, 앞뒤 5ms 페이드)."""
    import numpy as np

    from .tones import sine, silence
    parts = [sine(hz, d, 0.7, 5.0) if on else silence(d) for on, d in steps]
    return np.concatenate(parts) if parts else np.zeros(0)
