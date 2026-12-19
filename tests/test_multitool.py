"""멀티툴 업그레이드: 핀 세션 통계·통계 앱, 새 앱 35개(소리·도구·시스템·GPIO), 제로 파일 보내기·진단 도구,
카드 메뉴·상태 줄, 되감기 녹음."""
import base64
import random
import wave
from datetime import datetime

import numpy as np
import pytest

from soundclock import appids
from soundclock.analysis import AnalysisFrame, RingBuffer
from soundclock.gpio.manager import PinEvent
from soundclock.gpio.stats import PinStats
from soundclock.pitch import NoteInfo
from soundclock.sound.rewind import RATE as RW_RATE
from soundclock.sound.rewind import Rewind, to_48k
from soundclock.ui import audio_apps, stat_apps, tool_apps, zero_more_apps
from soundclock.ui.audio_apps import best_chord, chroma, estimate_bpm, parse_song
from soundclock.ui.base import ComingSoon, MenuScreen
from soundclock.ui.gpio_apps import PinDetail
from soundclock.ui.registry import Registry
from soundclock.ui.sys_apps import CpuMeter, list_procs, restart_self
from soundclock.ui.tool_apps import DiceApp, LifeApp, roll, tempo_word

import test_zero_ui
from test_ui_apps import Env
from test_zero_ui import ZRig

no_screen_errors = test_zero_ui.no_screen_errors


def ev(name, on_before, on_after, mono, wall, source="lcd"):
    return PinEvent(name, "1" if on_before else "0", "1" if on_after else "0", source, mono, wall,
                    on_before=on_before, on_after=on_after, duty=1.0 if on_after else 0.0)


# ── 핀 세션 통계 ──────────────────────────────────────────────────────

def test_sessions_count_average_longest_and_survive_save(tmp_path):
    st = PinStats({"lamp": "out"})
    w0 = datetime(2026, 12, 14, 10, 0, 0).timestamp()
    st.on_event(ev("lamp", False, False, 0.0, w0, "start"))
    st.on_event(ev("lamp", False, True, 10.0, w0 + 10))       # 켜짐 30초
    st.on_event(ev("lamp", True, False, 40.0, w0 + 40))
    st.on_event(ev("lamp", False, True, 100.0, w0 + 100))     # 켜짐 90초
    st.on_event(ev("lamp", True, False, 190.0, w0 + 190))
    st.on_event(ev("lamp", False, True, 200.0, w0 + 200))     # 아직 켜져 있음
    x = st.extra("lamp")
    assert x["sessions"] == 2 and x["sess_s"] == pytest.approx(120.0) and x["max_on_s"] == pytest.approx(90.0)
    assert x["last_off"] == pytest.approx(w0 + 190) and x["last_on"] == pytest.approx(w0 + 200)
    assert st.session_open("lamp") == 200.0
    assert st.day_sessions("lamp", w0 + 300, 1) == (2, pytest.approx(120.0), pytest.approx(90.0))
    best, n = st.busiest_hour("lamp", w0 + 300)
    assert best == 10 and n == 5
    st.save(tmp_path / "s.json")
    st2 = PinStats({"lamp": "out"})
    st2.load(tmp_path / "s.json")
    assert st2.extra("lamp")["sessions"] == 2
    assert st2.day_sessions("lamp", w0 + 300, 7)[0] == 2


def test_old_stats_file_without_sessions_still_loads(tmp_path):
    import json
    day = {"h": [[0.0] * 6 for _ in range(24)], "src": {"lcd": 3}}
    (tmp_path / "old.json").write_text(json.dumps({"version": 1, "pins": {"lamp": {
        "totals": {"changes": 3}, "days": {"2026-12-14": day}}}}))
    st = PinStats()
    st.load(tmp_path / "old.json")
    assert st.totals("lamp")["changes"] == 3
    assert st.extra("lamp")["sessions"] == 0
    assert st.day_sessions("lamp", datetime(2026, 12, 14, 12).timestamp()) == (0, 0.0, 0.0)


