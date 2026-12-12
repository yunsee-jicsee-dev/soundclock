"""모든 화면을 하드웨어 없이 PNG로 (`python3 -m soundclock --gallery DIR`).

예시 핀(전등·LED·문·유량계·서보·팬)과 가짜 GPIO·가짜 pinctrl로 하루치 사건을 흉내 낸 뒤,
홈·메뉴·묶음·앱·핀 상세 5쪽·예약 고치기·"준비 중" 화면을 그린다.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image

from . import appids
from .config import Config, LcdConfig, State, UiConfig
from .gpio.backend import FakeBackend
from .gpio.hub import GpioHub
from .gpio.pinctrl import parse_pinctrl
from .gpio.schedule import ScheduleItem
from .gpio.spec import FanConfig, GpioConfig, PinSpec, SceneSpec
from .render.screen import ScreenController
from .sim import contact_sheet, to_image
from .ui.base import ComingSoon
from .ui.gpio_apps import PinDetail, ScheduleEdit
from .ui.registry import Services

DEMO_PINS = (
    PinSpec("lamp", 17, label="전등", watts=9.0),
    PinSpec("led", 18, mode="pwm", label="무드등", follow="level"),
    PinSpec("door", 27, mode="in", label="문"),
    PinSpec("flow", 22, mode="count", label="유량계", per_unit=450, unit="L"),
    PinSpec("arm", 12, mode="servo", label="서보"),
    PinSpec("fan", 13, mode="pwm", label="팬"),
    PinSpec("relay", 5, label="릴레이", active_high=False, auto_off_min=30),
)
DEMO_SCENES = (SceneSpec("movie", "영화", (("lamp", "off"), ("led", "20%")), 0.0),
               SceneSpec("night", "잘 때", (("lamp", "off"), ("led", "off"), ("relay", "off")), 0.0))


def _pinctrl_text(levels: dict[int, bool]) -> str:
    lines = []
    for g in range(28):
        func = "op" if g in (5, 12, 13, 17, 18) else ("a0" if g in (2, 3, 7, 8, 9, 10, 11) else "ip")
        hi = "hi" if levels.get(g, g in (2, 3, 4)) else "lo"
        lines.append(f"{g:2d}: {func}    pu | {hi} // GPIO{g} = {'output' if func == 'op' else 'input'}")
    return "\n".join(lines)


class _Clock:
    def __init__(self, mono: float, wall: float):
        self.mono, self.wall = mono, wall

    def step(self, s: float) -> None:
        self.mono += s
        self.wall += s


def demo_hub(clk: _Clock, state: State, tmp: Path) -> GpioHub:
    cfg = Config(lcd=LcdConfig(), gpio=GpioConfig(pins=DEMO_PINS, fan=FanConfig(pin="fan"), scenes=DEMO_SCENES))
    be = FakeBackend()
    levels = {}
    hub = GpioHub(cfg, state, backend=be, stats_path=tmp / "pinstats.json", log_dir=tmp / "pinlog",
                  clock=lambda: clk.mono, wall=lambda: clk.wall, read_temp=lambda: 63.5,
                  pinctrl_runner=lambda: (parse_pinctrl(_pinctrl_text(levels)), ""))
    hub.stats.load(Path("/nonexistent"))
    # 하루를 흉내: 07시부터 지금까지
    g = hub.gpio
    for hour in range(7, 16):
        for k, (pin, val, src) in enumerate((("lamp", "on", "schedule"), ("led", "60%", "scene"),
                                             ("lamp", "off", "lcd"), ("relay", "on", "terminal"),
                                             ("relay", "off", "lcd"), ("arm", f"{(hour * 17) % 180 - 90}deg", "lcd"))):
            if (hour + k) % 3 == 0:
                continue
            g.set(pin, val, src, clk.mono)
            hub.tick(clk.mono, clk.wall)
            clk.step(420 + 60 * k)
        for _ in range(hour % 4 + 1):
            be.drive(27, True)
            hub.tick(clk.mono, clk.wall)
            clk.step(3)
            be.drive(27, False)
            hub.tick(clk.mono, clk.wall)
        for _ in range(40):
            be.drive(22, True)
        clk.step(1.0)
        hub.tick(clk.mono, clk.wall)
        clk.step(600)
    g.set("lamp", "on", "note", clk.mono)
    g.set("led", "45%", "lcd", clk.mono)
    hub.tick(clk.mono, clk.wall)
    for _ in range(5):                   # 지금 흐르는 펄스 (약 37Hz)
        for _ in range(37):
            be.drive(22, True)
        clk.step(1.0)
        hub.tick(clk.mono, clk.wall)
    levels.update({17: True, 18: True, 27: False})
    hub.poller.poll_once()
    levels[27] = True
    hub.poller.poll_once()
    hub.fan.tick(clk.mono)
    return hub


def render_gallery(out_dir: Path, core, fonts, lang: str = "ko", theme: int = 0) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    wall0 = datetime(2026, 12, 12, 7, 0, 0).timestamp()
    clk = _Clock(1000.0, wall0)
    state = State(theme=theme, language=lang, schedules=[
        ScheduleItem(7, 30, [True] * 5 + [False] * 2, "lamp", "on", True).to_dict(),
        ScheduleItem(23, 0, [True] * 7, "scene:night", "scene", True).to_dict(),
        ScheduleItem(18, 0, [False] * 5 + [True] * 2, "led", "50%", False).to_dict()])
    hub = demo_hub(clk, state, out / ".tmp")
    hub.backend_drive = lambda pin: hub.gpio.backend.drive(pin, True)
    svc = Services(hub=hub)
    ui = UiConfig()
    s = ScreenController(core, fonts, state, ui, svc=svc)
    paths: list[Path] = []
    thumbs: list[Image.Image] = []

    def wall_dt():
        return datetime.fromtimestamp(clk.wall)

    def shot(name: str, settle: float = 1.2) -> None:
        t = clk.mono
        for k in range(int(settle / 0.05)):
            s.frame(t + k * 0.05, wall_dt(), None, 0.0, False)
        clk.step(settle)
        for _ in range(37):               # 펄스 카운터가 0Hz로 보이지 않게 (시계를 옮긴 뒤 1초 창 안에)
            hub.backend_drive(22)
        hub.tick(clk.mono)
        fb = s.frame(clk.mono, wall_dt(), None, 0.0, False)
        img = to_image(fb)
        p = out / f"{len(paths):02d}_{name}.png"
        img.resize((img.width * 3, img.height * 3), Image.NEAREST).save(p)
        paths.append(p)
        thumbs.append(img)

    def cmd(c: str) -> None:
        s.command(c, clk.mono)

    shot("home")
    cmd("enter")
    shot("menu")
    for cat in appids.CATEGORIES:
        s.navigator.stack[:] = ["menu", f"cat:{cat}"]
        shot(f"cat_{cat}")
    for app_id in ("pins", "dashboard", "pinmap", "fan", "pulse", "scenes", "schedules", "timeline", "week",
                   "ranking", "pinlog", "freq", "spectrum", "eye", "settings"):
        s.navigator.stack[:] = ["menu", app_id]
        shot(f"app_{app_id}")
    det = PinDetail(core, fonts, svc, "lamp")
    s.navigator.stack[:] = ["menu", "pins", det]
    for page in range(5):
        det.page = page
        shot(f"pindetail_{page + 1}")
    led = PinDetail(core, fonts, svc, "led")
    s.navigator.stack[:] = ["menu", "pins", led]
    shot("pindetail_led")
    flow = PinDetail(core, fonts, svc, "flow")
    s.navigator.stack[:] = ["menu", "pins", flow]
    shot("pindetail_flow")
    ed = ScheduleEdit(core, fonts, svc, 0, s._ctx_view(clk.mono))
    ed.field = 9
    s.navigator.stack[:] = ["menu", "schedules", ed]
    shot("schedit")
    s.navigator.stack[:] = ["menu", "cat:sound", ComingSoon(core, fonts, svc, "tuner")]
    shot("coming_soon")
    s.navigator.stack[:] = []
    s.toast("장면 · 영화" if lang != "zh" else "场景 · 电影", "핀 2개" if lang != "zh" else "2 个引脚", clk.mono)
    shot("toast", settle=0.6)
    contact_sheet(thumbs, cols=6).save(out / "sheet.png")
    paths.append(out / "sheet.png")
    hub.close()
    return paths
