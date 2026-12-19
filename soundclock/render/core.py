"""그리기 핵심 고르기: C 모듈(liblcdcore.so)이 있으면 그것, 없으면 같은 규칙의 numpy 구현."""
from __future__ import annotations

import warnings
from pathlib import Path

DEFAULT_LIB = Path(__file__).resolve().parents[2] / "lcdcore" / "liblcdcore.so"


def rgb565(r: int, g: int, b: int) -> int:
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def load_core(prefer: str = "c", lib_path: Path | None = None):
    from .core_np import NumpyCore
    if prefer == "numpy":
        return NumpyCore()
    try:
        from .core_c import CCore
        return CCore(Path(lib_path) if lib_path else DEFAULT_LIB)
    except OSError as e:
        warnings.warn(f"C 그리기 모듈을 못 읽어서 numpy로 그려요 (최대 30fps): {e}", UserWarning, stacklevel=2)
        return NumpyCore()
