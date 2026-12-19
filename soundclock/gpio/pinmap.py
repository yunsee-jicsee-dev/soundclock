"""라즈베리파이 40핀 헤더 표 (물리 번호 ↔ BCM, 전원, 기본 기능)."""
from __future__ import annotations

from dataclasses import dataclass

# 물리 번호 → BCM 번호 (전원·GND는 없음)
PHYS_TO_BCM = {
    3: 2, 5: 3, 7: 4, 8: 14, 10: 15, 11: 17, 12: 18, 13: 27, 15: 22, 16: 23, 18: 24, 19: 10,
    21: 9, 22: 25, 23: 11, 24: 8, 26: 7, 27: 0, 28: 1, 29: 5, 31: 6, 32: 12, 33: 13, 35: 19,
    36: 16, 37: 26, 38: 20, 40: 21,
}
BCM_TO_PHYS = {b: p for p, b in PHYS_TO_BCM.items()}
POWER = {1: "3V3", 17: "3V3", 2: "5V", 4: "5V",
         6: "GND", 9: "GND", 14: "GND", 20: "GND", 25: "GND", 30: "GND", 34: "GND", 39: "GND"}
ALT_NAMES = {
    0: "ID_SD", 1: "ID_SC", 2: "SDA1", 3: "SCL1", 4: "GPCLK0", 14: "TXD", 15: "RXD",
    18: "PWM0", 12: "PWM0", 13: "PWM1", 19: "PWM1",
    7: "SPI0 CE1", 8: "SPI0 CE0", 9: "SPI0 MISO", 10: "SPI0 MOSI", 11: "SPI0 SCLK",
    16: "SPI1 CE2", 17: "SPI1 CE1", 20: "SPI1 MOSI", 21: "SPI1 SCLK",
}


@dataclass(frozen=True)
class HeaderPin:
    phys: int
    bcm: int            # 전원·GND면 -1
    kind: str           # gpio · 3V3 · 5V · GND
    alt: str            # 기본 기능 이름 (없으면 "")


def header() -> list[HeaderPin]:
    out = []
    for phys in range(1, 41):
        if phys in POWER:
            out.append(HeaderPin(phys, -1, POWER[phys], ""))
        else:
            bcm = PHYS_TO_BCM[phys]
            out.append(HeaderPin(phys, bcm, "gpio", ALT_NAMES.get(bcm, "")))
    return out


def pin_label(bcm: int) -> str:
    return f"GPIO{bcm} (핀 {BCM_TO_PHYS[bcm]})"


def ascii_pinout(locked: dict[int, str], names: dict[int, str], levels: dict[int, bool] | None = None) -> str:
    """터미널용 그림. locked: 잠긴 BCM → 까닭, names: 등록 BCM → 이름, levels: BCM → HIGH."""
    levels = levels or {}

    def cell(hp: HeaderPin, left: bool) -> str:
        if hp.bcm < 0:
            text = hp.kind
        else:
            tag = names.get(hp.bcm) or (f"[{locked[hp.bcm]}]" if hp.bcm in locked else hp.alt)
            lv = {True: "●", False: "○"}.get(levels.get(hp.bcm), " ")
            text = f"{tag} GPIO{hp.bcm} {lv}" if left else f"{lv} GPIO{hp.bcm} {tag}"
        return text.rjust(26) if left else text.ljust(26)

    rows = header()
    lines = []
    for i in range(0, 40, 2):
        a, b = rows[i], rows[i + 1]
        lines.append(f"{cell(a, True)} {a.phys:>2} | {b.phys:<2} {cell(b, False)}".rstrip())
    return "\n".join(lines)
