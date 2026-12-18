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
from .demo import DemoZero, demo_mqtt, demo_net
from .zero.store import PairStore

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
DEMO_ZERO_PINS = [{"name": "porch", "kind": "lamp", "pin": 6, "mode": "out", "label": "현관등"},
                  {"name": "gate", "kind": "door", "pin": 26, "mode": "in", "label": "대문"}]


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


def demo_hub(clk: _Clock, state: State, tmp: Path, zero=None) -> GpioHub:
    state.gpio_pins = [dict(d) for d in DEMO_PINS]
    state.gpio_scenes = [dict(d) for d in DEMO_SCENES]
    state.gpio_fan = {"pin": "fan", "on_c": 60.0, "off_c": 50.0}
    state.binds = [dict(d) for d in DEMO_BINDS]
    if zero is not None:
        state.zero_pins = [dict(d) for d in DEMO_ZERO_PINS]
    cfg = Config(lcd=LcdConfig())
    be = FakeBackend()
    levels = {}
    hub = GpioHub(cfg, state, backend=be, stats_path=tmp / "pinstats.json", log_dir=tmp / "pinlog",
                  clock=lambda: clk.mono, wall=lambda: clk.wall, read_temp=lambda: 63.5,
                  pinctrl_runner=lambda: (parse_pinctrl(_pinctrl_text(levels)), ""), zero=zero)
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
    zero = DemoZero(PairStore(out / ".tmp" / "zero.json"), clock=lambda: clk.mono, wall=lambda: clk.wall)
    net = demo_net(clock=lambda: clk.mono, wall=lambda: clk.wall)
    hub = demo_hub(clk, state, out / ".tmp", zero=zero)
    be = hub.gpio.backend
    hub.backend_drive = lambda pin: (be.local if hasattr(be, "local") else be).drive(pin, True)
    state.knocks = [{"n": 5, "ratios": [0.2, 0.2, 0.2, 0.4]}, {"n": 4, "ratios": [0.4, 0.1, 0.5]}, None]
    listen = SoundCommands(state, fire=hub.binds.fire)
    speaker = SoundOut(spawn=lambda: None, clock=lambda: clk.mono)
    state.alarms = [{"hh": 7, "mm": 30, "days": [True] * 5 + [False] * 2, "on": True, "sunrise": True},
                    {"hh": 9, "mm": 0, "days": [False] * 5 + [True] * 2, "on": True, "sunrise": False},
                    {"hh": 14, "mm": 20, "days": [False] * 7, "on": False, "sunrise": False}]
    state.sunrise_pin = "led"
    clocks = ClockEngine(state)
    mqtt = demo_mqtt(out / ".tmp" / "mqtt.json", hub=hub, zero=zero, net=net, lang=lambda: lang,
                     clock=lambda: clk.mono, wall=lambda: clk.wall, note="快递到了" if lang == "zh" else "택배가 왔어요")
    svc = Services(hub=hub, speaker=speaker, listen=listen, cfg=Config(), clocks=clocks, zero=zero, net=net,
                   mqtt=mqtt)
    ui = UiConfig()
    s = ScreenController(core, fonts, state, ui, svc=svc)
    paths: list[Path] = []
    thumbs: list[Image.Image] = []

    def wall_dt():
        return datetime.fromtimestamp(clk.wall)

    def shot(name: str, settle: float = 1.2, ctl=None) -> None:
        c = ctl if ctl is not None else s           # ctl: 다른 화면 묶음 (제로 두 대 사진)
        t = clk.mono
        for k in range(int(settle / 0.05)):
            c.frame(t + k * 0.05, wall_dt(), None, 0.0, False)
        clk.step(settle)
        for _ in range(37):               # 펄스 카운터가 0Hz로 보이지 않게 (시계를 옮긴 뒤 1초 창 안에)
            hub.backend_drive(22)
        hub.tick(clk.mono)
        fb = c.frame(clk.mono, wall_dt(), None, 0.0, False)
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
                      ("bindedit", BindEdit(core, fonts, svc, 1)),
                      ("bindedit_revert", BindEdit(core, fonts, svc, 3))):       # 온도 > 70 → 팬: 끝나면 칸
        if name == "pinedit":
            scr.list.sel = 3
        if name == "bindedit_revert":                                          # '끝나면' 칸을 보이게
            scr.list.sel = [f.key for f in scr.current_fields(lang)].index("revert")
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
    _zero_and_net_shots(s, core, fonts, svc, clk, lang, shot)
    _admin_and_mqtt_shots(s, core, fonts, svc, clk, lang, shot)
    _fleet_shots(core, fonts, svc, state, clk, shot, out / ".tmp")
    s.navigator.stack[:] = ["menu", "cat:sound", ComingSoon(core, fonts, svc, "tuner")]
    shot("coming_soon")
    s.navigator.stack[:] = []
    s.toast("장면 · 영화" if lang != "zh" else "场景 · 电影", "핀 2개" if lang != "zh" else "2 个引脚", clk.mono)
    shot("toast", settle=0.6)
    _look_shots(s, state, cmd, shot)
    contact_sheet(thumbs, cols=6).save(out / "sheet.png")
    paths.append(out / "sheet.png")
    hub.close()
    return paths


