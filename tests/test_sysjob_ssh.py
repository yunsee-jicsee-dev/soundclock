"""Pi 4에서 도는 오래 걸리는 명령(LocalJob)과 LCD에서 하는 SSH 설치(SshInstall)."""
import io
import os
import subprocess
import sys
import tarfile
import threading
import time

import pytest

from soundclock.demo import ZERO_ID, DemoZero
from soundclock.sysjob import POLL_LINES, LocalJob, run_steps
from soundclock.zero import sshinstall
from soundclock.zero.sshinstall import FILES, SshInstall, bundle, bundled_version, check_target, newer, pi_pubkey
from soundclock.zero.store import PairStore


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def texts(job) -> list:
    return [t for _, t in job.lines]


# ── LocalJob (진짜 sh로) ──────────────────────────────────────────────

def test_local_job_collects_lines_without_colour_codes():
    job = run_steps("시험", [["sh", "-c", "printf 'a\\n\\033[31mred\\033[0m\\n\\nb\\n50%%\\r100%%\\n'"]])
    assert job.wait(10)
    assert job.state == "done" and job.code == 0 and job.progress == 1.0
    assert texts(job) == ["$ sh -c printf 'a\\n\\033[31mred\\033[0m\\n\\nb\\n50%%\\r100%%\\n'", "a", "red", "b", "100%"]


def test_failed_step_stops_the_rest():
    job = run_steps("시험", [["sh", "-c", "echo one; exit 3"], ["sh", "-c", "echo never"]])
    assert job.wait(10)
    assert job.state == "failed" and job.code == 3
    assert "one" in texts(job) and "never" not in texts(job)


def test_missing_program_is_explained():
    job = run_steps("시험", [["/nonexistent/soundclock-prog", "x"]])
    assert job.wait(10)
    assert job.state == "failed"
    assert "/nonexistent/soundclock-prog이(가) 없어요" in texts(job)


def test_hints_once_and_apt_progress_lines():
    script = ("echo 'E: Could not get lock /var/lib/dpkg/lock-frontend'; "
              "echo 'E: Could not get lock /var/lib/dpkg/lock'; "
              "echo 'pmstatus:htop:42.5:Installing htop'")
    job = run_steps("시험", [["sh", "-c", script]])
    assert job.wait(10)
    lines = texts(job)
    assert lines.count("→ 다른 설치가 돌고 있어요 (잠시 뒤에 다시)") == 1
    assert not any(t.startswith("pmstatus") for t in lines)       # 진행 줄은 진행률로만
    assert job.phase == "Installing htop"


def test_stdin_reaches_the_command():
    job = LocalJob("시험", [lambda j: j.sh(["sh", "-c", "IFS= read -r x; echo got:$x"], stdin=b"hello there\n") == 0])
    assert job.wait(10)
    assert "got:hello there" in texts(job)


def test_cancel_stops_a_running_command_quickly():
    job = LocalJob("시험", [lambda j: j.sh(["sh", "-c", "echo start; sleep 30; echo never"]) == 0])
    assert wait_for(lambda: "start" in texts(job))
    t = time.monotonic()
    job.cancel()
    assert job.wait(5)
    assert time.monotonic() - t < 4
    assert job.state == "cancelled" and "never" not in texts(job)
    assert job.poll(0)["state"] == "cancelled"


def test_after_runs_even_when_a_step_breaks():
    seen = []

    class Boom(LocalJob):
        def after(self):
            seen.append("after")

    def step(job):
        raise RuntimeError("boom")
    job = Boom("시험", [step])
    assert job.wait(5)
    assert job.state == "failed" and seen == ["after"]
    assert "RuntimeError: boom" in texts(job)


def test_poll_pages_long_output():
    def step(job):
        for i in range(100):
            job.add(f"line {i}")
        return True
    job = LocalJob("시험", [step])
    assert job.wait(5)
    first = job.poll(0)
    assert len(first["lines"]) == POLL_LINES and first["more"] and first["next"] == POLL_LINES
    rest = job.poll(first["next"])
    assert rest["lines"][0] == [POLL_LINES + 1, f"line {POLL_LINES}"] and not rest["more"]
    assert job.fetch(100) == (True, job.poll(100)) and job.retry() is None


# ── SshInstall (가짜 ssh) ─────────────────────────────────────────────

class _Sink:
    def __init__(self, proc):
        self.proc, self.buf = proc, bytearray()

    def write(self, b):
        self.buf += b

    def close(self):
        self.proc.stdin_data = bytes(self.buf)
        self.proc.got_in.set()


