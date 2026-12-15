"""공통 화면 조각 (4단계): 확인 창, 글자 넣기 칸, 숫자 코드 칸, 오래 걸리는 일(Job) 돌리기, 글 줄 나누기.

모두 LCD 키만으로 쓸 수 있다. 키보드가 붙어 있으면 글자 넣기 칸은 키보드를 "글자 입력 모드"로
바꿔 글자를 바로 친다 (그동안 어떤 키도 바탕 화면으로 나가지 않는다).
"""
from __future__ import annotations

import re
from dataclasses import replace

from ..net.jobs import Job
from ..net.text import msg
from ..render.pages import W, _faces, _text
from .base import Outcome, Screen, tr

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731

# ↑↓로 고르는 글자 (키보드 없이 GPIO 버튼만 있어도 넣을 수 있게)
CHARSET = ("abcdefghijklmnopqrstuvwxyz" "ABCDEFGHIJKLMNOPQRSTUVWXYZ" "0123456789"
           " !@#$%^&*()-_=+[]{};:'\",.<>/?\\|`~")
SPINNER = "|/-\\"


_CJK = re.compile(r"[⺀-〿㐀-䶿一-鿿豈-﫿＀-￯]")
_CLOSE = set("。，、；：！？」』）】》〉,.!?;:)]")     # 줄 첫머리에 오지 않게 앞 글자에 붙인다
_OPEN = set("「『（【《〈([")                       # 줄 끝에 남지 않게 뒤 글자에 붙인다


def _tokens(para: str) -> list[str]:
    """줄을 나눌 수 있는 조각: 낱말(빈칸으로 나뉨) · 빈칸 · 중국어 글자 하나하나."""
    raw: list[str] = []
    buf = ""
    for ch in para:
        if ch == " " or _CJK.match(ch):
            if buf:
                raw.append(buf)
                buf = ""
            raw.append(ch)
        else:
            buf += ch
    if buf:
        raw.append(buf)
    out: list[str] = []
    for t in raw:
        if out and t != " " and out[-1] != " " and (t[0] in _CLOSE or out[-1][-1] in _OPEN):
            out[-1] += t
        else:
            out.append(t)
    return out


def wrap(scr: Screen, text: str, width: int, small: bool = True) -> list[str]:
    """글을 width 픽셀 안에 들어가게 나눈다. 한국어·영어는 빈칸에서, 중국어는 글자 사이에서
    (。，」 같은 문장 부호는 줄 첫머리에 오지 않게). 한 줄보다 긴 낱말은 글자에서 자른다."""
    out: list[str] = []
    for para in str(text).split("\n"):
        line, space = "", False
        for tok in _tokens(para):
            if tok == " ":
                space = bool(line)
                continue
            cand = line + (" " if space else "") + tok
            space = False
            if scr.measure(cand, small) <= width:
                line = cand
                continue
            if line:
                out.append(line)
            line = ""
            for ch in tok:
                if line and scr.measure(line + ch, small) > width:
                    out.append(line)
                    line = ch
                else:
                    line += ch
        out.append(line)
    return out


def draw_lines(scr: Screen, fb, v, lines: list[str], y: int, color=None, small=True, step=12, x=6,
               max_lines: int = 99) -> int:
    """여러 줄을 그리고 다음 y를 돌려준다."""
    ui, sm = _faces(v.lang)
    for line in lines[:max_lines]:
        _text(scr.core, scr.fonts, fb, line, x, y, sm if small else ui, v.theme.fg if color is None else color)
        y += step
    return y


def draw_kv(scr: Screen, fb, v, rows: list[tuple[str, str]], y: int = 17, step: int = 13) -> int:
    """왼쪽 이름(흐리게) · 오른쪽 값 줄들."""
    _, small = _faces(v.lang)
    for k, val in rows:
        _text(scr.core, scr.fonts, fb, k, 6, y, small, v.theme.dim)
        _text(scr.core, scr.fonts, fb, str(val), 154, y, small, v.theme.fg, "right")
        y += step
    return y


# ── 오래 걸리는 일 ────────────────────────────────────────────────────