def _helpers(s, clk, shot):
    """→ (view, show, busy): 화면을 쌓고 백그라운드 일이 끝난 뒤 찍기."""
    from .net.jobs import Job
    from .ui.widgets import JobHolder

    def view():
        return s._ctx_view(clk.mono)

    def settle(scr) -> None:
        """화면의 백그라운드 일이 끝나고 결과가 그려질 때까지 (진짜 스레드라 잠깐 기다린다)."""
        for _ in range(6):
            s.frame(clk.mono, datetime.fromtimestamp(clk.wall), None, 0.0, False)
            holders = [h for h in vars(scr).values() if isinstance(h, JobHolder) and h.job is not None]
            if not holders:
                return
            for h in holders:
                h.job.wait(3.0)
            clk.step(0.05)

    def show(stack: list, name: str, settle_s: float = 1.2):
        s.navigator.stack[:] = stack
        top = s.registry.get(s.navigator.top)
        if top is not None:
            top.on_show(view())
            settle(top)
        shot(name, settle_s)
        return top

    def busy(holder: JobHolder, label: str) -> None:
        """끝나지 않는 일 (돌아가는 표시를 찍으려고)."""
        holder.job = Job(lambda: (True, None), start=False)
        holder.label = label
    return view, show, busy


def _look_shots(s, state, cmd, shot) -> None:
    """3.2 화면 모양: 화면 모양 앱, 아이콘 메뉴(상태 줄 없이·미끄러지는 중), 큰 카드·목록, 움직이는 값 막대."""
    s.navigator.stack[:] = ["menu", "lookset"]
    shot("app_lookset", settle=2.5)                  # 앞 토스트가 다 사라진 뒤
    s.navigator.stack[:] = []
    state.page = 0
    cmd("enter")                                     # 키로 연다: 메뉴를 30초 두면 홈으로 가는 시계도 새로 센다
    state.status_bar = False
    shot("menu_nobar")
    state.status_bar = True
    cmd("right")
    shot("menu_gliding", settle=0.05)               # 고른 칸 막대가 옆 칸으로 미끄러지는 중
    shot("menu_landed")
    for style in ("card", "list"):
        state.menu_style = style
        shot(f"menu_{style}")
    state.menu_style = "icons"
    s.navigator.stack[:] = ["menu", "soundset"]
    shot("soundset_rest")
    cmd("right")
    shot("soundset_slider", settle=0.05)            # 음량 손잡이가 미끄러지는 중


