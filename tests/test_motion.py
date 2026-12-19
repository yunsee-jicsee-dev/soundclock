"""부드러운 움직임 (스프링)."""
import pytest

from soundclock.ui.motion import GENTLE, QUICK, SNAPPY, Spring, smoothstep


def run(s: Spring, seconds: float, dt: float = 1 / 30) -> list[float]:
    out = []
    for _ in range(int(round(seconds / dt))):
        out.append(s.step(dt))
    return out


def test_spring_reaches_the_target_exactly_and_rests():
    s = Spring(0.0)
    s.set(1.0)
    path = run(s, 0.5)
    assert 0.0 < path[0] < 0.3                      # 첫 프레임은 조금만 (부드럽게 출발)
    assert all(b >= a for a, b in zip(path, path[1:]))
    assert s.value == 1.0 and s.settled              # 끝에서는 딱 맞춘다 (화면이 같은 그림)


def test_spring_path_does_not_depend_on_the_frame_rate():
    a, b, c = Spring(0.0), Spring(0.0), Spring(0.0)
    for s in (a, b, c):
        s.set(3.0)
    a.step(0.1)
    for _ in range(10):
        b.step(0.01)
    run(c, 0.1, dt=1 / 60)
    assert a.value == pytest.approx(b.value, abs=1e-9) == pytest.approx(c.value, abs=1e-6)
    assert a.v == pytest.approx(b.v, abs=1e-6)


def test_new_target_keeps_the_speed_so_quick_presses_stay_smooth():
    s = Spring(0.0)
    s.set(1.0)
    run(s, 0.05)
    x0, v0 = s.value, s.v
    assert v0 > 0
    s.set(2.0)                                       # 키를 한 번 더 (아직 가는 중)
    assert s.v == v0                                 # 속도가 끊기지 않는다
    x1 = s.step(1 / 60)
    assert x1 > x0 and s.v > 0


def test_critical_damping_never_overshoots_and_low_damping_bounces_a_little():
    s = Spring(0.0, omega=QUICK)
    s.set(1.0)
    assert max(run(s, 1.0, dt=1 / 120)) <= 1.0
    b = Spring(0.0, omega=SNAPPY, damping=0.72)
    b.set(1.0)
    path = run(b, 1.0, dt=1 / 120)
    assert 1.0 < max(path) < 1.1 and b.value == 1.0


def test_jump_nudge_and_zero_dt():
    s = Spring(5.0, omega=GENTLE)
    s.set(9.0)
    assert s.step(0.0) == 5.0
    s.jump(2.0)
    assert s.value == 2.0 and s.target == 2.0 and s.settled
    s.nudge(1.0)                                     # 자리만 옮김 → 다시 목표로 돌아간다
    assert s.value == 3.0 and not s.settled
    run(s, 1.0)
    assert s.value == 2.0


def test_smoothstep_clamps():
    assert smoothstep(-1) == 0.0 and smoothstep(2) == 1.0 and smoothstep(0.5) == 0.5
