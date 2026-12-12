from datetime import datetime

from soundclock.gpio.manager import PinEvent
from soundclock.gpio.pinctrl import PinctrlPoller, parse_pinctrl
from soundclock.gpio.pinlog import PinLog, read_log
from soundclock.gpio.stats import PinStats, date_key, split_interval

T0 = datetime(2026, 12, 12, 9, 50, 0).timestamp()      # 로컬 09:50


def ev(name, new, on, t, source="lcd", old="0", kind="change", duty=None, count=0, on_before=None):
    return PinEvent(name, old, new, source, mono=t - T0, wall=t, kind=kind,
                    on_before=(not on) if on_before is None else on_before, on_after=on,
                    duty=(1.0 if on else 0.0) if duty is None else duty, count=count)


def test_split_interval_cuts_at_hour_boundaries():
    end = datetime(2026, 12, 12, 11, 15).timestamp()
    parts = split_interval(end, 2 * 3600)          # 09:15 ~ 11:15
    hours = [(datetime.fromtimestamp(s).hour, round(p)) for s, p in parts]
    assert hours == [(11, 900), (10, 3600), (9, 2700)]
    assert split_interval(end, 0) == [] and split_interval(end, -5) == []


def test_on_time_crosses_hour_and_counts_changes_and_sources():
    s = PinStats({"lamp": "out"})
    s.on_event(ev("lamp", "1", True, T0, source="schedule"))           # 09:50 켜짐
    s.on_event(ev("lamp", "0", False, T0 + 30 * 60, old="1"))          # 10:20 꺼짐
    day = date_key(T0)
    hours = s.hours("lamp", day, "on_s")
    assert round(hours[9]) == 600 and round(hours[10]) == 1200
    v = s.day_values("lamp", day)
    assert v["changes"] == 2 and round(v["on_s"]) == 1800 and round(v["duty_s"]) == 1800
    assert s.sources("lamp", T0) == {"schedule": 1, "lcd": 1}
    assert s.totals("lamp")["changes"] == 2


def test_flush_counts_time_while_still_on_and_start_is_not_a_change():
    s = PinStats({"led": "pwm"})
    s.on_event(ev("led", "50%", True, T0, source="start", duty=0.5))
    s.flush(mono=600, wall=T0 + 600)
    v = s.day_values("led", date_key(T0))
    assert v["changes"] == 0 and round(v["on_s"]) == 600 and round(v["duty_s"]) == 300
    s.flush(mono=900, wall=T0 + 900)
    assert round(s.day_values("led", date_key(T0))["on_s"]) == 900      # 두 번 더하지 않는다


def test_presses_moves_pulses_and_minute_ring():
    s = PinStats({"door": "in", "arm": "servo", "flow": "count"})
    s.on_event(ev("door", "1", True, T0, source="button"))
    s.on_event(ev("door", "0", False, T0 + 5, source="button", old="1"))
    s.on_event(ev("arm", "30°", True, T0 + 10, old="-"))
    s.on_event(ev("flow", "12", False, T0 + 20, kind="pulse", count=12))
    v = s.day_values("door", date_key(T0))
    assert v["presses"] == 1 and v["changes"] == 2
    assert s.day_values("arm", date_key(T0))["moves"] == 1
    assert s.day_values("flow", date_key(T0))["pulses"] == 12
    ring = s.minutes("door", T0 + 30)
    assert len(ring) == 60 and ring[-1][1] == 2 and abs(ring[-1][0] - 5 / 60) < 1e-6
    assert len(s.marks("door")) == 2


def test_last_days_ranking_and_clear():
    s = PinStats({"a": "out", "b": "out"})
    for i in range(3):
        s.on_event(ev("a", "1", True, T0 + i, on_before=False))
    s.on_event(ev("b", "1", True, T0 - 86400))     # 어제
    days = s.last_days("b", T0, 7)
    assert len(days) == 7 and days[-2][1]["changes"] == 1 and days[-1][1]["changes"] == 0
    assert s.ranking(["a", "b"], "changes", T0, 1) == [("a", 3.0), ("b", 0.0)]
    assert s.ranking(["a", "b"], "changes", T0, 7)[0] == ("a", 3.0)
    s.clear()
    assert s.day_values("a", date_key(T0))["changes"] == 0


