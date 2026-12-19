"""제로 이름 붙이기: "제로" → "제로 2" (제로가 여러 대일 때), 숫자 뒤 조사 맞추기.

한국어 조사는 숫자를 읽은 소리를 따른다: 1(일)·3(삼)은 받침이 있고 2(이)·4(사)는 없다.
"제로"는 받침이 없어서 원래 말에는 가·는·를·와·로가 붙어 있다. "제로 3"이 되면 이·은·을·과·으로로 바꾼다.
"""
from __future__ import annotations

import re

_HAS_FINAL = (True, True, False, True, False, False, True, True, True, False)   # 영 일 이 삼 사 오 육 칠 팔 구
_RIEUL = (1, 7, 8)                                                           # ㄹ 받침: "으로"가 아니라 "로"
_SWAP = {"가": ("이", "가"), "는": ("은", "는"), "를": ("을", "를"), "와": ("과", "와"), "로": ("으로", "로")}
_LEAD_KO = re.compile(r"^제로(가|는|를|와|로|에서|에게|에|의|도|만|까지|부터)?(?![가-힣])")
_LEAD_ZH = re.compile(r"^Zero(?![A-Za-z0-9])")


def josa(n: int, final: str, plain: str) -> str:
    """숫자 n 뒤에 붙일 조사. final은 받침 있을 때(이·은·을·과·으로), plain은 없을 때."""
    d = abs(int(n)) % 10
    if final == "으로":
        return plain if (not _HAS_FINAL[d] or d in _RIEUL) else final
    return final if _HAS_FINAL[d] else plain


def zero_name(slot: int, lang: str = "ko", multi: bool = True) -> str:
    """"제로 2" / "Zero 2" (여러 대가 아니면 그냥 "제로")."""
    zh = lang == "zh"
    if not multi or slot <= 0:
        return "Zero" if zh else "제로"
    return f"Zero {slot}" if zh else f"제로 {slot}"


def slotify(text: str, slot: int, lang: str = "ko") -> str:
    """맨 앞의 "제로"(조사 포함)를 "제로 N"으로. 앞에 "제로"가 없으면 "제로 N · "을 붙인다."""
    if not text or slot <= 0:
        return text
    if lang == "zh":
        m = _LEAD_ZH.match(text)
        return f"Zero {slot}{text[m.end():]}" if m else f"Zero {slot} · {text}"
    m = _LEAD_KO.match(text)
    if not m:
        return f"제로 {slot} · {text}"
    p = m.group(1) or ""
    tail = josa(slot, *_SWAP[p]) if p in _SWAP else p
    return f"제로 {slot}{tail}{text[m.end():]}"
