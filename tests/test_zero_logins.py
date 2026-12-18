"""제로 입력 칸 기억: SSH로 설치(주소·사용자·비밀번호·USB), 주소로 찾기, 제로 Wi-Fi 비밀번호."""
import json
import os

from soundclock.demo import demo_fleet
from soundclock.zero.logins import LoginMemory
from soundclock.ui.zero_admin_apps import SshWizard
from soundclock.ui.zero_apps import ZFindScreen, ZWifiScreen, _on_off

from test_zero_ui import ZRig


def test_memory_keeps_each_zero_and_shares_the_account(tmp_path):
    p = tmp_path / "st" / "zero_login.json"
    m = LoginMemory(p)
    assert m.get(1) == {} and m.keep_pw
    m.put(1, host="192.168.0.42", user="jicsee", password="hunter22", usb=True)
    assert oct(os.stat(p).st_mode & 0o777) == "0o600"                    # 나만 읽는 파일
    m2 = LoginMemory(p)                                                   # 다시 켜도 그대로
    assert m2.get(1) == {"host": "192.168.0.42", "user": "jicsee", "password": "hunter22", "usb": True}
    assert m2.get(2) == {"user": "jicsee", "password": "hunter22", "usb": True}      # 새 칸: 계정은 물려받고 주소는 안
    m2.put(2, host="10.12.194.1", user="pi")
    assert m2.get(2)["user"] == "pi" and m2.get(1)["user"] == "jicsee"
    m2.put(1, password="")                                                # 비우면 지운다
    assert "password" not in LoginMemory(p).get(1)


def test_turning_remember_off_takes_passwords_out_of_the_file(tmp_path):
    p = tmp_path / "zero_login.json"
    m = LoginMemory(p)
    m.put(1, host="zero.local", password="hunter22")
    m.put_wifi("HomeWiFi", "sunny2026")
    m.set_keep_pw(False)
    raw = p.read_text()
    assert "hunter22" not in raw and "sunny2026" not in raw and "zero.local" in raw
    assert m.get(1)["password"] == "hunter22"                             # 이번 실행 동안은 기억
    assert LoginMemory(p).get(1).get("password") is None and not LoginMemory(p).keep_pw
    m.put(1, password="other123")
    assert "other123" not in p.read_text() and m.get(1)["password"] == "other123"
    m.set_keep_pw(True)                                                   # 다시 켜면 파일로
    assert LoginMemory(p).get(1)["password"] == "other123"


def test_wifi_passwords_are_capped_and_valid(tmp_path):
    m = LoginMemory(tmp_path / "zero_login.json")
    m.put_wifi("short", "1234")                                           # 8자보다 짧으면 안 남긴다
    assert m.wifi_password("short") == ""
    for i in range(10):
        m.put_wifi(f"net{i}", f"password{i}")
    d = json.loads((tmp_path / "zero_login.json").read_text())
    assert len(d["wifi"]) == 8 and "net0" not in d["wifi"] and m.wifi_password("net9") == "password9"


def test_broken_file_is_ignored(tmp_path):
    p = tmp_path / "zero_login.json"
    p.write_text('{"slots": {"1": {"host": 5, "user": "' + "x" * 99 + '"}}, "last": [1], "wifi": "no"}')
    m = LoginMemory(p)
    assert m.get(1) == {} and m.wifi_password("x") == ""
    p.write_text("not json")
    assert LoginMemory(p).get(1) == {}


def _view(r):
    return r.app.screen._ctx_view(r.t)


def test_ssh_install_fields_survive_reopening(tmp_path):
    r = ZRig(tmp_path)
    s = r.app.screen
    w = SshWizard(s.core, s.fonts, r.app.svc)
    assert w.host == "zero2w.local" and w.password == ""                  # 처음: 짝 맺은 이름
    for key, text in (("host", "192.168.0.42"), ("user", "jicsee"), ("pw", "hunter22")):
        out = w.pick(key, _view(r))
        out.push.on_done(text, _view(r))
    w.pick("usb", _view(r))
    w2 = SshWizard(s.core, s.fonts, r.app.svc)                            # 닫았다 다시 열어도
    assert (w2.host, w2.user, w2.password, w2.usb) == ("192.168.0.42", "jicsee", "hunter22", True)
    entry = w2.pick("pw", _view(r)).push
    assert entry.value == "hunter22" and entry.secret
    rows = dict(w2.items(_view(r)))
    assert rows["pw"].right == "••••" and rows["keep"].right == _on_off(True, "ko")
    out = w2.pick("keep", _view(r))                                       # 기억 끄기
    assert out.toast and not w2.memory.keep_pw
    assert "hunter22" not in (tmp_path / "zero_login.json").read_text()
    w3 = SshWizard(s.core, s.fonts, r.app.svc)
    assert w3.password == "hunter22"                                      # 끌 때까지는 기억


def test_second_zero_gets_its_own_address(tmp_path):
    r = ZRig(tmp_path, zeros=lambda rig: demo_fleet(tmp_path / "z", count=2, clock=lambda: rig.t))
    s = r.app.screen
    w1 = SshWizard(s.core, s.fonts, s.registry.svc_for(1))
    w1.pick("host", _view(r)).push.on_done("192.168.0.42", _view(r))
    w1.pick("pw", _view(r)).push.on_done("hunter22", _view(r))
    w2 = SshWizard(s.core, s.fonts, s.registry.svc_for(2))
    assert w2.host == "zero2w-b.local" and w2.password == "hunter22"     # 주소는 제로 2 것, 비밀번호는 물려받기


def test_find_by_address_is_remembered(tmp_path):
    r = ZRig(tmp_path)
    s = r.app.screen
    f = ZFindScreen(s.core, s.fonts, r.app.svc)
    assert f.target == ""
    f.pick("addr", _view(r)).push.on_done(" 10.12.194.1 ", _view(r))
    f.jobs.job.wait(3.0)
    f2 = ZFindScreen(s.core, s.fonts, r.app.svc)
    assert f2.target == "10.12.194.1"
    assert dict(f2.items(_view(r)))["addr"].right == "10.12.194.1"
    entry = f2.pick("addr", _view(r)).push
    assert entry.value == "10.12.194.1"
    entry.on_done("", _view(r))                                           # 비우면 잊는다
    f2.jobs.job.wait(3.0)
    assert ZFindScreen(s.core, s.fonts, r.app.svc).target == ""


def test_zero_wifi_password_is_filled_in_after_it_worked(tmp_path):
    r = ZRig(tmp_path)
    s = r.app.screen
    zw = ZWifiScreen(s.core, s.fonts, r.app.svc)
    r.app.screen.navigator.push(zw)
    zw.on_show(_view(r))
    zw.jobs.job.wait(3.0)
    r.render()
    ap = next(a for a in zw.aps if str(a.get("security", "")) not in ("", "--") and not a.get("in_use"))
    entry = zw.pick("ap:" + ap["ssid"], _view(r)).push
    assert entry.value == ""
    entry.on_done("sunny2026", _view(r))
    zw.jobs.job.wait(3.0)
    r.render()
    zw2 = ZWifiScreen(s.core, s.fonts, r.app.svc)
    zw2.aps = zw.aps
    assert zw2.pick("ap:" + ap["ssid"], _view(r)).push.value == "sunny2026"
