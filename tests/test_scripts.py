import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_scripts_are_valid_and_safe():
    for s in ("install.sh", "uninstall.sh"):
        path = REPO / s
        subprocess.run(["bash", "-n", str(path)], check=True)
        if shutil.which("shellcheck"):
            subprocess.run(["shellcheck", str(path)], check=True)
        assert "cmdline.txt" not in path.read_text()
    text = (REPO / "install.sh").read_text()
    for pkg in ("python3-numpy", "python3-pil", "python3-spidev", "python3-evdev", "python3-gi",
                "gir1.2-gtk-3.0", "gir1.2-gtklayershell-0.1", "python3-gpiozero", "python3-lgpio",
                "fonts-noto-cjk", "pulseaudio-utils", "build-essential", "python3-cairo", "python3-gi-cairo"):
        assert pkg in text
    assert "raspi-config nonint do_spi 0" in text and 'KERNEL=="uinput", GROUP="input", MODE="0660"' in text
    assert "config.txt" not in text.replace("raspi-config", "")       # config.txt는 raspi-config만 건드림


def test_autostart_entry():
    d = (REPO / "autostart" / "soundclock.desktop").read_text()
    assert "Exec=" in d and "python3 -m soundclock" in d and "Type=Application" in d and "@REPO@" in d


def test_install_refuses_root_and_odd_paths(tmp_path):
    text = (REPO / "install.sh").read_text()
    assert 'id -u' in text and "sudo 없이" in text


def test_readme_covers_wiring_keys_and_troubleshooting():
    r = (REPO / "README.md").read_text()
    for s in ("GPIO11", "GPIO10", "GPIO8", "GPIO24", "GPIO25", "GPIO18", "bash install.sh", "Scroll Lock",
              "--test-pattern", "--list-inputs", "16000000", "F20", "F13", "F19", "wev"):
        assert s in r


def test_install_survives_c_build_failure():
    assert 'make -C "$REPO/lcdcore" ||' in (REPO / "install.sh").read_text()
    assert "-Werror" not in (REPO / "lcdcore" / "Makefile").read_text()


def test_c_source_builds_warning_free(tmp_path):
    subprocess.run(["gcc", "-O2", "-std=c11", "-fPIC", "-Wall", "-Wextra", "-Werror", "-shared",
                    "-o", str(tmp_path / "x.so"), str(REPO / "lcdcore" / "lcdcore.c"), "-lm"], check=True)


def test_readme_mentions_stopping_autostart_before_terminal_run():
    assert "pkill -f" in (REPO / "README.md").read_text()


def test_readme_wiring_matches_gbcam():
    r = (REPO / "README.md").read_text()
    assert "| DC (A0) | GPIO25" in r and "| RST | GPIO24" in r and "3.3V (17번 핀" in r
    assert "systemctl disable --now gbcam" in r
