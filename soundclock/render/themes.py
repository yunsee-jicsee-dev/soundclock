"""LCD 색 테마 7가지 (RGB565). 앞의 3개는 1차와 같다."""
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
    Theme("주황 LCD", _hex(0x2A1400), _hex(0xD06A10), _hex(0x000000), _hex(0xFF8C1A)),
    Theme("레드 LED", _hex(0xFF4A3A), _hex(0x3A0C08), _hex(0xFFC0B0), _hex(0x060202)),
    Theme("아이스 블루", _hex(0x6CC8FF), _hex(0x0C2638), _hex(0xE2F4FF), _hex(0x02060A)),
    Theme("흰 종이", _hex(0x2B2B2B), _hex(0xBEB8A6), _hex(0xB3322A), _hex(0xEAE6DA)),
)
