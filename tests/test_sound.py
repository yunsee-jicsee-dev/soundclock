"""2단계 B: 스피커, 박수, 비밀 박자, 멜로디, 모스, 자기 소리 무시, 소리 앱 화면."""
from types import SimpleNamespace

import numpy as np
import pytest

from soundclock.binds import BindEngine, parse_binds
from soundclock.config import Config, State, load_state
from soundclock.sound import morse, tones
from soundclock.sound.listen import SoundCommands
from soundclock.sound.melody import MelodyLine, NoteSegmenter, pitch_class
from soundclock.sound.onset import knock_match, knock_ratios
from soundclock.sound.out import IDLE_CLOSE_S, SoundOut

from test_lcd_edit import Rig

RATE = 48000
HOP = 1024
NOTE_HZ = {"C": 261.63, "D": 293.66, "E": 329.63, "F": 349.23, "G": 392.0, "A": 440.0, "B": 493.88}


# ── 스피커 ──

class FakeProc:
    def __init__(self, fail=False):
        self.data = bytearray()
        self.closed = False
        self.fail = fail
        self.stdin = self

    def write(self, b):
        if self.fail:
            raise BrokenPipeError("gone")
        self.data += b

    def flush(self):
        pass

    def close(self):
        self.closed = True

    def terminate(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_speaker_plays_and_stays_busy_for_tail():
    clk, procs = Clock(), []
    out = SoundOut(volume=0.5, spawn=lambda: procs.append(FakeProc()) or procs[-1], clock=clk)
    beep = tones.make("beep")
    out.play(beep)
    assert out.busy() and out.playing
    while out.step():
        pass
    assert len(procs) == 1 and len(procs[0].data) > 0
    assert np.abs(np.frombuffer(bytes(procs[0].data), np.float32)).max() <= 0.5 + 1e-6   # 음량
    assert not out.playing and out.busy()                # 꼬리 0.3초 동안은 아직 "내 소리"
    clk.t = beep.size / RATE + 0.31
    assert not out.busy()
    clk.t += IDLE_CLOSE_S + 0.1                          # 한참 조용하면 pacat을 닫는다
    out.step()
    assert procs[0].closed and out._proc is None


def test_speaker_without_pacat_drops_sound_and_does_not_block_mic():
    def boom():
        raise FileNotFoundError("pacat")
    out = SoundOut(spawn=boom, clock=Clock())
    out.play(tones.make("chime"))
    assert not out.step()
    assert "pacat" in out.error and not out.busy()
    out2 = SoundOut(spawn=lambda: FakeProc(fail=True), clock=Clock())
    out2.play(tones.make("click"))
    assert not out2.step() and not out2.busy()


def test_tones_all_kinds_are_short_and_clean():
    for k in tones.KINDS:
        x = tones.make(k)
        assert 0 < x.size <= RATE * 3 and np.abs(x).max() <= 1.0 and np.isfinite(x).all()


# ── 듣기: 가짜 마이크 ──

class Mic:
    """시각표대로 '딱' 소리(짧은 터짐)나 휘파람 프레임을 만들어 SoundCommands.step에 넣는다."""

    def __init__(self, listen):
        self.listen = listen
        self.t = 0.0
        self.rng = np.random.default_rng(1)

    def run(self, dur, bursts=(), voice=None, blocked=False, focus=None):
        """dur초 동안. bursts: 터짐 시각(절대), voice(t) → f0 또는 None."""
        n = int(dur * RATE / HOP)
        for _ in range(n):
            t0 = self.t
            x = self.rng.normal(0, 0.001, HOP)
            for b in bursts:
                i = int((b - t0) * RATE)
                if -480 < i < HOP:
                    seg = 0.4 * np.exp(-np.arange(480) / 60.0) * self.rng.choice([-1, 1], 480)
                    lo, hi = max(0, i), min(HOP, i + 480)
                    x[lo:hi] += seg[lo - i:hi - i]
            self.t += HOP / RATE
            f0 = voice(self.t) if voice else None
            if focus:
                self.listen.focus(focus, self.t)
            frame = SimpleNamespace(level_db=-40.0, voiced=f0 is not None, f0=f0, stale=False)
            self.listen.step(frame, x, self.t, blocked=blocked)


def make_listen(**kw):
    st = State.from_config(Config())
    fired = []
    lst = SoundCommands(st, fire=lambda trig: fired.append(trig) or 1, **kw)
    return st, lst, fired


def test_two_claps_fire_clap_2():
    st, lst, fired = make_listen()
    mic = Mic(lst)
    mic.run(2.0, bursts=[0.5, 0.9])
    assert fired == ["clap:2"]
    assert lst.last_clap[0] == 2 and len(lst.clap_marks) == 2


def test_claps_ignored_while_blocked_or_turned_off():
    st, lst, fired = make_listen()
    mic = Mic(lst)
    mic.run(2.0, bursts=[0.5, 0.9], blocked=True)        # 내 스피커 소리 / 다른 입력
    assert fired == []
    st.clap_on = False
    mic.run(2.0, bursts=[mic.t + 0.5, mic.t + 0.9])
    assert fired == [] and lst.last_clap[0] == 2         # 화면에는 보이지만 명령은 안 함


def test_knock_record_twice_then_match(tmp_path):
    saved = {}
    st, lst, fired = make_listen(on_save=lambda k, v: saved.update({k: v}))
    mic = Mic(lst)
    pattern = [0.0, 0.25, 0.5, 1.0]                      # 딱 딱 딱 — 딱

    def knock(at):
        mic.run(2.8, bursts=[mic.t + 0.3 + p for p in pattern])

    lst.start_knock(1)
    knock(0)
    assert lst.recording.stage == 2
    knock(0)
    assert lst.recording is None and saved["knocks"][1]["n"] == 4
    st.knocks = saved["knocks"]
    knock(0)
    assert fired[-1] == "knock:2" and lst.last_knock[0] == 2
    mic.run(2.8, bursts=[mic.t + 0.3 + p for p in (0.0, 0.7, 0.8, 1.0)])   # 다른 박자
    assert fired.count("knock:2") == 1 and lst.last_knock[0] == 0


def test_knock_mismatch_restarts_recording():
    st, lst, fired = make_listen()
    mic = Mic(lst)
    lst.start_knock(0)
    mic.run(2.8, bursts=[mic.t + 0.3 + p for p in (0, 0.25, 0.5, 1.0)])
    mic.run(2.8, bursts=[mic.t + 0.3 + p for p in (0, 0.7, 0.8, 1.0)])
    assert lst.recording.result == "mismatch" and lst.recording.stage == 1


def test_knock_ratio_helpers():
    r = knock_ratios([0, 0.25, 0.5, 1.0])
    assert r == [0.25, 0.25, 0.5]
    assert knock_match([0.27, 0.24, 0.49], r) and not knock_match([0.5, 0.25, 0.25], r)
    assert not knock_match(r[:2], r)


# ── 멜로디 ──

def whistle(notes, start, each=0.25, gap=0.1):
    def f(t):
        k = (t - start) / (each + gap)
        i = int(k)
        if t < start or i >= len(notes) or (k - i) * (each + gap) > each:
            return None
        return NOTE_HZ[notes[i]] * 2                     # 휘파람은 한 옥타브 위여도 같은 음
    return f


def test_note_segmenter_and_line():
    assert pitch_class(440.0) == 9 and pitch_class(452.0) is None
    seg, line = NoteSegmenter(), MelodyLine()
    got = []
    f = whistle(["C", "E", "G"], 0.1)
    for i in range(80):
        t = i * HOP / RATE
        n = seg.feed(f(t) is not None, f(t), t)
        if n:
            got.append(n)
            line.add(n, t)
    assert got == ["C", "E", "G"]
    assert line.match([("E", "G"), ("C", "E", "G")]) == ("C", "E", "G") and line.notes == []


def test_melody_fires_bind_trigger():
    st, lst, fired = make_listen(melodies=lambda: [("C", "E", "G")])
    mic = Mic(lst)
    mic.run(2.0, voice=whistle(["C", "E", "G"], 0.2))
    assert fired == ["melody:C E G"] and lst.last_melody[0] == ("C", "E", "G")
    mic.run(2.0, voice=whistle(["C", "E", "A"], mic.t + 0.2))
    assert fired == ["melody:C E G"]


def test_melody_learning_needs_same_tune_twice():
    st, lst, fired = make_listen()
    mic = Mic(lst)
    lst.start_learning()
    mic.run(2.6, voice=whistle(["G", "E", "C"], 0.2))
    assert lst.learning.stage == 2 and lst.learning.first == ("G", "E", "C")
    mic.run(2.6, voice=whistle(["G", "D", "C"], mic.t + 0.2))
    assert lst.learning.mismatch and lst.learning.stage == 1
    mic.run(2.6, voice=whistle(["G", "E", "C"], mic.t + 0.2))
    mic.run(2.6, voice=whistle(["G", "E", "C"], mic.t + 0.2))
    assert lst.learning.result == ("G", "E", "C")
    assert fired == []                                   # 배우는 동안은 아무것도 안 함


# ── 모스 ──

def morse_voice(text, start, wpm=12):
    steps = morse.timings(text, wpm)
    edges, t = [], start
    for on, d in steps:
        edges.append((t, t + d, on))
        t += d
    end = t

    def f(x):
        for a, b, on in edges:
            if a <= x < b:
                return 700.0 if on else None
        return None
    return f, end


def test_morse_word_fires_when_bound_and_types_letters():
    letters = []
    st, lst, fired = make_listen(morse_wanted=lambda: True, on_letter=letters.append)
    mic = Mic(lst)
    f, end = morse_voice("SOS", 0.3)
    mic.run(end + 2.5, voice=f)
    assert "".join(letters) == "SOS" and fired == ["morse:SOS"]


def test_morse_not_listened_unless_bound_or_focused():
    st, lst, fired = make_listen()
    mic = Mic(lst)
    f, end = morse_voice("OK", 0.3)
    mic.run(end + 2.5, voice=f)
    assert fired == []
    f, end = morse_voice("OK", mic.t + 0.3)
    mic.run(end - mic.t + 2.5, voice=f, focus="morse")
    assert fired == ["morse:OK"]


def test_morse_focus_mutes_claps():
    st, lst, fired = make_listen()
    mic = Mic(lst)
    mic.run(2.0, bursts=[0.5, 0.9], focus="morse")
    assert fired == []


def test_morse_timings_shape():
    s = morse.timings("E E", 12)
    unit = morse.wpm_unit(12)
    assert s[0] == (True, pytest.approx(unit))
    assert sum(d for on, d in s if not on) == pytest.approx(7 * unit)
    assert morse.timings("", 12) == [] and morse.timings("ㄱ", 12) == []
    audio = morse.morse_audio(morse.timings("SOS", 20))
    assert audio.size > 0 and np.abs(audio).max() <= 1.0


# ── 연결 엔진과 앱 ──

def test_sound_binds_parse_and_fire():
    warns = []
    raw = [{"when": "melody:도 미 솔", "do": "sound:chime"}, {"when": "knock:2", "do": "morse:OK"},
           {"when": "morse:SOS", "do": "notify:SOS!"}, {"when": "knock:5", "do": "sound:beep"}]
    binds = parse_binds(raw, "config", warns)
    assert [b.when.key for b in binds] == ["melody:C E G", "knock:2", "morse:SOS"]
    assert warns and "knock" in warns[0]
    done = []
    runner = SimpleNamespace(run=lambda a, src, now, allow_run=False: done.append((a, src)) or None)
    eng = BindEngine(runner, clock=lambda: 10.0)
    eng.set_binds(raw)
    assert eng.fire("melody:C E G") == 1 and done[-1][0].kind == "sound" and done[-1][1] == "melody"


def test_app_sound_and_morse_go_to_speaker(tmp_path):
    r = Rig(tmp_path)
    played = []
    r.app.speaker.play = played.append
    r.app._ui_cmd("sound:chime", r.t)
    assert len(played) == 1
    assert r.app.send_morse("SOS", r.t) is None and len(played) == 2
    assert r.app.send_morse("ㄱㄴ", r.t)                  # 보낼 글자 없음
    r.app.speaker.busy = lambda now=None: True
    assert r.app.sound_blocked(r.t)                      # 내 소리가 나는 동안 마이크 명령은 쉰다


def test_morse_to_pin_uses_sequencer(tmp_path):
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "led", "kind": "led", "pin": 17, "mode": "out", "label": "LED"}]
    st.morse_out = "led"
    r = Rig(tmp_path, st)
    assert r.app.send_morse("E", r.t) is None
    assert r.hub.sequencing("led")
    r.hub._tick_seqs(r.t + 0.01)
    assert r.hub.gpio.is_on("led")
    r.hub._tick_seqs(r.t + 5.0)
    assert not r.hub.gpio.is_on("led") and not r.hub.sequencing("led")


