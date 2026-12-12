from soundclock.actions import run_detached


def test_run_detached():
    assert run_detached(["true"]) is True and run_detached(["/nonexistent/x"]) is False
    assert run_detached([]) is False
