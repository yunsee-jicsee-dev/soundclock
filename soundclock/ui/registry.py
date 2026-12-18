"""화면 id → 화면. 1차 페이지(home·freq·spectrum·eye·settings)는 컨트롤러가 직접 그린다."""
from __future__ import annotations

from dataclasses import dataclass

from .. import appids
from .base import ComingSoon, MenuScreen, Screen, ZeroMenu, category_items, main_menu_items

CLASSIC = {"home": 0, "freq": 1, "spectrum": 2, "eye": 3, "settings": 4}
CLASSIC_USES = {"settings": frozenset({"up", "down", "enter"})}


@dataclass
class Services:
    """화면이 쓰는 바깥 것들. 2단계부터 알람·타이머 등이 더해진다."""
    hub: object = None           # gpio.hub.GpioHub (없으면 None)
    speaker: object = None       # sound.out.SoundOut
    listen: object = None        # sound.listen.SoundCommands
    cfg: object = None           # config.Config (음 명령표 등)
    clocks: object = None        # clocks.ClockEngine (알람·타이머·스톱워치·뽀모도로)
    zero: object = None          # zero.link.ZeroLink: 이 화면의 제로 (제로 1, "앱@2" 화면이면 제로 2)
    zeros: object = None         # zero.fleet.ZeroFleet: 제로 여러 대 (3.3)
    zslot: int = 0               # 이 화면이 맡은 제로 칸 (0: 정하지 않음 → 제로 1)
    net: object = None           # net.monitor.NetMonitor (4단계)
    mqtt: object = None          # iot.hass.HassBridge (MQTT · Home Assistant)
    audio: object = None         # hw.audio.AudioSource (buf = 최근 2초 RingBuffer, 48kHz)
    rewind: object = None        # sound.rewind.Rewind (최근 30초, 16kHz)
    app: object = None           # app.App (전원 메뉴·미디어 키 등)
    activity: object = None      # 최근 알림 deque[(wall, 제목, 본문)] (ScreenController가 채운다)


class Registry:
    def __init__(self, core, fonts, svc: Services | None = None):
        self.core, self.fonts = core, fonts
        self.svc = svc or Services()
        self.factories = self.all_factories()
        self._cache: dict[str, Screen] = {}

    @staticmethod
    def all_factories() -> dict:
        from .audio_apps import FACTORIES as AUDIO
        from .clock_apps import FACTORIES as CLOCK
        from .edit_apps import FACTORIES as EDIT
        from .gpio_apps import FACTORIES
        from .gpio_more_apps import FACTORIES as GPIO2
        from .mqtt_apps import FACTORIES as MQTT
        from .net_apps import FACTORIES as NET
        from .sound_apps import FACTORIES as SOUND
        from .stat_apps import FACTORIES as STATS
        from .sys_apps import FACTORIES as SYS
        from .tool_apps import FACTORIES as TOOLS
        from .zero_admin_apps import FACTORIES as ZADMIN
        from .zero_apps import FACTORIES as ZERO
        from .zero_fleet_apps import FACTORIES as ZFLEET
        from .zero_more_apps import FACTORIES as ZMORE
        out = dict(FACTORIES)
        for f in (EDIT, SOUND, CLOCK, ZERO, ZADMIN, NET, MQTT, AUDIO, TOOLS, SYS, GPIO2, STATS, ZMORE, ZFLEET):
            out.update(f)
        return out

    def is_classic(self, entry) -> bool:
        return isinstance(entry, str) and entry in CLASSIC

    def get(self, entry) -> Screen | None:
        if not isinstance(entry, str):
            return entry
        if entry in CLASSIC:
            return None
        zs = getattr(self.svc, "zeros", None)
        if zs is not None and zs.multi:
            from .zero_fleet_apps import PICK_APPS, ZeroPick
            if entry in PICK_APPS:                        # 제로가 여럿: 어느 제로로 보낼지 먼저
                key = f"{entry}#pick"
                scr = self._cache.get(key)
                if scr is None:
                    scr = self._cache[key] = ZeroPick(self.core, self.fonts, self.svc, entry)
                return scr
        scr = self._cache.get(entry)
        if scr is None:
            scr = self._cache[entry] = self._make(entry)
        return scr

    def svc_for(self, slot: int) -> Services:
        """제로 N의 화면이 쓸 Services (zero = 제로 N의 연결, zslot = N)."""
        from .zero_apps import slot_svc
        return slot_svc(self.svc, slot)

    def _make(self, sid: str) -> Screen:
        if sid == "menu":
            return MenuScreen(self.core, self.fonts, self.svc, "menu", main_menu_items(), ready=self.ready)
        if sid == "cat:zero":
            return ZeroMenu(self.core, self.fonts, self.svc, sid, ready=self.ready)
        if sid.startswith("cat:"):
            return MenuScreen(self.core, self.fonts, self.svc, sid, category_items(sid[4:]), ready=self.ready)
        n = appids.zdev_slot(sid)
        if n:                                            # "제로 N" 칸: 그 제로의 앱들
            return MenuScreen(self.core, self.fonts, self.svc_for(n), sid, appids.zero_device_items(n),
                              ready=self.ready)
        base, slot = appids.split_slot(sid)
        f = self.factories.get(base)
        if f is not None:
            return f(self.core, self.fonts, self.svc_for(slot))
        return ComingSoon(self.core, self.fonts, self.svc, base)

    def uses(self, entry) -> tuple[frozenset, bool]:
        if self.is_classic(entry):
            return CLASSIC_USES.get(entry, frozenset()), False
        scr = self.get(entry)
        return scr.uses, scr.repeat

    def kind(self, entry) -> str:
        if self.is_classic(entry):
            return "app"
        return self.get(entry).kind

    def ready(self, sid: str) -> bool:
        """만든 화면인지 (아니면 "준비 중")."""
        if appids.zdev_slot(sid):
            return True
        sid = appids.split_slot(sid)[0]
        return sid in CLASSIC or sid == "menu" or sid.startswith("cat:") or sid in self.factories

    def known(self, sid: str) -> bool:
        if appids.zdev_slot(sid):
            return True
        sid = appids.split_slot(sid)[0]
        return sid in CLASSIC or sid in ("menu",) or sid.startswith("cat:") or appids.app(sid) is not None
