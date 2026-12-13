"""명령 실행 도우미 (nmcli·ip·udisksctl·bluetoothctl)."""
from __future__ import annotations

import subprocess
from typing import Callable

Runner = Callable[[list, float], tuple]


def run_cmd(argv: list, timeout: float = 10.0) -> tuple:
    """(돌아온 코드, 출력, 오류 글). 명령이 없으면 127, 시간 초과는 124."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"{argv[0]}이(가) 없어요"
    except subprocess.TimeoutExpired:
        return 124, "", "시간이 너무 걸려요"
    except OSError as e:
        return 126, "", str(e)


def perm_error(err: str) -> bool:
    e = (err or "").lower()
    return "not authorized" in e or "permission" in e or "insufficient privileges" in e or "권한" in (err or "")


def run_priv(run: Runner, argv: list, timeout: float = 15.0) -> tuple:
    """그대로 해 보고, 권한이 없다고 하면 sudo -n으로 한 번 더 (비밀번호를 묻지 않는다)."""
    code, out, err = run(argv, timeout)
    if code != 0 and perm_error(err):
        code2, out2, err2 = run(["sudo", "-n"] + list(argv), timeout)
        if code2 == 0 or "password" not in (err2 or "").lower():
            return code2, out2, err2
    return code, out, err


def split_t(line: str) -> list:
    """nmcli -t 한 줄 → 칸들 (\\: 와 \\\\ 풀기)."""
    out, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def last_line(text: str, default: str) -> str:
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    if not lines:
        return default
    msg = lines[-1]
    for pre in ("Error: ", "오류: "):
        if msg.startswith(pre):
            msg = msg[len(pre):]
    return msg[:80]
