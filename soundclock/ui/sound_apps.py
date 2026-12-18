"""소리 명령 앱 (2단계 B): 음 명령표, 멜로디 명령(배우기), 박수, 비밀 박자(녹음), 모스(듣기·보내기), 소리 설정.

모두 LCD 화면과 키만으로 쓴다. 저장할 것은 SettingsChange로 돌려준다 (App이 상태 파일에 쓴다).
"""
from __future__ import annotations

from ..binds import NOTE_NATURALS, note_text, when_text
from ..render.pages import W, _faces, _text
from ..sound.listen import MAX_KNOCKS
from .base import ListView, Outcome, Row, Screen, tr
from .form import Field, FormScreen, cannot_delete, delete_via

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def _setting(key, value):
    from ..render.screen import SettingsChange
    return SettingsChange(key, value)


def _ago(now: float, t: float, lang: str) -> str:
    s = max(0, int(now - t))
    if s < 60:
        return KO_ZH(lang, f"{s}초 전", f"{s} 秒前")
    if s < 3600:
        return KO_ZH(lang, f"{s // 60}분 전", f"{s // 60} 分前")
    return KO_ZH(lang, f"{s // 3600}시간 전", f"{s // 3600} 小时前")


class SoundScreen(Screen):
    @property
    def hub(self):
        return self.svc.hub if self.svc is not None else None

    @property
    def listen(self):
        return self.svc.listen if self.svc is not None else None

    def binds_of(self, kind: str) -> list:
        return [b for b in self.hub.binds.binds if b.when.kind == kind] if self.hub else []

    def pin_title(self, name: str) -> str:
        spec = self.hub.gpio.spec(name) if self.hub else None
        return spec.title if spec else name

    def scene_title(self, name: str) -> str:
        sc = self.hub.scenes.scenes.get(name) if self.hub else None
        return sc.title if sc else name


# ── 음 명령표 ─────────────────────────────────────────────────────────

