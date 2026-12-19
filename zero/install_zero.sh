#!/usr/bin/env bash
# SOUND CLOCK 제로 에이전트 설치 — 라즈베리파이 제로 2W에서 돌린다 (sudo 없이 실행, 필요할 때만 sudo를 부른다).
#
#   bash install_zero.sh            물어보면서 설치
#   bash install_zero.sh --usb      USB 케이블 연결(rpi-usb-gadget)도 켜기
#   bash install_zero.sh --no-usb   USB 연결은 건드리지 않기
#   bash install_zero.sh --yes      묻지 않고 기본값으로 (USB는 건드리지 않음, 다시 시작 안 함)
#   bash install_zero.sh --no-admin 관리 기능(원격 설치·명령·서비스·SSH·파일·업데이트)을 끈 채로
#
# 부팅 파일(config.txt·cmdline.txt)은 절대 고치지 않는다. USB 연결은 Raspberry Pi 공식
# rpi-usb-gadget 패키지가 있을 때만 켠다 (Raspberry Pi OS Trixie 2025-10 이후).
set -euo pipefail

# Pi 4 LCD의 "SSH로 설치"는 sudo 비밀번호를 SUDO_ASKPASS로 준다 (터미널이 없어서)
if [ -n "${SUDO_ASKPASS:-}" ]; then sudo() { command sudo -A "$@"; }; fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENT_SRC="$HERE/soundclock_zero.py"
DEST="$HOME/.local/share/soundclock-zero"
UNIT=/etc/systemd/system/soundclock-zero.service
SUDOERS=/etc/sudoers.d/soundclock-zero
USB_MODE=ask
YES=0
ADMIN=keep

for a in "$@"; do
  case "$a" in
    --usb) USB_MODE=on ;;
    --no-usb) USB_MODE=off ;;
    --yes|-y) YES=1 ;;
    --no-admin) ADMIN=off ;;
    --admin) ADMIN=on ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "모르는 옵션: $a" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m%s\033[0m\n' "$*"; }
ask() {  # ask "질문" 기본(y/n)
  local q="$1" def="$2" ans
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then [ "$def" = y ]; return; fi
  read -r -p "$q [$( [ "$def" = y ] && echo Y/n || echo y/N )] " ans || ans=""
  ans="${ans:-$def}"
  [[ "$ans" =~ ^[YyㅛNn]?$ ]] || true
  [[ "$ans" =~ ^[Yyㅛ] ]]
}

if [ "$(id -u)" = 0 ]; then
  echo "sudo 없이 실행해 주세요 (bash install_zero.sh). 필요한 곳에서만 sudo를 물어봐요." >&2
  exit 1
fi
[ -f "$AGENT_SRC" ] || { echo "soundclock_zero.py가 옆에 없어요: $AGENT_SRC" >&2; exit 1; }

MODEL="$(tr -d '\0' </proc/device-tree/model 2>/dev/null || true)"
if [ -z "$MODEL" ]; then
  say "라즈베리파이가 아닌 것 같아요. 그래도 설치는 해요 (GPIO 없이 돌아요)."
else
  say "이 기기: $MODEL"
  case "$MODEL" in
    *"Zero 2"*) ;;
    *) echo "  (제로 2W가 아니어도 돼요. 다른 Pi도 위성으로 쓸 수 있어요.)" ;;
  esac
fi

PY="$(command -v python3 || true)"
[ -n "$PY" ] || { echo "python3가 없어요: sudo apt install python3" >&2; exit 1; }
"$PY" - <<'EOF' || { echo "파이썬 3.9 이상이 필요해요" >&2; exit 1; }
import sys
sys.exit(0 if sys.version_info >= (3, 9) else 1)
EOF

# 1) gpiozero (Pi OS에는 보통 있다)
if ! "$PY" -c "import gpiozero" 2>/dev/null; then
  say "gpiozero를 설치해요 (sudo가 비밀번호를 물을 수 있어요)"
  sudo apt-get update -qq || true
  sudo apt-get install -y python3-gpiozero python3-lgpio || echo "  gpiozero 설치에 실패했어요. 핀 없이도 나머지는 돌아요."
fi

# 2) GPIO 권한
if getent group gpio >/dev/null && ! id -nG "$USER" | tr ' ' '\n' | grep -qx gpio; then
  say "$USER를 gpio 그룹에 넣어요"
  sudo usermod -aG gpio "$USER"
fi

