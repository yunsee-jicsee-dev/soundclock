#!/usr/bin/env bash
# SOUND CLOCK 설치 — Raspberry Pi 4 + Raspberry Pi OS trixie (64-bit)
# 여러 번 실행해도 안전해요. sudo는 이 스크립트 안에서만 씁니다.
# 부팅 설정 중에서는 SPI 켜기(raspi-config)만 바꾸고, 다른 부팅 파일은 건드리지 않아요.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
    echo "sudo 없이 실행해 주세요: bash install.sh  (필요한 곳에서만 스스로 sudo를 써요)" >&2
    exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
case "$REPO" in
    *\'* | *\"* | *\\* | *\$* | *\`* | *\|* | *\&*)
        echo "저장소 경로에 따옴표나 특수문자가 있어요. ~/soundclock 같은 경로로 옮긴 뒤 다시 실행해 주세요: $REPO" >&2
        exit 1 ;;
esac

PACKAGES=(
    python3-numpy python3-pil python3-spidev python3-evdev python3-gi
    gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 python3-gpiozero python3-lgpio
    fonts-noto-cjk pulseaudio-utils build-essential python3-cairo python3-gi-cairo
)

echo "== 1/6 패키지 설치"
sudo apt-get update
sudo apt-get install -y "${PACKAGES[@]}"

echo "== 2/6 SPI 켜기"
if command -v raspi-config >/dev/null 2>&1; then
    sudo raspi-config nonint do_spi 0
else
    echo "raspi-config가 없어요. SPI를 직접 켜 주세요 (Raspberry Pi OS가 아닌 것 같아요)." >&2
fi

echo "== 3/6 가상 키보드(uinput) 권한"
echo 'KERNEL=="uinput", GROUP="input", MODE="0660"' | sudo tee /etc/udev/rules.d/99-soundclock-uinput.rules >/dev/null
echo "uinput" | sudo tee /etc/modules-load.d/soundclock.conf >/dev/null
sudo udevadm control --reload
sudo modprobe uinput
sudo udevadm trigger --subsystem-match=misc --action=change

echo "== 4/6 그룹 추가 (input spi gpio audio)"
GROUPS_TO_ADD=()
for g in input spi gpio audio; do
    if getent group "$g" >/dev/null; then
        GROUPS_TO_ADD+=("$g")
    fi
done
if [ "${#GROUPS_TO_ADD[@]}" -gt 0 ]; then
    sudo usermod -aG "$(IFS=,; echo "${GROUPS_TO_ADD[*]}")" "$USER"
fi

echo "== 5/6 LCD 그리기 모듈(C) 빌드"
make -C "$REPO/lcdcore" || echo "C 그리기 모듈을 빌드하지 못했어요. numpy로 그려요(최대 30fps)." >&2

echo "== 6/6 로그인하면 자동 실행"
AUTOSTART_DIR="$HOME/.config/autostart"
mkdir -p "$AUTOSTART_DIR"
sed "s|@REPO@|$REPO|g" "$REPO/autostart/soundclock.desktop" > "$AUTOSTART_DIR/soundclock.desktop"

LABWC_AUTOSTART="$HOME/.config/labwc/autostart"
if [ -f "$LABWC_AUTOSTART" ] && ! grep -q "xdg-autostart" "$LABWC_AUTOSTART"; then
    # 사용자 labwc autostart가 XDG 자동 실행을 대신하는 환경: 한 줄만 추가 (중복 검사)
    if ! grep -q "python3 -m soundclock" "$LABWC_AUTOSTART"; then
        printf '%s\n' "sh -c \"cd '$REPO' && exec python3 -m soundclock\" &  # soundclock" >> "$LABWC_AUTOSTART"
    fi
fi

echo
echo "설치가 끝났어요. 그룹과 SPI 설정이 적용되도록 다시 로그인하거나 재부팅해 주세요."
echo "점검: python3 -m soundclock --test-pattern   (LCD 배선·방향)"
echo "      python3 -m soundclock --list-inputs    (웹캠 마이크)"
