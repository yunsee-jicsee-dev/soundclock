"""터미널 명령: gpio · do · status · zero.

  python3 -m soundclock gpio                      # 등록 핀 표 (실행 중일 때)
  python3 -m soundclock gpio pinout               # 40핀 그림
  python3 -m soundclock gpio stats [핀] [--days N] [--csv]
  python3 -m soundclock gpio log [핀] [-n N] [--csv]
  python3 -m soundclock gpio <핀> on|off|toggle|pulse[:ms]|N%|Ndeg
  python3 -m soundclock do <동작>                 # gpio:lamp:on, scene:movie, open:pins ...
  python3 -m soundclock status                    # 화면·온도·켜진 핀 + 제로·인터넷 한 줄씩
  python3 -m soundclock zero                      # 제로 연결 자세히 (SSH로 점검할 때)

stats·log는 꺼져 있어도 pinstats.json과 기록 파일을 직접 읽는다. 나머지는 실행 중이어야 한다.
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
import time
import unicodedata
from pathlib import Path

from . import ctl

NOT_RUNNING = "SOUND CLOCK이 실행 중이 아니에요"
METRICS = ("changes", "on_s", "presses", "pulses")
HEAD = {"changes": "바뀜", "on_s": "켜짐", "presses": "눌림", "pulses": "펄스"}


def _w(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s: str, n: int) -> str:
    return s + " " * max(0, n - _w(s))


def table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    widths = [max(_w(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(_pad(c, widths[i]) for i, c in enumerate(r)).rstrip() for r in rows)


def _dur(s: float) -> str:
    from .ui.fmt import dur
    return dur(s, "ko")


def _source(src: str) -> str:
    from .ui.fmt import source_name
    return source_name(src, "ko")


def _ask(msg: dict, path: Path | None = None) -> dict | None:
    try:
        return ctl.request(path or ctl.socket_path(), msg)
    except (OSError, ValueError):
        return None


def _out(text: str, out) -> None:
    out.write(text + ("\n" if not text.endswith("\n") else ""))


def _metric_text(m: str, v: float) -> str:
    return _dur(v) if m == "on_s" else f"{v:.0f}"


def cmd_list(out, path) -> int:
    snap = _ask({"cmd": "gpio"}, path)
    if snap is None:
        _out(NOT_RUNNING, out)
        return 1
    rows = [["이름", "GPIO", "종류", "값", "이어진 시간", "오늘 바뀜", "마지막 출처"]]
    from .ui.fmt import mode_name, state_text
    for p in snap["pins"]:
        val = "오류: " + p["error"] if p["error"] else state_text(p["mode"], p["value"], p["on"], "ko")
        rows.append([p["name"], str(p["gpio"]), mode_name(p["mode"], "ko"), val, _dur(p["on_for_s"]),
                     f"{p['today']['changes']:.0f}", _source(p["last_source"])])
    head = f"GPIO: {snap['backend']}" + (f" — {snap['error']}" if snap["error"] else "")
    _out(head, out)
    _out(table(rows) if snap["pins"] else "등록한 핀이 없어요 (config.toml [gpio.pins.<이름>])", out)
    return 0


def cmd_set(name: str, value: str, out, path) -> int:
    r = _ask({"cmd": "set", "name": name, "value": value}, path)
    if r is None:
        _out(NOT_RUNNING, out)
        return 1
    if not r.get("ok"):
        _out(r.get("error", "실패했어요"), out)
        return 2
    _out(f"{name} = {r.get('value')}", out)
    return 0


def cmd_do(action: str, out, path) -> int:
    r = _ask({"cmd": "do", "action": action}, path)
    if r is None:
        _out(NOT_RUNNING, out)
        return 1
    if not r.get("ok"):
        _out(r.get("error", "실패했어요"), out)
        return 2
    _out("했어요: " + action, out)
    return 0


def cmd_status(out, path) -> int:
    r = _ask({"cmd": "status"}, path)
    if r is None:
        _out(NOT_RUNNING, out)
        return 1
    lines = [f"화면: {r.get('screen')}", f"테마: {r.get('theme')}", f"조작 모드: {'켜짐' if r.get('lcd_mode') else '꺼짐'}"]
    if r.get("temp") is not None:
        lines.append(f"CPU 온도: {r['temp']:.1f}°C")
    if r.get("pins_on") is not None:
        lines.append(f"켜진 출력 핀: {', '.join(r['pins_on']) or '없음'}")
    if r.get("next_schedule"):
        lines.append(f"다음 예약: {r['next_schedule']}")
    zs = [z for z in (r.get("zeros") or []) if isinstance(z, dict)]
    if len(zs) > 1:
        lines += [f"제로 {z.get('slot', i + 1)}: " + _zero_line(z) for i, z in enumerate(zs)]
    elif isinstance(r.get("zero"), dict):
        lines.append("제로: " + _zero_line(r["zero"]))
    n = r.get("net")
    if isinstance(n, dict):
        inet = "확인 중" if n.get("online") is None else ("연결됨" if n.get("online") else "끊김")
        via = f" ({n['route']})" if n.get("route") else ""
        lines.append(f"인터넷: {inet}{via}" + (" · USB로 새는 중! (LCD: 제로 연결 → 인터넷 길 되찾기)"
                                              if n.get("hijack") else ""))
    _out("\n".join(lines), out)
    return 0


def _zero_line(z: dict) -> str:
    line = str(z.get("state", ""))
    if z.get("online") and isinstance(z.get("latency_ms"), (int, float)):
        line += f" · {z['latency_ms']:.0f}ms"
    return line


def cmd_zero(out, path) -> int:
    r = _ask({"cmd": "zero"}, path)
    if r is None:
        _out(NOT_RUNNING, out)
        return 1
    if not r.get("ok"):
        _out(r.get("error", "실패했어요"), out)
        return 2
    zs = [z for z in (r.get("zeros") or []) if isinstance(z, dict)]
    if len(zs) > 1:                              # 제로 여러 대 (3.3): 한 대씩
        _out("\n\n".join(_zero_lines(z, f"제로 {z.get('slot', i + 1)}") for i, z in enumerate(zs)), out)
        return 0
    _out(_zero_lines(r, "제로"), out)
    return 0


def _zero_lines(r: dict, name: str) -> str:
    from .net.text import throttle_text
    lines = [f"{name}: {_zero_line(r)}"]
    if r.get("host") or r.get("model"):
        lines.append(f"이름: {r.get('host', '')} · {r.get('model', '')}")
    if r.get("online"):
        lines.append(f"길: {r.get('path', '')} {r.get('addr', '')}")
        temp = r.get("temp")
        lines.append(("온도: " + (f"{temp:.1f}°C" if isinstance(temp, (int, float)) else "-"))
                     + " · 전원: " + throttle_text(r.get("throttled"), "ko"))
    elif r.get("paired"):
        if r.get("problem"):
            lines.append(f"까닭: {r['problem']}")
        lines.append("찾는 주소: " + (", ".join(r.get("addrs") or []) or "-"))
        lines.append("할 일: 제로 전원과 데이터 케이블(가운데 USB 포트)을 확인, LCD 제로 연결 → 도움말")
    else:
        lines.append("할 일: LCD 메뉴 → 제로 → 제로 연결 → 찾기 · 짝 맺기")
    return "\n".join(lines)


def _offline_stats():
    from .gpio.stats import PinStats, default_stats_path
    st = PinStats()
    st.load(default_stats_path())
    return st


def cmd_stats(name: str | None, days: int, as_csv: bool, out, path) -> int:
    wall = time.time()
    r = _ask({"cmd": "stats", "name": name, "days": days}, path)
    if r is not None and not r.get("ok", True):
        _out(r.get("error", "실패했어요"), out)
        return 2
    if r is None:                        # 꺼져 있으면 파일에서
        st = _offline_stats()
        if name is not None:
            r = {"days": [{"date": d, **vals} for d, vals in st.last_days(name, wall, days)]}
        else:
            r = {"pins": [{"name": n, "today": st.sum_days(n, wall, 1), "week": st.sum_days(n, wall, 7)}
                          for n in sorted(st.pins)]}
    if name is not None:
        rows = [["날짜"] + [HEAD[m] for m in METRICS]]
        for d in r["days"]:
            rows.append([d["date"]] + [_metric_text(m, d[m]) for m in METRICS])
        csv_rows = [["date"] + list(METRICS)] + [[d["date"]] + [f"{d[m]:.1f}" for m in METRICS] for d in r["days"]]
    else:
        rows = [["이름"] + [f"오늘 {HEAD[m]}" for m in METRICS] + [f"7일 {HEAD[m]}" for m in METRICS]]
        csv_rows = [["pin"] + [f"today_{m}" for m in METRICS] + [f"week_{m}" for m in METRICS]]
        for p in r["pins"]:
            rows.append([p["name"]] + [_metric_text(m, p["today"][m]) for m in METRICS]
                        + [_metric_text(m, p["week"][m]) for m in METRICS])
            csv_rows.append([p["name"]] + [f"{p['today'][m]:.1f}" for m in METRICS]
                            + [f"{p['week'][m]:.1f}" for m in METRICS])
    if as_csv:
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(csv_rows)
        out.write(buf.getvalue())
    else:
        _out(table(rows) if len(rows) > 1 else "통계가 아직 없어요", out)
    return 0


def cmd_log(name: str | None, n: int, as_csv: bool, out, path) -> int:
    r = _ask({"cmd": "log", "name": name, "n": n}, path)
    if r is not None:
        rows = r.get("rows", [])
    else:
        from .gpio.pinlog import default_log_dir, read_log
        rows = read_log(default_log_dir(), name, n)
    if as_csv:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["time", "pin", "gpio", "old", "new", "source"])
        for x in rows:
            w.writerow([x["time"], x["pin"], x["gpio"], x["old"], x["new"], x["source"]])
        out.write(buf.getvalue())
        return 0
    if not rows:
        _out("기록이 아직 없어요", out)
        return 0
    _out(table([[x["time"], x["pin"], f"{x['old']}→{x['new']}", _source(x["source"])] for x in rows]), out)
    return 0


def cmd_pinout(out, config_path: Path | None) -> int:
    from .config import default_config_path, load_config
    from .gpio.pinctrl import run_pinctrl
    from .gpio.pinmap import ascii_pinout
    from .gpio.spec import locked_pins
    cfg, _ = load_config(config_path or default_config_path())
    table_, _ = run_pinctrl()
    levels = {g: line.high for g, line in table_.items()}
    names = {p.pin: p.name for p in cfg.gpio.pins}
    _out(ascii_pinout(locked_pins(cfg.lcd), names, levels), out)
    _out("[ ]는 잠긴 핀, ●/○는 지금 HIGH/LOW" + ("" if table_ else " (pinctrl 없음)"), out)
    return 0


def main(argv: list[str], out=None, path: Path | None = None) -> int:
    out = out or sys.stdout
    if not argv:
        return 2
    top, rest = argv[0], argv[1:]
    if top == "status":
        return cmd_status(out, path)
    if top == "zero":
        return cmd_zero(out, path)
    if top == "do":
        if len(rest) != 1:
            _out("사용법: python3 -m soundclock do <동작>   예) do gpio:lamp:on", out)
            return 2
        return cmd_do(rest[0], out, path)
    if top != "gpio":
        return 2
    if not rest:
        return cmd_list(out, path)
    sub = rest[0]
    if sub == "pinout":
        cfg_path = None
        if "--config" in rest:
            i = rest.index("--config")
            cfg_path = Path(rest[i + 1]) if i + 1 < len(rest) else None
        return cmd_pinout(out, cfg_path)
    if sub in ("stats", "log"):
        p = argparse.ArgumentParser(prog=f"python3 -m soundclock gpio {sub}", add_help=True)
        p.add_argument("name", nargs="?")
        p.add_argument("--csv", action="store_true")
        if sub == "stats":
            p.add_argument("--days", type=int, default=7)
            a = p.parse_args(rest[1:])
            return cmd_stats(a.name, max(1, min(8, a.days)), a.csv, out, path)
        p.add_argument("-n", type=int, default=50)
        a = p.parse_args(rest[1:])
        return cmd_log(a.name, max(1, min(200, a.n)), a.csv, out, path)
    if len(rest) == 2:
        return cmd_set(rest[0], rest[1], out, path)
    _out(__doc__.strip(), out)
    return 2


def log_rows(events, name: str | None, n: int) -> list[dict]:
    """실행 중인 앱의 최근 사건 → CLI 줄 (오래된 것부터)."""
    from .gpio.pinlog import _ts
    rows = [e for e in events if name is None or e.name == name][-n:]
    return [{"time": _ts(e.wall), "pin": e.name, "gpio": "", "old": e.old, "new": e.new, "source": e.source}
            for e in rows]


def fleet_info(app) -> list[dict]:
    """쓰는 제로마다 zero_info + slot (제로 1부터)."""
    zs = getattr(app, "zeros", None)
    if zs is not None:
        return [dict(zero_info(z), slot=s) for s, z in zs.items()]
    z = getattr(app, "zero", None)
    return [dict(zero_info(z), slot=1)] if z is not None else []


def zero_info(z) -> dict:
    """제로 연결 상태 (소켓으로 보낼 수 있는 값만)."""
    st = z.status if z.online else {}
    r = z.route
    return {"paired": z.paired, "enabled": z.enabled, "online": z.online, "state": z.state_text("ko"),
            "host": z.hello.get("host") or z.store.hostname, "model": z.hello.get("model") or z.store.model,
            "path": r.path if r else "", "addr": r.label() if r else "", "latency_ms": z.latency_ms,
            "temp": st.get("temp"), "throttled": st.get("throttled"), "problem": z.problem,
            "addrs": list(z.store.addrs)}


def ctl_handler(app):
    """실행 중인 App에 붙는 소켓 처리기."""
    from .gpio.actions import parse_action

    def handle(msg: dict) -> dict:
        cmd = msg.get("cmd")
        hub = app.hub
        net = getattr(app, "net", None)
        zeros = fleet_info(app) if cmd in ("zero", "status") else []
        if cmd == "zero":
            if not zeros:
                return {"ok": False, "error": "제로 연결을 못 써요 (프로그램을 다시 켜 보세요)"}
            return {"ok": True, **zeros[0], "zeros": zeros}
        if cmd == "status":
            res = {"ok": True, "screen": app.screen.top_id, "theme": app.state.theme, "lcd_mode": app.lcd_mode,
                   "temp": None, "pins_on": None, "next_schedule": None}
            if zeros:
                res["zero"], res["zeros"] = zeros[0], zeros
            if net is not None:
                res["net"] = {"online": net.online, "route": net.routes[0].get("dev", "") if net.routes else "",
                              "ssid": net.ssid, "hijack": bool(net.hijack)}
            if hub is not None:
                res["temp"] = hub.fan.temp if hub.fan.temp is not None else hub.fan.read_temp()
                res["pins_on"] = [n for n in hub.gpio.names if hub.gpio.spec(n).is_output and hub.gpio.is_on(n)]
                nxt = hub.next_schedule()
                if nxt:
                    res["next_schedule"] = nxt[1].strftime("%m/%d %H:%M") + f" {nxt[0].target}"
            return res
        if hub is None:
            return {"ok": False, "error": "GPIO가 꺼져 있어요"}
        if cmd == "gpio":
            return {"ok": True, **hub.snapshot()}
        if cmd == "set":
            err = hub.gpio.set(str(msg.get("name")), str(msg.get("value")), "terminal")
            if err:
                return {"ok": False, "error": err}
            return {"ok": True, "value": hub.gpio.value(str(msg.get("name")))}
        if cmd == "do":
            try:
                a = parse_action(str(msg.get("action")), allow_run=False)
            except ValueError as e:
                return {"ok": False, "error": str(e)}
            if a.kind in ("open", "lcd", "theme"):
                app.handle_lcd_command(str(a), app.clock())
                return {"ok": True}
            if a.kind == "notify":
                title, _, body = a.arg.partition("|")
                app.on_gpio_notice(title, body)
                return {"ok": True}
            err = hub.actions.run(a, "terminal", hub.clock())
            return {"ok": err is None, "error": err} if err else {"ok": True}
        if cmd == "stats":
            wall = hub.wall()
            hub.stats.flush(hub.clock(), wall)
            name = msg.get("name")
            days = int(msg.get("days") or 7)
            if name:
                if hub.gpio.spec(name) is None and name not in hub.stats.pins:
                    return {"ok": False, "error": f"'{name}' 핀이 없어요"}
                return {"ok": True, "days": [{"date": d, **v} for d, v in hub.stats.last_days(name, wall, days)]}
            return {"ok": True, "pins": [{"name": n, "today": hub.stats.sum_days(n, wall, 1),
                                          "week": hub.stats.sum_days(n, wall, 7)} for n in hub.gpio.names]}
        if cmd == "log":
            return {"ok": True, "rows": log_rows(list(hub.log.recent), msg.get("name"), int(msg.get("n") or 50))}
        return {"ok": False, "error": f"모르는 명령: {cmd}"}

    return handle


