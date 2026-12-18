"""제로 여러 대 화면 (3.3): 제로 개수 앱, 제로 묶음 메뉴, "제로 N" 칸, 칸별 앱, 핀·연결 편집기, 성능 창."""
import pytest

from soundclock import appids
from soundclock.demo import ZERO2_ID, demo_fleet
from soundclock.ui.edit_apps import BindEdit, PinEdit, dev_slot, slot_dev
from soundclock.ui.zero_fleet_apps import ZPerfApp, scale, uptime_text, value_text

from test_zero_ui import ZRig, no_screen_errors  # noqa: F401 (no_screen_errors: 화면 오류가 없어야 한다)


def two(tmp_path, **kw):
    return lambda rig: demo_fleet(tmp_path / "z", count=kw.pop("count", 2), clock=lambda: rig.t, **kw)


def view(r):
    return r.app.screen._ctx_view(r.t)


# ── 제로 개수 ─────────────────────────────────────────────────────────

def test_zero_menu_follows_the_count(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:cat:zero")
    r.render()
    menu = r.screen()
    assert menu.items == ["zcount", "zdev:1", "zdev:2", "zperf"]
    assert [row.label for row in menu.rows("ko")][1:3] == ["제로 1", "제로 2"]
    assert menu._sub("zdev:2", "ko").startswith("zero2w-b · ")
    r.press("open:zcount")
    r.render()
    assert r.top == "zcount" and r.screen().n == 2
    r.press("left", "enter")                              # 2 → 1, 저장
    r.render()
    assert r.app.state.zero_count == 1 and r.zeros.count == 1
    assert r.top == "cat:zero" and "1대로 바꿨어요" in r.bodies()
    assert r.screen().items == ["zcount", *appids.ZERO_DEVICE_APPS, "zperf"]      # 한 대: 예전 그대로 + 개수·성능
    assert not r.zeros.link(2).enabled                    # 남는 제로는 쉰다 (짝은 그대로)
    assert r.zeros.link(2).paired


def test_zero_count_digit_keys_and_unchanged_enter(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zcount", "page2")                       # 숫자 키 3
    assert r.screen().n == 3
    r.press("page7")                                      # 8대는 없다
    assert r.screen().n == 3
    r.press("up")
    assert r.screen().n == 4
    r.press("up")
    assert r.screen().n == 4                              # 4대까지
    r.press("enter")
    assert r.app.state.zero_count == 4 and r.zeros.count == 4
    r.press("open:zcount")
    r.render()
    n_toasts = len(r.toasts)
    r.press("enter")                                      # 그대로면 그냥 닫는다
    assert r.top != "zcount" and len(r.toasts) == n_toasts and r.app.state.zero_count == 4


def test_zero_count_renders_in_both_languages(tmp_path):
    for lang in ("ko", "zh"):
        r = ZRig(tmp_path / lang, zeros=two(tmp_path / lang, paired2=False))
        r.app.state.language = lang
        r.press("open:zcount")
        r.render()
        scr = r.screen()
        assert scr._state(1, 2, lang)[1] == "accent"                       # 연결
        assert scr._state(2, 2, lang)[0] == ("짝 없음" if lang == "ko" else "未配对")
        assert scr._state(3, 2, lang)[0] == ("안 씀" if lang == "ko" else "不用")
        r.press("right")
        for _ in range(4):
            r.render()


# ── "제로 N" 칸과 칸별 앱 ─────────────────────────────────────────────

def test_zero_two_tile_opens_zero_two_apps(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zdev:2")
    r.render()
    assert r.top == "zdev:2"
    dev = r.screen()
    assert dev.items == [f"{a}@2" for a in appids.ZERO_DEVICE_APPS] + ["zperf@2"]
    assert dev.title("ko") == "제로 2" and dev.item_title("zstatus@2", "ko") == "제로 상태"   # 칸 안은 짧게
    assert dev.svc.zslot == 2 and dev.svc.zero is r.zeros.link(2)
    r.press("enter")                                      # 제로 연결
    r.render()
    assert r.top == "zconnect@2"
    scr = r.screen()
    assert scr.zero is r.zeros.link(2) and scr.slot == 2
    assert scr.title("ko") == "제로 2 연결" and scr.title("zh") == "连接 Zero 2"
    r.go_row("state")
    r.press("enter")                                      # 상태 → 같은 칸의 제로 상태
    r.render()
    assert r.top == "zstatus@2" and r.screen().zero is r.zeros.link(2)
    assert r.screen().title("ko") == "제로 2 상태"


def test_slot_ids_are_known_and_cached_apart(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    reg = r.app.screen.registry
    assert reg.known("zdev:2") and reg.ready("zstatus@2") and reg.known("zperf@4")
    assert not reg.known("zstatus@5") and not reg.known("zdev:9")
    one, two_ = reg.get("zstatus@1"), reg.get("zstatus@2")
    assert one is not two_ and one.zero is r.zeros.link(1) and two_.zero is r.zeros.link(2)
    assert reg.get("zstatus").zero is r.zeros.link(1)                     # 칸 없이 = 제로 1
    assert appids.title("zpins@3", "ko") == "제로 3 핀" and appids.title("zdev:3", "zh") == "Zero 3"


def test_problem_text_names_the_zero(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path, paired2=False, online2=False))
    r.press("open:zstatus@2")
    r.render()
    title, tip = r.screen().zero_problem("ko")
    assert title == "제로 2와 짝을 안 맺었어요"
    assert tip == "제로 → 제로 2 → 제로 연결 → 찾기 · 짝 맺기"
    assert r.screen().zero_problem("zh")[0] == "Zero 2 还没有配对"


def test_single_zero_screens_keep_their_old_words(tmp_path):
    r = ZRig(tmp_path, paired=False, online=False)
    r.press("open:zstatus")
    r.render()
    assert r.screen().zero_problem("ko") == ("짝을 맺은 제로가 없어요", "제로 → 제로 연결 → 찾기 · 짝 맺기")
    assert r.screen().title("ko") == "제로 상태"


# ── 핀 ────────────────────────────────────────────────────────────────

def test_zero_two_pins_live_under_zero_two(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.app.state.zero_pins = [{"name": "lamp1", "kind": "lamp", "pin": 17, "mode": "out", "label": "램프 1"},
                             {"name": "pump", "kind": "relay", "pin": 17, "mode": "out", "label": "펌프", "slot": 2}]
    r.hub.rebuild()
    assert set(r.hub.gpio.names) >= {"zero.lamp1", "zero2.pump"}
    r.press("open:zpins@2")
    r.render()
    scr = r.screen()
    assert scr._names() == ["zero2.pump"]
    r.press("down", "enter")                              # "+ 새 제로 핀"
    ed = r.screen()
    assert isinstance(ed, PinEdit) and ed.values["dev"] == "zero2" and ed.slot == 2
    assert ed.title("ko") == "새 제로 2 핀"
    assert 17 not in ed._free() and ed.values["name"] == "lamp"            # 이름·번호는 제로 2 안에서만 센다
    devs = dict(ed._dev_options("ko"))
    assert devs == {"pi": "Pi 4", "zero": "제로 1", "zero2": "제로 2"}
    r.press("enter")
    r.render()
    saved = r.app.state.zero_pins[-1]
    assert saved["slot"] == 2 and saved["name"] == "lamp"
    assert "zero2.lamp" in r.hub.gpio.names and "zero.lamp1" in r.hub.gpio.names
    assert "제로 2 GPIO" in r.bodies()


def test_editing_a_zero_two_pin_finds_its_entry(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.app.state.zero_pins = [{"name": "fan", "pin": 5, "mode": "out", "label": "팬"},
                             {"name": "fan", "pin": 6, "mode": "out", "label": "팬 2", "slot": 2}]
    r.hub.rebuild()
    ed = PinEdit(r.app.screen.core, r.app.screen.fonts, r.app.screen.svc, "zero2.fan", "ko")
    assert ed.index == 1 and ed.values["pin"] == 6 and ed.slot == 2 and ed.title("ko") == "제로 2 핀 고치기"
    assert "slot" not in ed.values
    one = PinEdit(r.app.screen.core, r.app.screen.fonts, r.app.screen.svc, "zero.fan", "ko")
    assert one.index == 0 and one.values["pin"] == 5 and one.slot == 1


def test_dev_values():
    assert [dev_slot(d) for d in ("pi", "zero", "zero2", "zero4", "zeroX")] == [0, 1, 2, 4, 0]
    assert [slot_dev(n) for n in (0, 1, 3)] == ["pi", "zero", "zero3"]


def test_one_zero_pin_editor_still_says_zero(tmp_path):
    r = ZRig(tmp_path)
    ed = PinEdit(r.app.screen.core, r.app.screen.fonts, r.app.screen.svc, None, "ko", dev="zero")
    assert ed.title("ko") == "새 제로 핀" and dict(ed._dev_options("ko")) == {"pi": "Pi 4", "zero": "제로"}


# ── 연결 조건 ─────────────────────────────────────────────────────────

def test_bind_editor_offers_each_zero(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    ed = BindEdit(r.app.screen.core, r.app.screen.fonts, r.app.screen.svc, None)
    kinds = dict(next(f for f in ed.current_fields("ko") if f.key == "wk").options)
    assert kinds["zero"] == "제로 1 연결" and kinds["zero2"] == "제로 2 연결" and "zero3" not in kinds
    ed.values["wk"] = "zero2"
    fs = {f.key: f for f in ed.current_fields("ko")}
    assert [v for v, _ in fs["nev"].options] == ["online", "offline"]
    assert ed.when_str() == "zero2:online"
    one = ZRig(tmp_path / "one")
    ed1 = BindEdit(one.app.screen.core, one.app.screen.fonts, one.app.screen.svc, None)
    kinds1 = dict(next(f for f in ed1.current_fields("ko") if f.key == "wk").options)
    assert kinds1["zero"] == "제로 연결" and "zero2" not in kinds1


# ── 성능 창 ───────────────────────────────────────────────────────────

def test_perf_window_lists_every_zero_and_jumps_by_number(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zperf")
    r.render()
    p = r.screen()
    assert isinstance(p, ZPerfApp) and p.slots() == [1, 2]
    assert p.sel == (1, "cpu") and p.title("ko") == "제로 1 성능"
    r.press("down")
    assert p.sel == (1, "mem")
    r.press("page1")                                      # 숫자 키 2 → 제로 2의 같은 항목
    assert p.sel == (2, "mem") and p.title("ko") == "제로 2 성능"
    r.render()
    assert p.scroll.target == p.HEAD + 5 * p.ROW            # 제로 2 머리줄이 목록 맨 위로 (항목 5개 아래)
    for _ in range(9):
        r.press("down")
    assert p.sel == (2, "temp")                           # 끝에서 멈춘다
    for _ in range(4):
        r.press("up")
    assert p.sel == (2, "cpu")
    r.press("enter")
    assert p.cores
    for _ in range(5):
        r.render()
    r.press("left")                                       # 코어별 → 전체
    assert not p.cores and r.top == "zperf"
    r.press("left")
    assert r.top != "zperf"


def test_perf_window_draws_every_item(tmp_path):
    for lang in ("ko", "zh"):
        r = ZRig(tmp_path / lang, zeros=two(tmp_path / lang))
        r.app.state.language = lang
        r.press("open:zperf@2")
        r.render()
        p = r.screen()
        assert p.slots() == [2] and p.title("ko") == "제로 2 성능"
        for item in ("cpu", "mem", "disk", "net", "temp"):
            assert p.sel == (2, item)
            pts = p.points(r.zeros.link(2))
            st = r.zeros.link(2).status
            rows = p._stat_rows(item, pts, st, st["perf"], lang)
            assert rows and all(isinstance(a, str) and isinstance(b, str) for a, b in rows)
            for _ in range(3):
                r.render()
            r.press("down")


def test_perf_window_stats_read_the_agent(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zperf@2")
    r.render()
    p, z = r.screen(), r.zeros.link(2)
    pts, st = p.points(z), z.status
    cpu = dict(p._stat_rows("cpu", pts, st, st["perf"], "ko"))
    assert cpu["속도"].endswith("/1.0GHz") and cpu["프로세스"] == f"{st['perf']['procs']} · {st['perf']['threads']}"
    mem = dict(p._stat_rows("mem", pts, st, st["perf"], "ko"))
    assert mem["사용 가능"] == f"{st['perf']['mem']['avail']}MB" and mem["스왑"] == "12/99MB"
    disk = dict(p._stat_rows("disk", pts, st, st["perf"], "ko"))
    assert disk["용량"] == "6.4/29.1GB"
    net = p._stat_rows("net", pts, st, st["perf"], "ko")
    assert {name for name, _ in net} == {"wlan0", "usb0"} and all("↓" in x and "↑" in x for _, x in net)
    assert p._head_right("disk", pts, st["perf"], 0, 100, "ko") == "SD 29GB"
    assert p._head_right("cpu", pts, st["perf"], 0, 100, "ko") == "4코어"


def test_perf_window_with_an_old_agent(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    z1 = r.zeros.link(1)
    z1.agent = "2.0"
    z1.set_online(True)                                   # 2.0: 전체 CPU·메모리·온도만
    r.press("open:zperf@1")
    r.render()
    p = r.screen()
    r.press("enter")                                      # CPU 코어별 → 안내만
    assert not p.cores and "에이전트 2.1부터 보여요" in r.bodies()
    for _ in range(4):
        r.press("down")
        r.render()
    pts = p.points(z1)
    assert value_text("disk", pts[-1]) == "-" and value_text("cpu", pts[-1]).endswith("%")


def test_perf_window_for_an_unpaired_zero(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path, paired2=False, online2=False))
    r.press("open:zperf")
    r.render()
    p = r.screen()
    r.press("page1")
    r.render()
    assert p.sel == (2, "cpu")
    assert p.link_problem(r.zeros.link(2), 2, "ko")[0] == "제로 2와 짝을 안 맺었어요"


def test_perf_window_when_the_zero_drops(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zperf@2")
    r.render()
    z = r.zeros.link(2)
    n = len(z.perf)
    z.set_online(False)
    r.render()
    assert len(z.perf) == n                               # 끊겨도 그래프는 남는다 (짝을 풀면 지운다)
    assert r.screen()._stat_rows("cpu", r.screen().points(z), {}, {}, "ko")[0][0] == "이용률"


def test_one_zero_perf_shows_zero_one(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zperf")
    r.render()
    p = r.screen()
    assert p.slots() == [1] and p.title("ko") == "제로 성능"
    r.press("page3")                                      # 한 대: 숫자 키 = 항목 (4 = 네트워크)
    assert p.sel == (1, "net")


def test_perf_helpers():
    assert scale("cpu", [5, None, 80]) == (0.0, 100.0)
    lo, hi = scale("net", [1000.0, 30000.0])
    assert lo == 0 and hi == 64 * 1024                    # 8K·16K·32K·64K… 로 올림
    lo, hi = scale("temp", [50.0, 52.0])
    assert hi - lo >= 10
    assert value_text("net", {"rx": 2048.0, "tx": 1024.0}) == "3K/s" and value_text("temp", None) == "-"
    assert uptime_text(9252, "ko") == "2:34:12" and uptime_text(3 * 86400 + 3600, "ko") == "3일 1:00"


@pytest.mark.parametrize("lang", ["ko", "zh"])
def test_status_bar_counts_zeros(tmp_path, lang):
    r = ZRig(tmp_path, zeros=two(tmp_path, online2=False))
    r.app.state.language = lang
    r.app.state.status_bar = True
    r.press("open:cat:zero")
    r.render()
    assert r.zeros.online_count == 1 and r.zeros.paired_count == 2
    assert ZERO2_ID == r.zeros.link(2).store.id


# ── 먼저 제로를 고르는 앱 · 제로별 기록 · 정보 · 브로커 찾기 · 네트워크 ─────

def test_send_asks_which_zero_first(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zsend")
    r.render()
    pick = r.screen()
    assert r.top == "zsend" and pick.app_id == "zpick" and pick.title("ko") == "제로로 보내기"
    rows = pick.rows("ko")
    assert [x.label for x in rows] == ["제로 1", "제로 2"]
    assert rows[1].right.startswith("zero2w-b · ") and not rows[1].dim
    r.press("page1")                                      # 숫자 키 2 → 제로 2
    r.render()
    assert r.top == "zsend@2"
    scr = r.screen()
    assert scr.zero is r.zeros.link(2) and scr.title("ko") == "Z2 ~"              # 파일 고르기 제목 = 폴더
    assert "zsend" not in r.app.screen.navigator.stack    # 고르는 창은 남지 않는다
    r.press("left")
    assert r.top != "zsend@2"


def test_pick_with_arrows_and_dim_offline_zero(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path, online2=False))
    r.app.state.language = "zh"
    r.press("open:zsync")
    r.render()
    pick = r.screen()
    rows = pick.rows("zh")
    assert [x.label for x in rows] == ["Zero 1", "Zero 2"] and rows[1].dim and not rows[0].dim
    r.press("down", "enter")
    r.render()
    assert r.top == "zsync@2" and r.screen().zero is r.zeros.link(2)


def test_one_zero_opens_the_app_directly(tmp_path):
    r = ZRig(tmp_path, zeros=two(tmp_path, count=1))
    r.press("open:zsend")
    r.render()
    assert r.top == "zsend" and r.screen().app_id == "zsend" and r.screen().title("ko") == "~"


def test_sync_keeps_a_record_per_zero(tmp_path, monkeypatch):
    from soundclock.ui import zero_more_apps
    monkeypatch.setattr(zero_more_apps, "OUTBOX", tmp_path / "out")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "st"))
    assert zero_more_apps._sync_state_path(1).name == "zsync.json"
    assert zero_more_apps._sync_state_path(3).name == "zsync3.json"
    r = ZRig(tmp_path, zeros=two(tmp_path))
    r.press("open:zsync", "page1")
    r.render()
    scr = r.screen()
    assert r.top == "zsync@2" and scr.title("ko") == "폴더 맞추기 · 제로 2"
    scr.sent = {"a.txt": [1.0, 3]}
    scr._save()
    folder = tmp_path / "st" / "soundclock"
    assert (folder / "zsync2.json").exists() and not (folder / "zsync.json").exists()
    r.press("left", "open:zsync", "page0")                # 제로 1은 따로 센다
    r.render()
    assert r.top == "zsync@1" and r.screen().sent == {}


def test_about_screen_lists_each_zero(tmp_path):
    from types import SimpleNamespace
    from soundclock.ui.sys_apps import zero_lines
    f = demo_fleet(tmp_path / "z")
    svc = SimpleNamespace(zeros=f)
    assert [x.split(":")[0] for x in zero_lines(svc, f.link(1), "ko")] == ["제로 1", "제로 2"]
    assert [x.split(":")[0] for x in zero_lines(svc, f.link(1), "zh")] == ["Zero 1", "Zero 2"]
    f.set_count(1)
    assert zero_lines(svc, f.link(1), "ko")[0].startswith("제로: ")
    assert zero_lines(SimpleNamespace(), None, "zh") == ["Zero: -"]


def test_broker_search_asks_every_zero(tmp_path):
    from types import SimpleNamespace
    from soundclock.ui.mqtt_apps import find_targets
    f = demo_fleet(tmp_path / "z")
    f.link(1).status["ips"]["wlan0"] = "192.168.0.42"
    f.link(2).status["ips"] = {"usb0": "10.12.194.1", "wlan0": "192.168.0.43"}
    first, _ = find_targets(SimpleNamespace(zeros=f, zero=f.link(1), net=None))
    assert first[0] == "127.0.0.1" and first[-1] == "homeassistant.local"
    assert {"10.12.194.1", "192.168.0.42", "192.168.0.43"} <= set(first)
    assert any(h.startswith("fe80::") for h in first) and len(first) == len(set(first))
    f.link(2).set_online(False)
    first, _ = find_targets(SimpleNamespace(zeros=f, zero=f.link(1), net=None))
    assert "192.168.0.43" not in first and not any(h.startswith("fe80::") for h in first)


def test_network_screens_know_both_zero_links(tmp_path):
    from types import SimpleNamespace
    from soundclock.ui import net_apps
    from soundclock.zero.discover import Route
    f = demo_fleet(tmp_path / "z")
    scr = SimpleNamespace(zeros=f, zero=f.link(1))
    assert net_apps.zero_ifaces(scr) == ["usb0", "usb1"] and net_apps.zero_iface(scr) == "usb0"
    assert net_apps.is_zero_usb(scr, SimpleNamespace(ifnames=["usb1"]))
    f.link(2).route = Route("192.168.0.43", 0, "wlan0", "wifi")       # 제로 2가 Wi-Fi로 붙으면 Wi-Fi 화면이 경고한다
    wifi = net_apps.WifiApp.__new__(net_apps.WifiApp)
    wifi.svc = SimpleNamespace(zeros=f, zero=f.link(1))
    assert "Wi-Fi" in wifi._warn("ko")
    f.link(2).set_online(False)
    assert net_apps.zero_ifaces(scr) == ["usb0"]
    assert wifi._warn("ko") == ""
    assert net_apps.zero_ifaces(SimpleNamespace(zero=None)) == []


def test_inbox_resend_asks_which_zero(tmp_path):
    from soundclock.ui import zero_more_apps
    r = ZRig(tmp_path, zeros=two(tmp_path))
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "n.txt").write_text("hello")
    scr = zero_more_apps.ZInboxApp(r.app.screen.core, r.app.screen.fonts, r.app.svc, tmp_path / "in")
    r.app.screen.navigator.push(scr)
    r.render()
    r.press("right")                                      # → 다시 보내기: 어느 제로로?
    r.render()
    pick = r.screen()
    assert pick.app_id == "zpick" and pick.title("ko") == "제로로 보내기"
    r.press("page1")
    r.render()
    target = r.screen()
    assert isinstance(target, zero_more_apps.ZSendTarget) and target.zero is r.zeros.link(2)
    assert target.files == [tmp_path / "in" / "n.txt"] and target.title("ko") == "제로 2로 보내기"
    assert pick not in r.app.screen.navigator.stack
    r.press("left")
    assert r.screen() is scr                              # 뒤로 → 받은 파일함