class NotesApp(SoundScreen):
    """도~시 → 함수키와 연결. 지금 들리는 음과 유지 막대. Enter 소리 명령 켜기/끄기."""
    app_id = "notes"
    uses = frozenset({"enter", "up", "down"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView(visible=4, y0=46, row_h=17)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "toggle")), ("ud", KO_ZH(lang, "넘기기", "翻看"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(NOTE_NATURALS))
            return None
        if base == "enter":
            on = not v.state.notes_enabled
            return Outcome(setting=_setting("notes_enabled", on),
                           toast=(self.title(v.lang), KO_ZH(v.lang, "켜짐" if on else "꺼짐", "开" if on else "关")))
        return None

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        on = v.state.notes_enabled and v.state.source == "mic"
        note = v.frame.note if v.frame is not None else None
        big = note_text(note.letter, v.lang) if note is not None else "—"
        _text(self.core, self.fonts, fb, big, 8, 16, ui, t.accent if note else t.dim)
        if note is not None:
            _text(self.core, self.fonts, fb, f"{note.name} {note.cents:+d}¢", 60, 19, small, t.fg)
        state = KO_ZH(v.lang, "켜짐", "开") if on else KO_ZH(v.lang, "꺼짐", "关")
        _text(self.core, self.fonts, fb, state, 154, 19, small, t.accent if on else t.dim, "right")
        self.core.fill_rect(fb, 8, 36, 144, 5, t.dim)
        w = int(144 * max(0.0, min(1.0, v.hold_progress)))
        if w:
            self.core.fill_rect(fb, 8, 36, w, 5, t.fg)
        keys = self.svc.cfg.notes.keys if self.svc and self.svc.cfg else {}
        rows = []
        for n in NOTE_NATURALS:
            key = keys.get(n, "")
            nb = len([b for b in self.binds_of("note") if b.when.arg == n])
            right = (key if key and key != "none" else "") + (f" +{nb}" if nb else "")
            rows.append(Row(note_text(n, v.lang), right, icon="note", dim=not on))
        self.list.draw(self.core, self.fonts, fb, rows, v)


# ── 멜로디 명령 ───────────────────────────────────────────────────────

def heard_notes(listen, now: float, window: float = 3.0) -> list:
    """최근 window초 안에 들은 음 (오래된 것부터)."""
    if listen is None:
        return []
    return [n for n, ts in list(listen.recent) if now - ts < window]   # 분석 스레드가 채운다: 복사 먼저


class MelodyApp(SoundScreen):
    """배운 멜로디(연결) 목록 + "새 멜로디 배우기". 위에 방금 들은 음 줄."""
    app_id = "melody"
    uses = frozenset({"up", "down", "enter", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.list = ListView(visible=5, y0=31)

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "고치기", "编辑"))]

    def key(self, cmd, v):
        mel = self.binds_of("melody")
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            self.list.move(-1 if base == "up" else 1, len(mel) + 1)
            return None
        self.list.clamp(len(mel) + 1)
        if base == "del" and self.list.sel < len(mel):
            b = mel[self.list.sel]
            if b.origin != "lcd":
                return cannot_delete(v.lang)
            from .edit_apps import BindEdit
            return delete_via(BindEdit(self.core, self.fonts, self.svc, b.index), v)
        if base != "enter":
            return None
        if self.list.sel >= len(mel):
            if self.hub is None:
                return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "GPIO 묶음이 없어요", "没有 GPIO 服务")))
            return Outcome(push=MelodyLearn(self.core, self.fonts, self.svc))
        b = mel[self.list.sel]
        if b.origin != "lcd":
            return Outcome(toast=(self.title(v.lang), KO_ZH(v.lang, "config.toml 연결이라 보기만 해요",
                                                                 "config.toml 的绑定只能查看")))
        from .edit_apps import BindEdit
        return Outcome(push=BindEdit(self.core, self.fonts, self.svc, b.index))

    def tick(self, dt, v):
        self.list.tick(dt)

    def render(self, fb, v):
        t = v.theme
        _, small = _faces(v.lang)
        heard = heard_notes(self.listen, v.now)
        line = " ".join(note_text(n, v.lang) for n in heard[-6:]) or KO_ZH(v.lang, "휘파람으로 짧게 2~5음", "用口哨吹 2~5 个短音")
        _text(self.core, self.fonts, fb, line, W // 2, 16, small, t.accent if heard else t.dim, "center")
        from ..binds import action_text
        rows = []
        for b in self.binds_of("melody"):
            right = action_text(b.actions[0], v.lang, self.pin_title, self.scene_title) if b.actions else ""
            rows.append(Row(when_text(b.when, v.lang), right, icon="melody", dim=not b.enabled))
        rows.append(Row(KO_ZH(v.lang, "+ 새 멜로디 배우기", "+ 学习新旋律"), icon="melody"))
        self.list.draw(self.core, self.fonts, fb, rows, v)


class MelodyLearn(SoundScreen):
    """휘파람 2~5음 → 한 번 더 → 같으면 연결 편집기(무엇을 할지)로."""
    app_id = "melody"

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.started = False

    def title(self, lang):
        return KO_ZH(lang, "멜로디 배우기", "学习旋律")

    def hints(self, lang):
        return [("left", KO_ZH(lang, "그만", "取消")), ("OK", KO_ZH(lang, "처음부터", "重来"))]

    uses = frozenset({"enter"})

    def key(self, cmd, v):
        if cmd.split(":")[0] == "enter" and self.listen is not None:
            self.listen.start_learning()
        return None

    def tick(self, dt, v):
        lrn = self.listen.learning if self.listen else None
        if lrn is not None and lrn.result and self._next is None:
            from .edit_apps import BindEdit
            ed = BindEdit(self.core, self.fonts, self.svc, None, pop_n=2)
            ed.values.update(wk="melody", melody=" ".join(lrn.result))
            self.listen.cancel_learning()
            self._next = ed
            self.pending = Outcome(push=ed)

    _next = None

    def on_show(self, v):
        """처음 열 때와, 연결 편집기에서 그냥 나왔을 때 다시 듣기 시작."""
        if self.listen is not None and (not self.started or self._next is not None):
            self.listen.start_learning()
            self.started = True
            self._next = None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        lrn = self.listen.learning if self.listen else None
        if lrn is None:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "듣고 있지 않아요", "未在聆听"), W // 2, 50, ui, t.dim, "center")
            return
        step = KO_ZH(v.lang, f"{lrn.stage}/2 · 휘파람 2~5음", f"{lrn.stage}/2 · 吹 2~5 个音")
        _text(self.core, self.fonts, fb, step, W // 2, 18, small, t.fg, "center")
        shown = lrn.notes
        x0 = W // 2 - (len(shown) * 26) // 2
        for i, n in enumerate(shown):
            self.core.fill_rect(fb, x0 + i * 26, 40, 22, 22, t.fg)
            _text(self.core, self.fonts, fb, note_text(n, v.lang), x0 + i * 26 + 11, 43, ui, t.bg, "center")
        if not shown:
            _text(self.core, self.fonts, fb, "♪ ♪ ♪", W // 2, 42, ui, t.dim, "center")
        if lrn.stage == 2:
            first = " ".join(note_text(n, v.lang) for n in lrn.first)
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"한 번 더: {first}", f"再来一次：{first}"), W // 2, 72,
                  small, t.accent, "center")
        elif lrn.mismatch:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "두 번이 달라요. 처음부터", "两次不同，重新开始"), W // 2, 72,
                  small, t.accent, "center")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "음마다 짧게, 끝나면 1초 쉬기", "每个音要短，结束后停 1 秒"),
              W // 2, 92, small, t.dim, "center")


