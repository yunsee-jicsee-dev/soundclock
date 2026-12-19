"""블루투스 (bluetoothctl): 켜고 끄기, 짝 맺은 기기 연결·끊기.

새 기기 짝 맺기는 비밀번호·확인이 오가서 바탕 화면에서 한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .cmd import Runner, last_line, run_cmd

_DEV_RE = re.compile(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.*)$")


@dataclass
class BtDev:
    mac: str
    name: str
    connected: bool = False


def show(run: Runner = run_cmd) -> dict:
    """{"ok","powered","name","addr","error"}."""
    code, out, err = run(["bluetoothctl", "show"], 5.0)
    if code == 127:
        return {"ok": False, "error": "bluetoothctl이 없어요"}
    if code != 0 or "No default controller" in out + err:
        return {"ok": False, "error": "블루투스 장치가 없어요"}
    info = {"ok": True, "powered": False, "name": "", "addr": "", "error": ""}
    m = re.search(r"Controller\s+([0-9A-Fa-f:]{17})", out)
    if m:
        info["addr"] = m.group(1)
    for line in out.splitlines():
        k, _, v = line.strip().partition(":")
        if k == "Powered":
            info["powered"] = v.strip() == "yes"
        elif k == "Alias" or (k == "Name" and not info["name"]):
            info["name"] = v.strip()
    return info


def _devices(run: Runner, which: str) -> list[BtDev] | None:
    code, out, err = run(["bluetoothctl", "devices", which], 5.0)
    if code != 0 or "Invalid" in out + err or "Too many" in out + err:
        return None
    out_list = []
    for line in out.splitlines():
        m = _DEV_RE.match(line.strip())
        if m:
            out_list.append(BtDev(m.group(1).upper(), m.group(2).strip()[:30]))
    return out_list


def paired(run: Runner = run_cmd) -> list[BtDev]:
    devs = _devices(run, "Paired")
    if devs is None:                                  # 옛 BlueZ
        code, out, _ = run(["bluetoothctl", "paired-devices"], 5.0)
        devs = []
        for line in out.splitlines() if code == 0 else []:
            m = _DEV_RE.match(line.strip())
            if m:
                devs.append(BtDev(m.group(1).upper(), m.group(2).strip()[:30]))
    conn = {d.mac for d in (_devices(run, "Connected") or [])}
    for d in devs:
        d.connected = d.mac in conn
    return devs


def power(run: Runner, on: bool) -> tuple:
    code, out, err = run(["bluetoothctl", "power", "on" if on else "off"], 10.0)
    text = out + err
    if code == 0 and "succeeded" in text:
        return True, "블루투스를 켰어요" if on else "블루투스를 껐어요"
    if "Blocked" in text or "rfkill" in text.lower():
        return False, "rfkill로 막혀 있어요 (sudo rfkill unblock bluetooth)"
    return False, last_line(text, "바꾸지 못했어요")


def connect(run: Runner, mac: str) -> tuple:
    code, out, err = run(["bluetoothctl", "connect", mac], 20.0)
    text = out + err
    if "Connection successful" in text or (code == 0 and "Failed" not in text):
        return True, "연결했어요"
    if "not available" in text:
        return False, "기기가 안 보여요 (켜져 있나요?)"
    return False, last_line(text, "연결하지 못했어요")


def disconnect(run: Runner, mac: str) -> tuple:
    code, out, err = run(["bluetoothctl", "disconnect", mac], 10.0)
    text = out + err
    if "Successful" in text or code == 0:
        return True, "끊었어요"
    return False, last_line(text, "끊지 못했어요")
