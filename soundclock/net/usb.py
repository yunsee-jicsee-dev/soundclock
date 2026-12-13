"""USB 장치 읽기 (/sys/bus/usb/devices) + USB 저장장치(크기·남은 칸·꺼내기).

꺼내기는 udisksctl(바탕 화면이 자동으로 붙이는 것과 같은 길): unmount → power-off.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .cmd import Runner, last_line, run_priv

USB_ROOT = "/sys/bus/usb/devices"
BLOCK_ROOT = "/sys/block"
MOUNTS = "/proc/self/mounts"

# 장치 종류 (인터페이스 class 기준)
KIND_KO = {"keyboard": "키보드", "mouse": "마우스", "hid": "입력 장치", "storage": "저장장치", "audio": "소리",
           "video": "카메라", "net": "네트워크", "serial": "직렬", "bt": "블루투스", "wifi": "Wi-Fi",
           "printer": "프린터", "hub": "허브", "card": "카드 읽개", "other": "장치"}
KIND_ZH = {"keyboard": "键盘", "mouse": "鼠标", "hid": "输入设备", "storage": "存储", "audio": "音频",
           "video": "摄像头", "net": "网络", "serial": "串口", "bt": "蓝牙", "wifi": "Wi-Fi",
           "printer": "打印机", "hub": "集线器", "card": "读卡器", "other": "设备"}


@dataclass
class Part:
    dev: str                 # /dev/sda1
    size: int                # 바이트
    label: str = ""
    mount: str = ""
    free: int = -1           # 붙어 있으면 남은 바이트


@dataclass
class Disk:
    dev: str                 # /dev/sda
    size: int
    parts: list = field(default_factory=list)

    @property
    def mounted(self) -> bool:
        return any(p.mount for p in self.parts)


@dataclass
class UsbDev:
    key: str                 # sysfs 이름 (1-1.3)
    vid: str
    pid: str
    name: str                # 사람이 읽을 이름 (제조사 + 제품)
    kind: str
    speed: str               # "480" (Mb/s)
    bus: int
    port: str
    ifnames: list = field(default_factory=list)      # 이 장치의 네트워크 인터페이스 (usb0 …)
    disks: list = field(default_factory=list)
    syspath: str = ""

    def kind_text(self, lang: str) -> str:
        return (KIND_ZH if lang == "zh" else KIND_KO).get(self.kind, self.kind)

    @property
    def speed_text(self) -> str:
        return {"1.5": "USB 1 (느림)", "12": "USB 1.1", "480": "USB 2", "5000": "USB 3",
                "10000": "USB 3.1", "20000": "USB 3.2"}.get(self.speed, self.speed and f"{self.speed}Mb/s")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _guess(classes: list[tuple[str, str, str]], dev_class: str) -> str:
    """[(class, subclass, protocol)] 인터페이스들 → 종류."""
    cs = [c[0].lower() for c in classes]
    if dev_class.lower() == "09" or "09" in cs:
        return "hub"
    for c, sub, proto in classes:
        c = c.lower()
        if c == "03":
            if proto == "01":
                return "keyboard"
            if proto == "02":
                return "mouse"
    if "08" in cs:
        return "storage"
    if "0e" in cs:
        return "video"
    if "01" in cs:
        return "audio"
    if "e0" in cs:
        if any(c[0].lower() == "e0" and c[1] == "01" and c[2] == "01" for c in classes):
            return "bt"
        return "net"            # RNDIS (e0/01/03)
    if "02" in cs or "0a" in cs:
        return "net" if any(c[0].lower() == "02" and c[1] in ("06", "0d", "0c") for c in classes) else "serial"
    if "07" in cs:
        return "printer"
    if "0b" in cs:
        return "card"
    if "03" in cs:
        return "hid"
    return "other"


def scan(root: str = USB_ROOT, block_root: str = BLOCK_ROOT, mounts: str = MOUNTS,
         statvfs=os.statvfs) -> list[UsbDev]:
    """꽂힌 USB 장치들 (루트 허브와 허브는 빼고)."""
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    devs: list[UsbDev] = []
    for n in names:
        if n.startswith("usb") or ":" in n:
            continue
        base = f"{root}/{n}"
        vid = _read(f"{base}/idVendor")
        if not vid:
            continue
        classes = []
        ifnames = []
        try:
            subs = sorted(os.listdir(base))
        except OSError:
            subs = []
        for s in subs:
            if not s.startswith(n + ":"):
                continue
            ib = f"{base}/{s}"
            classes.append((_read(f"{ib}/bInterfaceClass"), _read(f"{ib}/bInterfaceSubClass"),
                            _read(f"{ib}/bInterfaceProtocol")))
            try:
                ifnames += sorted(os.listdir(f"{ib}/net"))
            except OSError:
                pass
        kind = _guess(classes, _read(f"{base}/bDeviceClass"))
        if kind == "hub":
            continue
        maker, prod = _read(f"{base}/manufacturer"), _read(f"{base}/product")
        if ifnames and kind not in ("net", "wifi"):
            kind = "wifi" if any(os.path.isdir(f"/sys/class/net/{i}/wireless") for i in ifnames) else "net"
        name = prod or f"{vid}:{_read(f'{base}/idProduct')}"
        if maker and prod and not prod.lower().startswith(maker.lower().split()[0]):
            name = f"{maker} {prod}"
        try:
            syspath = os.path.realpath(base)
        except OSError:
            syspath = base
        bus = _read(f"{base}/busnum")
        devs.append(UsbDev(n, vid, _read(f"{base}/idProduct"), name[:40], kind, _read(f"{base}/speed"),
                           int(bus) if bus.isdigit() else 0, n.split("-", 1)[-1], ifnames, [], syspath))
    _attach_disks(devs, block_root, mounts, statvfs)
    return devs


def _mounts(path: str) -> dict[str, str]:
    out = {}
    for line in _read(path).splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("/dev/"):
            out.setdefault(parts[0], parts[1].replace("\\040", " "))
    return out


def _labels(by_label: str = "/dev/disk/by-label") -> dict[str, str]:
    out = {}
    try:
        for lab in os.listdir(by_label):
            try:
                out[os.path.realpath(f"{by_label}/{lab}")] = lab.replace("\\x20", " ")
            except OSError:
                continue
    except OSError:
        pass
    return out


def _attach_disks(devs: list[UsbDev], block_root: str, mounts_path: str, statvfs) -> None:
    try:
        blocks = sorted(b for b in os.listdir(block_root) if b.startswith("sd"))
    except OSError:
        return
    mounts = _mounts(mounts_path)
    labels = _labels()
    for b in blocks:
        try:
            real = os.path.realpath(f"{block_root}/{b}")
        except OSError:
            continue
        owner = None
        for d in devs:
            if d.syspath and (real.startswith(d.syspath + "/") or f"/{d.key}/" in real):
                owner = d
                break
        if owner is None:
            continue
        size = _read(f"{block_root}/{b}/size")
        disk = Disk(f"/dev/{b}", int(size) * 512 if size.isdigit() else 0)
        try:
            parts = sorted(p for p in os.listdir(f"{block_root}/{b}") if p.startswith(b))
        except OSError:
            parts = []
        for p in parts or [b]:
            psize = _read(f"{block_root}/{b}/{p}/size") if p != b else size
            dev = f"/dev/{p}"
            mp = mounts.get(dev, "")
            free = -1
            if mp:
                try:
                    st = statvfs(mp)
                    free = st.f_bavail * st.f_frsize
                except OSError:
                    pass
            disk.parts.append(Part(dev, int(psize) * 512 if psize.isdigit() else 0, labels.get(dev, ""), mp, free))
        owner.disks.append(disk)
        owner.kind = "storage"


def eject(run: Runner, disk: Disk) -> tuple:
    """붙은 칸을 모두 떼고 전원을 끈다. (ok, 사람이 읽을 말)."""
    for p in disk.parts:
        if p.mount:
            code, out, err = run_priv(run, ["udisksctl", "unmount", "-b", p.dev], 20.0)
            if code == 127:
                return False, "udisksctl이 없어요 (sudo apt install udisks2)"
            if code != 0:
                msg = last_line(err, "떼지 못했어요")
                if "busy" in msg.lower():
                    msg = "쓰는 중이라 못 떼요 (파일 창을 닫아 보세요)"
                return False, msg
    code, out, err = run_priv(run, ["udisksctl", "power-off", "-b", disk.dev], 20.0)
    if code != 0:
        return True, "떼었어요 (전원은 못 껐지만 뽑아도 돼요)"
    return True, "꺼냈어요. 뽑아도 돼요"


def human_size(n: int) -> str:
    if n < 0:
        return "?"
    for unit, size in (("TB", 1 << 40), ("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= size:
            v = n / size
            return f"{v:.1f}{unit}" if v < 10 else f"{v:.0f}{unit}"
    return f"{n}B"