# ── 박수 ──────────────────────────────────────────────────────────────

class ClapApp(SoundScreen):
    """소리 크기 곡선과 박수 표시. ↑↓ 감도, Enter 박수 명령 켜기/끄기."""
    app_id = "clap"
    uses = frozenset({"up", "down", "enter"})
    repeat = True

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", tr(lang, "toggle")), ("ud", KO_ZH(lang, "감도", "灵敏度"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base in ("up", "down"):
            # 감도가 높다 = 기준(dB)이 낮다
            db = max(8.0, min(24.0, v.state.clap_db + (-1.0 if base == "up" else 1.0)))
            return Outcome(setting=_setting("clap_db", db))
        if base == "enter":
            on = not v.state.clap_on
            return Outcome(setting=_setting("clap_on", on),
                           toast=(self.title(v.lang), KO_ZH(v.lang, "켜짐" if on else "꺼짐", "开" if on else "关")))
        return None

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        lst = self.listen
        x0, y0, w, h = 6, 18, 148, 54
        self.core.fill_rect(fb, x0, y0 + h, w, 1, t.dim)
        if lst is not None:
            pts = [p for p in lst.levels if v.now - p[0] <= 3.0]
            prev = None
            for ts, db in pts:
                x = x0 + int((1.0 - (v.now - ts) / 3.0) * (w - 1))
                y = y0 + h - int(max(0.0, min(1.0, (db + 70.0) / 70.0)) * h)
                if prev is not None:
                    self.core.line(fb, prev[0], prev[1], x, y, t.fg)
                prev = (x, y)
            for ts in lst.clap_marks:
                if v.now - ts <= 3.0:
                    x = x0 + int((1.0 - (v.now - ts) / 3.0) * (w - 1))
                    self.core.fill_rect(fb, x - 1, y0, 3, 4, t.accent)
        sens = int(round(32 - v.state.clap_db))             # 8dB → 24, 24dB → 8 (클수록 예민)
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"감도 {sens}", f"灵敏度 {sens}"), 6, 78, small, t.fg)
        on = v.state.clap_on
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "켜짐", "开") if on else KO_ZH(v.lang, "꺼짐", "关"), 154, 78,
              small, t.accent if on else t.dim, "right")
        last = lst.last_clap if lst else None
        if last is not None:
            text = KO_ZH(v.lang, f"박수 {last[0]}번 · {_ago(v.now, last[1], v.lang)}",
                         f"拍手 {last[0]} 次 · {_ago(v.now, last[1], v.lang)}")
        else:
            text = KO_ZH(v.lang, "두 번이나 세 번 쳐 보세요", "拍两下或三下试试")
        _text(self.core, self.fonts, fb, text, W // 2, 94, ui if last else small, t.accent if last else t.dim, "center")


# ── 비밀 박자 ─────────────────────────────────────────────────────────

def _draw_pattern(core, fb, ratios, x, y, w, color, dot=3):
    pos = [0.0]
    for r in ratios:
        pos.append(pos[-1] + r)
    for p in pos:
        core.fill_rect(fb, x + int(p * (w - dot)), y, dot, dot, color)


class KnockApp(SoundScreen):
    """비밀 박자 3칸. ↑↓ 칸, Enter 새로 녹음(4~10번 두드리고 한 번 더), 0 두 번 지우기."""
    app_id = "knock"
    uses = frozenset({"up", "down", "enter", "zero", "del"})
    repeat = True

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc)
        self.sel = 0
        self._delete_at = None

    def hints(self, lang):
        rec = self.listen.recording if self.listen else None
        if rec is not None:
            return [("left", KO_ZH(lang, "그만", "取消"))]
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "녹음", "录制")), ("0", KO_ZH(lang, "지우기", "删除"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        lst = self.listen
        if lst is None:
            return None
        if lst.recording is not None:
            return None
        if base in ("up", "down"):
            self.sel = (self.sel + (-1 if base == "up" else 1)) % MAX_KNOCKS
            self._delete_at = None
        elif base == "enter":
            lst.start_knock(self.sel)
        elif base in ("zero", "del"):
            knocks = lst.knocks()
            if self.sel >= len(knocks) or not knocks[self.sel]:
                return None
            if base == "del" or (self._delete_at is not None and v.now - self._delete_at <= 3.0):
                self._delete_at = None
                knocks[self.sel] = None
                return Outcome(setting=_setting("knocks", knocks),
                               toast=(self.title(v.lang), KO_ZH(v.lang, f"{self.sel + 1}번을 지웠어요", f"已删除 {self.sel + 1}")))
            self._delete_at = v.now
            return Outcome(toast=(KO_ZH(v.lang, "지우기", "删除"), KO_ZH(v.lang, "0을 한 번 더 누르면 지워요",
                                                                      "再按一次 0 删除")))
        return None

    def on_show(self, v):
        pass

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        lst = self.listen
        if lst is None:
            return
        knocks = lst.knocks()
        rec = lst.recording
        for i in range(MAX_KNOCKS):
            y = 16 + i * 22
            sel = i == self.sel
            k = knocks[i] if i < len(knocks) else None
            if sel:
                self.core.fill_rect(fb, 2, y, 156, 20, t.fg)
            col = t.bg if sel else t.fg
            _text(self.core, self.fonts, fb, str(i + 1), 8, y + 3, ui, col)
            if k:
                _draw_pattern(self.core, fb, k["ratios"], 26, y + 8, 100, col)
                _text(self.core, self.fonts, fb, KO_ZH(v.lang, f"{k['n']}번", f"{k['n']}下"), 152, y + 4, small,
                      col, "right")
            else:
                _text(self.core, self.fonts, fb, KO_ZH(v.lang, "비어 있음", "空"), 26, y + 4, small,
                      t.bg if sel else t.dim)
        y = 86
        if rec is not None:
            msg = KO_ZH(v.lang, f"두드리세요 {rec.stage}/2 (4~10번)", f"请敲击 {rec.stage}/2 (4~10 下)")
            if rec.result == "mismatch":
                msg = KO_ZH(v.lang, "두 번이 달라요. 다시 1/2", "两次不同，重来 1/2")
            _text(self.core, self.fonts, fb, msg, W // 2, y, small, t.accent, "center")
            line = rec.line
            if len(line) >= 2:
                span = max(1e-6, line[-1] - line[0])
                _draw_pattern(self.core, fb, [(b - a) / span for a, b in zip(line, line[1:])], 26, y + 16, 108, t.fg)
            return
        last = lst.last_knock
        if last is not None and last[1] > 0:
            text = (KO_ZH(v.lang, f"맞음: {last[0]}번 · {_ago(v.now, last[1], v.lang)}",
                          f"正确：{last[0]} · {_ago(v.now, last[1], v.lang)}") if last[0]
                    else KO_ZH(v.lang, f"틀림 · {_ago(v.now, last[1], v.lang)}", f"不对 · {_ago(v.now, last[1], v.lang)}"))
            _text(self.core, self.fonts, fb, text, W // 2, y + 6, small, t.accent if last[0] else t.dim, "center")
        else:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "책상을 두드려 암호를 만들어요", "敲桌子做暗号"), W // 2, y + 6,
                  small, t.dim, "center")


# ── 모스 부호 ─────────────────────────────────────────────────────────

class MorseApp(SoundScreen):
    """받은 글자 흐름, 지금 점·선, 속도. Enter 지우기, → 보내기. 열려 있는 동안 다른 소리 명령은 쉰다."""
    app_id = "morse"
    uses = frozenset({"enter", "right"})

    def hints(self, lang):
        return [("left", tr(lang, "back")), ("OK", KO_ZH(lang, "지우기", "清除")), ("right", KO_ZH(lang, "보내기", "发送"))]

    def key(self, cmd, v):
        base = cmd.split(":")[0]
        if base == "enter" and self.listen is not None:
            self.listen.morse.clear_text()
        elif base == "right":
            return Outcome(push=MorseSend(self.core, self.fonts, self.svc))
        return None

    def tick(self, dt, v):
        if self.listen is not None:
            self.listen.focus("morse", v.now)

    def render(self, fb, v):
        t = v.theme
        ui, small = _faces(v.lang)
        lst = self.listen
        if lst is None:
            return
        m = lst.morse
        text = m.text[-26:]
        lines = [text[i:i + 13] for i in range(0, len(text), 13)] or [""]
        for i, ln in enumerate(lines[-2:]):
            _text(self.core, self.fonts, fb, ln, 6, 18 + i * 20, ui, t.fg)
        sym = m.symbols
        x = 8
        for c in sym:
            w = 4 if c == "." else 14
            self.core.fill_rect(fb, x, 66, w, 4, t.accent)
            x += w + 4
        on = v.frame is not None and v.frame.voiced
        self.core.fill_rect(fb, 146, 64, 8, 8, t.accent if on else t.dim)
        _text(self.core, self.fonts, fb, f"{m.wpm:.0f} WPM", 6, 84, small, t.dim)
        if lst.blocked:
            _text(self.core, self.fonts, fb, KO_ZH(v.lang, "쉬는 중", "暂停"), 154, 84, small, t.accent, "right")
        _text(self.core, self.fonts, fb, KO_ZH(v.lang, "휘파람: 짧게=점 길게=선", "口哨：短=点 长=划"), W // 2, 100, small,
              t.dim, "center")


MORSE_WORDS = ("SOS", "OK", "HELLO", "HI", "YES", "NO", "TIME")


class MorseSend(FormScreen):
    app_id = "morse"

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {"word": "SOS"})

    def title(self, lang):
        return KO_ZH(lang, "모스 보내기", "发送摩尔斯")

    def hints(self, lang):
        return [("ud", tr(lang, "field")), ("lr", tr(lang, "value")), ("OK", KO_ZH(lang, "보내기", "发送"))]

    def on_show(self, v):
        if "out" not in self.values:
            self.values.update(out=v.state.morse_out, wpm=v.state.morse_wpm)

    def fields(self, lang):
        hub = self.svc.hub if self.svc else None
        outs = [("speaker", KO_ZH(lang, "스피커", "扬声器"))]
        if hub is not None:
            outs += [(n, hub.gpio.spec(n).title) for n in hub.gpio.names
                     if hub.gpio.spec(n).mode in ("out", "pwm", "buzzer")]
        words = [(w, KO_ZH(lang, "지금 시각", "现在时间") if w == "TIME" else w) for w in MORSE_WORDS]
        return [Field("word", KO_ZH(lang, "글자", "内容"), words),
                Field("out", KO_ZH(lang, "출력", "输出"), outs),
                Field("wpm", KO_ZH(lang, "속도", "速度"), [(n, f"{n} WPM") for n in range(5, 26)])]

    def save(self, v):
        self.current_fields(v.lang)
        word = self.values["word"]
        if word == "TIME":
            word = v.wall.strftime("%H %M")
        out = []
        if self.values["out"] != v.state.morse_out:
            out.append(_setting("morse_out", self.values["out"]))
        if self.values["wpm"] != v.state.morse_wpm:
            out.append(_setting("morse_wpm", self.values["wpm"]))
        # 설정을 먼저 저장하고 나서 보낸다 (App이 순서대로 적용)
        return Outcome(setting=out or None, ui=f"morse:{word}",
                       toast=(self.title(v.lang), word))


# ── 소리 설정 ─────────────────────────────────────────────────────────

class SoundSettings(FormScreen):
    """설정 → 소리 설정: 스피커 음량, 소리 명령, 박수, 비밀 박자 감도, 모스."""
    app_id = "soundset"
    METERS = ("volume", "clap_db", "knock_db", "morse_wpm")

    def __init__(self, core, fonts, svc):
        super().__init__(core, fonts, svc, {})
        self._loaded = False

    KEYS = ("volume", "notes_enabled", "clap_on", "clap_db", "knock_db", "morse_wpm", "morse_type")

    def _load(self, v):
        self.values = {k: getattr(v.state, k) for k in self.KEYS}
        self._loaded = True

    def on_show(self, v):
        self._load(v)

    def key(self, cmd, v):
        if not self._loaded:
            self._load(v)
        out = super().key(cmd, v)
        if cmd.split(":")[0] in ("left", "right") and self.values.get("volume") != v.state.volume:
            # 음량은 바로 들려준다
            return Outcome(setting=_setting("volume", self.values["volume"]), ui="sound:beep")
        return out

    def render(self, fb, v):
        if not self._loaded:
            self._load(v)
        super().render(fb, v)

    def fields(self, lang):
        onoff = [(True, KO_ZH(lang, "켜짐", "开")), (False, KO_ZH(lang, "꺼짐", "关"))]
        return [Field("volume", KO_ZH(lang, "스피커 음량", "扬声器音量"), [(n / 10, f"{n * 10}%") for n in range(0, 11)]),
                Field("notes_enabled", KO_ZH(lang, "음 명령", "音符命令"), onoff),
                Field("clap_on", KO_ZH(lang, "박수 명령", "拍手命令"), onoff),
                Field("clap_db", KO_ZH(lang, "박수 감도", "拍手灵敏度"), [(float(d), str(int(32 - d))) for d in range(24, 7, -1)]),
                Field("knock_db", KO_ZH(lang, "두드림 감도", "敲击灵敏度"), [(float(d), str(int(32 - d))) for d in range(24, 7, -1)]),
                Field("morse_wpm", KO_ZH(lang, "모스 속도", "摩尔斯速度"),       # 중국어 이름이 길어 값은 붙여 쓴다
                      [(n, KO_ZH(lang, f"{n} WPM", f"{n}WPM")) for n in range(5, 26)]),
                Field("morse_type", KO_ZH(lang, "모스 타이핑", "摩尔斯打字"), onoff)]

    def save(self, v):
        out = [_setting(k, self.values[k]) for k in self.KEYS if self.values.get(k) != getattr(v.state, k)]
        return Outcome(pop=True, setting=out or None,
                       toast=(self.title(v.lang), KO_ZH(v.lang, "저장했어요", "已保存") if out else
                              KO_ZH(v.lang, "바뀐 것이 없어요", "没有变化")))


FACTORIES = {
    "notes": NotesApp, "melody": MelodyApp, "clap": ClapApp, "knock": KnockApp, "morse": MorseApp,
    "soundset": SoundSettings,
}
