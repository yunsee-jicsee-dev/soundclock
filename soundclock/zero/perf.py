"""제로 성능 (3.3): 2초마다 오는 status → 성능 창 그래프의 점 하나.

에이전트 2.1은 status에 perf(코어별 CPU·클럭·메모리·디스크·네트워크·프로세스)를 싣는다.
예전 에이전트(2.0 이하)는 전체 CPU·메모리·온도만 있어서, 그것만 그린다.
"""
from __future__ import annotations

ITEMS = ("cpu", "mem", "disk", "net", "temp")


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def point(st: dict) -> dict:
    """status 메시지 → {cpu, cores, mem, disk, dr, dw, rx, tx, temp} (모르는 값은 None)."""
    perf = st.get("perf") if isinstance(st.get("perf"), dict) else {}
    mem = st.get("mem")
    mem_pct = None
    if isinstance(mem, list) and len(mem) == 2 and _num(mem[1]):
        mem_pct = max(0.0, min(100.0, _num(mem[0] or 0) * 100.0 / _num(mem[1])))
    cores = perf.get("cores")
    cores = [max(0.0, min(100.0, _num(c) or 0.0)) for c in cores][:16] if isinstance(cores, list) else None
    disk = perf.get("disk") if isinstance(perf.get("disk"), dict) else {}
    net = perf.get("net") if isinstance(perf.get("net"), dict) else None
    rx = tx = None
    if net is not None:
        rx = tx = 0.0
        for v in net.values():
            if isinstance(v, list) and len(v) == 2:
                rx += _num(v[0]) or 0.0
                tx += _num(v[1]) or 0.0
    return {"cpu": _num(st.get("cpu")), "cores": cores or None, "mem": mem_pct,
            "disk": _num(disk.get("busy")), "dr": _num(disk.get("r")), "dw": _num(disk.get("w")),
            "rx": rx, "tx": tx, "temp": _num(st.get("temp"))}


def series(points, item: str, core: int | None = None) -> list:
    """성능 창 항목 하나의 값들 (모르는 값은 빼지 않고 None)."""
    out = []
    for p in points:
        if item == "cpu" and core is not None:
            cs = p.get("cores")
            out.append(cs[core] if isinstance(cs, list) and core < len(cs) else None)
        elif item == "net":
            out.append(None if p.get("rx") is None else (p.get("rx") or 0.0) + (p.get("tx") or 0.0))
        elif item == "disk" and p.get("disk") is None and p.get("dr") is not None:
            out.append((p.get("dr") or 0.0) + (p.get("dw") or 0.0))
        else:
            out.append(p.get(item))
    return out


def has_detail(points) -> bool:
    """에이전트 2.1 이상의 값(코어별 CPU)이 있는지."""
    return any(p.get("cores") for p in points)


def rate(bps) -> str:
    """바이트/초 → "0B/s"·"850K/s"·"1.2M/s" (좁은 칸용)."""
    b = float(bps or 0)
    if b >= 1 << 20:
        return f"{b / (1 << 20):.1f}M/s"
    if b >= 1024:
        return f"{b / 1024:.0f}K/s"
    return f"{b:.0f}B/s"
