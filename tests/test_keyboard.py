import errno
import os
from types import SimpleNamespace

from evdev import ecodes

from soundclock.hw.keyboard import VIRTUAL_NAME, KeyboardManager, VirtualKeyboard, find_keyboards
from soundclock.keyroute import KeyRouter

T = ("KEY_SCROLLLOCK", "KEY_PAUSE")
_NULL_FD = os.open(os.devnull, os.O_RDONLY)          # select가 항상 "읽을 수 있음"이라고 답하는 fd


def ev(code, value, type_=ecodes.EV_KEY):
    return SimpleNamespace(type=type_, code=ecodes.ecodes[code] if isinstance(code, str) else code, value=value)


class FakeDev:
    def __init__(self, name, keys=("KEY_A", "KEY_SCROLLLOCK")):
        self.name, self.path = name, f"/dev/input/fake-{name}"
        self.keys = [ecodes.ecodes[k] for k in keys]
        self.grabbed, self.leds, self.queue, self._fail = False, {}, [], None

    def capabilities(self):
        return {ecodes.EV_KEY: self.keys}

    def fileno(self):
        return _NULL_FD

    def read(self):
        if self._fail:
            err, self._fail = self._fail, None
            raise err
        if not self.queue:
            raise BlockingIOError
        out, self.queue = self.queue, []
        return out

    def fail_next_read(self, err):
        self._fail = err

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def set_led(self, led, value):
        self.leds[ecodes.LED[led]] = bool(value)

    def close(self):
        pass


class FakeVK:
    def __init__(self):
        self.log = []

    def emit(self, code, value):
        self.log.append(("emit", code, value))

    def tap(self, key, hold_s=0.03):
        self.log.append(("tap", key))

    def release(self, codes):
        self.log.append(("release", list(codes)))


def manager_with(found, commands=None):
    return KeyboardManager(KeyRouter(T), FakeVK(), on_command=(commands if commands is not None else []).append,
                           finder=lambda: list(found))


def test_device_removed_while_grabbed():                # Review Focus 2
    dev = FakeDev("kbd")
    mgr = manager_with([dev])
    mgr.rescan()
    mgr.on_mode(True)
    assert dev.grabbed
    dev.fail_next_read(OSError(errno.ENODEV, "gone"))
    mgr.poll_once(0)
    assert dev not in mgr.devices and mgr.router.lcd_mode is True


def test_new_device_grabbed_in_lcd_mode():
    a, b = FakeDev("a"), FakeDev("b")
    found = [a]
    mgr = manager_with(found)
    mgr.rescan()
    mgr.on_mode(True)
    found.append(b)
    mgr.rescan()
    assert b.grabbed and b.leds == {"LED_SCROLLL": True} and mgr.devices == [a, b]


def test_virtual_device_is_ignored_and_stop_ungrabs():
    v, k = FakeDev(VIRTUAL_NAME), FakeDev("kbd")
    mgr = manager_with([v, k])
    mgr.rescan()
    assert mgr.devices == [k]
    mgr.on_mode(True)
    mgr.stop()
    assert not k.grabbed and k.leds["LED_SCROLLL"] is False


def test_toggle_routes_commands_and_forwards_other_keys():
    k = FakeDev("kbd")
    cmds = []
    mgr = manager_with([k], cmds)
    mgr.rescan()
    k.queue = [ev("KEY_SCROLLLOCK", 1), ev(0, 0, ecodes.EV_SYN)]
    mgr.poll_once(0)
    assert mgr.router.lcd_mode and k.grabbed and cmds == ["toggle"]
    k.queue = [ev("KEY_SCROLLLOCK", 0), ev("KEY_LEFT", 1), ev("KEY_LEFT", 0), ev("KEY_B", 1), ev("KEY_ESC", 1)]
    mgr.poll_once(0)
    # 2차: Esc는 "뒤로". 홈에서 조작 모드를 끌지는 앱이 정하고 on_mode(False)를 부른다
    assert cmds == ["toggle", "left", "back"] and mgr.router.lcd_mode
    mgr.on_mode(False)
    assert not mgr.router.lcd_mode and not k.grabbed
    assert mgr.vk.log == [("emit", "KEY_SCROLLLOCK", 0), ("emit", "KEY_B", 1), ("release", ["KEY_B"])]


def test_lcd_mode_times_out():
    k = FakeDev("kbd")
    cmds = []
    now = [0.0]
    mgr = KeyboardManager(KeyRouter(T, timeout_s=60), FakeVK(), cmds.append, finder=lambda: [k], clock=lambda: now[0])
    mgr.rescan()
    mgr.on_mode(True)
    now[0] = 61.0
    mgr.poll_once(0)
    assert cmds == ["exit"] and not k.grabbed


def test_find_keyboards_filters_by_capabilities_and_name():
    devs = {"/a": FakeDev("kbd"), "/b": FakeDev("mouse", keys=("BTN_LEFT",)),
            "/c": FakeDev(VIRTUAL_NAME), "/d": FakeDev("numpad", keys=("KEY_A",))}

    def opener(p):
        if p == "/e":
            raise PermissionError(13, "denied")
        return devs[p]

    assert find_keyboards(list_devices=lambda: ["/a", "/b", "/c", "/d", "/e"], open_device=opener) == [devs["/a"]]


def test_virtual_keyboard_tap_and_release():
    writes = []

    class FakeUInput:
        def __init__(self, events=None, name=None, **kw):
            writes.append(("open", name, ecodes.KEY_F13 in events[ecodes.EV_KEY]))

        def write(self, etype, code, value):
            writes.append((etype, code, value))

        def syn(self):
            writes.append("syn")

        def close(self):
            pass

    vk = VirtualKeyboard(uinput_factory=FakeUInput)
    vk.tap("F13", hold_s=0)
    vk.release(["KEY_LEFTSHIFT"])
    assert writes == [("open", VIRTUAL_NAME, True), (ecodes.EV_KEY, ecodes.KEY_F13, 1), "syn",
                      (ecodes.EV_KEY, ecodes.KEY_F13, 0), "syn", (ecodes.EV_KEY, ecodes.KEY_LEFTSHIFT, 0), "syn"]
