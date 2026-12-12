"""알림 카드 시안 A(깔끔한 카드)를 cairo + Pango로 그린다. 원점에서 320×76."""
from __future__ import annotations

import math
from pathlib import Path

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from .anim import CARD_H, CARD_W  # noqa: E402

RADIUS = 12
PAD = 12
ICON_D = 32
TEXT_X = 54
TEXT_W = 254
BAR_Y, BAR_H = 73, 3


def _rgb(hex_: str, a: float = 1.0) -> tuple[float, float, float, float]:
    v = int(hex_.lstrip("#"), 16)
    return ((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255, a


LIGHT = dict(bg=_rgb("FFFFFF"), border=(0, 0, 0, 0.18), title=_rgb("1F1F1F"), body=_rgb("5E5E5E"),
             accent=_rgb("378ADD"))
DARK = dict(bg=_rgb("1F1F1F"), border=(1, 1, 1, 0.18), title=_rgb("EDEDED"), body=_rgb("A3A3A3"),
            accent=_rgb("85B7EB"))


def _rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


WJ = "\u2060"          # WORD JOINER: 줄바꿈을 막고 화면에는 안 보임


def keep_all(text: str) -> str:
    """한글 낱말 안에서 줄이 바뀌지 않게(CSS word-break: keep-all처럼) 음절 사이에 WJ를 넣는다."""
    out = []
    for i, ch in enumerate(text):
        if i and "\uac00" <= ch <= "\ud7a3" and "\uac00" <= text[i - 1] <= "\ud7a3":
            out.append(WJ)
        out.append(ch)
    return "".join(out)


def _layout(cr, text, family, px, weight, color, max_lines):
    layout = PangoCairo.create_layout(cr)
    fd = Pango.FontDescription()
    fd.set_family(family)
    fd.set_absolute_size(px * Pango.SCALE)
    fd.set_weight(weight)
    layout.set_font_description(fd)
    layout.set_width(TEXT_W * Pango.SCALE)
    layout.set_wrap(Pango.WrapMode.WORD)
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_height(-max_lines)
    layout.set_text(keep_all(text), -1)
    return layout


def body_lines(body: str, family: str = "Noto Sans CJK KR") -> list[str]:
    """본문이 카드에서 어떻게 줄바꿈되는지 (테스트·확인용)."""
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
    layout = _layout(cr, body, family, 12, Pango.Weight.NORMAL, None, 2)
    raw = layout.get_text().encode("utf-8")
    lines = []
    for i in range(layout.get_line_count()):
        ln = layout.get_line_readonly(i)
        lines.append(raw[ln.start_index:ln.start_index + ln.length].decode("utf-8").replace(WJ, "").strip())
    return lines


def family_for(text: str) -> str:
    """한글이 있으면 KR, 한자만 있으면 SC(간체) 글꼴."""
    if any("\uac00" <= ch <= "\ud7a3" for ch in text):
        return "Noto Sans CJK KR"
    if any("\u4e00" <= ch <= "\u9fff" for ch in text):
        return "Noto Sans CJK SC"
    return "Noto Sans CJK KR"


def paint_card(cr, title: str, body: str, progress: float, dark: bool, family: str | None = None) -> None:
    c = DARK if dark else LIGHT
    family = family or family_for(title + body)
    cr.save()
    _rounded(cr, 0, 0, CARD_W, CARD_H, RADIUS)
    cr.clip()
    cr.set_source_rgba(*c["bg"])
    cr.paint()

    # 아이콘: 강조색 14% 원 + 사인파 한 주기 반
    cx, cy = PAD + ICON_D / 2, PAD + ICON_D / 2
    cr.arc(cx, cy, ICON_D / 2, 0, 2 * math.pi)
    cr.set_source_rgba(*c["accent"][:3], 0.14)
    cr.fill()
    cr.set_source_rgba(*c["accent"])
    cr.set_line_width(1.5)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    x0, span, amp = cx - 10, 20, 5
    for i in range(41):
        x = x0 + span * i / 40
        y = cy - amp * math.sin(3 * math.pi * i / 40)
        cr.line_to(x, y) if i else cr.move_to(x, y)
    cr.stroke()

    # 글자
    t = _layout(cr, title, family, 13, Pango.Weight.MEDIUM, c["title"], 1)
    cr.set_source_rgba(*c["title"])
    cr.move_to(TEXT_X, 13)
    PangoCairo.show_layout(cr, t)
    b = _layout(cr, body, family, 12, Pango.Weight.NORMAL, c["body"], 2)
    cr.set_source_rgba(*c["body"])
    cr.move_to(TEXT_X, 35)
    PangoCairo.show_layout(cr, b)

    # 진행 막대
    cr.set_source_rgba(*c["accent"])
    cr.rectangle(0, BAR_Y, CARD_W * max(0.0, min(1.0, progress)), BAR_H)
    cr.fill()
    cr.restore()

    # 1px 테두리
    cr.save()
    _rounded(cr, 0.5, 0.5, CARD_W - 1, CARD_H - 1, RADIUS - 0.5)
    cr.set_source_rgba(*c["border"])
    cr.set_line_width(1)
    cr.stroke()
    cr.restore()


def render_card_png(path, title: str, body: str, progress: float, dark: bool) -> None:
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, CARD_W, CARD_H)
    paint_card(cairo.Context(surf), title, body, progress, dark)
    surf.write_to_png(str(Path(path)))
