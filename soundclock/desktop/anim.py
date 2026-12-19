"""알림 카드 시간표 (순수 로직): 들어옴 → 표시(마우스 올리면 멈춤) → 나감."""
from __future__ import annotations

ENTER_S = 0.36
SHOW_S = 4.0
EXIT_S = 0.24
PUSH_S = 0.22
MAX_CARDS = 3
MARGIN = 12
GAP = 8
CARD_W = 320
CARD_H = 76
OFFSCREEN = CARD_W + MARGIN


def _clamp01(p: float) -> float:
    return 0.0 if p < 0 else (1.0 if p > 1 else p)


def ease_out_cubic(p: float) -> float:
    p = _clamp01(p)
    return 1.0 - (1.0 - p) ** 3


def ease_in_cubic(p: float) -> float:
    return _clamp01(p) ** 3


def stack_tops(n: int) -> list[int]:
    return [MARGIN + i * (CARD_H + GAP) for i in range(n)]


class CardTimeline:
    def __init__(self, shown_at: float):
        self.shown_at = shown_at
        self._show_start = shown_at + ENTER_S
        self._pauses: list[tuple[float, float]] = []
        self._paused_since: float | None = None
        self._dismissed_at: float | None = None

    def pause(self, now: float) -> None:
        if self._paused_since is None and self._exit_start(now) is None:
            self._paused_since = now

    def resume(self, now: float) -> None:
        if self._paused_since is not None:
            self._pauses.append((self._paused_since, max(now, self._paused_since)))
            self._paused_since = None

    def dismiss(self, now: float) -> None:
        if self._exit_start(now) is None:
            self.resume(now)
            self._dismissed_at = now

    def _paused_total(self, now: float) -> float:
        """표시 단계가 시작된 뒤 멈춰 있던 시간."""
        spans = list(self._pauses)
        if self._paused_since is not None:
            spans.append((self._paused_since, now))
        total = 0.0
        for a, b in spans:
            a, b = max(a, self._show_start), min(b, now)
            if b > a:
                total += b - a
        return total

    def _exit_start(self, now: float) -> float | None:
        natural = None
        if self._paused_since is None:
            t = self._show_start + SHOW_S + self._paused_total(now)
            if t <= now:
                natural = t
        if self._dismissed_at is not None and self._dismissed_at <= now:
            return self._dismissed_at if natural is None else min(natural, self._dismissed_at)
        return natural

    def x_offset(self, now: float) -> float:
        ex = self._exit_start(now)
        if ex is not None:
            return ease_in_cubic((now - ex) / EXIT_S) * OFFSCREEN
        return (1.0 - ease_out_cubic((now - self.shown_at) / ENTER_S)) * OFFSCREEN

    def opacity(self, now: float) -> float:
        ex = self._exit_start(now)
        if ex is not None:
            return 1.0 - ease_in_cubic((now - ex) / EXIT_S)
        return ease_out_cubic((now - self.shown_at) / ENTER_S)

    def progress(self, now: float) -> float:
        shown = now - self._show_start - self._paused_total(now)
        return 1.0 - min(SHOW_S, max(0.0, shown)) / SHOW_S

    def leaving(self, now: float) -> bool:
        """나가기 시작했는지 (dismiss 했거나 표시 시간이 다 참)."""
        return self._exit_start(now) is not None

    def done(self, now: float) -> bool:
        ex = self._exit_start(now)
        return ex is not None and now - ex >= EXIT_S
