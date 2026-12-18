"""제로 관리 화면 (2.0): LCD 키만으로 패키지·명령·작업·서비스·로그·SSH·파일·카메라·업데이트, SSH 설치,
Pi 4 시스템 업데이트 (가짜 제로·가짜 명령)."""
import hashlib
import io
import subprocess
import threading

import numpy as np
from PIL import Image

from soundclock.appids import APPS
from soundclock.ui import zero_admin_apps as za
from soundclock.ui.zero_admin_apps import CAM_H, CAM_W, DANGER_RE, fast_wrap, jpeg_to_565
from soundclock.zero import sshinstall

import test_zero_ui
from test_sysjob_ssh import FakeProc, FakeSsh
from test_zero_ui import ZRig

no_screen_errors = test_zero_ui.no_screen_errors          # 저절로 쓰는 fixture: 화면 오류가 없어야 한다


def pump(r, n: int = 3):
    """시간을 1초씩 흘리며 백그라운드 일을 받는다 (작업 보기는 0.7초마다 읽는다)."""
    for _ in range(n):
        r.t += 1.0
        r.settle()


def reqs(r, op: str) -> list:
    return [a for o, a in r.zero.requests if o == op]


def open_app(r, app_id: str):
    r.press(f"open:{app_id}")
    r.settle()
    assert r.top == app_id


def test_zero_menu_lists_admin_apps_and_all_render(tmp_path):
    zero = [a.app_id for a in APPS if a.category == "zero"]
    assert zero == ["zcount", "zconnect", "zstatus", "zpins", "zpinmap", "zsensors", "znet", "zpkg", "zshell",
                    "zjobs", "zsvc", "zlogs", "zssh", "zfiles", "zcam", "zupdate", "zpower", "ztools", "zspeed",
                    "zbackup", "zperf"]                  # 3.3: 맨 앞 제로 개수, 맨 끝 성능 창
    assert "sysupdate" in [a.app_id for a in APPS if a.category == "system"]
    for lang in ("ko", "zh"):
        r = ZRig(tmp_path / lang)
        r.app.state.language = lang
        for app_id in ("zpkg", "zshell", "zjobs", "zsvc", "zlogs", "zssh", "zfiles", "zcam", "zupdate", "sysupdate"):
            open_app(r, app_id)
            pump(r, 1)
            r.press("left")
            r.render()


# ── 패키지 ────────────────────────────────────────────────────────────

