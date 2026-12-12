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
    monkeypatch.setattr(inst, "lock_path", lambda: p)
    held = acquire_single_instance(p)
    cfg = str(tmp_path / "config.toml")
    assert main(["--no-lcd", "--no-desktop", "--config", cfg]) == 1
    assert "이미 실행 중" in capsys.readouterr().err
    assert main(["--test-pattern", "--config", cfg]) == 1
    held.close()
