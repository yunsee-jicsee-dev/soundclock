"""NetworkManager (nmcli): Wi-Fi 목록·연결·지우기, 유선 장치, 인터넷 연결 상태, 제로 USB 인터넷 나눠 주기.

Raspberry Pi OS Bookworm·Trixie는 NetworkManager를 쓴다. 바탕 화면 사용자(우리 앱)는 보통
sudo 없이 nmcli로 바꿀 수 있고, 안 되면 sudo -n으로 한 번 더 해 본다.
"""
from __future__ import annotations

from dataclasses import dataclass

from .cmd import Runner, last_line, run_cmd, run_priv, split_t

SHARE_CONN = "soundclock-zero-usb"        # Pi 4 → 제로 인터넷 나눠 주기 연결 이름
WIFI_TYPES = ("802-11-wireless", "wifi")


@dataclass
class AP:
    ssid: str
    signal: int
    security: str
    chan: str
    in_use: bool = False
    saved: bool = False

    @property
    def locked(self) -> bool:
        return bool(self.security and self.security != "--")


def wifi_list(run: Runner = run_cmd, rescan: bool = False) -> tuple:
    """([AP] 쓰는 것 먼저·신호 센 것부터, 오류)."""
    code, out, err = run_priv(run, ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,CHAN", "device", "wifi",
                                    "list", "--rescan", "yes" if rescan else "auto"], 25.0)
    if code == 127:
        return [], "nmcli가 없어요"
    if code != 0:
        return [], last_line(err, "Wi-Fi 목록을 못 읽었어요")
    best: dict[str, AP] = {}
    for line in out.splitlines():
        f = split_t(line)
        if len(f) < 5 or not f[1]:
            continue
        sig = int(f[2]) if f[2].isdigit() else 0
        ap = AP(f[1], sig, f[3], f[4], in_use=f[0].strip() == "*")
        old = best.get(ap.ssid)
        if old is None:
            best[ap.ssid] = ap
        else:
            old.in_use = old.in_use or ap.in_use
            if sig > old.signal:
                old.signal, old.chan, old.security = sig, ap.chan, ap.security
    saved = set(wifi_saved(run))
    for ap in best.values():
        ap.saved = ap.ssid in saved
    return sorted(best.values(), key=lambda a: (not a.in_use, -a.signal))[:30], ""


def wifi_saved(run: Runner = run_cmd) -> list[str]:
    code, out, _ = run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], 5.0)
    if code != 0:
        return []
    return [f[0] for f in (split_t(x) for x in out.splitlines()) if len(f) >= 2 and f[1] in WIFI_TYPES]


def connections(run: Runner = run_cmd) -> list[dict]:
    """저장된 연결 [{"name","type","device"}]."""
    code, out, _ = run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show"], 5.0)
    if code != 0:
        return []
    out_list = []
    for line in out.splitlines():
        f = split_t(line)
        if len(f) >= 3:
            out_list.append({"name": f[0], "type": f[1], "device": f[2]})
    return out_list


def wifi_connect(run: Runner, ssid: str, password: str | None = None) -> tuple:
    """(ok, 사람이 읽을 말). 저장된 Wi-Fi면 비밀번호 없이 다시 붙는다."""
    if not ssid:
        return False, "Wi-Fi 이름이 비어 있어요"
    if password is not None and password and not 8 <= len(password) <= 63:
        return False, "비밀번호는 8~63자예요"
    before = set(wifi_saved(run))
    if ssid in before and not password:
        code, out, err = run_priv(run, ["nmcli", "--wait", "30", "connection", "up", "id", ssid], 40.0)
    else:
        argv = ["nmcli", "--wait", "30", "device", "wifi", "connect", ssid]
        if password:
            argv += ["password", password]
        code, out, err = run_priv(run, argv, 40.0)
    if code == 0:
        return True, f"{ssid}에 연결했어요"
    for made in set(wifi_saved(run)) - before:            # 실패하며 남긴 연결은 지운다
        run_priv(run, ["nmcli", "connection", "delete", "id", made], 10.0)
    msg = last_line(err or out, "연결하지 못했어요")
    if "Secrets were required" in msg or "802-11-wireless-security.psk" in msg:
        msg = "비밀번호가 틀렸거나 필요해요"
    elif "No network with SSID" in msg:
        msg = "그 Wi-Fi가 안 보여요"
    return False, msg


def wifi_forget(run: Runner, name: str) -> tuple:
    code, out, err = run_priv(run, ["nmcli", "connection", "delete", "id", name], 10.0)
    return (True, f"{name}을(를) 잊었어요") if code == 0 else (False, last_line(err, "지우지 못했어요"))


def wifi_radio(run: Runner = run_cmd) -> bool | None:
    code, out, _ = run(["nmcli", "radio", "wifi"], 3.0)
    if code != 0:
        return None
    return out.strip() == "enabled"


def set_wifi_radio(run: Runner, on: bool) -> tuple:
    code, out, err = run_priv(run, ["nmcli", "radio", "wifi", "on" if on else "off"], 10.0)
    if code == 0:
        return True, "Wi-Fi를 켰어요" if on else "Wi-Fi를 껐어요"
    return False, last_line(err, "바꾸지 못했어요")


