from soundclock.instance import acquire_single_instance


def test_second_instance_is_refused(tmp_path):
    p = tmp_path / "soundclock.lock"
    first = acquire_single_instance(p)
    assert first is not None
    assert acquire_single_instance(p) is None
    first.close()
    again = acquire_single_instance(p)
    assert again is not None
    again.close()


def test_main_refuses_when_already_running(tmp_path, monkeypatch, capsys):
    import soundclock.instance as inst
    from soundclock.__main__ import main
    p = tmp_path / "soundclock.lock"
    monkeypatch.setattr(inst, "lock_paths", lambda: [tmp_path / "env.lock", p])
    held = acquire_single_instance(p)
    cfg = str(tmp_path / "config.toml")
    assert main(["--no-lcd", "--no-desktop", "--config", cfg]) == 1
    assert "이미 실행 중" in capsys.readouterr().err
    assert main(["--test-pattern", "--config", cfg]) == 1
    held.close()


def test_lock_held_at_any_path_counts(tmp_path):
    """자동 실행과 터미널이 다른 잠금 파일을 봐도, 어느 한 곳이 잡혀 있으면 실행 중이다."""
    from soundclock.instance import acquire_all, lock_paths
    a, b = tmp_path / "run.lock", tmp_path / "state.lock"
    other = acquire_single_instance(b)
    assert acquire_all([a, b]) is None
    assert acquire_single_instance(a) is not None          # 실패하면 잡았던 것은 푼다
    other.close()
    held = acquire_all([tmp_path / "x.lock", b])
    assert held is not None and len(held) == 2
    assert len(set(lock_paths())) == len(lock_paths()) >= 1