def test_pin_detail_has_session_and_event_pages(tmp_path):
    e = Env(tmp_path)
    for _ in range(4):
        e.hub.gpio.set("lamp", "toggle", "lcd")
        e.t[0] += 5
        e.hub.tick(e.t[0], e.w[0])
    det = PinDetail(e.s.core, e.s.fonts, e.s.svc, "lamp")
    e.s.navigator.push(det)
    for _ in range(7):
        e.cmd("right")
    assert det.page == 7 and det.PAGES == 8
    assert len(det._my_events()) >= 4
    e.cmd("down", "up")
    e.cmd("left")
    assert det.page == 6
    e.frame()


# ── 통계 앱 ───────────────────────────────────────────────────────────

def test_stat_apps_render_and_open_pin_detail(tmp_path):
    e = Env(tmp_path)
    e.hub.gpio.set("lamp", "on", "lcd")
    e.hub.tick(e.t[0], e.w[0])
    for sid in ("pinactive", "pinhealth", "statsum", "energy", "heatmap"):
        e.s.navigator.stack.clear()
        e.s.navigator.push(sid)
        e.frame()
        e.cmd("down", "up", "right", "enter")
        e.frame()
    e.s.navigator.stack.clear()
    e.s.navigator.push("pinactive")
    e.cmd("enter")
    assert e.s.top_id == "pindetail"


def test_pin_checks_flags_errors_and_long_on(tmp_path):
    e = Env(tmp_path)
    e.hub.gpio.set("lamp", "on", "lcd")
    e.t[0] += stat_apps.LONG_ON_S + 10
    rows = {n: (lvl, why) for lvl, n, why in stat_apps.pin_checks(e.hub, e.w[0], "ko")}
    assert rows["lamp"][0] == 1 and "오래 켜짐" in rows["lamp"][1]
    assert rows["door"][0] == 0


# ── 모든 앱이 만들어져 있고 그려진다 ─────────────────────────────────

def test_every_menu_app_has_a_screen():
    facts = Registry.all_factories()
    classic = {"freq", "spectrum", "eye", "settings"}
    missing = [a.app_id for a in appids.APPS if a.app_id not in facts and a.app_id not in classic]
    assert missing == []
    assert len(appids.APPS) >= 100 and "files" in appids.CATEGORIES


def _frame(level=-20.0, hz=440.0):
    return AnalysisFrame(t=0, level_db=level, gate_db=-45, voiced=True, f0=hz, aperiodicity=0.05, hz_display=hz,
                         note=NoteInfo(69, "A", 4, 3, "라"), bands=tuple(np.linspace(0, 1, 32)), overall=0.5,
                         gain_db=0, stale=False)


@pytest.mark.parametrize("lang", ["ko", "zh"])
def test_all_new_apps_open_take_keys_and_render(tmp_path, monkeypatch, lang):
    monkeypatch.setattr(audio_apps, "REC_DIR", tmp_path / "rec")
    monkeypatch.setattr(tool_apps, "PAINT_DIR", tmp_path / "paint")
    e = Env(tmp_path)
    e.state.language = lang

    class Audio:
        buf = RingBuffer(48000 * 2)
    t = np.arange(48000) / 48000
    Audio.buf.write(0.3 * np.sin(2 * np.pi * 440 * t))
    e.s.svc.audio = Audio()
    e.s.svc.rewind = Rewind()
    e.s.svc.rewind.feed(Audio.buf.latest(48000))
    orig = e.s.frame
    e.s.frame = lambda now, wall, an, hold, miss: orig(now, wall, _frame(), hold, miss)
    skip_enter = {"powermenu", "procs", "media"}
    new = [a.app_id for a in appids.APPS if a.stage in (3, 5, 6)]
    for sid in new:
        e.s.navigator.stack.clear()
        e.s.navigator.push(sid)
        top = e.s.navigator.top
        assert not isinstance(e.s.registry.get(top), ComingSoon), sid
        e.frame(0.2)
        for k in ("down", "up", "right", "enter", "zero", "page0", "down"):
            if sid in skip_enter and k in ("enter", "right"):
                continue
            e.s.command(k, e.t[0])
            e.frame(0.1)
            if e.s.top_id == "confirm":
                e.s.command("left", e.t[0])
        e.frame(0.2)


# ── 소리 계산 ─────────────────────────────────────────────────────────

def test_chroma_finds_c_major_and_a_minor():
    t = np.arange(8192) / 48000
    c_major = sum(np.sin(2 * np.pi * f * t) for f in (261.63, 329.63, 392.0))
    name, score = best_chord(chroma(c_major))
    assert name == "C" and score > 0.8
    a_minor = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 261.63, 329.63))
    assert best_chord(chroma(a_minor))[0] == "Am"
    assert best_chord(chroma(np.zeros(4096))) == ("", 0.0)


