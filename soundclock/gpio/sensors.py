"""Pi 4에 꽂은 센서 찾기: I2C 버스 주소 훑기, 1-Wire(DS18B20) 온도. 제로 에이전트와 같은 방법."""
from __future__ import annotations

import errno
import os
import re

I2C_SLAVE = 0x0703
I2C_KNOWN = {0x20: "MCP23017", 0x23: "BH1750", 0x27: "LCD PCF8574", 0x29: "VL53L0X", 0x38: "AHT20",
             0x3C: "OLED", 0x3D: "OLED", 0x40: "INA219·PCA9685", 0x44: "SHT3x", 0x48: "ADS1115·TMP102",
             0x5A: "MLX90614", 0x5C: "AM2320", 0x60: "Si5351", 0x68: "DS3231·MPU6050", 0x76: "BME280",
             0x77: "BME280·BMP180"}


def i2c_scan(bus: int = 1, dev_root: str = "/dev") -> tuple:
    """0x03~0x77을 1바이트씩 읽어 본다. ({"found": [...], "busy": [...]}, 오류 또는 None)."""
    path = f"{dev_root}/i2c-{bus}"
    if not os.path.exists(path):
        return None, "I2C가 꺼져 있어요 (raspi-config → Interface → I2C)"
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError as e:
        return None, f"I2C를 열지 못했어요: {e.strerror or e}"
    found, busy = [], []
    try:
        import fcntl
        for addr in range(0x03, 0x78):
            try:
                fcntl.ioctl(fd, I2C_SLAVE, addr)
            except OSError as e:
                if e.errno == errno.EBUSY:
                    busy.append(addr)
                continue
            try:
                os.read(fd, 1)
                found.append(addr)
            except OSError:
                continue
    finally:
        os.close(fd)
    return {"found": found, "busy": busy}, None


def onewire(root: str = "/sys/bus/w1/devices") -> tuple:
    """([{"id", "c"}], 오류 또는 None)."""
    try:
        names = sorted(n for n in os.listdir(root) if re.match(r"^[0-9a-f]{2}-", n))
    except OSError:
        return None, "1-Wire가 꺼져 있어요 (raspi-config → Interface → 1-Wire)"
    out = []
    for n in names:
        if not n.startswith("28-"):
            continue
        c = None
        try:
            t = open(f"{root}/{n}/temperature").read().strip()
            if t.lstrip("-").isdigit():
                c = int(t) / 1000.0
        except OSError:
            try:
                raw = open(f"{root}/{n}/w1_slave").read()
                m = re.search(r"t=(-?\d+)", raw)
                if "YES" in raw and m:
                    c = int(m.group(1)) / 1000.0
            except OSError:
                pass
        out.append({"id": n, "c": None if c is None else round(c, 2)})
    return out, None