def test_save_load_round_trip_and_bad_pin_is_emptied(tmp_path):
    s = PinStats({"lamp": "out"})
    s.on_event(ev("lamp", "1", True, T0))
    s.on_event(ev("lamp", "0", False, T0 + 60, old="1"))
    path = tmp_path / "pinstats.json"
    s.save(path)
    t = PinStats()
    t.load(path)
    assert t.day_values("lamp", date_key(T0))["changes"] == 2
    data = path.read_text().replace('"days":{', '"days":{"bad-date":{"h":[]},', 1)
    path.write_text(data)
    u = PinStats()
    u.load(path)
    assert u.day_values("lamp", date_key(T0))["changes"] == 0 and "lamp" in u.pins
    path.write_text("not json")
    PinStats().load(path)                          # 터지지 않는다


def test_pinlog_writes_csv_every_30s_and_pulses_per_minute(tmp_path):
    log = PinLog(tmp_path, {"lamp": 17, "flow": 22})
    log.tick(0.0, T0)
    log.on_event(ev("lamp", "1", True, T0 + 1))
    log.on_event(ev("flow", "5", False, T0 + 2, kind="pulse", count=5))
    log.on_event(ev("flow", "7", False, T0 + 3, kind="pulse", count=7))
    log.tick(10.0, T0 + 10)
    assert not (tmp_path / f"{date_key(T0)}.csv").exists()     # 아직 30초가 안 됨
    log.tick(31.0, T0 + 61)                                    # 다음 분 → 펄스 한 줄, 쓰기
    text = (tmp_path / f"{date_key(T0)}.csv").read_text().splitlines()
    assert text[0] == "time,pin,gpio,old,new,source"
    assert text[1].endswith(",lamp,17,0,1,lcd") and text[2].endswith(",flow,22,,12,pulse")
    assert len(log.recent) == 1
    rows = read_log(tmp_path, "lamp")
    assert rows[0]["new"] == "1" and rows[0]["source"] == "lcd"


def test_pinlog_disabled_keeps_recent_and_prunes_old_files(tmp_path):
    (tmp_path / "2020-01-01.csv").write_text("time\n")
    log = PinLog(tmp_path, {"lamp": 17}, enabled=False, keep_days=7)
    log.tick(0.0, T0)
    assert not (tmp_path / "2020-01-01.csv").exists()
    log.on_event(ev("lamp", "1", True, T0))
    log.tick(0.0, T0, force=True)
    assert list(tmp_path.glob("*.csv")) == [] and len(log.recent) == 1


PINCTRL_BOOKWORM = """\
 0: ip    pu | hi // ID_SDA/GPIO0 = input
 2: a0    pu | hi // GPIO2 = SDA1
17: op dh pd | hi // GPIO17 = output
18: ip    pd | lo // GPIO18 = input
27: no    pd | lo // GPIO27 = none
"""
RASPI_GPIO = """\
BANK0 (GPIO 0 to 27):
GPIO 4: level=1 fsel=0 func=INPUT pull=UP
GPIO 17: level=0 fsel=1 func=OUTPUT pull=DOWN
GPIO 14: level=1 fsel=4 alt=0 func=TXD0 pull=NONE
"""


def test_parse_pinctrl_both_formats():
    t = parse_pinctrl(PINCTRL_BOOKWORM)
    assert set(t) == {0, 2, 17, 18, 27}
    assert (t[17].func, t[17].pull, t[17].high, t[17].name) == ("op", "down", True, "output")
    assert t[2].name == "SDA1" and t[27].func == "no"
    o = parse_pinctrl(RASPI_GPIO)
    assert (o[4].func, o[4].pull, o[4].high) == ("ip", "up", True)
    assert o[17].func == "op" and not o[17].high and o[14].name == "TXD0"
    assert parse_pinctrl("garbage\n\n") == {}


class FakeGpio:
    def __init__(self):
        self.calls = []

    names = ["lamp"]

    def spec(self, name):
        class S:
            pin = 17
        return S

    def external(self, name, high, now):
        self.calls.append((name, high))


def test_poller_reports_external_changes_only_when_wanted():
    outputs = [PINCTRL_BOOKWORM, PINCTRL_BOOKWORM.replace("17: op dh pd | hi", "17: op dl pd | lo")
               .replace("18: ip    pd | lo", "18: ip    pd | hi")]
    g = FakeGpio()
    t = [0.0]
    p = PinctrlPoller(g, runner=lambda: (parse_pinctrl(outputs.pop(0)), ""), clock=lambda: t[0],
                      wall=lambda: T0)
    assert not p.wanted
    p.want(True)
    assert p.wanted
    p.poll_once()
    p.poll_once()
    assert g.calls == [("lamp", False)] and [x[1] for x in p.other] == [18]
    assert 17 in p.changed_at and p.available
    t[0] = 5.0
    assert not p.wanted
    p2 = PinctrlPoller(None, runner=lambda: ({}, "pinctrl 없음"))
    p2.poll_once()
    assert not p2.available and p2.error == "pinctrl 없음"