def test_sound_apps_open_and_render(tmp_path):
    r = Rig(tmp_path)
    for app in ("notes", "melody", "clap", "knock", "morse", "soundset"):
        r.press("open:" + app)
        r.render()
        assert r.top == app
        r.press("down", "up")
        r.render()
        r.press("left")
        r.render()


def test_melody_learn_to_bind_editor_saves_and_pops_two(tmp_path):
    r = Rig(tmp_path)
    r.press("open:melody")
    r.render()
    r.press("enter")                                     # + 새 멜로디 배우기
    assert type(r.screen()).__name__ == "MelodyLearn"
    assert r.app.listen.learning is not None
    r.app.listen.learning.result = ("C", "E", "G")
    r.render()
    r.t += 1.0
    r.render()
    assert type(r.screen()).__name__ == "BindEdit"
    r.render()
    r.press("enter")                                     # 기본 동작으로 저장
    assert r.top == "melody"
    assert r.state.binds and r.state.binds[0]["when"] == "melody:C E G"
    assert r.hub.binds.binds[0].when.key == "melody:C E G"
    assert load_state(r.path, Config()).binds[0]["when"] == "melody:C E G"


def test_knock_app_records_and_deletes(tmp_path):
    r = Rig(tmp_path)
    r.press("open:knock", "down", "enter")
    assert r.app.listen.recording is not None and r.app.listen.recording.slot == 1
    r.app.listen.cancel_knock()
    r.state.knocks = [None, {"n": 4, "ratios": [0.25, 0.25, 0.5]}, None]
    r.press("zero")
    assert r.state.knocks[1]
    r.press("zero")
    assert not r.state.knocks[1]


