"""글자를 미리 그려 8비트 알파 마스크로 캐시해 둔다 (Pillow)."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FACES = {"nixie": "NixieOne-Regular.ttf", "ui": "Galmuri11.ttf", "small": "Galmuri9.ttf",
         "ui_zh": "fusion-pixel-12px-proportional-zh_hans.ttf",
         "small_zh": "fusion-pixel-10px-proportional-zh_hans.ttf"}
PIXEL_FACES = ("ui", "small", "ui_zh", "small_zh")          # 픽셀 글꼴: 안티에일리어싱 없이
MASK_CAP = 6000            # 마스크 캐시 상한 (로그·작업 출력처럼 줄이 끝없이 바뀌어도 메모리가 늘지 않게)


def missing_fonts(fonts_dir: Path) -> list[str]:
    """없는 글꼴 파일 이름들 (없으면 화면을 그리다 "cannot open resource"로 멈춘다)."""
    return sorted({f for f in FACES.values() if not (Path(fonts_dir) / f).is_file()})


class FontBank:
    def __init__(self, fonts_dir: Path):
        self.dir = Path(fonts_dir)
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._masks: dict[tuple, np.ndarray] = {}
        self._memo: dict = {}
        self._fits: dict = {}

    def font(self, face: str, size: int) -> ImageFont.FreeTypeFont:
        key = (face, size)
        if key not in self._fonts:
            self._fonts[key] = ImageFont.truetype(str(self.dir / FACES[face]), size)
        return self._fonts[key]

    def mask(self, text: str, face: str, size: int, glow: int = 0) -> np.ndarray:
        key = (text, face, size, glow)
        cached = self._masks.get(key)
        if cached is not None:
            return cached
        font = self.font(face, size)
        ascent, descent = font.getmetrics()
        pad = glow * 2
        width = max(1, int(math.ceil(font.getlength(text)))) + 2 * pad
        img = Image.new("L", (width, ascent + descent + 2 * pad), 0)
        draw = ImageDraw.Draw(img)
        if face in PIXEL_FACES:
            draw.fontmode = "1"
        draw.text((pad, pad), text, font=font, fill=255)
        arr = np.asarray(img, dtype=np.uint8)
        if glow:
            blur = np.asarray(img.filter(ImageFilter.GaussianBlur(glow)), dtype=np.float32) * 0.6
            arr = np.maximum(arr, blur.astype(np.uint8))
        arr = np.ascontiguousarray(arr)
        if len(self._masks) >= MASK_CAP:
            for k in list(self._masks)[:MASK_CAP // 2]:      # 오래된 절반을 버린다
                del self._masks[k]
        self._masks[key] = arr
        return arr

    def measure(self, text: str, face: str, size: int) -> tuple[int, int]:
        m = self.mask(text, face, size)
        return m.shape[1], m.shape[0]

    def width(self, text: str, face: str, size: int) -> int:
        """그리지 않고 너비만 (마스크 캐시를 늘리지 않는다)."""
        return int(math.ceil(self.font(face, size).getlength(text)))

    def fit(self, text: str, face: str, size: int, width: int, ell: str = "…") -> str:
        """width 픽셀에 들어가게 자른다. 넘치면 끝을 …로 (목록 줄의 글자가 겹치지 않게)."""
        key = (text, face, size, width)
        hit = self._fits.get(key)
        if hit is not None:
            return hit
        font = self.font(face, size)
        if font.getlength(text) <= width:
            out = text
        elif width <= font.getlength(ell):
            out = ""
        else:
            lo, hi = 0, len(text)
            while lo < hi:                      # 들어가는 가장 긴 앞부분
                mid = (lo + hi + 1) // 2
                if font.getlength(text[:mid].rstrip() + ell) <= width:
                    lo = mid
                else:
                    hi = mid - 1
            out = text[:lo].rstrip() + ell
        if len(self._fits) > 4000:
            self._fits.clear()
        self._fits[key] = out
        return out

    def ink_span(self, text: str, face: str, size: int) -> tuple[int, int]:
        """마스크(여백 없는 것) 안에서 글자 잉크가 차지하는 줄 범위 [top, bottom)."""
        box = self.font(face, size).getbbox(text)
        return int(box[1]), int(box[3])

    def memo(self, key, make):
        """페이지가 미리 합성해 두는 마스크(유령 숫자 등)용 캐시."""
        if key not in self._memo:
            self._memo[key] = make()
        return self._memo[key]