def _zero_and_net_shots(s, core, fonts, svc, clk, lang, shot) -> None:
    """4단계: 제로 묶음 7개 + 연결 묶음 5개 + 찾기·코드·글자 입력·확인 창·자세히 화면."""
    from .ui.edit_apps import PinEdit
    from .ui.net_apps import IfaceScreen, NetHistoryScreen, UsbDevScreen
    from .ui.widgets import ConfirmScreen, TextEntry
    from .ui.zero_apps import POWER_BODY, PairCodeEntry, ZFindScreen, ZHelpScreen, ZWifiScreen
    zh = lang == "zh"
    zero, net = svc.zero, svc.net
    view, show, busy = _helpers(s, clk, shot)

    for app_id in ("zconnect", "zstatus", "zpins", "zpinmap", "zsensors", "znet", "zpower"):
        show(["menu", "cat:zero", app_id], f"app_{app_id}")
    st = s.registry.get("zstatus")
    st.page = 1
    s.navigator.stack[:] = ["menu", "cat:zero", "zstatus"]
    shot("zstatus_temps")
    st.page = 0
    # 찾기: 찾는 중 → 찾음 → 코드
    find = ZFindScreen(core, fonts, svc)
    busy(find.jobs, "찾는 중…" if not zh else "寻找中…")
    s.navigator.stack[:] = ["menu", "zconnect", find]
    shot("zfind_searching")
    find.jobs.job = None
    show(["menu", "zconnect", find], "zfind")
    code = PairCodeEntry(core, fonts, svc, zero.demo_found[0], "zero2w", lang)
    for d in "481":
        code.key(f"char:{d}", view())
    show(["menu", "zconnect", find, code], "zpair_code")
    show(["menu", "zconnect", ZHelpScreen(core, fonts, svc, 1)], "zhelp_install")
    show(["menu", "zconnect", ZHelpScreen(core, fonts, svc, 4)], "zhelp_internet")
    # 제로 Wi-Fi 바꾸기 → 비밀번호
    zw = show(["menu", "znet", ZWifiScreen(core, fonts, svc)], "zwifi")
    pw = TextEntry(core, fonts, svc, "Office-5G", lambda t, v: None, secret=True, min_len=8, max_len=63,
                   note="제로 Wi-Fi 비밀번호" if not zh else "Zero Wi-Fi 密码")
    for ch in "sunny2026":
        pw.key(f"char:{ch}", view())
    pw.key("left", view())
    s.navigator.stack[:] = ["menu", "znet", zw, pw]
    shot("textentry_secret", settle=0.3)
    busy(zw.jobs, "연결하는 중…" if not zh else "连接中…")
    s.navigator.stack[:] = ["menu", "znet", zw]
    shot("zwifi_connecting")
    zw.jobs.job = None
    title = "제로 끄기" if not zh else "关闭 Zero"
    show(["menu", "zpower", ConfirmScreen(core, fonts, svc, title, POWER_BODY["poweroff"][1 if zh else 0],
                                          lambda v: None, yes="하기" if not zh else "执行", danger=True)],
         "confirm_danger")
    # 새 제로 핀 (기기 칸)
    show(["menu", "zpins", PinEdit(core, fonts, svc, None, lang, dev="zero")], "pinedit_zero")
    # 연결 묶음
    for app_id in ("network", "wifi", "lan", "usb", "bluetooth"):
        show(["menu", "cat:connect", app_id], f"app_{app_id}")
    show(["menu", "network", NetHistoryScreen(core, fonts, svc)], "net_history")
    show(["menu", "lan", IfaceScreen(core, fonts, svc, "eth0")], "iface_eth0")
    show(["menu", "network", IfaceScreen(core, fonts, svc, "usb0")], "iface_usb0")
    show(["menu", "usb", UsbDevScreen(core, fonts, svc, "1-1.3")], "usbdev_storage")
    show(["menu", "usb", UsbDevScreen(core, fonts, svc, "1-1.4")], "usbdev_zero")
    # 인터넷 길을 제로 USB가 가져갔을 때
    keep_routes = list(net.routes)
    net.routes.insert(0, {"dev": "usb0", "gateway": "10.12.194.1", "metric": 50})
    net.hijack = {"dev": "usb0", "via": "10.12.194.1", "other": "eth0", "zero": True}
    show(["menu", "network"], "network_hijack")
    show(["menu", "zconnect"], "zconnect_hijack")
    net.routes[:] = keep_routes
    net.hijack = None
    # 제로가 끊겼을 때
    zero.set_online(False)
    zero.since = clk.mono - 95
    show(["menu", "zstatus"], "zstatus_offline")
    show(["menu", "zpins"], "zpins_offline")
    show(["menu", "zsensors"], "zsensors_offline")
    zero.set_online(True)


