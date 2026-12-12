"""핀 예약 (LCD에서 만드는 10개, 상태 파일 schedules[])과 분 단위 시각 엔진.

벽시계 점프 규칙: 앞으로 2분 넘게 튀면 마지막 2분 안의 예약만 실행하고,
뒤로 튀면 아무것도 실행하지 않는다 (같은 분이 두 번 실행되지 않게).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

ACTIONS = ("on", "off", "toggle", "25%", "50%", "75%", "scene")
DAY_NAMES = {"ko": "월화수목금토일", "zh": "一二三四五六日"}


@dataclass
class ScheduleItem:
    hh: int = 7
    mm: int = 0
    days: list = field(default_factory=lambda: [True] * 7)     # 월~일
    target: str = ""            # 핀 이름 또는 "scene:<이름>"
    action: str = "on"          # on · off · toggle · N% · scene
    enabled: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> "ScheduleItem":
        return cls(d["hh"], d["mm"], list(d["days"]), d["target"], d["action"], d["enabled"])

    def to_dict(self) -> dict:
        return {"hh": self.hh, "mm": self.mm, "days": list(self.days), "target": self.target,
                "action": self.action, "enabled": self.enabled}

    @property
    def is_scene(self) -> bool:
        return self.target.startswith("scene:")

    def action_text(self) -> str:
        if self.is_scene:
            return self.target
        return f"gpio:{self.target}:{self.action}"

    def matches(self, when: datetime) -> bool:
        return (self.enabled and bool(self.target) and when.hour == self.hh
                and when.minute == self.mm and self.days[when.weekday()])

    def days_text(self, lang: str = "ko") -> str:
        names = DAY_NAMES.get(lang, DAY_NAMES["ko"])
        if all(self.days):
            return "매일" if lang != "zh" else "每天"
        if self.days == [True] * 5 + [False] * 2:
            return "평일" if lang != "zh" else "工作日"
        if self.days == [False] * 5 + [True] * 2:
            return "주말" if lang != "zh" else "周末"
        return "".join(n for n, on in zip(names, self.days) if on) or "-"


class MinuteTicker:
    def __init__(self):
        self.last: int | None = None

    def step(self, wall: float) -> list[datetime]:
        """새로 다다른 분들 (보통 0개나 1개)."""
        cur = int(wall // 60)
        if self.last is None:
            self.last = cur
            return []
        if cur <= self.last:
            self.last = min(self.last, cur)
            return []
        start = max(self.last + 1, cur - 1)
        self.last = cur
        return [datetime.fromtimestamp(m * 60) for m in range(start, cur + 1)]


def due(items: list[ScheduleItem], when: datetime) -> list[ScheduleItem]:
    return [it for it in items if it.matches(when)]


def next_due(items: list[ScheduleItem], wall: float) -> tuple[ScheduleItem, datetime] | None:
    """앞으로 7일 안에 처음 오는 예약."""
    best = None
    base = datetime.fromtimestamp(wall).replace(second=0, microsecond=0)
    for it in items:
        if not it.enabled or not it.target or not any(it.days):
            continue
        for d in range(8):
            cand = (base + timedelta(days=d)).replace(hour=it.hh, minute=it.mm)
            if cand <= base or not it.days[cand.weekday()]:
                continue
            if best is None or cand < best[1]:
                best = (it, cand)
            break
    return best
