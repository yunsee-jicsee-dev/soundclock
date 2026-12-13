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
from .render.screen import ScreenController
from .sim import contact_sheet, to_image
from .ui.base import ComingSoon
from .ui.edit_apps import BindEdit, PinEdit, SceneEdit
from .ui.gpio_apps import PinDetail, ScheduleEdit
from .sound.listen import KnockRecording, MelodyLearning, SoundCommands
from .sound.out import SoundOut
from .clocks import ClockEngine, Ring
from .ui.registry import Services
from .ui.sound_apps import MelodyLearn, MorseSend

# LCD에서 만든 것처럼 상태 파일에 넣는다 (config.toml 없이)
DEMO_PINS = [
    {"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out", "label": "전등", "watts": 9.0},
    {"name": "led", "kind": "led", "pin": 18, "mode": "pwm", "label": "무드등", "follow": "level"},
    {"name": "door", "kind": "door", "pin": 27, "mode": "in", "label": "문"},
    {"name": "flow", "kind": "flow", "pin": 22, "mode": "count", "label": "유량계", "per_unit": 450.0, "unit": "L"},
    {"name": "arm", "kind": "servo", "pin": 12, "mode": "servo", "label": "서보"},
    {"name": "fan", "kind": "fan", "pin": 13, "mode": "pwm", "label": "팬"},
    {"name": "relay", "kind": "relay", "pin": 5, "mode": "out", "label": "릴레이", "active_high": False,
     "auto_off_min": 30.0},
]
DEMO_SCENES = [{"name": "movie", "kind": "movie", "label": "영화", "fade_s": 0.0, "pins": {"lamp": "off", "led": "20%"}},
               {"name": "sleep", "kind": "sleep", "label": "잠", "fade_s": 2.0,
                "pins": {"lamp": "off", "led": "off", "relay": "off"}}]