def test_install_a_recommended_package_and_watch_the_job(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zpkg")
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["upgrade"].right == "12"                     # 업그레이드할 것 12개
    r.go_row("apt")
    r.press("enter")
    r.settle()
    assert r.top == "zpkgpick"
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["htop"].right == "✓" and rows["tmux"].right == ""
    r.go_row("tmux")
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    r.settle()
    assert r.top == "zjob"
    assert reqs(r, "job_start") == [{"kind": "apt", "action": "install", "pkgs": ["tmux"]}]
    pump(r)
    view = r.screen()
    assert view.state == "running" and "Unpacking htop (3.4.1-4) ..." in view.lines
    r.press("up", "up", "zero", "zero", "down", "right")          # 줄 넘기기·따라가기
    r.render()
    r.zero.jobs.finish()
    pump(r)
    assert view.state == "done" and view.ended
    r.press("enter")                                              # 끝났으면 Enter = 닫기
    assert r.top == "zpkgpick"                                    # 확인 창은 남지 않는다


def test_installed_package_asks_before_removing(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zpkg")
    r.go_row("apt")
    r.press("enter")
    r.settle()
    r.go_row("htop")
    r.press("enter")
    assert r.top == "confirm" and "지울까요" in r.screen().body and r.screen().danger
    r.press("left")
    assert r.top == "zpkgpick" and not reqs(r, "job_start")
    r.press("enter", "enter")
    r.settle()
    assert reqs(r, "job_start") == [{"kind": "apt", "action": "remove", "pkgs": ["htop"]}]


def test_search_apt_from_lcd_keys(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zpkg")
    r.go_row("search")
    r.press("enter")
    assert r.top == "textentry"
    r.type("mqtt")
    r.press("enter")
    r.settle()
    assert r.top == "zpkgfind"
    assert reqs(r, "apt_search")[-1] == {"q": "mqtt"}
    keys = [k for k, _ in r.screen().items(r.app.screen._ctx_view(r.t))]
    assert keys == ["mosquitto", "mosquitto-clients", "python3-paho-mqtt", "mqtt-cli"]
    r.go_row("mosquitto")
    r.press("enter", "enter")
    r.settle()
    assert r.top == "zjob"
    assert reqs(r, "job_start") == [{"kind": "apt", "action": "install", "pkgs": ["mosquitto"]}]
    r.press("left")
    assert r.top == "zpkgfind"
    r.press("left")
    assert r.top == "textentry"                                   # 뒤로 = 찾는 말 고치기


def test_pip_by_name_list_and_uninstall(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zpkg")
    r.go_row("pipname")
    r.press("enter")
    r.type("smbus2")
    r.press("enter")
    r.settle()
    assert r.top == "zjob"
    assert reqs(r, "job_start")[-1] == {"kind": "pip", "action": "install", "pkgs": ["smbus2"]}
    r.press("left")
    assert r.top == "zpkg"
    r.go_row("piplist")
    r.press("enter")
    r.settle()
    assert r.top == "zpiplist"
    r.go_row("p:paho-mqtt")
    r.press("enter")
    assert r.top == "confirm" and "2.1.0" in r.screen().body
    r.press("enter")
    r.settle()
    assert reqs(r, "job_start")[-1] == {"kind": "pip", "action": "uninstall", "pkgs": ["paho-mqtt"]}
    r.press("left")
    r.go_row("upip")
    r.press("enter")
    r.settle()
    assert reqs(r, "job_start")[-1] == {"kind": "pip", "action": "upgrade_pip"}


# ── 명령 · 작업 ───────────────────────────────────────────────────────

def test_shell_runs_typed_command_and_asks_for_dangerous_ones(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zshell")
    r.go_row("new")
    r.press("enter")
    r.type("df -h")
    r.press("enter")
    r.settle()
    assert r.top == "zjob"
    assert reqs(r, "job_start")[-1] == {"kind": "sh", "cmd": "df -h"}
    pump(r)
    assert "/dev/mmcblk0p2   29G  5.1G   23G  19% /" in r.screen().lines
    r.press("left")
    assert r.top == "zshell"
    r.go_row("r:0")                                               # 최근 명령
    r.go_row("new")
    r.press("enter")
    assert r.screen().value == "df -h"                            # 마지막 명령이 미리 들어 있다
    r.press(*["del"] * 5)
    r.type("rm -rf /tmp/x")
    r.press("enter")
    assert r.top == "confirm" and r.screen().danger
    r.press("left")                                               # 아니요 → 고치기로 돌아감
    assert r.top == "textentry"
    n = len(reqs(r, "job_start"))
    r.press("enter", "enter")
    r.settle()
    assert r.top == "zjob" and len(reqs(r, "job_start")) == n + 1
    assert reqs(r, "job_start")[-1] == {"kind": "sh", "cmd": "rm -rf /tmp/x"}
    r.press("left")
    assert r.top == "zshell"                                      # 글 칸·확인 창이 남지 않는다
    r.go_row("p:disk")
    r.press("enter")
    r.settle()
    assert reqs(r, "job_start")[-1] == {"kind": "sh", "cmd": "df -h -x tmpfs -x devtmpfs", "limit": 120}


def test_danger_pattern():
    for cmd in ("rm -rf x", "sudo rm x", "ls; reboot", "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=x",
                "chmod -R 777 /", "echo hi && sudo shutdown now", "(poweroff)"):
        assert DANGER_RE.search(cmd), cmd
    for cmd in ("df -h", "free -h", "systemctl status ssh", "ls -la ~/firmware", "cat /etc/hostname"):
        assert not DANGER_RE.search(cmd), cmd


def test_cancel_running_job_and_jobs_list(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zpkg")
    r.go_row("update")
    r.press("enter")
    r.settle()
    assert r.top == "zjob"
    r.press("enter")                                              # 도는 중 Enter = 멈추기 (묻고)
    assert r.top == "confirm" and r.screen().danger
    r.press("enter")
    r.settle()
    pump(r)
    assert r.zero.jobs.cancelled == ["j1"] and r.screen().state == "cancelled"
    r.press("left", "left")
    open_app(r, "zjobs")
    keys = [k for k, _ in r.screen().items(r.app.screen._ctx_view(r.t))]
    assert keys == ["j:j1"]
    r.press("enter")
    r.settle()
    assert r.top == "zjob" and r.screen().src.jid == "j1"


def test_job_lost_when_zero_agent_restarted(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zshell")
    r.go_row("p:mem")
    r.press("enter")
    r.settle()
    assert r.top == "zjob"
    r.zero.jobs.jobs.clear()                                      # 에이전트가 다시 시작함
    pump(r)
    view = r.screen()
    assert view.state == "lost" and view.ended and "그 작업이 없어요" in view.err
    r.press("enter")
    assert r.top == "zshell"


# ── 쓸 수 있는지 ──────────────────────────────────────────────────────

def test_admin_off_blocks_changing_screens_but_not_reading(tmp_path):
    r = ZRig(tmp_path)
    r.zero.set_agent("2.0", admin=False)
    for app_id in ("zshell", "zfiles", "zcam"):
        open_app(r, app_id)
        r.press("enter")
        assert r.toasts[-1][0] == "관리 기능이 꺼져 있어요"
        r.press("left")
    open_app(r, "zsvc")                                           # 읽기는 된다
    assert r.screen().data is not None


def test_old_agent_points_to_update_and_ssh_install(tmp_path):
    r = ZRig(tmp_path)
    r.zero.set_agent("1.0")
    open_app(r, "zpkg")
    r.press("enter")
    assert r.toasts[-1] == ("에이전트가 예전 것이에요", "제로 → 제로 업데이트에서 새로 넣어요")
    assert not reqs(r, "apt_upgradable")
    r.press("left")
    open_app(r, "zupdate")
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["agent"].right == "1.0 → " + sshinstall.bundled_version() and "ssh" in rows
    r.go_row("agent")
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    assert r.top == "zsshinst"                                    # 확인 창은 닫히고 마법사가 열린다
    r.press("left")
    assert r.top == "zupdate"


# ── 서비스 · 로그 ─────────────────────────────────────────────────────

def test_services_list_info_and_actions(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zsvc")
    keys = [k for k, _ in r.screen().items(r.app.screen._ctx_view(r.t))]
    assert keys[0] == "failed" and "u:hciuart.service" in keys and "u:nginx.service" not in keys
    r.press("zero")                                               # 0 = 꺼진 것도 모두
    keys = [k for k, _ in r.screen().items(r.app.screen._ctx_view(r.t))]
    assert "u:nginx.service" in keys
    r.go_row("u:soundclock-zero.service")
    r.press("enter")
    r.settle()
    assert r.top == "zsvcinfo"
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["i:since"].right == "12-13 09:12"                  # 'Sun 2026-12-13 09:12:44 KST'
    assert za.since_text("") == "-" and za.since_text("2026-01-02T03:04:05") == "01-02 03:04"
    r.go_row("a:restart")
    r.press("enter")
    assert "제로가 쓰는 서비스" in r.toasts[-1][1] and not reqs(r, "svc_do")
    r.press("left")
    r.go_row("u:ssh.service")
    r.press("enter")
    r.settle()
    r.go_row("a:restart")
    r.press("enter")
    r.settle()
    assert reqs(r, "svc_do") == [{"unit": "ssh.service", "action": "restart"}]
    assert r.toasts[-1] == ("ssh", "다시 시작했어요")
    r.go_row("a:stop")
    r.press("enter")
    assert r.top == "confirm" and r.screen().danger
    r.press("enter")
    r.settle()
    assert reqs(r, "svc_do")[-1] == {"unit": "ssh.service", "action": "stop"}
    r.go_row("log")
    r.press("enter")
    r.settle()
    assert r.top == "ztext"
    assert reqs(r, "logs")[-1] == {"what": "unit", "unit": "ssh.service", "n": 200}
    assert any("Accepted publickey" in x for x in r.screen().lines)


def test_logs_view_scrolls(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zlogs")
    r.go_row("warn")
    r.press("enter")
    r.settle()
    assert r.top == "ztext" and reqs(r, "logs")[-1] == {"what": "warn", "n": 200}
    assert any("Under-voltage detected!" in x for x in r.screen().lines)
    r.press("up", "down", "right", "zero", "zero", "enter")
    r.settle()
    r.app.state.language = "zh"
    r.render()


# ── SSH ───────────────────────────────────────────────────────────────

def test_ssh_settings_keys_and_how_to_connect(tmp_path, monkeypatch):
    monkeypatch.setattr(sshinstall, "pi_pubkey", lambda run=None, home=None, make=True:
                        (True, "ssh-ed25519 AAAAtest soundclock@pi4"))
    r = ZRig(tmp_path)
    open_app(r, "zssh")
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["keys"].right == "1" and rows["logins"].right == "실패 1"
    r.go_row("how")
    r.press("enter")
    lines = r.screen().lines
    assert "  ssh pi@zero2w.local" in lines and "  ssh pi@10.12.194.1" in lines
    assert any("SHA256:Qk5n7c0hQ0e1" in x for x in lines)
    r.press("left")
    r.go_row("logins")
    r.press("enter")
    assert any("✗ admin password 192.168.0.77" in x for x in r.screen().lines)
    r.press("left")
    r.go_row("addkey")
    r.press("enter")
    r.settle()
    assert reqs(r, "ssh_key_add") == [{"key": "ssh-ed25519 AAAAtest soundclock@pi4"}]
    assert "넣었어요" in r.toasts[-1][1]
    r.go_row("keys")
    r.press("enter")
    assert r.top == "zsshkeys"
    r.press("enter")
    assert r.top == "confirm" and r.screen().danger
    r.press("enter")
    r.settle()
    assert reqs(r, "ssh_key_del") == [{"fp": "SHA256:new"}]
    r.press("left")
    r.go_row("pw")                                                # 열쇠가 없으면 비밀번호를 못 끈다
    r.press("enter")
    assert "먼저 열쇠를 넣어요" in r.toasts[-1][1] and not reqs(r, "ssh_set")
    r.go_row("on")
    r.press("enter")
    assert r.top == "confirm" and r.screen().danger               # 끄기는 위험 표시
    r.press("enter")
    r.settle()
    assert reqs(r, "ssh_set") == [{"on": False}]


def test_password_login_off_when_a_key_is_there(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zssh")
    r.go_row("pw")
    r.press("enter", "enter")
    r.settle()
    assert reqs(r, "ssh_set") == [{"pw": False}]


# ── 파일 · 카메라 ─────────────────────────────────────────────────────

def test_files_browse_view_and_pull_to_pi4(tmp_path, monkeypatch):
    pulled = tmp_path / "pulled"
    monkeypatch.setattr(za, "PULL_DIR", pulled)
    r = ZRig(tmp_path)
    open_app(r, "zfiles")
    assert r.screen().path == "/home/pi" and r.screen().title("ko") == "/home/pi"
    r.go_row("d:projects")
    r.press("enter")
    r.settle()
    assert reqs(r, "ls")[-1] == {"path": "/home/pi/projects"}
    r.go_row("up")
    r.press("enter")
    r.settle()
    assert r.screen().path == "/home/pi" and r.screen().list.sel == 1       # 들어갔던 줄로 돌아온다
    r.go_row("f:notes.txt")
    r.press("enter")
    r.settle()
    assert r.top == "zfile" and "GPIO17 = 버튼" in r.screen().lines
    r.press("enter")                                              # Enter = Pi 4로 가져오기
    r.settle()
    assert (pulled / "notes.txt").read_text(encoding="utf-8").startswith("# SOUND CLOCK 제로 메모")
    r.press("enter")
    r.settle()
    assert (pulled / "notes-1.txt").exists()                      # 겹치면 새 이름
    assert r.toasts[-1][1].startswith("notes-1.txt · ")


def test_binary_file_shows_hex(tmp_path):
    import base64
    r = ZRig(tmp_path)
    blob = bytes(range(256)) * 2
    r.zero.replies["file_get"] = lambda path="", offset=0, n=0: (True, {
        "path": path, "size": len(blob), "offset": 0, "data": base64.b64encode(blob).decode(), "eof": True})
    open_app(r, "zfiles")
    r.go_row("f:photo.jpg")
    r.press("enter")
    r.settle()
    lines = r.screen().lines
    assert lines[0].startswith("(글이 아닌 파일") and lines[2] == "0000 00 01 02 03 04 05 06 07"


def test_camera_shoot_save_and_live(tmp_path, monkeypatch):
    monkeypatch.setattr(za, "PULL_DIR", tmp_path / "pulled")
    r = ZRig(tmp_path)
    open_app(r, "zcam")
    r.press("enter")
    r.settle()
    scr = r.screen()
    assert scr.img is not None and scr.img.shape == (CAM_H, CAM_W) and scr.img.dtype == np.uint16
    assert reqs(r, "camera")[-1] == {"w": CAM_W * 2, "h": CAM_H * 2}
    r.press("right")                                              # → = 크게 찍어 저장
    r.settle()
    assert reqs(r, "camera")[-1] == {"w": 1640, "h": 1232}
    saved = list((tmp_path / "pulled").glob("cam-*.jpg"))
    assert len(saved) == 1 and r.toasts[-1][1].startswith(saved[0].name + " · ")
    n = len(reqs(r, "camera"))
    r.press("zero")                                               # 0 = 계속 찍기
    pump(r, 3)
    assert scr.live and len(reqs(r, "camera")) >= n + 2
    r.press("zero")
    assert not scr.live


def test_jpeg_to_565_colours():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (255, 0, 0)).save(out, "JPEG", quality=95)
    a = jpeg_to_565(out.getvalue(), 8, 6)
    assert a.shape == (6, 8)
    r, g, b = a >> 11, (a >> 5) & 0x3F, a & 0x1F
    assert (r >= 30).all() and (g <= 4).all() and (b <= 2).all()


# ── 업데이트 ──────────────────────────────────────────────────────────

def test_update_agent_over_the_link(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "zupdate")
    ver = sshinstall.bundled_version()
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    cur = r.zero.agent_ver
    if ver == cur:
        assert rows["agent"].right == f"{cur} 최신"
    else:
        assert rows["agent"].right == f"{cur} → " + ver
    assert rows["sys"].right == "12" and rows["reboot"].right == "!"
    r.go_row("agent")
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    r.settle()
    data = sshinstall.AGENT_FILE.read_bytes()
    begin = reqs(r, "update_begin")
    assert begin == [{"size": len(data), "sha": hashlib.sha256(data).hexdigest()}]
    chunks = reqs(r, "update_chunk")
    assert sum(len(__import__("base64").b64decode(c["data"])) for c in chunks) == len(data)
    assert reqs(r, "update_commit") == [{}]
    assert r.toasts[-1][1] == "2.0 → 2.0 · 다시 붙는 중"
    r.go_row("about")
    r.press("enter")
    assert "OS: Debian GNU/Linux 13 (trixie)" in r.screen().lines


def test_newer_bundled_agent_is_offered(tmp_path):
    r = ZRig(tmp_path)
    r.zero.set_agent("1.9")
    open_app(r, "zupdate")
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["agent"].right == "1.9 → " + sshinstall.bundled_version()
    r.go_row("reboot")
    r.press("enter", "enter")
    r.settle()
    assert reqs(r, "power") == [{"what": "reboot"}]


# ── SSH로 설치 (마법사) ───────────────────────────────────────────────

def test_ssh_wizard_installs_and_pairs_from_lcd(tmp_path, monkeypatch):
    fake = FakeSsh()
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAAk soundclock@pi4\n")
    real = sshinstall.SshInstall

    def make(*a, **kw):
        kw.update(popen=fake, home=home, known_hosts=tmp_path / "kh")
        return real(*a, **kw)
    monkeypatch.setattr(sshinstall, "SshInstall", make)
    r = ZRig(tmp_path, paired=False)
    open_app(r, "zconnect")
    r.go_row("sshinst")
    r.press("enter")
    assert r.top == "zsshinst"
    wiz = r.screen()
    assert wiz.host == "zero.local"                               # 짝이 없으면 기본 이름
    r.go_row("host")
    r.press("enter")
    r.press(*["del"] * 12)
    r.type("zero2w.local")
    r.press("enter")
    r.go_row("user")
    r.press("enter")
    r.press(*["del"] * 40)
    r.type("pi")
    r.press("enter")
    r.go_row("pw")
    r.press("enter")
    assert r.screen().secret
    r.type("raspberry")
    r.press("enter")
    assert (wiz.host, wiz.user, wiz.password) == ("zero2w.local", "pi", "raspberry")
    r.go_row("go")
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    assert r.top == "zjob"
    assert wiz.job.wait(10) and wiz.job.state == "done", list(wiz.job.lines)
    pump(r)
    assert r.screen().state == "done"
    assert ("제로에 설치 · pi@zero2w.loc", "끝났어요") in r.toasts         # 제목은 22자까지
    assert r.zero.paired
    r.press("enter")
    assert r.top == "zsshinst"
    rows = dict(wiz.items(r.app.screen._ctx_view(r.t)))
    assert rows["view"].right == "끝났어요"


def test_ssh_wizard_retry_after_host_key_change(tmp_path, monkeypatch):
    fake = FakeSsh(check=("keychanged", 255))
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAAk soundclock@pi4\n")
    real = sshinstall.SshInstall

    def make(*a, **kw):
        kw.update(popen=fake, home=home, known_hosts=tmp_path / "kh")
        return real(*a, **kw)
    monkeypatch.setattr(sshinstall, "SshInstall", make)
    r = ZRig(tmp_path)
    open_app(r, "zconnect")
    r.go_row("sshinst")
    r.press("enter")
    wiz = r.screen()
    assert wiz.host == "zero2w.local"
    r.go_row("go")
    r.press("enter", "enter")
    assert wiz.job.wait(10) and wiz.job.state == "failed"
    pump(r)
    view = r.screen()
    assert view.state == "failed" and view.src.retry_label == "예전 열쇠 잊고 다시"
    r.render()
    r.press("enter")                                              # Enter = 예전 열쇠 잊고 다시
    assert view.src is not wiz.job and view.src.forget
    assert view.src.wait(10) and view.src.state == "done"
    pump(r)
    assert view.state == "done"


# ── Pi 4 시스템 업데이트 ──────────────────────────────────────────────

class FakeCmds:
    def __init__(self, gate=None):
        self.calls: list = []
        self.gate = gate

    def __call__(self, argv, stdout=None, stderr=None, stdin=None, start_new_session=False, env=None):
        self.calls.append(list(argv))
        if "rpi-eeprom-update" in argv:
            if "-a" in argv:
                return FakeProc(argv, "*** INSTALLING EEPROM UPDATES ***\n", 0, stdin == subprocess.PIPE, self.gate)
            return FakeProc(argv, "*** UPDATE AVAILABLE ***\nBOOTLOADER: update available\n", 1,
                            stdin == subprocess.PIPE, self.gate)
        if "--upgradable" in argv:
            return FakeProc(argv, "Listing...\nbluez/stable 5.82-1 arm64 [upgradable from: 5.79-2]\n", 0,
                            stdin == subprocess.PIPE, self.gate)
        return FakeProc(argv, "pmstatus:bluez:50:Unpacking bluez\nSetting up bluez (5.82-1) ...\n", 0,
                        stdin == subprocess.PIPE, self.gate)


def test_pi4_system_update_from_lcd(tmp_path):
    gate = threading.Event()
    fake = FakeCmds(gate)
    r = ZRig(tmp_path)
    open_app(r, "sysupdate")
    r.screen().popen = fake
    r.go_row("list")
    r.press("enter")
    assert r.top == "zjob"
    job = r.screen().src
    r.press("left")
    r.go_row("fw")
    r.press("enter")
    assert r.toasts[-1][1] == "작업이 도는 중이에요" and r.top == "sysupdate"
    gate.set()
    assert job.wait(10) and job.state == "done"
    assert fake.calls[0][:3] == ["sudo", "-n", "env"] and fake.calls[0][-1] == "update"
    assert fake.calls[1] == ["apt", "list", "--upgradable"]
    r.go_row("view")
    r.press("enter")
    pump(r)
    assert "bluez/stable 5.82-1 arm64 [upgradable from: 5.79-2]" in r.screen().lines
    assert ("업그레이드 목록", "끝났어요") in r.toasts
    r.press("left")
    r.go_row("fw")                                                # 코드 1 = 새 것이 있음 (실패 아님)
    r.press("enter")
    assert r.screen().src.wait(10) and r.screen().src.state == "done"
    assert "→ 새 펌웨어가 있어요 · '펌웨어 업데이트'로 넣어요" in [t for _, t in r.screen().src.lines]
    r.press("left")
    r.go_row("upgrade")
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    assert r.top == "zjob"
    assert r.screen().src.wait(10) and r.screen().src.state == "done"
    up = fake.calls[-1]
    assert up[:2] == ["sudo", "-n"] and "full-upgrade" in up and "-y" in up and "APT::Status-Fd=1" in up
    assert "DEBIAN_FRONTEND=noninteractive" in up
    assert r.screen().src.phase == "Unpacking bluez"


def test_pi_job_kinds():
    for kind in ("upgrade", "list", "fw", "fwapply", "autoremove", "fix", "reboot"):
        job = za.pi_job(kind, popen=FakeCmds())
        assert job.wait(10) and job.state == "done", (kind, list(job.lines))
    try:
        za.pi_job("nope")
    except ValueError:
        pass
    else:
        raise AssertionError("모르는 작업")


# ── 그 밖 ─────────────────────────────────────────────────────────────

def test_net_speed_row(tmp_path):
    r = ZRig(tmp_path)
    open_app(r, "znet")
    r.go_row("speed")
    r.press("enter")
    r.settle()
    title, body = r.toasts[-1]
    assert title == "연결 속도" and body.startswith("왕복 ") and "받기" in body and "보내기" in body
    assert len(reqs(r, "speed")) == 5 + 4 + 4


def test_saved_text_puts_the_name_first():
    from pathlib import Path
    assert za.saved_text(Path.home() / "SoundClock" / "zero" / "a.txt") == "a.txt · ~/SoundClock/zero"
    assert za.saved_text("/mnt/usb/b.jpg") == "b.jpg · /mnt/usb"


def test_fast_wrap_fits_width(tmp_path):
    r = ZRig(tmp_path)
    fonts = r.app.screen.fonts
    from soundclock.render.pages import _faces
    _, small = _faces("ko")
    text = ("Get:1 http://deb.debian.org/debian trixie/main arm64 htop arm64 3.4.1-4 [152 kB] "
            "아주아주긴한국어줄이에요잘라서보여줘야해요 " + "x" * 80)
    lines = fast_wrap(fonts, small, text, 150, 144)
    assert len(lines) > 3
    assert fonts.width(lines[0], *small) <= 150
    assert all(fonts.width(x, *small) <= 144 for x in lines[1:])
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    assert fast_wrap(fonts, small, "a\n\nb", 150) == ["a", "", "b"]
