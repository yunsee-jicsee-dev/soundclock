"""LCD 색 테마 3가지 (RGB565)."""
from __future__ import annotations

from dataclasses import dataclass

from .core import rgb565


def _hex(v: int) -> int:
    return rgb565((v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF)


@dataclass(frozen=True)
class Theme:
    name: str
    fg: int
    dim: int
    accent: int
    bg: int


THEMES = (
    Theme("닉시 주황", _hex(0xFF8A2A), _hex(0x3A1A08), _hex(0xFFD09A), _hex(0x050302)),
    Theme("VFD 청록", _hex(0x3FF0D0), _hex(0x0A2E28), _hex(0xC8FFF4), _hex(0x020605)),
    Theme("게임보이", _hex(0x9BBC0F), _hex(0x1F3A0C), _hex(0xE0F8A0), _hex(0x0F2A0F)),
)
