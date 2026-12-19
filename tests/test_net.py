"""네트워크·USB·블루투스 읽기 (가짜 /sys와 가짜 명령으로)."""
from __future__ import annotations

import json
import os
from collections import namedtuple

from soundclock.net import bt, nm, sysnet, usb
from soundclock.net.cmd import split_t
from soundclock.net.monitor import NetMonitor, signal_bars, wireless_signal


def w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Cmd:
    """명령 → 출력 표. 키는 argv 앞부분 (sudo -n은 뗀다)."""

    def __init__(self, table=None):
        self.table = dict(table or {})
        self.calls = []

    def __call__(self, argv, timeout=10.0):
        a = [x for x in argv if x not in ("sudo", "-n")]
        self.calls.append(a)
        for k in sorted(self.table, key=len, reverse=True):
            if tuple(a[:len(k)]) == k:
                v = self.table[k]
                return v(a) if callable(v) else v
        return 127, "", "없음"


IP_ADDR = [
    {"ifindex": 1, "ifname": "lo", "flags": ["LOOPBACK", "UP", "LOWER_UP"], "address": "00:00:00:00:00:00",
     "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8}]},
    {"ifindex": 2, "ifname": "eth0", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
     "address": "dc:a6:32:00:00:01",
     "addr_info": [{"family": "inet", "local": "192.168.0.5", "prefixlen": 24, "broadcast": "192.168.0.255"}]},
    {"ifindex": 3, "ifname": "wlan0", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
     "address": "dc:a6:32:00:00:02",
     "addr_info": [{"family": "inet", "local": "192.168.0.9", "prefixlen": 24, "broadcast": "192.168.0.255"},
                   {"family": "inet6", "local": "fe80::1", "prefixlen": 64, "scope": "link"}]},
    {"ifindex": 4, "ifname": "usb0", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
     "address": "02:00:00:00:00:03",
     "addr_info": [{"family": "inet", "local": "10.12.194.2", "prefixlen": 28, "broadcast": "10.12.194.15"}]},
]


def sys_tree(tmp_path):
    root = tmp_path / "net"
    for n in ("lo", "eth0", "wlan0", "usb0"):
        (root / n).mkdir(parents=True)
    (root / "wlan0" / "wireless").mkdir()
    for n, drv in (("eth0", "bcmgenet"), ("usb0", "cdc_ether")):
        d = tmp_path / "drivers" / drv
        d.mkdir(parents=True, exist_ok=True)
        (root / n / "device").mkdir()
        os.symlink(d, root / n / "device" / "driver")
    w(str(root / "eth0" / "speed"), "1000\n")
    return str(root)


def ip_cmd(addrs=None, routes=None):
    addrs = IP_ADDR if addrs is None else addrs
    routes = routes or []
    return {("ip", "-j", "addr"): (0, json.dumps(addrs), ""),
            ("ip", "-j", "route"): (0, json.dumps(routes), "")}


def test_split_t_unescapes():
    assert split_t(r"*:cafe\:5G:55:WPA2") == ["*", "cafe:5G", "55", "WPA2"]
    assert split_t(r"a\\b:c") == ["a\\b", "c"]
    assert split_t("") == [""]


def test_interfaces_and_paths(tmp_path):
    root = sys_tree(tmp_path)
    ifs = sysnet.interfaces(Cmd(ip_cmd()), root)
    kinds = {f.name: f.kind for f in ifs}
    assert kinds == {"lo": "loop", "eth0": "lan", "wlan0": "wifi", "usb0": "usb"}
    eth = next(f for f in ifs if f.name == "eth0")
    assert eth.ip == "192.168.0.5" and eth.speed == 1000 and eth.up
    usb0 = next(f for f in ifs if f.name == "usb0")
    assert usb0.contains("10.12.194.1") and not usb0.contains("192.168.0.1")
    assert sysnet.path_of(sysnet.iface_for("10.12.194.1", ifs), ifs) == "usb"
    assert sysnet.path_of(sysnet.iface_for("fe80::2", ifs, scope=3), ifs) == "wifi"
    assert sysnet.iface_for("8.8.8.8", ifs) is None
    # ip이 없으면 /sys만으로
    ifs2 = sysnet.interfaces(Cmd({}), root)
    assert {f.name for f in ifs2} == {"lo", "eth0", "wlan0", "usb0"}


def test_hijack_detection(tmp_path):
    root = sys_tree(tmp_path)
    ifs = sysnet.interfaces(Cmd(ip_cmd()), root)
    bad = [{"dev": "usb0", "gateway": "10.12.194.1", "metric": 100},
           {"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}]
    hj = sysnet.hijack(sorted(bad, key=lambda r: r["metric"]), ifs)
    assert hj == {"dev": "usb0", "via": "10.12.194.1", "other": "wlan0", "zero": True}
    good = [{"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}]
    assert sysnet.hijack(good, ifs) is None
    only_usb = [{"dev": "usb0", "gateway": "10.12.194.1", "metric": 100}]
    assert sysnet.hijack(only_usb, ifs) is None          # 다른 길이 없으면 가로챈 게 아니다


def test_wifi_list_merges_and_marks_saved():
    cmd = Cmd({
        ("nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,CHAN"): (
            0, " :cafe\\:5G:40:WPA2:36\n*:home:70:WPA2:6\n :home:80:WPA2:1\n :open:30::11\n :::20::1\n", ""),
        ("nmcli", "-t", "-f", "NAME,TYPE"): (0, "home:802-11-wireless\nWired:802-3-ethernet\n", ""),
    })
    aps, err = nm.wifi_list(cmd)
    assert err == ""
    assert [a.ssid for a in aps] == ["home", "cafe:5G", "open"]
    assert aps[0].in_use and aps[0].signal == 80 and aps[0].saved
    assert not aps[2].locked and aps[1].locked


def test_wifi_connect_cleans_up_failed_profile():
    saved = {"home"}

    def conn_show(a):
        return 0, "".join(f"{n}:802-11-wireless\n" for n in sorted(saved)), ""

    def connect(a):
        saved.add(a[a.index("connect") + 1])
        return 4, "", "Error: Connection activation failed: Secrets were required, but not provided."

    def delete(a):
        saved.discard(a[-1])
        return 0, "", ""

    cmd = Cmd({("nmcli", "-t", "-f", "NAME,TYPE"): conn_show,
               ("nmcli", "--wait", "30", "device", "wifi", "connect"): connect,
               ("nmcli", "connection", "delete"): delete})
    ok, msg = nm.wifi_connect(cmd, "cafe", "wrongpass")
    assert not ok and msg == "비밀번호가 틀렸거나 필요해요"
    assert saved == {"home"}
    assert nm.wifi_connect(cmd, "cafe", "short")[1] == "비밀번호는 8~63자예요"


def test_saved_wifi_reconnects_without_password():
    cmd = Cmd({("nmcli", "-t", "-f", "NAME,TYPE"): (0, "home:802-11-wireless\n", ""),
               ("nmcli", "--wait", "30", "connection", "up"): (0, "", "")})
    ok, msg = nm.wifi_connect(cmd, "home")
    assert ok and ["nmcli", "--wait", "30", "connection", "up", "id", "home"] in cmd.calls


def test_permission_falls_back_to_sudo():
    calls = []

    def run(argv, timeout=10.0):
        calls.append(argv)
        if argv[0] == "sudo":
            return 0, "", ""
        return 1, "", "Error: Not authorized to control networking."
    ok, msg = nm.set_wifi_radio(run, False)
    assert ok and calls[-1][:2] == ["sudo", "-n"]


def test_share_to_zero_commands():
    cmd = Cmd({("nmcli", "connection", "delete"): (10, "", "Error: unknown connection"),
               ("nmcli", "connection", "add"): (0, "", ""),
               ("nmcli", "--wait", "20", "connection", "up"): (0, "", "")})
    ok, msg = nm.share_to_zero(cmd, "usb0")
    assert ok
    add = next(c for c in cmd.calls if c[:3] == ["nmcli", "connection", "add"])
    assert add[add.index("ifname") + 1] == "usb0" and add[add.index("ipv4.method") + 1] == "shared"
    assert add[add.index("con-name") + 1] == nm.SHARE_CONN
    assert nm.unshare(cmd) == (True, "이미 꺼져 있어요")


def usb_tree(tmp_path):
    root = tmp_path / "usb"
    block = tmp_path / "block"
    block.mkdir()

    def dev(key, vid, pid, prod, maker, speed, ifs):
        b = root / key
        for k, v in (("idVendor", vid), ("idProduct", pid), ("product", prod), ("manufacturer", maker),
                     ("speed", speed), ("busnum", "1"), ("bDeviceClass", "00")):
            w(str(b / k), v + "\n")
        for i, (c, s, p) in enumerate(ifs):
            ib = b / f"{key}:1.{i}"
            for k, v in (("bInterfaceClass", c), ("bInterfaceSubClass", s), ("bInterfaceProtocol", p)):
                w(str(ib / k), v + "\n")
        return b

    (root / "usb1").mkdir(parents=True)                      # 루트 허브는 뺀다
    w(str(root / "usb1" / "idVendor"), "1d6b\n")
    dev("1-1", "2109", "3431", "USB2.0 Hub", "VIA Labs", "480", [])
    w(str(root / "1-1" / "bDeviceClass"), "09\n")
    dev("1-1.2", "046d", "c31c", "USB Keyboard", "Logitech", "1.5", [("03", "01", "01")])
    stick = dev("1-1.3", "0781", "5567", "Cruzer Blade", "SanDisk", "480", [("08", "06", "50")])
    net = dev("1-1.4", "1d6b", "0104", "Pi USB Gadget", "Raspberry Pi", "480", [("02", "06", "00"), ("0a", "00", "00")])
    (net / "1-1.4:1.0" / "net" / "usb0").mkdir(parents=True)
    real = stick / "1-1.3:1.0" / "host0" / "target0" / "0:0:0:0" / "block" / "sda"
    w(str(real / "size"), "30031872\n")
    w(str(real / "sda1" / "size"), "30029824\n")
    os.symlink(real, block / "sda")
    mounts = tmp_path / "mounts"
    w(str(mounts), "/dev/mmcblk0p2 / ext4 rw 0 0\n/dev/sda1 /media/pi/MY\\040STICK vfat rw 0 0\n")
    return str(root), str(block), str(mounts)


def fake_statvfs(path):
    S = namedtuple("S", "f_bavail f_frsize")
    return S(1000, 4096)


def test_usb_scan_kinds_and_disks(tmp_path):
    root, block, mounts = usb_tree(tmp_path)
    devs = usb.scan(root, block, mounts, fake_statvfs)
    by = {d.key: d for d in devs}
    assert set(by) == {"1-1.2", "1-1.3", "1-1.4"}           # 허브와 루트 허브는 빠진다
    assert by["1-1.2"].kind == "keyboard" and by["1-1.2"].name == "Logitech USB Keyboard"
    assert by["1-1.2"].speed_text == "USB 1 (느림)"
    assert by["1-1.4"].kind == "net" and by["1-1.4"].ifnames == ["usb0"]
    stick = by["1-1.3"]
    assert stick.kind == "storage" and len(stick.disks) == 1
    disk = stick.disks[0]
    assert disk.dev == "/dev/sda" and disk.mounted
    assert disk.parts[0].mount == "/media/pi/MY STICK" and disk.parts[0].free == 4096000
    assert usb.human_size(disk.size) == "14GB"


def test_eject_unmounts_then_powers_off(tmp_path):
    root, block, mounts = usb_tree(tmp_path)
    disk = next(d for d in usb.scan(root, block, mounts, fake_statvfs) if d.disks).disks[0]
    cmd = Cmd({("udisksctl", "unmount"): (0, "Unmounted /dev/sda1.", ""),
               ("udisksctl", "power-off"): (0, "", "")})
    assert usb.eject(cmd, disk) == (True, "꺼냈어요. 뽑아도 돼요")
    assert cmd.calls == [["udisksctl", "unmount", "-b", "/dev/sda1"], ["udisksctl", "power-off", "-b", "/dev/sda"]]
    busy = Cmd({("udisksctl", "unmount"): (1, "", "Error unmounting /dev/sda1: target is busy")})
    ok, msg = usb.eject(busy, disk)
    assert not ok and "쓰는 중" in msg


def test_bluetooth_parsing():
    cmd = Cmd({("bluetoothctl", "show"): (0, "Controller DC:A6:32:00:00:09 (public)\n\tName: raspberrypi\n"
                                             "\tAlias: raspberrypi\n\tPowered: yes\n", ""),
               ("bluetoothctl", "devices", "Paired"): (0, "Device AA:BB:CC:DD:EE:01 Buds\n"
                                                          "Device AA:BB:CC:DD:EE:02 Keyboard K380\n", ""),
               ("bluetoothctl", "devices", "Connected"): (0, "Device AA:BB:CC:DD:EE:02 Keyboard K380\n", "")})
    info = bt.show(cmd)
    assert info["ok"] and info["powered"] and info["addr"] == "DC:A6:32:00:00:09"
    devs = bt.paired(cmd)
    assert [(d.name, d.connected) for d in devs] == [("Buds", False), ("Keyboard K380", True)]
    none = Cmd({("bluetoothctl", "show"): (1, "No default controller available", "")})
    assert bt.show(none)["error"] == "블루투스 장치가 없어요"
    blocked = Cmd({("bluetoothctl", "power"): (1, "Failed to set power on: org.bluez.Error.Blocked", "")})
    assert "rfkill" in bt.power(blocked, True)[1]


def test_wireless_signal_and_bars(tmp_path):
    p = tmp_path / "wireless"
    w(str(p), "Inter-| sta-|   Quality        |   Discarded packets\n face | tus | link level noise |  nwid\n"
              " wlan0: 0000   55.  -55.  -256        0      0      0      0      0        0\n")
    assert wireless_signal(str(p)) == {"wlan0": (55, -55)}
    assert [signal_bars(x) for x in (-50, -60, -70, -79, -90, None)] == [4, 3, 2, 1, 0, 0]


def test_monitor_events_after_baseline(tmp_path):
    root = sys_tree(tmp_path)
    uroot, block, mounts = usb_tree(tmp_path)
    state = {"addrs": [a for a in IP_ADDR if a["ifname"] != "usb0"],
             "routes": [{"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}],
             "wifi": "connected", "conn": "full"}

    def table():
        return {("ip", "-j", "addr"): lambda a: (0, json.dumps(state["addrs"]), ""),
                ("ip", "-j", "route"): lambda a: (0, json.dumps(state["routes"]), ""),
                ("nmcli", "-v"): (0, "nmcli tool, version 1.52", ""),
                ("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"):
                    lambda a: (0, f"wlan0:wifi:{state['wifi']}:preconfigured\neth0:ethernet:connected:Wired\n", ""),
                ("nmcli", "-t", "-f", "ACTIVE,SSID"): (0, "yes:home\nno:cafe\n", ""),
                ("nmcli", "-t", "networking"): lambda a: (0, state["conn"] + "\n", "")}
    got, seen_ifaces = [], []
    mon = NetMonitor(run=Cmd(table()), usb_root=uroot, block_root=block, mounts=mounts, sys_net=root,
                     wireless=str(tmp_path / "nowireless"), statvfs=fake_statvfs, clock=lambda: 0.0,
                     on_event=got.append, on_ifaces=seen_ifaces.append)
    t = [0.0]
    mon.clock = lambda: t[0]
    assert mon.poll_once() == []                      # 처음은 기준만
    assert mon.ssid == "home" and mon.online is True and len(seen_ifaces) == 1

    def step(secs=31.0):
        t[0] += secs
        return mon.poll_once()

    # USB 뽑기·꽂기
    import shutil
    shutil.move(os.path.join(uroot, "1-1.2"), str(tmp_path / "kbd"))
    assert [(e.kind, e.what, e.name) for e in step()] == [("usb", "removed", "Logitech USB Keyboard")]
    shutil.move(str(tmp_path / "kbd"), os.path.join(uroot, "1-1.2"))
    assert [e.key for e in step()] == ["usb:added"]
    # 랜선 빠짐 → 다시
    state["addrs"] = [dict(a, flags=["BROADCAST", "UP"], addr_info=[]) if a["ifname"] == "eth0" else a
                      for a in state["addrs"]]
    evs = step()
    assert [(e.key, e.name) for e in evs] == [("lan:down", "eth0")]
    state["addrs"] = [a for a in IP_ADDR if a["ifname"] != "usb0"]
    evs = step()
    assert [(e.key, e.detail) for e in evs] == [("lan:up", "192.168.0.5")]
    # Wi-Fi 끊김, 인터넷 끊김
    state["wifi"] = "disconnected"
    state["conn"] = "limited"
    keys = [e.key for e in step()]
    assert keys == ["wifi:down", "net:offline"]
    state["wifi"] = "connected"
    state["conn"] = "full"
    assert [e.key for e in step()] == ["wifi:up", "net:online"]
    # 제로 USB(SHARED)가 기본 경로를 가로챔
    state["addrs"] = IP_ADDR
    state["routes"] = [{"dev": "usb0", "gateway": "10.12.194.1", "metric": 100},
                       {"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}]
    evs = step(2.0)
    assert [(e.kind, e.what, e.name, e.key) for e in evs] == [("hijack", "on", "usb0", None)]
    assert mon.hijack["zero"] and len(seen_ifaces) >= 3
    state["routes"] = state["routes"][1:]
    assert [(e.kind, e.what) for e in step(2.0)] == [("hijack", "off")]
    assert [e.kind for _, e in mon.history][-2:] == ["hijack", "hijack"]
