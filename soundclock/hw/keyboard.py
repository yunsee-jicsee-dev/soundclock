"""키보드 듣기(evdev)와 가상 키보드(uinput).

평소에는 키보드를 읽기만 하고(독점 안 함), LCD 조작 모드에서만 grab해서
방향키는 LCD가 쓰고 나머지 키는 가상 키보드 `soundclock-virtual`로 다시 내보낸다.
"""
from __future__ import annotations

import logging
import select
import threading
import time
from typing import Callable

from evdev import ecodes

from ..keyroute import Act, KeyEvent, KeyRouter

log = logging.getLogger(__name__)

VIRTUAL_NAME = "soundclock-virtual"
RESCAN_S = 2.0


def key_name(code: int) -> str | None:
    name = ecodes.KEY.get(code)
    if isinstance(name, (list, tuple)):
        name = name[0]
    return name


def _key_code(name: str) -> int | None:
    if not name.startswith("KEY_"):
        name = "KEY_" + name
    return ecodes.ecodes.get(name)


class VirtualKeyboard:
    def __init__(self, uinput_factory=None):
        if uinput_factory is None:
            from evdev import UInput
            uinput_factory = UInput
        keys = sorted(c for c in ecodes.KEY if 0 < c < ecodes.KEY_CNT)
        self._ui = uinput_factory(events={ecodes.EV_KEY: keys}, name=VIRTUAL_NAME)
        self._lock = threading.Lock()

    def _write(self, name: str, value: int) -> None:
        code = _key_code(name)
        if code is None:
            return
        self._ui.write(ecodes.EV_KEY, code, value)
        self._ui.syn()

    def tap(self, key: str, hold_s: float = 0.03) -> None:
        with self._lock:
            self._write(key, 1)
            if hold_s > 0:
                time.sleep(hold_s)
            self._write(key, 0)

    def emit(self, code: str, value: int) -> None:
        with self._lock:
            self._write(code, value)

    def release(self, codes: list[str]) -> None:
        with self._lock:
            for c in codes:
                self._write(c, 0)

    def close(self) -> None:
        with self._lock:
            try:
                self._ui.close()
            except Exception:
                pass


def _is_keyboard(dev) -> bool:
    keys = dev.capabilities().get(ecodes.EV_KEY, [])
    return (ecodes.KEY_A in keys and (ecodes.KEY_SCROLLLOCK in keys or ecodes.KEY_PAUSE in keys)
            and dev.name != VIRTUAL_NAME)


def find_keyboards(list_devices=None, open_device=None) -> list:
    if list_devices is None or open_device is None:
        import evdev
        list_devices = list_devices or evdev.list_devices
        open_device = open_device or evdev.InputDevice
    found = []
    for path in list_devices():
        try:
            dev = open_device(path)
        except OSError:
            continue
        try:
            if _is_keyboard(dev):
                found.append(dev)
                continue
        except OSError:
            pass
        try:
            dev.close()
        except Exception:
            pass
    return found


def _dev_key(dev):
    return getattr(dev, "path", None) or id(dev)


class KeyboardManager(threading.Thread):
    def __init__(self, router: KeyRouter, vk, on_command: Callable[[str], None],
                 finder: Callable[[], list] = find_keyboards, clock: Callable[[], float] = time.monotonic):
        super().__init__(name="soundclock-keyboard", daemon=True)
        self.router, self.vk, self.on_command, self.finder, self.clock = router, vk, on_command, finder, clock
        self.devices: list = []
        self._lock = threading.RLock()
        self._stop_evt = threading.Event()
        self._last_scan = -float("inf")

    # ── 장치 목록 ─────────────────────────────────────────────────────
    def rescan(self) -> None:
        self._last_scan = self.clock()
        try:
            found = [d for d in self.finder() if getattr(d, "name", "") != VIRTUAL_NAME]
        except OSError:
            log.exception("키보드 찾기 실패")
            return
        with self._lock:
            known = {_dev_key(d): d for d in self.devices}
            listed = {_dev_key(d) for d in found}
            for d in list(self.devices):
                if _dev_key(d) not in listed:          # 사라진 장치
                    self._drop(d)
            for d in found:
                if _dev_key(d) in known:
                    if d is not known[_dev_key(d)]:
                        self._close(d)                  # 같은 장치를 새로 연 것: 버림
                    continue
                self.devices.append(d)
                if self.router.lcd_mode:
                    self._set_grab(d, True)

    def _set_grab(self, dev, on: bool) -> None:
        try:
            dev.grab() if on else dev.ungrab()
        except OSError as e:
            log.debug("grab 변경 실패 %s: %s", getattr(dev, "name", dev), e)
        try:
            dev.set_led(ecodes.LED_SCROLLL, 1 if on else 0)
        except OSError:
            pass

    @staticmethod
    def _close(dev) -> None:
        try:
            dev.close()
        except Exception:
            pass

    def _drop(self, dev) -> None:
        with self._lock:
            if dev in self.devices:
                self.devices.remove(dev)
        try:
            dev.ungrab()
        except Exception:
            pass
        self._close(dev)

    # ── 모드 ──────────────────────────────────────────────────────────
    def on_mode(self, on: bool) -> None:
        with self._lock:
            release = self.router.set_mode(on, self.clock())
            for d in list(self.devices):
                self._set_grab(d, on)
        if release:
            self.vk.release(release)

    def stop(self) -> None:
        self._stop_evt.set()
        with self._lock:
            release = self.router.set_mode(False, self.clock())
            for d in list(self.devices):
                self._set_grab(d, False)
        if release:
            self.vk.release(release)

    # ── 읽기 ──────────────────────────────────────────────────────────
    def run(self) -> None:
        while not self._stop_evt.is_set():
            try:
                if self.clock() - self._last_scan >= RESCAN_S:
                    self.rescan()
                self.poll_once(0.25)
            except Exception:
                log.exception("키보드 처리 오류")
                self._stop_evt.wait(1.0)

    def poll_once(self, timeout: float) -> None:
        with self._lock:
            devs = list(self.devices)
        ready = []
        if devs:
            try:
                ready, _, _ = select.select(devs, [], [], timeout)
            except (OSError, ValueError):
                ready = devs                            # 어느 장치가 문제인지 읽어 보며 골라낸다
        elif timeout > 0:
            self._stop_evt.wait(timeout)
        for dev in ready:
            try:
                events = list(dev.read())
            except BlockingIOError:
                continue
            except OSError:                             # ENODEV 등: 뽑힌 키보드
                self._drop(dev)
                continue
            for e in events:
                self._on_event(e)
        if self.router.tick(self.clock()) == "exit":
            self.on_mode(False)
            self.on_command("exit")

    def _on_event(self, e) -> None:
        if e.type != ecodes.EV_KEY:
            return
        name = key_name(e.code)
        if name is None:
            return
        route = self.router.handle(KeyEvent(name, e.value, self.clock()))
        if route.act is Act.FORWARD:
            self.vk.emit(name, e.value)
        if route.command == "toggle":
            self.on_mode(not self.router.lcd_mode)
        elif route.command == "exit":
            self.on_mode(False)
        if route.command is not None:
            self.on_command(route.command)