def test_morse_send_screen_and_sound_settings(tmp_path):
    r = Rig(tmp_path)
    played = []
    r.app.speaker.play = played.append
    r.press("open:morse")
    r.render()
    r.press("right")
    assert type(r.screen()).__name__ == "MorseSend"
    r.render()
    r.press("enter")                                     # SOS를 스피커로
    assert len(played) == 1
    r.press("open:soundset")
    r.render()
    r.press("left")                                      # 음량 60% → 50%, 바로 삐 소리
    assert r.state.volume == pytest.approx(0.5) and r.app.speaker.volume == pytest.approx(0.5)
    assert len(played) == 2
    r.press("down", "down", "right")                     # 박수 명령 끄기 (켜짐 → 꺼짐)
    r.press("enter")
    assert r.state.clap_on is False


def test_bind_editor_offers_sound_kinds(tmp_path):
    r = Rig(tmp_path)
    r.press("open:binds")
    r.render()
    r.press("enter")                                     # + 새 연결
    assert r.top == "bindedit"
    ed = r.screen()
    r.render()
    ed.values.update(wk="knock", knock="2", dk="sound", snd="chime")
    r.render()
    r.press("enter")
    assert r.state.binds[-1]["when"] == "knock:2" and r.state.binds[-1]["do"] == "sound:chime"
