"""제로 에이전트 2.0 관리 기능: 요청 서명, 작업(apt·pip·명령), 패키지·서비스·로그 읽기, SSH, 파일,
자체 업데이트와 부팅 안전장치, 카메라, 속도 재기. Pi 4 쪽 연결(ZeroLink)과 실제로 붙여 본다."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import threading
import time

import pytest

from soundclock.zero import proto
from soundclock.zero.link import OLD_AGENT

from test_zero import A, Box, FakeRun, found_for, make_link, raw, recv, wait_for

TOKEN = "cd" * 32
ED_KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGgZ0QqL0kQnVtBR4b3Yk3dTxjdA6Lbd8YQ0Z7mJ3s9X pi4@soundclock")
NO_PID = 2 ** 31 - 1                   # 있을 수 없는 프로세스 번호 (가짜 프로세스용)


# ── 도우미 ──────────────────────────────────────────────────────

@pytest.fixture
def box(tmp_path):
    b = Box(tmp_path)
    yield b
    b.close()


def admin_sock(box, tok=TOKEN):
    """짝을 맺어 두고, 날 소켓으로 인증까지. (소켓, 읽개, 제로 nonce, Pi 4 nonce)."""
    box.store.pair(tok, "pi4")
    s, r = raw(box)
    hello = recv(s, r)
    assert "jobs" in hello["caps"] and "perf" in hello["caps"] and hello["ver"] == A.VERSION
    pn = proto.new_nonce()
    s.sendall(proto.encode({"op": "auth", "nonce": pn, "mac": proto.auth_mac(tok, hello["nonce"], pn)}))
    assert recv(s, r)["op"] == "welcome"
    return s, r, hello["nonce"], pn


def reply_to(s, r, rid):
    while True:
        m = recv(s, r)
        if m.get("op") == "reply" and m.get("id") == rid:
            return m


def call(sock, msg, tok=TOKEN, sign=True):
    s, r, zn, pn = sock
    if sign:
        msg = dict(msg, sig=proto.req_sig(tok, zn, pn, msg))
    s.sendall(proto.encode(msg))
    return reply_to(s, r, msg["id"])


@pytest.fixture
def online(tmp_path, box):
    """짝 맺고 붙은 (Pi 4 연결, 상자)."""
    box.agent.home = tmp_path / "home"
    box.agent.home.mkdir()
    link = make_link(tmp_path, box)
    toasts = []
    link.on_toast = lambda t, b: toasts.append((t, b))
    link.toasts = toasts
    assert link.pair(found_for(box), box.store.code)[0]
    link.start()
    assert wait_for(lambda: link.online)
    yield link, box
    link.stop()


class FakeProc:
    """줄을 내고, gate가 열릴 때까지 끝나지 않는 가짜 프로세스."""

    def __init__(self, lines, code=0, gate=None):
        self.lines, self.code, self.gate = lines, code, gate
        self.pid = NO_PID
        self.stdout = self._out()

    def _out(self):
        for line in self.lines:
            yield line + "\n"
        if self.gate is not None:
            self.gate.wait(5)

    def wait(self):
        return self.code

    def poll(self):
        return None if self.gate is not None and not self.gate.is_set() else self.code

    def terminate(self):
        if self.gate is not None:
            self.gate.set()


def fake_popen(script, calls=None):
    """script: argv → FakeProc 를 만드는 함수."""
    def popen(argv, **kw):
        if calls is not None:
            calls.append(list(argv))
        return script(argv)
    return popen


def poll_until_done(link, jid, timeout=10.0):
    lines, since = [], 0
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ok, d = link.request("job_poll", 5.0, jid=jid, since=since)
        assert ok, d
        lines += [t for _, t in d["lines"]]
        since = d["next"]
        if d["state"] != "running" and not d["more"]:
            return d, lines
        time.sleep(0.05)
    raise AssertionError("작업이 끝나지 않아요")


# ── 서명 ────────────────────────────────────────────────────────

def test_admin_requests_need_signature_and_rising_ids(box):
    sock = admin_sock(box)
    try:
        r = call(sock, {"op": "job_list", "id": 3}, sign=False)
        assert not r["ok"] and "서명" in r["error"]
        bad = {"op": "job_list", "id": 4, "sig": "00" * 32}
        sock[0].sendall(proto.encode(bad))
        assert "서명" in reply_to(sock[0], sock[1], 4)["error"]
        other = call(sock, {"op": "job_list", "id": 5}, tok="ef" * 32)          # 다른 열쇠
        assert not other["ok"] and "서명" in other["error"]
        good = call(sock, {"op": "job_list", "id": 6})
        assert good["ok"] and good["data"] == {"jobs": []}
        again = call(sock, {"op": "job_list", "id": 6})                          # 엿들은 요청 다시 보내기
        assert not again["ok"] and "번호" in again["error"]
        assert call(sock, {"op": "job_list", "id": 9})["ok"]
        # 서명한 뒤 내용을 바꾸면 안 된다
        s, r, zn, pn = sock
        msg = {"op": "job_start", "id": 10, "kind": "sh", "cmd": "echo hi"}
        msg["sig"] = proto.req_sig(TOKEN, zn, pn, msg)
        msg["cmd"] = "rm -rf ~"
        s.sendall(proto.encode(msg))
        assert "서명" in reply_to(s, r, 10)["error"]
        # 예전 명령(1.0)은 서명 없이 그대로 된다
        s.sendall(proto.encode({"op": "pinctrl", "id": 11}))
        assert reply_to(s, r, 11)["ok"]
    finally:
        sock[0].close()


def test_signature_matches_on_both_sides():
    msg = {"op": "apt_search", "id": 7, "q": "mosquitto", "names": None, "ko": "한글"}
    zn, pn = "11" * 16, "22" * 16
    assert A.req_sig(TOKEN, zn, pn, msg) == proto.req_sig(TOKEN, zn, pn, msg)
    assert A.req_sig(TOKEN, zn, pn, dict(msg, sig="x")) == proto.req_sig(TOKEN, zn, pn, msg)
    assert A.SIGNED_OPS == proto.SIGNED_OPS and A.CHUNK == proto.CHUNK


def test_link_signs_by_itself_and_knows_caps(online):
    link, box = online
    assert link.has("jobs") and link.has("update") and link.agent_ver == A.VERSION and link.admin
    ok, data = link.request("job_list")
    assert ok and data == {"jobs": []}
    ok, data = link.request("speed", down=100)
    assert ok and len(base64.b64decode(data["down"])) == 100
    ok, sp = link.speed_test(rounds=2)
    assert ok and sp["rtt_ms"] >= 0 and sp["down"] > 0 and sp["up"] > 0 and "path" in sp


def test_old_agent_without_nonces_is_refused_politely(tmp_path, box):
    link = make_link(tmp_path, box)
    link.online = True                                   # 붙은 척 (서명할 nonce 없음)
    ok, err = link.request("job_list", 0.2)
    assert not ok and err == OLD_AGENT
    assert not link.has("jobs")


def test_admin_off_blocks_changes_but_not_reading(tmp_path, box):
    box.store.set_admin(False)
    link = make_link(tmp_path, box)
    assert link.pair(found_for(box), box.store.code)[0]
    link.start()
    try:
        assert wait_for(lambda: link.online)
        assert not link.admin
        ok, err = link.request("job_start", kind="sh", cmd="echo hi")
        assert not ok and "관리 기능" in err
        ok, err = link.request("file_get", path="/etc/hostname")
        assert not ok and "관리 기능" in err
        assert link.request("job_list")[0]
    finally:
        link.stop()


def test_cli_admin_switch(tmp_path, capsys):
    d = str(tmp_path / "c")
    assert A.main(["--dir", d, "--admin", "off"]) == 0
    assert "끔" in capsys.readouterr().out and not A.Store(tmp_path / "c").admin
    assert A.main(["--dir", d, "--admin", "on"]) == 0
    assert A.Store(tmp_path / "c").admin


# ── 작업 ────────────────────────────────────────────────────────

def test_shell_job_streams_lines_and_reports_end(online):
    link, box = online
    ok, d = link.request("job_start", kind="sh", cmd="echo one; echo two >&2; exit 3")
    assert ok and d["jid"] == "j1"
    end, lines = poll_until_done(link, "j1")
    assert end["state"] == "failed" and end["code"] == 3
    assert lines[0] == "$ echo one; echo two >&2; exit 3" and "one" in lines and "two" in lines
    assert wait_for(lambda: any(t == "제로 작업" and "실패" in b for t, b in link.toasts))
    assert link.jobs_done[-1]["jid"] == "j1"
    ok, lst = link.request("job_list")
    assert ok and lst["jobs"][0]["jid"] == "j1" and lst["jobs"][0]["state"] == "failed"


def test_job_cancel_stops_the_whole_process_group(online):
    link, box = online
    ok, d = link.request("job_start", kind="sh", cmd="echo start; sleep 30 & sleep 30; echo never")
    assert ok
    jid = d["jid"]
    assert wait_for(lambda: box.agent.jobs[jid].proc is not None)
    ok, c = link.request("job_cancel", jid=jid)
    assert ok
    end, lines = poll_until_done(link, jid, 8.0)
    assert end["state"] == "cancelled" and "never" not in lines
    ok, err = link.request("job_poll", jid="j99")
    assert not ok and "작업이 없어요" in err


def test_job_rules_one_apt_at_a_time_and_names_checked(tmp_path):
    gate = threading.Event()
    calls = []
    b = Box(tmp_path)
    b.agent.popen = fake_popen(lambda argv: FakeProc(["Reading package lists..."], gate=gate), calls)
    b.agent.me = tmp_path / "soundclock_zero.py"

    def quick(msg):
        with b.lock:
            return b.agent._quick(msg)
    try:
        assert quick({"op": "job_start", "kind": "apt", "action": "upgrade"})[1] is None
        assert quick({"op": "job_start", "kind": "apt", "action": "update"})[1] == "apt 작업이 이미 돌고 있어요"
        assert quick({"op": "job_start", "kind": "pip", "action": "install", "pkgs": ["paho-mqtt"]})[1] is None
        assert "이미 2개" in quick({"op": "job_start", "kind": "sh", "cmd": "true"})[1]
        assert "작업이 돌고" in b.agent._power_req("reboot")[1]            # 설치 중에 끄지 않는다
        assert "끝난 뒤" in quick({"op": "update_begin", "size": 5000, "sha": "0" * 64})[1]
        for bad in (["rm -rf /"], ["--allow-unauthenticated"], ["a;b"], [], ["x"] * 9):
            with pytest.raises(ValueError):
                A.job_steps("apt", {"action": "install", "pkgs": bad})
        for bad in (["--index-url=http://evil"], ["-r", "req.txt"], ["git+https://x"], ["a b"]):
            with pytest.raises(ValueError):
                A.job_steps("pip", {"action": "install", "pkgs": bad})
        assert A.job_steps("pip", {"action": "install", "pkgs": ["adafruit-circuitpython-dht==4.0.4", "smbus2"]})
        with pytest.raises(ValueError):
            A.job_steps("sh", {"cmd": "  "})
        with pytest.raises(ValueError):
            A.job_steps("nope", {})
    finally:
        gate.set()
        b.close()
    assert wait_for(lambda: all(j.state != "running" for j in b.agent.jobs.values()))
    upgrade = calls[0]
    assert upgrade[:2] == ["sudo", "-n"] and "DEBIAN_FRONTEND=noninteractive" in upgrade and upgrade[-1] == "update"


def test_apt_install_updates_lists_only_when_old():
    fresh = A.job_steps("apt", {"action": "install", "pkgs": "mosquitto mosquitto-clients"}, lists_old=lambda: False)
    assert len(fresh["steps"]) == 1 and fresh["steps"][0][-3:] == ["install", "mosquitto", "mosquitto-clients"]
    assert "-y" in fresh["steps"][0] and "APT::Status-Fd=1" in fresh["steps"][0]
    old = A.job_steps("apt", {"action": "install", "pkgs": ["htop"]}, lists_old=lambda: True)
    assert old["steps"][0][-1] == "update" and old["steps"][1][-2:] == ["install", "htop"]
    fix = A.job_steps("apt", {"action": "fix"})
    assert fix["steps"][0][-3:] == ["dpkg", "--configure", "-a"]
    assert A.pretty(old["steps"][1]) == "apt-get install htop"
    assert A.pretty(["/v/bin/python", "-m", "pip", "--disable-pip-version-check", "install", "--progress-bar", "off",
                     "--no-input", "smbus2"]) == "pip install smbus2"


def test_pip_uses_its_own_venv(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    spec = A.job_steps("pip", {"action": "install", "pkgs": ["paho-mqtt"]})
    venv = tmp_path / "data" / "soundclock-zero" / "venv"
    assert spec["steps"][0][-2:] == ["--system-site-packages", str(venv)]
    assert spec["steps"][1][0] == str(venv / "bin" / "python")
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    assert len(A.job_steps("pip", {"action": "uninstall", "pkgs": ["x"]})["steps"]) == 1
    sh = A.job_steps("sh", {"cmd": "python3 -V"})
    assert sh["env"]["PATH"].startswith(str(venv / "bin")) and sh["env"]["PYTHONUNBUFFERED"] == "1"


def test_apt_status_lines_become_progress_and_hints():
    j = A.Job("j1", "apt", "설치 foo", [["apt-get"]],
              popen=fake_popen(lambda argv: FakeProc(["dlstatus:1:12.5:Retrieving file 1 of 3",
                                                       "pmstatus:foo:42.5:Installing foo (arm64)",
                                                       "E: Could not get lock /var/lib/dpkg/lock-frontend",
                                                       "sudo: a password is required",
                                                       "sudo: a password is required"], code=100)))
    j.run()
    assert j.state == "failed" and j.code == 100
    assert j.progress == pytest.approx(0.425) and j.phase == "Installing foo (arm64)"
    texts = [t for _, t in j.lines]
    assert texts[0] == "$ apt-get"
    assert not any(t.startswith(("pmstatus", "dlstatus")) for t in texts)
    assert sum(1 for t in texts if t.startswith("→ ")) == 2               # 같은 힌트는 한 번만
    assert any("다른 설치" in t for t in texts) and any("sudo" in t and "비밀번호" in t for t in texts)
    d = j.poll(0)
    assert d["next"] == j.seq and not d["more"] and d["lines"][0] == [1, "$ apt-get"]
    assert j.poll(d["next"])["lines"] == []


def test_job_output_is_paged():
    j = A.Job("j1", "sh", "많이", [["x"]], popen=fake_popen(lambda argv: FakeProc([f"line {i}" for i in range(150)])))
    j.run()
    first = j.poll(0)
    assert len(first["lines"]) == A.POLL_LINES and first["more"]
    second = j.poll(first["next"])
    assert second["lines"][0][1] == f"line {A.POLL_LINES - 1}"


def test_missing_program_fails_cleanly():
    def popen(argv, **kw):
        raise FileNotFoundError(argv[0])
    j = A.Job("j1", "sh", "x", [["nothere"]], popen=popen)
    j.run()
    assert j.state == "failed" and j.code == 127 and "없어요" in list(j.lines)[-1][1]


# ── 패키지·서비스·로그 읽기 ──────────────────────────────────────────

class AdminRun(FakeRun):
    def __init__(self, table=None):
        super().__init__()
        self.table = table or {}

    def __call__(self, argv, timeout=10.0):
        self.calls.append(list(argv))
        key = " ".join(argv)
        for prefix, result in self.table.items():
            if key.startswith(prefix):
                return result(argv) if callable(result) else result
        return 127, "", "없음"


def test_apt_search_sorts_and_marks_installed():
    run = AdminRun({
        "apt-cache search": (0, "mosquitto-dev - MQTT dev\nmosquitto - MQTT broker\nlibmosquitto1 - MQTT lib\n"
                                "mosquitto-clients - MQTT clients\n", ""),
        "dpkg-query": (0, "mosquitto\tinstall ok installed\t2.0.20-1\nlibmosquitto1\tdeinstall ok config-files\t2.0\n",
                       ""),
    })
    data, err = A.apt_search(run, "mosquitto")
    assert err is None and data["total"] == 4
    assert [x[0] for x in data["items"]] == ["mosquitto", "mosquitto-dev", "mosquitto-clients", "libmosquitto1"]
    assert data["items"][0][2] == "2.0.20-1" and data["items"][3][2] == ""
    assert A.apt_search(run, "a")[1].startswith("찾을 말")
    assert A.apt_search(run, "x; rm")[1].startswith("찾을 말")
    names, err = A.apt_search(run, None, ["mosquitto", "htop"])
    assert err is None and names["items"] == [["mosquitto", "", "2.0.20-1"], ["htop", "", ""]]


def test_upgradable_and_pip_list(tmp_path, monkeypatch):
    run = AdminRun({"apt list": (0, "Listing...\nbash/stable 5.2 arm64 [upgradable from: 5.1]\n"
                                    "curl/stable 8.0 arm64 [upgradable from: 7.0]\n", "")})
    data, err = A.apt_upgradable(run, lists_old=lambda: False)
    assert data == {"count": 2, "names": ["bash", "curl"], "old": False}
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert A.pip_list(run)[0]["venv"] is False
    py = A.venv_dir() / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("")
    run.table[str(py)] = (0, json.dumps([{"name": "paho-mqtt", "version": "2.1.0"}]), "")
    assert A.pip_list(run)[0]["items"] == [["paho-mqtt", "2.1.0"]]


UNITS = ("ssh.service loaded active running OpenBSD Secure Shell server\n"
         "bluetooth.service loaded failed failed Bluetooth service\n"
         "soundclock-zero.service loaded active running SOUND CLOCK Zero agent\n"
         "ghost.service not-found inactive dead ghost.service\n")
FILES = "ssh.service enabled enabled\nbluetooth.service enabled enabled\nnginx.service disabled enabled\n" \
        "getty@.service enabled enabled\n"
SHOW = ("Id=ssh.service\nDescription=OpenBSD Secure Shell server\nActiveState=active\nSubState=running\n"
        "UnitFileState=enabled\nMainPID=612\nActiveEnterTimestamp=Sat 2026-12-12 09:00:01 KST\n"
        "MemoryCurrent=4321000\nNRestarts=0\nFragmentPath=/usr/lib/systemd/system/ssh.service\n")


def test_services_list_info_and_protected_ones():
    run = AdminRun({"systemctl list-units": (0, UNITS, ""), "systemctl list-unit-files": (0, FILES, ""),
                    "systemctl show": (0, SHOW, ""), "journalctl": (0, "-- Boot abc --\n2026-12-12T09:00 zero sshd[1]: x\n", ""),
                    "sudo -n systemctl restart ssh.service": (0, "", ""),
                    "sudo -n systemctl stop nginx.service": (1, "", "sudo: a password is required")})
    data, err = A.svc_list(run)
    assert err is None and data["failed"] == 1
    names = [u[0] for u in data["units"]]
    assert names == ["bluetooth.service", "ssh.service", "soundclock-zero.service", "nginx.service"]  # 실패 먼저
    assert data["units"][1] == ["ssh.service", "active", "running", "enabled", "OpenBSD Secure Shell server"]
    info, err = A.svc_info(run, "ssh.service")
    assert info["mem"] == 4321000 and info["pid"] == "612" and info["log"] == ["2026-12-12T09:00 zero sshd[1]: x"]
    assert not info["protected"]
    assert "여기서는 못 해요" in A.svc_do(run, "soundclock-zero.service", "stop")[1]
    assert A.svc_do(run, "ssh.service", "restart")[1] is None
    assert "비밀번호" in A.svc_do(run, "nginx.service", "stop")[1]
    assert "잘못" in A.svc_do(run, "../../etc", "start")[1]
    assert "중 하나" in A.svc_do(run, "ssh.service", "mask")[1]


def test_logs_fall_back_to_sudo(online):
    link, box = online
    seen = []

    def journal(argv):
        seen.append(argv)
        if argv[0] == "sudo":
            return 0, "2026-12-12T09:00:00+0900 zero kernel: hello\n", ""
        return 0, "", "Hint: You are currently not seeing messages from other users and the system."
    box.agent.run = AdminRun({"journalctl": journal, "sudo -n journalctl": journal})
    ok, d = link.request("logs", 15.0, what="kernel", n=50)
    assert ok and d["lines"] == ["2026-12-12T09:00:00+0900 zero kernel: hello"]
    assert seen[0][-2:] == ["-b", "-k"] and seen[1][:2] == ["sudo", "-n"]
    assert link.request("logs", what="nope")[1].startswith("warn")
    assert "잘못" in link.request("logs", what="unit", unit="a b")[1]


# ── SSH ─────────────────────────────────────────────────────────

def test_ssh_keys_add_list_delete(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    d, err = A.ssh_key_add(home, ED_KEY)
    assert err is None and d["added"] and d["fp"].startswith("SHA256:")
    path = home / ".ssh" / "authorized_keys"
    assert oct(path.stat().st_mode & 0o777) == "0o600" and oct(path.parent.stat().st_mode & 0o777) == "0o700"
    assert A.ssh_key_add(home, ED_KEY)[0]["added"] is False                      # 같은 열쇠는 한 번만
    assert "모양" in A.ssh_key_add(home, "ssh-ed25519 not base64!!")[1]
    assert "모양" in A.ssh_key_add(home, ED_KEY + "\nssh-rsa AAAA evil")[1]
    keys = A.ssh_keys(home)
    assert len(keys) == 1 and keys[0]["comment"] == "pi4@soundclock" and keys[0]["type"] == "ssh-ed25519"
    raw_key = base64.b64decode(ED_KEY.split()[1])
    assert keys[0]["fp"] == "SHA256:" + base64.b64encode(hashlib.sha256(raw_key).digest()).decode().rstrip("=")
    assert A.ssh_key_del(home, "SHA256:nope")[1] == "그 열쇠가 없어요"
    gone, err = A.ssh_key_del(home, keys[0]["fp"])
    assert gone["removed"] == 1 and gone["keys"] == [] and path.read_text() == ""


def test_ssh_password_login_needs_a_key_and_is_tested(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    run = AdminRun({"systemctl is-active": (0, "active\n", ""), "systemctl is-enabled": (0, "enabled\n", ""),
                    "sudo -n sshd -T": (0, "port 22\npasswordauthentication yes\n", ""),
                    "sudo -n sh -c": (0, "", ""), "sudo -n sshd -t": (1, "", "/etc/ssh/x: bad"),
                    "sudo -n rm -f": (0, "", "")})
    assert "열쇠가 하나도 없어서" in A.ssh_set(run, home, {"pw": False})[1]
    A.ssh_key_add(home, ED_KEY)
    data, err = A.ssh_set(run, home, {"pw": False})
    assert data is None and "되돌렸어요" in err
    assert any(c[:4] == ["sudo", "-n", "rm", "-f"] for c in run.calls)             # 깨진 설정은 지운다
    run.table["sudo -n sshd -t"] = (0, "", "")
    run.table["sudo -n systemctl reload ssh"] = (0, "", "")
    data, err = A.ssh_set(run, home, {"pw": False})
    assert err is None and data["active"] and data["pw"] is True                 # (가짜 sshd -T는 그대로 yes)
    assert any("PasswordAuthentication no" in " ".join(c) for c in run.calls)


def test_ssh_info_reads_recent_logins(tmp_path):
    home = tmp_path / "jicsee"
    home.mkdir()
    log = ("2026-12-12T09:00:01+0900 zero sshd-session[812]: Accepted publickey for jicsee from 10.12.194.2 port 5 ssh2\n"
           "2026-12-12T09:05:00+0900 zero sshd[900]: Failed password for invalid user admin from 203.0.113.9 port 2\n"
           "2026-12-12T09:06:00+0900 zero sshd[901]: Failed password for root from 203.0.113.9 port 3\n")
    run = AdminRun({"systemctl is-active": (3, "inactive\n", ""), "systemctl is-enabled": (1, "disabled\n", ""),
                    "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub": (0, "256 SHA256:abc root@zero (ED25519)\n", ""),
                    "journalctl": (0, log, "")})
    d, err = A.ssh_info(run, home)
    assert not d["active"] and not d["enabled"] and d["state"] == "inactive" and d["pw"] is None
    assert d["host_fp"] == "SHA256:abc (ED25519)" and d["user"] == "jicsee" and d["failed"] == 2
    assert d["logins"][0] == {"t": "2026-12-12T09:00:01", "ok": True, "how": "publickey", "user": "jicsee",
                              "from": "10.12.194.2"}
    assert d["logins"][1]["user"] == "admin" and not d["logins"][1]["ok"]


# ── 파일 ────────────────────────────────────────────────────────

def test_files_round_trip_and_stay_in_home(online):
    link, box = online
    home = box.agent.home
    blob = os.urandom(70000)                                       # 조각 3개
    seen = []
    ok, d = link.send_file(blob, "~/up/data.bin", progress=lambda a, b: seen.append(a), mode=0o600)
    assert ok and d["done"] and (home / "up" / "data.bin").read_bytes() == blob
    assert seen == [32768, 65536, 70000] and oct((home / "up" / "data.bin").stat().st_mode & 0o777) == "0o600"
    assert not (home / "up" / "data.bin.part").exists()
    ok, back = link.get_file(str(home / "up" / "data.bin"))
    assert ok and back == blob
    ok, ls = link.request("ls", path="~/up")
    assert ok and ls["items"][0][:3] == ["data.bin", False, 70000]
    ok, err = link.send_file(b"x", "/etc/evil.conf")
    assert not ok and "집 폴더" in err
    ok, err = link.send_file(b"x", "~/" + "../" * 30 + "etc/evil.conf")
    assert not ok and "집 폴더" in err
    ok, err = link.send_file(b"x", "relative.txt")
    assert not ok and "집 폴더" in err
    ok, err = link.request("file_put", path="~/a.txt", offset=5, data="eA==")
    assert not ok and "순서" in err
    ok, err = link.request("file_put", path="~/b.txt", offset=0, data="eA==", final=True, sha="0" * 64)
    assert not ok and "깨졌어요" in err and not (home / "b.txt").exists()
    assert link.request("ls", path="relative")[1] == "절대 경로를 써요"


# ── 자체 업데이트 ────────────────────────────────────────────────

def real_selftest_run(argv, timeout=10.0):
    if "--self-test" in argv:
        return A.run_cmd(argv, timeout)
    return 127, "", "없음"


@pytest.fixture
def updatable(tmp_path):
    me = tmp_path / "share" / "soundclock_zero.py"
    me.parent.mkdir()
    src = open(A.__file__, encoding="utf-8").read()
    me.write_text(src, encoding="utf-8")
    b = Box(tmp_path, run=real_selftest_run)
    b.agent.me = me
    b.agent.boot_dir = tmp_path / "cfg"
    link = make_link(tmp_path, b)
    assert link.pair(found_for(b), b.store.code)[0]
    link.start()
    assert wait_for(lambda: link.online)
    yield link, b, me, src
    link.stop()
    b.close()


def test_self_update_tests_then_swaps_and_restarts(updatable):
    link, b, me, src = updatable
    new = src.replace(f'VERSION = "{A.VERSION}"', 'VERSION = "2.9"', 1)
    seen = []
    ok, d = link.update_agent(new.encode(), progress=lambda a, n: seen.append(a))
    assert ok, d
    assert d == {"from": A.VERSION, "to": "2.9"} and seen[-1] == len(new.encode())
    assert me.read_text(encoding="utf-8") == new
    assert me.with_name(me.name + ".bak").read_text(encoding="utf-8") == src
    assert not me.with_name(me.name + ".new").exists()
    assert json.loads((b.agent.boot_dir / "boot.json").read_text())["phase"] == "new"
    assert wait_for(lambda: b.agent.stop_evt.is_set(), 3.0)                       # 다시 시작 (systemd가 띄운다)


def test_broken_update_is_refused_and_nothing_changes(updatable):
    link, b, me, src = updatable
    broken = src.replace("def self_test() -> int:", "def self_test() -> int:\n    raise SystemExit(3)", 1)
    ok, err = link.update_agent(broken.encode())
    assert not ok and "시험에서 멈췄어요" in err
    syntax = src + "\nthis is not python(\n"
    ok, err = link.update_agent(syntax.encode())
    assert not ok and "시험" in err
    assert me.read_text(encoding="utf-8") == src and not me.with_name(me.name + ".bak").exists()
    assert not me.with_name(me.name + ".new").exists() and not b.agent.stop_evt.is_set()
    ok, err = link.request("update_begin", size=10, sha="0" * 64)
    assert not ok and "크기" in err
    ok, _ = link.request("update_begin", size=2000, sha="0" * 64)
    assert ok
    ok, err = link.request("update_chunk", offset=5, data="eA==")
    assert not ok and "순서" in err
    ok, _ = link.request("update_chunk", offset=0, data=base64.b64encode(b"x" * 2000).decode())
    assert ok
    ok, err = link.request("update_commit", 30.0)
    assert not ok and "깨졌어요" in err


def test_boot_guard_rolls_back_only_unproven_versions(tmp_path):
    me = tmp_path / "soundclock_zero.py"
    me.write_text("new")
    me.with_name(me.name + ".bak").write_text("old")
    folder = tmp_path / "cfg"
    execs = []
    fake_exec = lambda exe, args: execs.append(args)       # noqa: E731
    for _ in range(A.BOOT_FAILS):                           # 시작하자마자 멈추기를 되풀이
        assert A.boot_guard(me, folder, execv=fake_exec) is False
    assert A.boot_guard(me, folder, execv=fake_exec) is True
    assert me.read_text() == "old" and execs and execs[0][1] == str(me)
    # 잘 뜬 적이 있는 버전은 되돌리지 않는다
    me.write_text("new")
    me.with_name(me.name + ".bak").write_text("old")
    A.boot_ok(folder)
    for _ in range(A.BOOT_FAILS + 2):
        assert A.boot_guard(me, folder, execv=fake_exec) is False
    assert me.read_text() == "new"
    # 멈추라고 해서 멈춘 것은 세지 않는다
    (folder / "boot.json").unlink()
    for _ in range(A.BOOT_FAILS + 2):
        assert A.boot_guard(me, folder, execv=fake_exec) is False
        A.boot_clean(folder)
    assert json.loads((folder / "boot.json").read_text())["fails"] == 0


def test_agent_marks_boot_ok_after_a_while(tmp_path):
    now = [100.0]
    b = Box(tmp_path, clock=lambda: now[0])
    try:
        b.agent.boot_dir = tmp_path / "cfg"
        now[0] += A.BOOT_OK_S + 1
        assert wait_for(lambda: (tmp_path / "cfg" / "boot.json").exists())
        assert json.loads((tmp_path / "cfg" / "boot.json").read_text())["proven"] is True
    finally:
        b.close()


def test_boot_file_is_never_seen_half_written(tmp_path):
    """boot.json은 늘 통째로 바뀐다 (읽는 쪽이나 전원이 꺼진 뒤에 반쯤 쓴 파일이 보이지 않게)."""
    f = tmp_path / "cfg" / "boot.json"
    A._write_boot(f, {"ver": "x"})
    stop, bad = threading.Event(), []

    def reader():
        while not stop.is_set():
            try:
                txt = f.read_text()
            except OSError:
                continue
            try:
                json.loads(txt)
            except ValueError:
                bad.append(txt)
    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(400):
            A._write_boot(f, {"ver": "2.0", "phase": "ok", "n": i, "pad": "x" * 2000})
    finally:
        stop.set()
        t.join()
    assert not bad
    assert json.loads(f.read_text())["n"] == 399
    assert [p.name for p in f.parent.iterdir()] == ["boot.json"]      # 임시 파일이 남지 않는다


def test_self_test_flag():
    code, out, err = A.run_cmd([sys.executable, A.__file__, "--self-test"], 30.0)
    assert code == 0 and out.strip() == f"ok {A.VERSION}", err


# ── 카메라·정보 ─────────────────────────────────────────────────

def test_camera_shot_inline_or_missing(tmp_path):
    path = tmp_path / "cam.jpg"

    def shoot(argv):
        path.write_bytes(b"\xff\xd8jpeg\xff\xd9")
        return 0, "", ""
    run = AdminRun({"rpicam-still": shoot})
    d, err = A.camera_shot(run, 320, 240, str(path))
    assert err is None and base64.b64decode(d["data"]) == b"\xff\xd8jpeg\xff\xd9" and d["w"] == 320
    assert "rpicam-still이 없어요" in A.camera_shot(AdminRun(), 320, 240, str(path))[1]
    nocam = AdminRun({"rpicam-still": (1, "", "ERROR: *** no cameras available ***")})
    assert "카메라가 없어요" in A.camera_shot(nocam, 320, 240, str(path))[1]
    big = AdminRun({"libcamera-still": lambda argv: (path.write_bytes(b"x" * (A.CAM_INLINE + 1)), (0, "", ""))[1]})
    d, err = A.camera_shot(big, 9999, 9999, str(path))
    assert "data" not in d and d["w"] == 2592 and d["h"] == 1944


def test_about_and_status_show_jobs_and_reboot_flag(online):
    link, box = online
    ok, d = link.request("about")
    assert ok and d["ver"] == A.VERSION and d["admin"] and "jobs" in d["caps"] and d["jobs"] == 0
    assert wait_for(lambda: "jobs" in link.status and "rr" in link.status)