def devices(run: Runner = run_cmd) -> dict:
    """{장치: {"type","state","conn"}} (wifi·ethernet·bridge …)."""
    code, out, _ = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"], 5.0)
    if code != 0:
        return {}
    out_d = {}
    for line in out.splitlines():
        f = split_t(line)
        if len(f) >= 4:
            out_d[f[0]] = {"type": f[1], "state": f[2], "conn": f[3]}
    return out_d


def dev_show(run: Runner, dev: str) -> dict:
    """{"gateway","dns":[...],"conn"} (nmcli device show)."""
    code, out, _ = run(["nmcli", "-t", "-f", "GENERAL.CONNECTION,IP4.GATEWAY,IP4.DNS", "device", "show", dev], 5.0)
    info = {"gateway": "", "dns": [], "conn": ""}
    if code != 0:
        return info
    for line in out.splitlines():
        f = split_t(line)
        key, val = f[0], ":".join(f[1:]).strip()
        if key == "GENERAL.CONNECTION":
            info["conn"] = "" if val == "--" else val
        elif key == "IP4.GATEWAY":
            info["gateway"] = "" if val == "--" else val
        elif key.startswith("IP4.DNS") and val:
            info["dns"].append(val)
    return info


def dev_connect(run: Runner, dev: str) -> tuple:
    code, out, err = run_priv(run, ["nmcli", "--wait", "20", "device", "connect", dev], 30.0)
    return (True, "연결했어요") if code == 0 else (False, last_line(err, "연결하지 못했어요"))


def dev_disconnect(run: Runner, dev: str) -> tuple:
    code, out, err = run_priv(run, ["nmcli", "device", "disconnect", dev], 15.0)
    return (True, "끊었어요") if code == 0 else (False, last_line(err, "끊지 못했어요"))


def connectivity(run: Runner = run_cmd) -> str:
    """full · limited · portal · none · unknown (NetworkManager가 마지막으로 본 것)."""
    code, out, _ = run(["nmcli", "-t", "networking", "connectivity"], 5.0)
    if code != 0:
        return "unknown"
    v = out.strip().splitlines()[-1:] or ["unknown"]
    return v[0] if v[0] in ("full", "limited", "portal", "none") else "unknown"


# ── 제로 USB ──

def share_to_zero(run: Runner, dev: str) -> tuple:
    """Pi 4가 USB 쪽으로 인터넷을 나눠 준다 (제로는 저절로 CLIENT가 되어 Pi 4를 통해 인터넷을 쓴다).

    Pi 4의 기본 경로가 USB로 가로채이지도 않는다.
    """
    run_priv(run, ["nmcli", "connection", "delete", "id", SHARE_CONN], 10.0)
    code, out, err = run_priv(run, ["nmcli", "connection", "add", "type", "ethernet", "ifname", dev,
                                    "con-name", SHARE_CONN, "ipv4.method", "shared", "ipv6.method", "ignore",
                                    "connection.autoconnect", "yes", "connection.autoconnect-priority", "50"],
                              15.0)
    if code != 0:
        return False, last_line(err, "연결을 만들지 못했어요")
    code, out, err = run_priv(run, ["nmcli", "--wait", "20", "connection", "up", "id", SHARE_CONN], 30.0)
    if code != 0:
        return False, last_line(err, "켜지 못했어요")
    return True, "제로에게 인터넷을 나눠 줘요"


def unshare(run: Runner) -> tuple:
    code, out, err = run_priv(run, ["nmcli", "connection", "delete", "id", SHARE_CONN], 10.0)
    if code == 0:
        return True, "나눠 주기를 껐어요"
    if "unknown connection" in (err or "").lower() or "not found" in (err or "").lower():
        return True, "이미 꺼져 있어요"
    return False, last_line(err, "끄지 못했어요")


def sharing(run: Runner = run_cmd) -> bool:
    return any(c["name"] == SHARE_CONN for c in connections(run))


def never_default(run: Runner, dev: str) -> tuple:
    """그 장치의 연결이 기본 경로·DNS를 가져가지 않게 (제로와 이야기만 하고 인터넷은 Wi-Fi·랜선으로)."""
    conn = dev_show(run, dev).get("conn", "")
    if not conn:
        return False, "그 장치에 연결이 없어요"
    code, out, err = run_priv(run, ["nmcli", "connection", "modify", "id", conn, "ipv4.never-default", "yes",
                                    "ipv6.never-default", "yes", "ipv4.ignore-auto-dns", "yes",
                                    "ipv6.ignore-auto-dns", "yes"], 10.0)
    if code != 0:
        return False, last_line(err, "바꾸지 못했어요")
    run_priv(run, ["nmcli", "--wait", "15", "connection", "up", "id", conn], 25.0)
    return True, "인터넷 길을 되찾았어요"


def active_ssid(run: Runner = run_cmd) -> str:
    """지금 붙은 Wi-Fi 이름 (연결 이름이 "preconfigured"여도 진짜 SSID)."""
    code, out, _ = run(["nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi", "list", "--rescan", "no"], 5.0)
    if code != 0:
        return ""
    for line in out.splitlines():
        f = split_t(line)
        if len(f) >= 2 and f[0] == "yes":
            return f[1]
    return ""