def test_bpm_from_onset_envelope():
    hz = 30.0
    env = np.zeros(int(hz * 8))
    for k in range(0, env.size, 15):          # 0.5초마다 = 120 BPM
        env[k] = 1.0
    bpm, conf = estimate_bpm(env, hz)
    assert abs(bpm - 120) < 3 and conf > 0.5


def test_parse_song_and_tempo_words():
    assert parse_song("C D C5") == [60, 62, 72]
    assert tempo_word(100) == "Andante" and tempo_word(250) == "Prestissimo"


def test_rewind_keeps_last_seconds_and_saves_wav(tmp_path):
    rw = Rewind(seconds=2)
    rw.feed(np.ones(48000 * 3) * 0.1)
    assert rw.filled_s == pytest.approx(2.0)
    assert rw.last(1.0).size == RW_RATE
    env = rw.envelope(2, 10)
    assert env.shape == (10,) and np.allclose(env, 0.1, atol=1e-3)
    got = rw.save_wav(tmp_path / "a.wav", 1.5)
    assert got == pytest.approx(1.5)
    with wave.open(str(tmp_path / "a.wav")) as w:
        assert w.getframerate() == RW_RATE and w.getnframes() == int(1.5 * RW_RATE)
    assert to_48k(np.ones(10, np.float32)).size == 30


def test_recorder_saves_and_lists_recordings(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_apps, "REC_DIR", tmp_path / "rec")
    e = Env(tmp_path)
    e.s.svc.rewind = Rewind()
    e.s.svc.rewind.feed(np.sin(np.arange(48000 * 6) / 20.0) * 0.2)
    e.s.navigator.push("recorder")
    e.frame()
    e.cmd("enter")
    files = list((tmp_path / "rec").glob("rec-*.wav"))
    assert len(files) == 1


# ── 도구 ──────────────────────────────────────────────────────────────

def test_dice_kinds_and_life_steps():
    rng = random.Random(1)
    assert 1 <= roll("d6", rng)[0] <= 6 and len(roll("2d6", rng)) == 2 and 1 <= roll("100", rng)[0] <= 100
    life = LifeApp(None, None, None, rng=3)
    life.grid[:] = 0
    life.grid[10, 10:13] = 1                    # 깜빡이(blinker)
    life.step()
    assert life.grid[9:12, 11].sum() == 3 and life.grid[10].sum() == 1
    d = DiceApp(None, None, None, rng=random.Random(2))
    assert d.result


def test_counter_saves_through_setting(tmp_path):
    e = Env(tmp_path)
    e.s.navigator.push("counter")
    e.frame()
    res = e.s.command("enter", e.t[0])
    assert res.setting.key == "counter" and res.setting.value == 1


def test_paint_saves_png(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_apps, "PAINT_DIR", tmp_path / "paint")
    e = Env(tmp_path)
    e.s.navigator.push("paint")
    e.frame()
    e.cmd("enter", "right", "right", "page1", "down", "page8")
    from PIL import Image
    files = list((tmp_path / "paint").glob("*.png"))
    assert len(files) == 1 and Image.open(files[0]).size == (76 * 4, 50 * 4)


def test_blink_starts_and_stops_a_sequence(tmp_path):
    e = Env(tmp_path)
    e.s.navigator.push("blink")
    e.frame()
    e.cmd("enter")
    pin = e.s.registry.get(e.s.navigator.top).values["pin"]
    assert e.hub.sequencing(pin)
    e.cmd("enter")
    assert not e.hub.sequencing(pin) and not e.hub.gpio.is_on(pin)


# ── 시스템 ────────────────────────────────────────────────────────────

def test_cpu_meter_and_procs():
    vals = iter([[(10, 100), (5, 50)], [(60, 200), (30, 100)]])
    m = CpuMeter(read=lambda: next(vals))
    assert m.sample() == [50.0, 50.0]
    assert any(p["pid"] == __import__("os").getpid() for p in list_procs())