# 3) 에이전트 복사
mkdir -p "$DEST"
install -m 0755 "$AGENT_SRC" "$DEST/soundclock_zero.py"
rm -f "$DEST/soundclock_zero.py.new"
say "에이전트를 $DEST에 넣었어요"
if [ "$ADMIN" != keep ]; then
  "$PY" "$DEST/soundclock_zero.py" --admin "$ADMIN" >/dev/null
  say "관리 기능: $( [ "$ADMIN" = on ] && echo 켬 || echo '끔 (읽기만)')"
fi

# 4) 끄기·다시 시작 권한 (LCD의 "제로 전원"용, 이 두 명령만)
if ! sudo -n -l systemctl reboot >/dev/null 2>&1 || ! sudo -n -l systemctl poweroff >/dev/null 2>&1; then
  SYSTEMCTL="$(command -v systemctl)"
  TMP="$(mktemp)"
  printf '%s ALL=(root) NOPASSWD: %s reboot, %s poweroff\n' "$USER" "$SYSTEMCTL" "$SYSTEMCTL" >"$TMP"
  if sudo visudo -cf "$TMP" >/dev/null; then
    sudo install -m 0440 "$TMP" "$SUDOERS"
    say "Pi 4 LCD에서 제로를 끄고 다시 시작할 수 있게 했어요 ($SUDOERS)"
  fi
  rm -f "$TMP"
fi

# 5) 서비스
TMP="$(mktemp)"
cat >"$TMP" <<EOF
[Unit]
Description=SOUND CLOCK Zero agent
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
User=$USER
ExecStart=$PY $DEST/soundclock_zero.py
Restart=always
RestartSec=2
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
sudo install -m 0644 "$TMP" "$UNIT"
rm -f "$TMP"
sudo systemctl daemon-reload
sudo systemctl enable soundclock-zero.service >/dev/null
sudo systemctl restart soundclock-zero.service
say "서비스 soundclock-zero를 켰어요 (부팅하면 저절로 시작)"

# 6) USB 케이블 연결 (선택)
REBOOT_NEEDED=0
usb_on() {
  if command -v rpi-usb-gadget >/dev/null 2>&1; then
    sudo rpi-usb-gadget on && REBOOT_NEEDED=1
    return 0
  fi
  if apt-cache policy rpi-usb-gadget 2>/dev/null | grep -q 'Candidate: [0-9]'; then
    sudo apt-get install -y rpi-usb-gadget && sudo rpi-usb-gadget on && REBOOT_NEEDED=1
    return 0
  fi
  cat <<'EOF'
  이 OS에는 rpi-usb-gadget 패키지가 없어요.
  - Raspberry Pi OS Trixie(2025-10-20 이후 이미지)로 새로 굽거나 업그레이드하면 돼요.
  - 그 전까지는 랜선이나 Wi-Fi로 연결하세요. (부팅 파일은 건드리지 않았어요.)
EOF
}
if [ "$USB_MODE" = on ]; then
  usb_on
elif [ "$USB_MODE" = ask ] && [ "$YES" = 0 ]; then
  echo
  echo "Pi 4와 USB 케이블 하나로 이을 수 있어요 (전원 + 네트워크)."
  echo "  - 제로의 '데이터' 마이크로 USB 포트(mini HDMI 쪽, PWR IN 아님)를 Pi 4 USB에 꽂아요."
  echo "  - 그 포트에는 키보드 같은 다른 USB 장치를 못 꽂아요."
  if ask "USB 연결을 켤까요?" n; then usb_on; fi
fi

# 7) 안내
CODE="$("$PY" "$DEST/soundclock_zero.py" --show-code | sed -n 's/^짝 맺기 코드: //p')"
IPS="$(hostname -I 2>/dev/null || true)"
echo
say "다 됐어요!"
echo "  짝 맺기 코드: $CODE"
echo "  이 제로: $(hostname)  ${IPS:+(주소 $IPS)}"
echo
echo "Pi 4 LCD에서: 메뉴 → 제로 → 제로 연결 → 찾기 · 짝 맺기 → 이 제로 고르기 → 코드 6자리"
echo "코드를 다시 보려면:  python3 $DEST/soundclock_zero.py --show-code"
echo "로그 보기:           journalctl -u soundclock-zero -f"
echo "관리 기능 끄기:      python3 $DEST/soundclock_zero.py --admin off   (짝 맺기 코드 = 이 제로의 관리 비밀번호)"
if [ "$REBOOT_NEEDED" = 1 ]; then
  echo
  echo "USB 연결은 다시 시작해야 켜져요."
  if ask "지금 다시 시작할까요?" n; then sudo systemctl reboot; fi
fi