class JobHolder:
    """화면 하나가 일 하나를 백그라운드로 돌린다. 끝나면 done(ok, data, v) → Outcome(알림·이동)."""

    def __init__(self):
        self.job: Job | None = None
        self.label = ""
        self._done = None

    @property
    def busy(self) -> bool:
        return self.job is not None

    def start(self, fn, label: str, done=None) -> bool:
        """fn: () → (ok, data). 이미 하는 일이 있으면 False."""
        if self.job is not None:
            return False
        self.label = label
        self._done = done
        self.job = Job(fn)
        return True

    def poll(self, v) -> Outcome | None:
        j = self.job
        if j is None or not j.done:
            return None
        self.job = None
        done, self._done = self._done, None
        if done is None:
            return Outcome(toast=(self.label, msg(str(j.data if j.ok else j.error), v.lang)[:60]))
        return done(j.ok, j.data if j.ok else j.error, v)

    def draw(self, scr: Screen, fb, v, y: int = 100) -> None:
        if self.job is None or not self.label:          # 말 없는 일 = 몰래 새로 읽기 (표시 안 함)
            return
        _, small = _faces(v.lang)
        spin = SPINNER[int(v.now * 8) % len(SPINNER)]
        scr.core.fill_rect(fb, 0, y - 2, W, 15, v.theme.bg)
        scr.core.fill_rect(fb, 0, y - 2, W, 1, v.theme.dim)
        _text(scr.core, scr.fonts, fb, f"{spin} {self.label}", W // 2, y, small, v.theme.accent, "center")


def job_toast(title: str):
    """일이 끝나면 (title, 결과 말) 알림만 띄우는 done."""
    def done(ok, data, v):
        text = data if isinstance(data, str) else (KO_ZH(v.lang, "됐어요", "完成") if ok else tr(v.lang, "error"))
        return Outcome(toast=(title, msg(text, v.lang)[:60]))
    return done


# ── 확인 창 ───────────────────────────────────────────────────────────

class ConfirmScreen(Screen):
    """되돌리기 어려운 일 앞에서 한 번 묻는다. Enter = 예, ← 또는 Esc = 아니요."""
    app_id = "confirm"
    uses = frozenset({"enter", "left"})

    def __init__(self, core, fonts, svc, title: str, body: str, on_yes, yes: str = "", danger: bool = False):
        super().__init__(core, fonts, svc)
        self._title, self.body, self.on_yes, self.yes, self.danger = title, body, on_yes, yes, danger

    def title(self, lang):
        return self._title

    def hints(self, lang):
        return [("left", KO_ZH(lang, "아니요", "取消")), ("OK", self.yes or KO_ZH(lang, "예", "确定"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "left":
            return Outcome(pop=True)
        if base == "enter":
            out = self.on_yes(v) or Outcome()
            extra = out.pop if type(out.pop) is int else (1 if out.pop else 0)
            return replace(out, pop=1 + extra)
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        self.icon(fb, "info", 6, 18, t.accent if self.danger else t.fg)
        lines = wrap(self, self.body, 128)
        draw_lines(self, fb, v, lines, 18, x=24, max_lines=6, step=13)
        label = (self.yes or KO_ZH(v.lang, "예", "确定"))
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"Enter = {label}", f"Enter = {label}"), W // 2, 98, ui,
              t.accent if self.danger else t.fg, "center")


# ── 글자 넣기 ─────────────────────────────────────────────────────────

class TextEntry(Screen):
    """글자 한 줄 넣기 (Wi-Fi 비밀번호·이름). 키보드로 바로 치거나, ↑↓로 글자를 고르고 ←→로 옮긴다.

    Enter 끝, Backspace 앞 글자 지우기, Del 커서 글자 지우기, Esc 그만두기.
    secret이면 별표로 가리고, 방금 친 글자와 커서 글자만 보인다.
    """
    app_id = "textentry"
    uses = frozenset({"text", "up", "down", "left", "right", "enter", "del"})
    repeat = True
    SHOW_S = 1.2

    def __init__(self, core, fonts, svc, title: str, on_done, value: str = "", secret: bool = False,
                 min_len: int = 0, max_len: int = 63, note: str = ""):
        super().__init__(core, fonts, svc)
        self._title, self.on_done = title, on_done
        self.chars = list(value)[:max_len]
        self.cur = len(self.chars)
        self.secret, self.min_len, self.max_len, self.note = secret, min_len, max_len, note
        self.scroll = 0
        self._typed_at = -99.0
        self._typed_pos = -1

    @property
    def value(self) -> str:
        return "".join(self.chars)

    def title(self, lang):
        return self._title

    def corner(self, v):
        return f"{len(self.chars)}/{self.max_len}"

    def hints(self, lang):
        return [("ud", KO_ZH(lang, "글자", "字符")), ("lr", KO_ZH(lang, "칸", "移动")), ("OK", KO_ZH(lang, "끝", "完成"))]

    def _put(self, ch: str, now: float) -> None:
        if len(self.chars) >= self.max_len:
            return
        self.chars.insert(self.cur, ch)
        self._typed_pos, self._typed_at = self.cur, now
        self.cur += 1

    def key(self, cmd, v):
        base, _, arg = cmd.partition(":")
        if base == "char" and arg:
            self._put(arg[0], v.now)
            return None
        if base == "bksp":
            if self.cur > 0:
                self.cur -= 1
                del self.chars[self.cur]
            return None
        if base == "del":
            if self.cur < len(self.chars):
                del self.chars[self.cur]
            elif self.chars:
                self.chars.pop()
                self.cur = len(self.chars)
            return None
        if base == "left":
            self.cur = max(0, self.cur - 1)
            return None
        if base == "right":
            self.cur = min(len(self.chars), self.cur + 1)
            return None
        if base in ("up", "down"):
            step = 1 if base == "down" else -1
            if self.cur >= len(self.chars):           # 끝에서는 새 글자를 하나 만든다
                if len(self.chars) >= self.max_len:
                    return None
                self.chars.append("a" if step > 0 else "~")
                self._typed_pos, self._typed_at = self.cur, v.now
                return None
            ch = self.chars[self.cur]
            i = CHARSET.find(ch)
            self.chars[self.cur] = CHARSET[(i + step) % len(CHARSET)] if i >= 0 else CHARSET[0]
            self._typed_pos, self._typed_at = self.cur, v.now
            return None
        if base == "enter":
            if len(self.chars) < self.min_len:
                return Outcome(toast=(self._title, KO_ZH(v.lang, f"{self.min_len}자 이상 넣어 주세요",
                                                         f"至少 {self.min_len} 个字符")))
            out = self.on_done(self.value, v) or Outcome(pop=True)
            return out
        return None

    def _shown(self, now: float) -> list[str]:
        if not self.secret:
            return list(self.chars)
        out = []
        for i, ch in enumerate(self.chars):
            visible = i == self.cur or (i == self._typed_pos and now - self._typed_at < self.SHOW_S)
            out.append(ch if visible else "*")
        return out

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        shown = self._shown(v.now)
        box_x, box_w = 4, W - 8
        inner = box_w - 8
        if self.cur < self.scroll:
            self.scroll = self.cur
        while self.scroll < self.cur and self.measure("".join(shown[self.scroll:self.cur + 1])) > inner:
            self.scroll += 1
        self.core.fill_rect(fb, box_x, 34, box_w, 22, t.dim)
        self.core.fill_rect(fb, box_x + 1, 35, box_w - 2, 20, t.bg)
        x = box_x + 4
        cur_x = x
        for i in range(self.scroll, len(shown) + 1):
            if i == self.cur:
                cur_x = x
            if i == len(shown):
                break
            w = self.measure(shown[i])
            if x + w > box_x + box_w - 4:
                break
            _text(self.core, self.fonts, fb, shown[i], x, 39, ui, t.fg)
            x += w
        if int(v.now * 2) % 2 == 0 or v.now - self._typed_at < 0.5:
            self.core.fill_rect(fb, cur_x, 37, 1, 16, t.accent)
        if self.note:
            draw_lines(self, fb, v, wrap(self, self.note, 148), 17, t.dim, max_lines=1)
        tips = KO_ZH(v.lang, "키보드나 ↑↓로 글자 넣기", "键盘输入或 ↑↓ 选字")
        _text(self.core, self.fonts, fb, tips, W // 2, 62, small, t.dim, "center")
        tips2 = KO_ZH(v.lang, "Bksp·Del 지우기 · Esc 그만", "Bksp·Del 删除 · Esc 取消")
        _text(self.core, self.fonts, fb, tips2, W // 2, 76, small, t.dim, "center")
        if self.min_len and len(self.chars) < self.min_len:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"{self.min_len}자 이상", f"至少 {self.min_len} 个字符"),
                  W // 2, 94, small, t.accent, "center")


# ── 숫자 코드 (짝 맺기 6자리) ─────────────────────────────────────────

class CodeEntry(Screen):
    """숫자 칸 n개. 숫자 키로 바로 넣거나 ↑↓로 바꾸고 ←→로 옮긴다. 다 차면 Enter."""
    app_id = "codeentry"
    uses = frozenset({"text", "digits", "zero", "up", "down", "left", "right", "enter", "del"})
    repeat = True

    def __init__(self, core, fonts, svc, title: str, on_done, n: int = 6, note: str = ""):
        super().__init__(core, fonts, svc)
        self._title, self.on_done, self.n, self.note = title, on_done, n, note
        self.digits: list[int | None] = [None] * n
        self.cur = 0
        self.jobs = JobHolder()

    @property
    def code(self) -> str:
        return "".join(str(d) for d in self.digits if d is not None)

    @property
    def full(self) -> bool:
        return all(d is not None for d in self.digits)

    def title(self, lang):
        return self._title

    def hints(self, lang):
        return [("0~9", KO_ZH(lang, "숫자", "数字")), ("lr", KO_ZH(lang, "칸", "移动")), ("OK", KO_ZH(lang, "확인", "确认"))]

    def _type(self, d: int) -> None:
        self.digits[self.cur] = d
        self.cur = min(self.n - 1, self.cur + 1)

    def key(self, cmd, v):
        base, _, arg = cmd.partition(":")
        if self.jobs.busy:
            return None
        if base == "char" and arg[:1].isdigit():
            self._type(int(arg[0]))
            return None
        if base.startswith("page") and base[4:].isdigit():      # 숫자 키 1~9 = page0~page8
            self._type(int(base[4:]) + 1)
            return None
        if base == "zero":
            self._type(0)
            return None
        if base in ("bksp", "del"):
            if self.digits[self.cur] is None and self.cur > 0 and base == "bksp":
                self.cur -= 1
            self.digits[self.cur] = None
            return None
        if base == "left":
            if self.cur == 0:
                return Outcome(pop=True)
            self.cur -= 1
            return None
        if base == "right":
            self.cur = min(self.n - 1, self.cur + 1)
            return None
        if base in ("up", "down"):
            d = self.digits[self.cur]
            d = (0 if base == "up" else 9) if d is None else (d + (1 if base == "up" else -1)) % 10
            self.digits[self.cur] = d
            return None
        if base == "enter":
            if not self.full:
                return Outcome(toast=(self._title, KO_ZH(v.lang, f"숫자 {self.n}자리를 다 넣어 주세요",
                                                         f"请输入全部 {self.n} 位数字")))
            return self.on_done(self.code, v)
        return None

    def tick(self, dt, v):
        out = self.jobs.poll(v)
        if out is not None:
            self.pending = out

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        if self.note:
            draw_lines(self, fb, v, wrap(self, self.note, 148), 17, t.dim, max_lines=2)
        bw, gap = 20, 4
        x0 = (W - (self.n * bw + (self.n - 1) * gap)) // 2
        y = 46
        for i, d in enumerate(self.digits):
            x = x0 + i * (bw + gap)
            sel = i == self.cur
            self.core.fill_rect(fb, x, y, bw, 28, t.accent if sel else t.dim)
            self.core.fill_rect(fb, x + 1, y + 1, bw - 2, 26, t.bg)
            if d is not None:
                _text(self.core, self.fonts, fb, str(d), x + bw // 2, y + 3, ("nixie", 22), t.fg, "center")
            if sel:
                self.core.fill_rect(fb, x + 3, y + 24, bw - 6, 2, t.accent)
        self.jobs.draw(self, fb, v)