def test_restart_self_spawns_then_terminates(monkeypatch):
    import os
    calls, kills = [], []
    monkeypatch.setattr(os, "kill", lambda pid, sig: kills.append((pid, sig)))
    restart_self(spawn=lambda argv, **kw: calls.append(argv))
    assert calls and "sleep 2" in calls[0][2] and kills and kills[0][0] == os.getpid()


# ── 카드 메뉴 · 상태 줄 · 화면 모양 ──────────────────────────────────

def test_card_menu_keeps_list_keys_and_renders_status(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "card"
    e.state.status_bar = True
    e.cmd("enter")
    assert e.s.top_id == "menu"
    fb = e.frame()
    e.cmd("down", "down", "down", "enter")                  # 4번째 = GPIO (목록 모양과 같은 키)
    assert e.s.top_id == "cat:gpio"
    menu = e.s.registry.get("menu")
    assert isinstance(menu, MenuScreen) and menu._sub("cat:gpio", "ko").startswith("앱 ")
    e.state.menu_style = "list"
    e.frame()
    assert fb.shape == (128, 160)


def test_lookset_toggles_menu_style_and_status(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "card"                                 # 아이콘 → 큰 카드 → 목록 차례
    e.s.navigator.push("lookset")
    e.frame()
    r = e.s.command("enter", e.t[0])
    assert r.setting.key == "menu_style" and r.setting.value == "list"
    e.cmd("down")
    r = e.s.command("enter", e.t[0])
    assert r.setting.key == "status_bar" and r.setting.value is False


# ── 제로: 파일 보내기·폴더 맞추기·진단 도구·속도·백업 ─────────────────

def _auto_finish(r):
    """가짜 제로의 작업이 시작하자마자 끝나게."""
    start = r.zero.jobs.start

    def go(*a, **kw):
        ok, res = start(*a, **kw)
        r.zero.jobs.finish(res["jid"])
        return ok, res
    r.zero.replies["job_start"] = go


def test_send_a_pi4_file_to_zero_inbox(tmp_path):
    r = ZRig(tmp_path)
    src = tmp_path / "hello.py"
    src.write_text("print('hi')\n" * 5000)
    r.press("open:zsend")                                   # 보낸 뒤 돌아올 곳
    scr = zero_more_apps.ZSendTarget(r.app.screen.core, r.app.screen.fonts, r.app.svc, [src])
    r.app.screen.navigator.push(scr)
    r.render()
    r.press("enter")                                        # ~/inbox
    r.settle()
    puts = [a for o, a in r.zero.requests if o == "file_put"]
    assert len(puts) == 2 and puts[0]["path"] == "~/inbox/hello.py" and puts[-1]["final"] and puts[-1]["mode"] == 0o755
    data = b"".join(base64.b64decode(p["data"]) for p in puts)
    assert data == src.read_bytes()
    assert any("제로로 보냈어요" in t for t, _ in r.toasts)


def test_send_and_run_script(tmp_path):
    r = ZRig(tmp_path)
    src = tmp_path / "job.sh"
    src.write_text("echo hi\n")
    r.press("open:zsend")
    scr = zero_more_apps.ZSendTarget(r.app.screen.core, r.app.screen.fonts, r.app.svc, [src])
    r.app.screen.navigator.push(scr)
    r.render()
    r.press("down", "down", "down", "down", "enter")           # 보내고 실행하기
    r.settle()
    starts = [a for o, a in r.zero.requests if o == "job_start"]
    assert starts and starts[0]["cmd"] == "bash ~/bin/job.sh"
    assert r.top == "zjob"


def test_zsend_browses_local_folders(tmp_path, monkeypatch):
    r = ZRig(tmp_path)
    (tmp_path / "box").mkdir()
    (tmp_path / "box" / "a.txt").write_text("a")
    (tmp_path / "box" / "b.txt").write_text("b")
    scr = zero_more_apps.ZSendApp(r.app.screen.core, r.app.screen.fonts, r.app.svc, start=tmp_path)
    r.app.screen.navigator.push(scr)
    r.render()
    keys = [k for k, _ in scr.items(r.app.screen._ctx_view(r.t))]
    assert "d:box" in keys
    scr.pick("d:box", r.app.screen._ctx_view(r.t))
    r.press("zero")                                         # 이 폴더 모두
    assert r.top == "zsend" and len(r.screen().files) == 2


def test_zsync_sends_only_new_files(tmp_path, monkeypatch):
    monkeypatch.setattr(zero_more_apps, "OUTBOX", tmp_path / "out")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "st"))
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.txt").write_text("x")
    r = ZRig(tmp_path)
    r.press("open:zsync")
    r.settle()
    scr = r.screen()
    assert len(scr._pending()) == 1
    r.press("enter")                                        # 모두 보내기
    r.settle()
    assert [a["path"] for o, a in r.zero.requests if o == "file_put"] == ["~/inbox/x.txt"]
    assert scr._pending() == []