def _fleet_shots(core, fonts, svc, state, clk, shot, tmp: Path) -> None:
    """3.3: 제로 두 대 — 제로 묶음(제로 1·2 칸), 제로 개수, 제로 2의 앱, 성능 창, 먼저 제로 고르기."""
    from dataclasses import replace
    from .demo import demo_fleet
    fleet = demo_fleet(tmp / "fleet", count=2, clock=lambda: clk.mono, wall=lambda: clk.wall)
    keep = state.zero_count
    state.zero_count = 2
    fs = ScreenController(core, fonts, state, UiConfig(), svc=replace(svc, zero=fleet.link(1), zeros=fleet))

    def show(stack: list, name: str) -> None:
        fs.navigator.stack[:] = stack
        top = fs.registry.get(fs.navigator.top)
        if top is not None:
            top.on_show(fs._ctx_view(clk.mono))
        shot(name, ctl=fs)

    def key(*cmds) -> None:
        for c in cmds:
            fs.command(c, clk.mono)

    show(["menu", "cat:zero"], "cat_zero_fleet")
    show(["menu", "cat:zero", "zcount"], "zcount")
    show(["menu", "cat:zero", "zdev:2"], "zdev_2")
    show(["menu", "cat:zero", "zdev:2", "zstatus@2"], "zstatus_2")
    show(["menu", "cat:zero", "zperf"], "zperf_cpu")
    key("enter")                                         # 코어별
    shot("zperf_cores", ctl=fs)
    key("left", "down")                                  # 전체로 돌아와 메모리
    shot("zperf_mem", ctl=fs)
    key("down", "down")                                  # 디스크 → 네트워크
    shot("zperf_net", ctl=fs)
    key("up", "up", "up", "page1")                       # CPU로 올라가 숫자 키 2 → 제로 2의 CPU
    shot("zperf_zero2", ctl=fs)
    show(["menu", "cat:files", "zsend"], "zpick_send")
    state.zero_count = keep


def _admin_and_mqtt_shots(s, core, fonts, svc, clk, lang, shot) -> None:
    """제로 관리(2.0) 10개 + 작업·서비스·파일 보기, MQTT · HA (앱·상태·보내는 것·연결 방법·브로커·찾기·만들기)."""
    from .ui.mqtt_apps import LiveView, MqttBrokerScreen, MqttFindScreen, entity_lines, help_lines, status_lines
    from .ui.zero_admin_apps import RemoteJob, TextView, ZFileView, ZJobView, ZSvcInfo
    from .ui.zero_apps import KO_ZH
    zero, b = svc.zero, svc.mqtt
    view, show, busy = _helpers(s, clk, shot)
    # 제로 관리: 패키지 설치 작업이 도는 중
    ok, res = zero.request("job_start", kind="apt", action="install", pkgs=["htop"])
    show(["menu", "zpkg", ZJobView(core, fonts, svc, RemoteJob(zero, res["jid"], res["title"]))], "zjob_apt")
    for app_id in ("zpkg", "zshell", "zjobs", "zsvc", "zlogs", "zssh", "zfiles", "zcam", "zupdate"):
        show(["menu", "cat:zero", app_id], f"app_{app_id}")
    show(["menu", "zsvc", ZSvcInfo(core, fonts, svc, "ssh.service")], "zsvcinfo")
    show(["menu", "zfiles", ZFileView(core, fonts, svc, "/home/pi/memo.txt", 156)], "zfile")
    show(["menu", "cat:system", "sysupdate"], "app_sysupdate")
    # MQTT · Home Assistant
    b.step(clk.mono)                                     # 그새 읽은 1-Wire 온도까지 알린다
    show(["menu", "cat:connect", "mqtt"], "app_mqtt")
    show(["menu", "mqtt", LiveView(core, fonts, svc, KO_ZH(lang, "MQTT 상태", "MQTT 状态"),
                                   lambda: (True, status_lines(b, lang)))], "mqtt_state")
    show(["menu", "mqtt", TextView(core, fonts, svc, KO_ZH(lang, "보내는 것", "发布的实体"),
                                   load=lambda: (True, entity_lines(b, lang)))], "mqtt_entities")
    show(["menu", "mqtt", TextView(core, fonts, svc, KO_ZH(lang, "HA 연결 방법", "连接 HA 的方法"),
                                   load=lambda: (True, help_lines(b, lang)))], "mqtt_help")
    show(["menu", "mqtt", MqttBrokerScreen(core, fonts, svc)], "mqtt_broker")
    found = [("192.168.0.5", "auth"), ("homeassistant.local", "auth"), ("127.0.0.1", "open")]
    show(["menu", "mqtt", MqttFindScreen(core, fonts, svc, finder=lambda first, ifaces: found)], "mqtt_find")
    app = s.registry.get("mqtt")
    out = app.pick("zero", view())
    show(["menu", "mqtt", out.push], "mqtt_zero_confirm")
    ok, res = zero.request("job_start", kind="sh", cmd="bash ~/.soundclock-mqtt.sh ~/.soundclock-mqtt.pw",
                           title="MQTT 브로커 만들기", limit=900)
    show(["menu", "mqtt", ZJobView(core, fonts, svc, RemoteJob(zero, res["jid"], res["title"]))], "mqtt_zero_job")
