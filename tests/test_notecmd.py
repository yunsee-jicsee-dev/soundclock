from conftest import make_frame
from soundclock.config import NotesConfig
from soundclock.notecmd import NoteCommandTracker


def run(tr, hz_at, t_end, enabled=True):
    out, t = [], 0.0
    while t <= t_end + 1e-9:
        hz = hz_at(t)
        trg = tr.update(make_frame(hz, t, voiced=hz is not None), t, enabled)
        if trg:
            out.append((round(t, 3), trg))
        t += 0.02
    return out


def test_hold_triggers_once():
    out = run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5, 1.2)
    assert len(out) == 1 and 0.5 <= out[0][0] <= 0.54
    trg = out[0][1]
    assert (trg.key, trg.solfege, trg.note_name, trg.letter) == ("F13", "도", "C6", "C")
    assert abs(trg.hz - 1046.5) < 1e-9


def test_sharp_and_out_of_tolerance_ignored():
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 554.37, 1.0) == []        # C#5
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 523.25 * 2 ** (40 / 1200), 1.0) == []


def test_gap_tolerance():
    ok = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.20 < t < 0.25 else 1046.5, 0.8)
    assert len(ok) == 1
    reset = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.20 < t < 0.29 else 1046.5, 1.0)
    assert len(reset) == 1 and 0.79 <= reset[0][0] <= 0.83   # 0.30부터 다시 0.5초


def test_glide_never_triggers():
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 440 * 2 ** (3 * t / 12), 3.0) == []


def test_rearm_and_cooldown():
    held = run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5, 3.0)
    assert len(held) == 1
    short = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.6 < t < 0.7 else 1046.5, 1.5)
    assert len(short) == 1                                   # 0.1초 끊김 < 0.15 재무장
    long_ = run(NoteCommandTracker(NotesConfig()), lambda t: None if 0.6 < t < 0.8 else 1046.5, 1.8)
    assert len(long_) == 2                                   # 0.16초 끊김 ≥ 0.15 → 재무장
    other = run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5 if t < 0.55 else 587.33, 1.8)
    assert [k.key for _, k in other] == ["F13", "F14"] and other[1][0] >= 1.5   # 대기 1.0초


def test_disabled_and_custom_keys():
    assert run(NoteCommandTracker(NotesConfig()), lambda t: 1046.5, 1.0, enabled=False) == []
    cfg = NotesConfig(keys={**NotesConfig().keys, "C": "F19"})
    assert run(NoteCommandTracker(cfg), lambda t: 1046.5, 0.6)[0][1].key == "F19"


def test_hold_progress():
    tr = NoteCommandTracker(NotesConfig())
    run(tr, lambda t: 1046.5, 0.24)
    assert 0.45 <= tr.hold_progress <= 0.52


def test_disabling_mid_hold_resets_progress():
    tr = NoteCommandTracker(NotesConfig())
    run(tr, lambda t: 1046.5, 0.3)
    tr.update(make_frame(1046.5, 0.32), 0.32, enabled=False)
    assert tr.hold_progress == 0.0