def test_ztools_runs_a_remote_command_and_shows_output(tmp_path):
    r = ZRig(tmp_path)
    _auto_finish(r)
    lines = zero_more_apps.run_remote_sh(r.zero, "df -h")
    assert lines[0] and any("/dev/mmcblk0p2" in ln for ln in lines[1])
    r.press("open:ztools")
    r.settle()
    r.press("enter")
    r.settle()
    assert r.top == "ztext"
    r.settle()
    assert any("Filesystem" in ln for ln in r.screen().lines)


def test_zspeed_and_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(zero_more_apps, "pull_dir", lambda: tmp_path / "pull")
    r = ZRig(tmp_path)
    _auto_finish(r)
    r.press("open:zspeed")
    r.settle()
    r.press("enter")
    r.settle()
    assert r.screen().history and r.screen().history[0]["rtt_ms"] >= 0

    def ok_job(**kw):
        ok, res = r.zero.jobs.start(**kw)
        r.zero.jobs.jobs[res["jid"]]["lines"].append([9, "OK"])
        r.zero.jobs.finish(res["jid"])
        return ok, res
    r.zero.replies["job_start"] = ok_job
    r.press("open:zbackup")
    r.settle()
    r.press("enter")
    r.settle()
    files = list((tmp_path / "pull").glob("*.tgz"))
    assert len(files) == 1 and files[0].name.startswith("zero2w-agent-")


def test_zinbox_views_and_deletes(tmp_path):
    r = ZRig(tmp_path)
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "n.txt").write_text("hello\nworld")
    r.press("open:zinbox")
    scr = zero_more_apps.ZInboxApp(r.app.screen.core, r.app.screen.fonts, r.app.svc, tmp_path / "in")
    r.app.screen.navigator.push(scr)
    r.render()
    r.press("enter")
    assert r.top == "ztext" and r.screen().lines[:2] == ["hello", "world"]
    r.press("left")
    r.press("del", "del")
    assert not (tmp_path / "in" / "n.txt").exists()


def test_merged_v31_mqtt_status_bar_fullscreen_lcdtest_and_today(tmp_path):
    from soundclock.demo import demo_mqtt
    from soundclock.ui.tool_apps import LcdTestApp
    e = Env(tmp_path)
    b = demo_mqtt(tmp_path / "mqtt.json", hub=e.hub, lang=lambda: e.state.language)
    e.s.svc.mqtt = b
    assert any(a.app_id == "mqtt" for a in appids.APPS) and len(appids.APPS) >= 104

    # 목록 모양 + 상태 줄이 겹치지 않도록 5줄로 제한되고, MQTT 아이콘이 그려진다
    e.state.menu_style = "list"
    e.state.status_bar = True
    e.cmd("enter")
    menu = e.s.registry.get("menu")
    e.frame()
    assert menu.list.visible == 5
    e.state.status_bar = False
    e.frame()
    assert menu.list.visible == 6

    # LCD 테스트 → 전체 화면(160×128 테두리·가장자리 점) 전환
    e.s.navigator.stack[:] = ["menu", "lcdtest"]
    scr = e.s.registry.get("lcdtest")
    assert isinstance(scr, LcdTestApp)
    scr.i = 2                                                  # grid
    e.cmd("right")
    assert scr.fullscreen is True
    fb = e.frame()
    assert fb[0, 0] == 0xFFFF and fb[127, 159] == 0xFFFF and fb[1, 1] != 0xFFFF

    # 오늘 통계(MQTT 칸) · 정보 화면
    for sid in ("today", "about"):
        e.s.navigator.stack[:] = ["menu", sid]
        e.frame()

    # MQTT `do` 명령으로 멀티툴 동작(counter:+1) 실행 가능
    b._do("counter:+1", e.t[0], seq=99)
    assert b.last_cmd[-2] == "ok" or b.last_cmd[-2] == "아직 안 돼요"
