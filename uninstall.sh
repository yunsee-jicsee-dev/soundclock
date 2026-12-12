#!/usr/bin/env bash
# SOUND CLOCK 제거 — 설치 스크립트가 만든 시스템 설정과 자동 실행만 지워요.
# apt 패키지, 그룹 가입, SPI 설정, 설정 파일(~/.config/soundclock)은 그대로 둡니다.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
    echo "sudo 없이 실행해 주세요: bash uninstall.sh" >&2
    exit 1
fi

sudo rm -f /etc/udev/rules.d/99-soundclock-uinput.rules /etc/modules-load.d/soundclock.conf
sudo udevadm control --reload
rm -f "$HOME/.config/autostart/soundclock.desktop"

LABWC_AUTOSTART="$HOME/.config/labwc/autostart"
if [ -f "$LABWC_AUTOSTART" ] && grep -q "# soundclock" "$LABWC_AUTOSTART"; then
    tmp="$(mktemp)"
    grep -v "# soundclock" "$LABWC_AUTOSTART" > "$tmp" || true
    cat "$tmp" > "$LABWC_AUTOSTART"
    rm -f "$tmp"
fi

echo "자동 실행과 uinput 규칙을 지웠어요."
echo "apt 패키지, 그룹(input spi gpio audio), SPI 설정, ~/.config/soundclock 설정 파일은 그대로 남겨 뒀어요."
echo "저장소 폴더는 직접 지워 주세요."