DEMO_BINDS = [{"when": "note:C", "do": "gpio:lamp:toggle", "cooldown": 1.0, "enabled": True},
              {"when": "pin:door:press", "do": "notify:문이 열렸어요|문 누름", "cooldown": 5.0, "enabled": True},
              {"when": "clap:2", "do": "scene:movie", "cooldown": 1.0, "enabled": True},
              {"when": "temp:>70", "do": "gpio:fan:on", "cooldown": 1.0, "enabled": True},
              {"when": "time:23:00", "do": "scene:sleep", "cooldown": 1.0, "enabled": False},
              {"when": "melody:C E G", "do": "scene:movie", "cooldown": 1.0, "enabled": True},
              {"when": "melody:G E C", "do": "gpio:lamp:off", "cooldown": 1.0, "enabled": True},
              {"when": "knock:1", "do": "gpio:relay:toggle", "cooldown": 1.0, "enabled": True},
              {"when": "morse:SOS", "do": "notify:SOS!", "cooldown": 1.0, "enabled": True}]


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
    state.gpio_pins = [dict(d) for d in DEMO_PINS]
    state.gpio_scenes = [dict(d) for d in DEMO_SCENES]
    state.gpio_fan = {"pin": "fan", "on_c": 60.0, "off_c": 50.0}
    state.binds = [dict(d) for d in DEMO_BINDS]
    cfg = Config(lcd=LcdConfig())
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
        ScheduleItem(23, 0, [True] * 7, "scene:sleep", "scene", True).to_dict(),
        ScheduleItem(18, 0, [False] * 5 + [True] * 2, "led", "50%", False).to_dict()])
    hub = demo_hub(clk, state, out / ".tmp")
    hub.backend_drive = lambda pin: hub.gpio.backend.drive(pin, True)
    state.knocks = [{"n": 5, "ratios": [0.2, 0.2, 0.2, 0.4]}, {"n": 4, "ratios": [0.4, 0.1, 0.5]}, None]
    listen = SoundCommands(state, fire=hub.binds.fire)
    speaker = SoundOut(spawn=lambda: None, clock=lambda: clk.mono)
    state.alarms = [{"hh": 7, "mm": 30, "days": [True] * 5 + [False] * 2, "on": True, "sunrise": True},
                    {"hh": 9, "mm": 0, "days": [False] * 5 + [True] * 2, "on": True, "sunrise": False},
                    {"hh": 14, "mm": 20, "days": [False] * 7, "on": False, "sunrise": False}]
    state.sunrise_pin = "led"
    clocks = ClockEngine(state)
    svc = Services(hub=hub, speaker=speaker, listen=listen, cfg=Config(), clocks=clocks)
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
                   "ranking", "pinlog", "binds", "gpioset", "freq", "spectrum", "eye", "settings"):
        s.navigator.stack[:] = ["menu", app_id]
        shot(f"app_{app_id}")
    det = PinDetail(core, fonts, svc, "lamp")
    s.navigator.stack[:] = ["menu", "pins", det]
    for page in range(PinDetail.PAGES):
        det.page = page
        shot(f"pindetail_{page + 1}")
    view = s._ctx_view(clk.mono)
    for name, scr in (("pinedit", PinEdit(core, fonts, svc, "relay", lang)),
                      ("pinedit_new", PinEdit(core, fonts, svc, None, lang)),
                      ("sceneedit", SceneEdit(core, fonts, svc, "movie", lang)),
                      ("bindedit", BindEdit(core, fonts, svc, 1))):
        if name == "pinedit":
            scr.list.sel = 3
        s.navigator.stack[:] = ["menu", "pins", scr]
        shot(name)
    del view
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
    # ── 소리 명령 ──
    import math
    def fake_sound(at: float) -> None:
        for d in (listen.levels, listen.clap_marks, listen.recent):
            d.clear()
        for k in range(150):
            ts = at - 3.0 + k * 0.02
            claps = [at - 1.6, at - 1.25]
            db = -52 + 4 * math.sin(k * 0.7) + sum(40 * math.exp(-max(0.0, ts - c) * 18) for c in claps if ts >= c)
            listen.levels.append((ts, db))
        listen.clap_marks.extend([at - 1.6, at - 1.25])
        listen.last_clap = (2, at - 1.0)
        listen.recent.extend([("C", at - 1.1), ("E", at - 0.7), ("G", at - 0.3)])
        listen.last_knock = (1, at - 4.0)
        listen.morse.text = "HELLO SOS CQ"
        listen.morse.symbols = ".-."
    for app_id in ("notes", "melody", "clap", "knock", "morse", "soundset"):
        fake_sound(clk.mono + 1.2)
        s.navigator.stack[:] = ["menu", app_id]
        shot(f"app_{app_id}")
    learn = MelodyLearn(core, fonts, svc)
    learn.started = True
    s.navigator.stack[:] = ["menu", "melody", learn]
    listen.learning = MelodyLearning(stage=2, first=("C", "E", "G"), notes=["C", "E"])
    shot("melodylearn")
    listen.cancel_learning()
    listen.recording = KnockRecording(2, stage=1, line=[0.0, 0.3, 0.45, 0.9])
    s.navigator.stack[:] = ["menu", "knock"]
    s.registry.get("knock").sel = 2
    shot("knock_record")
    listen.cancel_knock()
    send = MorseSend(core, fonts, svc)
    send.on_show(s._ctx_view(clk.mono))
    s.navigator.stack[:] = ["menu", "morse", send]
    shot("morsesend")
    # ── 시계 ──
    from .config import HOME_FACES
    from .ui.clock_apps import AlarmEdit
    wall_keep = clk.wall
    clk.wall = datetime(2026, 12, 14, 15, 5, 7).timestamp()      # 월요일 오후 3:05
    for face in HOME_FACES:
        state.home_face = face
        s.navigator.stack[:] = []
        shot(f"face_{face}")
    state.home_face = "nixie"
    m = clk.mono
    clocks.timer_start(m, 300)
    clocks.timer.end = m + 187.4
    clocks.sw_toggle(m - 83.27)
    clocks.sw.laps = [(1, 25.1, 25.1), (2, 27.84, 52.94), (3, 24.6, 77.54)]
    clocks.pomo.done = 2
    clocks.pomo_toggle(m)
    clocks.pomo.end = m + 25 * 60 * 0.38
    for app_id in ("faces", "alarm", "timer", "stopwatch", "pomodoro", "worldclock", "calendar", "clockset"):
        s.navigator.stack[:] = ["menu", app_id]
        if app_id == "faces":
            s.registry.get("faces").sel = 5
        shot(f"app_{app_id}")
    ae = AlarmEdit(core, fonts, svc, 0, s._ctx_view(clk.mono))
    ae.on_show(s._ctx_view(clk.mono))
    ae.values["rep"] = "custom"
    s.navigator.stack[:] = ["menu", "alarm", ae]
    shot("alarmedit")
    s.navigator.stack[:] = []
    clocks.sunrise = 0.55
    clk.wall = datetime(2026, 12, 14, 7, 22, 0).timestamp()
    shot("home_sunrise")
    clocks.sunrise = None
    s.ring = Ring("alarm", "알람 · 07:30", "", "07:30", clk.mono, 0, sub="월요일" if lang != "zh" else "星期一")
    shot("ring_alarm")
    s.ring = Ring("timer", "타이머 끝" if lang != "zh" else "计时结束", "5분이 지났어요" if lang != "zh" else "已过 5 分钟",
                  "05:00", clk.mono)
    shot("ring_timer")
    s.ring = None
    clk.wall = wall_keep
    s.navigator.stack[:] = ["menu", "cat:sound", ComingSoon(core, fonts, svc, "tuner")]
    shot("coming_soon")
    s.navigator.stack[:] = []
    s.toast("장면 · 영화" if lang != "zh" else "场景 · 电影", "핀 2개" if lang != "zh" else "2 个引脚", clk.mono)
    shot("toast", settle=0.6)
    contact_sheet(thumbs, cols=6).save(out / "sheet.png")
    paths.append(out / "sheet.png")
    hub.close()
    return paths