class _Out:
    def __init__(self, proc, text, gate):
        self.proc, self.gate = proc, gate
        self.lines = [x.encode() for x in text.splitlines(True)]

    def readline(self):
        self.proc.got_in.wait(5)                # 진짜 프로그램처럼: 입력을 다 읽고 나서 출력
        if self.gate is not None:
            self.gate.wait(5)
        return self.lines.pop(0) if self.lines else b""


class FakeProc:
    def __init__(self, argv, out, code, want_stdin, gate=None):
        self.argv, self.code, self.pid = argv, code, 2 ** 22 + 7
        self.stdin_data = None
        self.got_in = threading.Event()
        if want_stdin:
            self.stdin = _Sink(self)
        else:
            self.stdin = None
            self.got_in.set()
        self.stdout = _Out(self, out, gate)

    def wait(self, timeout=None):
        return self.code

    def poll(self):
        return self.code


HOST_KEY_CHANGED = ("@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n"
                    "@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n"
                    "@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n"
                    "Host key for zero2w.local has changed and you have requested strict checking.\n"
                    "Host key verification failed.\n")


class FakeSsh:
    """ssh·ssh-keygen 대신. 원격 명령을 보고 그럴듯한 출력을 준다."""

    def __init__(self, code="123456", check=("ok", 0)):
        self.calls: list = []
        self.code = code
        self.check = check                   # ("ok"|"denied"|"keychanged", 코드)
        self.forgot = False
        self.askpass_seen = []

    def __call__(self, argv, stdout=None, stderr=None, stdin=None, start_new_session=False, env=None):
        want_in = stdin == subprocess.PIPE
        p = None
        if argv[0] == "ssh-keygen":
            self.forgot = True
            p = FakeProc(argv, "# Host zero2w.local found: line 1\n", 0, want_in)
        elif argv[0] == "ssh":
            remote = argv[-1]
            if env and env.get("SSH_ASKPASS"):
                ask = env["SSH_ASKPASS"]
                out = subprocess.run([ask], env={"SOUNDCLOCK_SSH_PW": env["SOUNDCLOCK_SSH_PW"]},
                                     capture_output=True, timeout=5).stdout
                self.askpass_seen.append((ask, os.stat(ask).st_mode & 0o777, out))
            if "SOUNDCLOCK-OK" in remote:
                kind, code = self.check
                if kind == "keychanged" and self.forgot:
                    kind, code = "ok", 0
                text = {"ok": "SOUNDCLOCK-OK\nRaspberry Pi Zero 2 W Rev 1.0\naarch64\n",
                        "denied": "pi@zero2w.local: Permission denied (publickey,password).\n",
                        "keychanged": HOST_KEY_CHANGED}[kind]
                p = FakeProc(argv, text, code, want_in)
            elif "authorized_keys" in remote:
                p = FakeProc(argv, "이 Pi 4의 열쇠를 넣었어요 (다음부터 비밀번호 없이)\n", 0, want_in)
            elif "tar -C" in remote:
                p = FakeProc(argv, "install_zero.sh\nsoundclock_zero.py\nuninstall_zero.sh\n", 0, want_in)
            elif "install_zero.sh" in remote:
                text = "→ 에이전트 설치\n✓ 설치 끝\n"
                if self.code:
                    text += f"  짝 맺기 코드: {self.code}\n"
                p = FakeProc(argv, text, 0, want_in)
        if p is None:
            raise FileNotFoundError(argv[0])
        self.calls.append({"argv": list(argv), "env": dict(env or {}), "proc": p})
        return p

    def remote(self, needle: str) -> dict:
        return next(c for c in self.calls if c["argv"][0] == "ssh" and needle in c["argv"][-1])


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / ".ssh").mkdir(parents=True)
    (h / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample soundclock@pi4\n")
    return h


def make_install(tmp_path, home, fake, *, password="", paired=False, found=None, clock=None, sleep=None, **kw):
    zero = DemoZero(PairStore(tmp_path / "zero.json"), paired=paired, found=found)
    t = [0.0]
    job = SshInstall(zero, "zero2w.local", "pi", password, popen=fake, home=home,
                     known_hosts=tmp_path / "kh" / "zero_known_hosts", clock=clock or (lambda: t[0]),
                     sleep=sleep or (lambda s: t.__setitem__(0, t[0] + s)), **kw)
    return zero, job


def test_ssh_install_with_password_pairs_and_leaves_no_secret(tmp_path, home):
    fake = FakeSsh()
    zero, job = make_install(tmp_path, home, fake, password="ra'sp berry")
    assert job.wait(10)
    assert job.state == "done", texts(job)
    assert job.paired and zero.paired and zero.store.id == ZERO_ID
    # 비밀번호는 명령 줄에 없고, askpass(0700)가 환경 변수에서 읽어 준다
    for c in fake.calls:
        assert not any("ra'sp berry" in a for a in c["argv"])
        assert "-oBatchMode=yes" not in c["argv"] and "BatchMode=yes" not in c["argv"]
        assert c["env"]["SSH_ASKPASS_REQUIRE"] == "force"
    ask, mode, out = fake.askpass_seen[0]
    assert mode == 0o700 and out == b"ra'sp berry\n"
    assert not os.path.exists(ask) and job._tmp is None               # 끝나면 임시 폴더를 지운다
    # 모르는 호스트 열쇠는 받아들이되 따로 둔 known_hosts에
    argv = fake.remote("SOUNDCLOCK-OK")["argv"]
    assert "StrictHostKeyChecking=accept-new" in argv
    assert f"UserKnownHostsFile={tmp_path / 'kh' / 'zero_known_hosts'}" in argv
    assert argv[-2] == "pi@zero2w.local"
    # Pi 4 열쇠는 표준 입력으로
    key = fake.remote("authorized_keys")["proc"].stdin_data
    assert key == b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample soundclock@pi4\n"
    # 파일은 tar 하나로
    blob = fake.remote("tar -C")["proc"].stdin_data
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        assert sorted(tar.getnames()) == sorted(FILES)
    # 설치: sudo 비밀번호도 표준 입력으로, 설치 스크립트에는 --yes --no-usb
    inst = fake.remote("install_zero.sh --yes")
    assert inst["proc"].stdin_data == b"ra'sp berry\n"
    assert 'SUDO_ASKPASS="$d/ap"' in inst["argv"][-1] and "--yes --no-usb" in inst["argv"][-1]
    assert "$ 짝 맺기 (코드 123456)" in texts(job) and "짝을 맺었어요" in texts(job)
    assert job.progress == 1.0


def test_ssh_install_with_key_only_uses_batch_mode(tmp_path, home):
    fake = FakeSsh()
    zero, job = make_install(tmp_path, home, fake, usb=True)
    assert job.wait(10)
    assert job.state == "done", texts(job)
    for c in fake.calls:
        assert "BatchMode=yes" in c["argv"] and "SOUNDCLOCK_SSH_PW" not in c["env"]
    inst = fake.remote("install_zero.sh --yes")
    assert inst["proc"].stdin_data is None and "SUDO_ASKPASS" not in inst["argv"][-1]
    assert inst["argv"][-1].endswith("--yes --usb </dev/null")
    assert not fake.askpass_seen


def test_ssh_install_when_already_paired_just_reconnects(tmp_path, home):
    fake = FakeSsh()
    zero, job = make_install(tmp_path, home, fake, paired=True)
    kicks = zero.kicks
    assert job.wait(10)
    assert job.state == "done" and job.paired
    assert zero.kicks == kicks + 1 and "이미 이 Pi 4와 짝이에요 · 곧 다시 붙어요" in texts(job)


def test_wrong_password_stops_with_a_hint(tmp_path, home):
    fake = FakeSsh(check=("denied", 255))
    zero, job = make_install(tmp_path, home, fake, password="nope")
    assert job.wait(10)
    assert job.state == "failed"
    assert "→ 이름이나 비밀번호가 틀렸어요" in texts(job)
    assert len(fake.calls) == 1 and not zero.paired                   # 연결 확인에서 멈춘다
    assert job.retry() is None and not job.retry_label


def test_changed_host_key_can_be_forgotten_and_retried(tmp_path, home):
    fake = FakeSsh(check=("keychanged", 255))
    zero, job = make_install(tmp_path, home, fake)
    assert job.wait(10)
    assert job.state == "failed" and job.key_changed
    assert job.retry_label == "예전 열쇠 잊고 다시"
    assert any(t.startswith("→ 제로의 SSH 열쇠가 바뀌었어요") for t in texts(job))
    again = job.retry()
    assert again is not None and again.forget
    assert again.wait(10)
    assert again.state == "done", texts(again)
    first = [c for c in fake.calls if c["argv"][0] == "ssh-keygen"][0]["argv"]
    assert first == ["ssh-keygen", "-R", "zero2w.local", "-f", str(tmp_path / "kh" / "zero_known_hosts")]


def test_wrong_code_and_missing_zero_end_the_pairing(tmp_path, home):
    fake = FakeSsh(code="654321")
    zero, job = make_install(tmp_path, home, fake)
    assert job.wait(10)
    assert job.state == "failed" and not zero.paired
    assert any("코드가 달라요" in t for t in texts(job))

    fake = FakeSsh()
    zero, job = make_install(tmp_path / "b", home, fake, found=[])
    assert job.wait(10)
    assert job.state == "failed"
    assert texts(job)[-1] == "→ 제로를 못 찾았어요. 제로 연결 → 찾기 · 짝 맺기에서 코드 123456"

    fake = FakeSsh(code="")
    zero, job = make_install(tmp_path / "c", home, fake)
    assert job.wait(10)
    assert job.state == "failed" and "짝 맺기 코드가 안 보여요" in texts(job)[-1]


def test_odd_address_or_missing_files_never_reach_ssh(tmp_path, home):
    for host in ("zero.local; rm -rf ~", "-oProxyCommand=sh", "", "a b"):
        fake = FakeSsh()
        zero = DemoZero(PairStore(tmp_path / f"z{len(host)}.json"), paired=False)
        job = SshInstall(zero, host, "pi", popen=fake, home=home, known_hosts=tmp_path / "kh")
        assert job.wait(5)
        assert job.state == "failed" and not fake.calls
        assert texts(job)[-1].startswith("→ 주소가 이상해요")
    fake = FakeSsh()
    job = SshInstall(None, "zero.local", "pi", popen=fake, home=home, known_hosts=tmp_path / "kh",
                     files_dir=tmp_path / "nothing")
    assert job.wait(5)
    assert job.state == "failed" and not fake.calls and "보낼 파일이 없어요" in texts(job)[-1]


def test_check_target_and_versions():
    for host in ("zero.local", "zero2w", "192.168.0.42", "fe80::1", "my-zero.lan"):
        assert check_target(host, "pi") == ""
    for host in ("-oProxyCommand=x", "zero local", "zero;ls", "$(id)", ""):
        assert check_target(host, "pi").startswith("주소가 이상해요")
    for user in ("Pi", "-l", "a b", "", "root;id"):
        assert check_target("zero.local", user).startswith("사용자 이름이 이상해요")
    assert newer("2.1", "2.0") and newer("10.0", "9.9") and newer("2.0", "1.x")
    assert not newer("2.0", "2.0") and not newer("", "1.0") and not newer("1.9", "2.0")


def test_bundled_agent_version_matches_its_self_test(tmp_path):
    out = subprocess.run([sys.executable, str(sshinstall.AGENT_FILE), "--self-test"], capture_output=True,
                         text=True, timeout=60).stdout.split()
    assert out[0] == "ok" and bundled_version() == out[1]
    assert bundled_version(tmp_path / "none.py") == ""
    with tarfile.open(fileobj=io.BytesIO(bundle(sshinstall.ZERO_DIR))) as tar:
        assert sorted(tar.getnames()) == sorted(FILES)
        assert all(m.mode == 0o755 for m in tar.getmembers())


def test_pi_pubkey_reads_or_makes_a_key(tmp_path, home):
    assert pi_pubkey(home=home) == (True, "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample soundclock@pi4")
    bare = tmp_path / "bare"
    assert pi_pubkey(home=bare, make=False) == (False, "이 Pi 4에 SSH 열쇠가 없어요")
    calls = []

    def keygen(argv, timeout=10.0):
        calls.append(argv)
        path = argv[argv.index("-f") + 1]
        with open(path, "w") as f:
            f.write("PRIVATE")
        with open(path + ".pub", "w") as f:
            f.write("ssh-ed25519 AAAAnew soundclock@pi4\n")
        return 0, "", ""
    assert pi_pubkey(keygen, home=bare) == (True, "ssh-ed25519 AAAAnew soundclock@pi4")
    assert calls[0][:6] == ["ssh-keygen", "-q", "-t", "ed25519", "-N", ""]
    assert (bare / ".ssh").stat().st_mode & 0o777 == 0o700
    ok, why = pi_pubkey(lambda argv, timeout=10.0: (1, "", "Saving key failed: disk full\n"), home=tmp_path / "x")
    assert not ok and why == "Saving key failed: disk full"
