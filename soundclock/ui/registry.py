"""화면 id → 화면. 1차 페이지(home·freq·spectrum·eye·settings)는 컨트롤러가 직접 그린다."""
from __future__ import annotations

from dataclasses import dataclass

from .. import appids
from .base import ComingSoon, MenuScreen, Screen, category_items, main_menu_items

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
    zero: object = None          # zero.link.ZeroLink (4단계)
    net: object = None           # net.monitor.NetMonitor (4단계)
    mqtt: object = None          # iot.hass.HassBridge (MQTT · Home Assistant)


class Registry:
    def __init__(self, core, fonts, svc: Services | None = None):
        from .clock_apps import FACTORIES as CLOCK
        from .edit_apps import FACTORIES as EDIT
        from .gpio_apps import FACTORIES
        from .mqtt_apps import FACTORIES as MQTT
        from .net_apps import FACTORIES as NET
        from .sound_apps import FACTORIES as SOUND
        from .zero_apps import FACTORIES as ZERO
        from .zero_admin_apps import FACTORIES as ZADMIN
        self.core, self.fonts = core, fonts
        self.svc = svc or Services()
        self.factories = dict(FACTORIES)
        self.factories.update(EDIT)
        self.factories.update(SOUND)
        self.factories.update(CLOCK)
        self.factories.update(ZERO)
        self.factories.update(ZADMIN)
        self.factories.update(NET)
        self.factories.update(MQTT)
        self._cache: dict[str, Screen] = {}

    def is_classic(self, entry) -> bool:
        return isinstance(entry, str) and entry in CLASSIC

    def get(self, entry) -> Screen | None:
        if not isinstance(entry, str):
            return entry
        if entry in CLASSIC:
            return None
        scr = self._cache.get(entry)
        if scr is None:
            scr = self._cache[entry] = self._make(entry)
        return scr

    def _make(self, sid: str) -> Screen:
        if sid == "menu":
            return MenuScreen(self.core, self.fonts, self.svc, "menu", main_menu_items(), ready=self.ready)
        if sid.startswith("cat:"):
            return MenuScreen(self.core, self.fonts, self.svc, sid, category_items(sid[4:]), ready=self.ready)
        f = self.factories.get(sid)
        if f is not None:
            return f(self.core, self.fonts, self.svc)
        return ComingSoon(self.core, self.fonts, self.svc, sid)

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
        return sid in CLASSIC or sid == "menu" or sid.startswith("cat:") or sid in self.factories

    def known(self, sid: str) -> bool:
        return sid in CLASSIC or sid in ("menu",) or sid.startswith("cat:") or appids.app(sid) is not None
