"""python3 -m soundclock — SOUND CLOCK 실행."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
log = logging.getLogger("soundclock")


class NullDisplay:
    """LCD 없이 돌릴 때 (--no-lcd 또는 LCD를 못 열었을 때)."""

    def show(self, data: bytes) -> None:
        pass

    def backlight(self, on: bool) -> None:
        pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m soundclock",
                                description="SOUND CLOCK — LCD 닉시 시계 · 소리(Hz) 감지 · 휘파람으로 함수키 누르기")
    p.add_argument("--config", type=Path, metavar="PATH", help="설정 파일 (기본: ~/.config/soundclock/config.toml)")
    p.add_argument("--sim", type=Path, metavar="DIR", help="하드웨어 없이 시뮬레이션해서 DIR에 프레임 PNG와 sheet.png를 만듦")
    p.add_argument("--seconds", type=float, default=8.0, help="시뮬레이션 길이 (초, 기본 8)")
    p.add_argument("--list-inputs", action="store_true", help="소리 입력 장치 목록")
    p.add_argument("--test-pattern", action="store_true", help="LCD에 배선 확인용 색 막대를 보내고 끝냄")
    p.add_argument("--no-lcd", action="store_true", help="LCD 없이 실행")
    p.add_argument("--no-desktop", action="store_true", help="데스크톱 알림 카드 없이 실행")
    p.add_argument("--no-gpio", action="store_true", help="GPIO를 건드리지 않고 실행 (핀 화면은 가짜 값)")
    p.add_argument("--gallery", type=Path, metavar="DIR", help="모든 화면을 DIR에 PNG로 그리고 끝냄 (하드웨어 없이)")
    p.add_argument("--lang", choices=("ko", "zh"), default="ko", help="--gallery 언어")
    p.add_argument("--theme", type=int, default=0, choices=range(7), metavar="0~6", help="--gallery 테마")
    p.add_argument("--verbose", action="store_true", help="자세한 로그")
    p.epilog = ("터미널 명령: python3 -m soundclock gpio [pinout|stats|log|<핀> <값>] · do <동작> · status")
    return p


CLI_COMMANDS = ("gpio", "do", "status", "zero")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in CLI_COMMANDS:
        from .cli import main as cli_main
        return cli_main(argv)
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.list_inputs:
        from .hw.audio import list_inputs_text
        print(list_inputs_text())
        return 0
    if not args.test_pattern:
        from .render.text import missing_fonts
        lost = missing_fonts(FONTS_DIR)
        if lost:
            print(f"글꼴 파일이 없어요: {FONTS_DIR}\n  없는 것: {', '.join(lost)}\n"
                  "  SOUND CLOCK 1 폴더의 assets/fonts를 이 폴더의 assets/ 안에 복사해 주세요.", file=sys.stderr)
            return 1
    if args.gallery is not None:
        from .gallery import render_gallery
        from .render.core import load_core
        from .render.text import FontBank
        paths = render_gallery(args.gallery, load_core("c"), FontBank(FONTS_DIR), args.lang, args.theme)
        print(f"{args.gallery}에 화면 PNG {len(paths) - 1}장과 sheet.png를 만들었어요.")
        return 0
    if args.sim is not None:
        from .sim import run_sim
        trig = run_sim(args.sim, seconds=args.seconds)
        done = ", ".join(f"{t.solfege}→{t.key}" for t in trig) or "없음"
        print(f"{args.sim}에 프레임 PNG와 sheet.png를 만들었어요. 음 명령: {done}")
        return 0

    from .config import default_config_path, load_config
    from .render.core import load_core
    cfg, warns = load_config(args.config or default_config_path())
    for w in warns:
        print(f"설정 경고: {w}", file=sys.stderr)
    from . import instance
    lock = instance.acquire_all(instance.lock_paths())   # 프로그램이 끝날 때까지 들고 있음
    if lock is None:
        print("SOUND CLOCK이 이미 실행 중이에요. 먼저 끄고 다시 실행해 주세요: pkill -f 'python3 -m soundclock'",
              file=sys.stderr)
        return 1
    core = load_core("c")
    if args.test_pattern:
        from .hw.st7735 import open_display, test_pattern_fb
        display = open_display(cfg.lcd, core)
        display.show(core.pack_be(test_pattern_fb(core)))
        print("테스트 화면을 보냈어요. 흰 테두리, 흰→검 세로 막대 8개, 왼쪽 위 빨간 점이 보이면 배선과 방향이 맞아요.")
        return 0
    try:
        return run_app(args, cfg, core)
    finally:
        lock.close()


def _open_lcd(cfg, core):
    from .hw.st7735 import open_display
    try:
        return open_display(cfg.lcd, core)
    except Exception as e:
        log.error("LCD를 열지 못해서 LCD 없이 계속해요: %s (배선·SPI 설정을 확인하거나 --test-pattern으로 점검)", e)
        return NullDisplay()


def _open_vk():
    try:
        from .hw.keyboard import VirtualKeyboard
        return VirtualKeyboard()
    except Exception as e:
        log.warning("가상 키보드(uinput)를 만들 수 없어 함수키 누르기와 LCD 조작 모드는 꺼져요: %s", e)
        return None


def _open_keyboard(cfg, vk, on_command):
    if vk is None:
        return None
    try:
        from .hw.keyboard import KeyboardManager
        from .keyroute import KeyRouter
        return KeyboardManager(KeyRouter(cfg.ui.toggle_keys, cfg.ui.lcd_mode_timeout_s), vk, on_command)
    except Exception as e:
        log.warning("키보드를 듣지 못해 LCD 조작 모드는 꺼져요: %s", e)
        return None


def _open_zero(state):
    """짝 맺은 제로들과의 연결 (제로 개수만큼, 짝이 없으면 아무것도 안 하고 기다린다)."""
    try:
        from .zero import ZeroFleet
        return ZeroFleet.open(count=state.zero_count, enabled=state.zero_on, off_mode=state.zero_off_mode)
    except Exception as e:
        log.warning("제로 연결을 준비하지 못했어요: %s", e)
        return None


def _open_net():
    try:
        from .net.monitor import NetMonitor
        return NetMonitor()
    except Exception as e:
        log.warning("네트워크 감시를 준비하지 못했어요: %s", e)
        return None


def _open_gpio(cfg, state, no_gpio: bool, holder, zero=None):
    """GPIO 묶음. 무엇이 잘못돼도 프로그램은 계속 돈다 (가짜 백엔드 또는 None)."""
    import time as _time
    try:
        from .gpio.hub import GpioHub
        hub = GpioHub(cfg, state, no_gpio=no_gpio, zero=zero,
                      ui=lambda c: holder["app"].handle_lcd_command(c, _time.monotonic()) if "app" in holder else None,
                      notify=lambda t, b: holder["app"].on_gpio_notice(t, b) if "app" in holder else None)
        for w in hub.warnings:
            log.warning("%s", w)
        return hub
    except Exception as e:
        log.error("GPIO를 시작하지 못해서 GPIO 없이 계속해요: %s", e)
        return None


def _open_mqtt(state, hub, zero, net):
    """MQTT · Home Assistant 다리 (꺼 두면 붙지 않고 기다린다)."""
    try:
        from .iot.hass import HassBridge
        from .iot.store import MqttStore
        return HassBridge(MqttStore(), hub=hub, zero=zero, net=net, lang=lambda: state.language)
    except Exception as e:
        log.warning("MQTT를 준비하지 못했어요: %s", e)
        return None


def _open_ctl(app):
    from .cli import ctl_handler
    from .ctl import CtlServer, socket_path
    try:
        srv = CtlServer(socket_path(), ctl_handler(app))
        srv.start()
        return srv
    except OSError as e:
        log.warning("터미널 명령 소켓을 열지 못했어요: %s", e)
        return None


def run_app(args, cfg, core) -> int:
    from .analysis import RingBuffer
    from .app import App
    from .config import default_state_path, load_state
    from .desktop.notify import GtkNotifier, HeadlessNotifier, create_notifier
    from .hw.audio import AudioSource
    from .render.text import FontBank

    state_path = default_state_path()
    state = load_state(state_path, cfg)
    display = NullDisplay() if args.no_lcd else _open_lcd(cfg, core)
    notifier = HeadlessNotifier() if args.no_desktop else create_notifier()
    vk = _open_vk()
    audio = AudioSource(RingBuffer(48000 * 2), get_mode=lambda: (state.source, cfg.audio.mic_match))
    holder = {}
    keyboard = _open_keyboard(cfg, vk, lambda cmd: holder["app"].on_key_command(cmd))
    zero = _open_zero(state)
    net = _open_net()
    hub = _open_gpio(cfg, state, args.no_gpio, holder, zero)
    mqtt = _open_mqtt(state, hub, zero, net)
    app = App(cfg, state, state_path, display=display, audio=audio, keyboard=keyboard, vk=vk, notifier=notifier,
              core=core, fonts=FontBank(FONTS_DIR), hub=hub, zero=zero, net=net, mqtt=mqtt)
    holder["app"] = app
    app.start()
    ctl_server = _open_ctl(app)
    log.info("SOUND CLOCK 시작 (그리기: %s, 알림: %s, GPIO: %s)", core.name, type(notifier).__name__,
             hub.gpio.backend.name + (f" — {hub.gpio.error}" if hub and hub.gpio.error else "") if hub else "없음")
    if isinstance(notifier, GtkNotifier):
        from gi.repository import GLib
        loop = GLib.MainLoop()

        def quit_loop(*_):
            app.stop()
            loop.quit()
            return GLib.SOURCE_REMOVE

        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, quit_loop)
        loop.run()
    else:
        done = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: done.set())
        while not done.is_set():
            done.wait(1.0)
        app.stop()
    if ctl_server is not None:
        ctl_server.stop()
    log.info("SOUND CLOCK 끝")
    return 0


if __name__ == "__main__":
    sys.exit(main())
