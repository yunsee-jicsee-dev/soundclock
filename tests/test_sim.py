from soundclock.__main__ import main
from soundclock.sim import run_sim


def test_sim_end_to_end(tmp_path):
    trig = run_sim(tmp_path, seconds=8.0, fps=10)
    assert [(t.key, t.solfege) for t in trig] == [("F13", "도")]
    assert len(list(tmp_path.glob("frame_*.png"))) >= 80 and (tmp_path / "sheet.png").exists()


def test_cli_sim_and_help(tmp_path, capsys):
    assert main(["--sim", str(tmp_path), "--seconds", "1.5"]) == 0
    assert len(list(tmp_path.glob("frame_*.png"))) == 15
    try:
        main(["--help"])
    except SystemExit as e:
        assert e.code == 0
    assert "--list-inputs" in capsys.readouterr().out
