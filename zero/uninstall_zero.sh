#!/usr/bin/env bash
# SOUND CLOCK 제로 에이전트 지우기 (제로에서, sudo 없이 실행).
#   bash uninstall_zero.sh          물어보면서
#   bash uninstall_zero.sh --all    짝 정보까지 지우기
set -euo pipefail

ALL=0
[ "${1:-}" = "--all" ] && ALL=1
DEST="$HOME/.local/share/soundclock-zero"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/soundclock-zero"

say() { printf '\033[1m%s\033[0m\n' "$*"; }

if systemctl list-unit-files soundclock-zero.service >/dev/null 2>&1; then
  sudo systemctl disable --now soundclock-zero.service 2>/dev/null || true
fi
sudo rm -f /etc/systemd/system/soundclock-zero.service /etc/sudoers.d/soundclock-zero
sudo systemctl daemon-reload
rm -rf "$DEST"
say "에이전트와 서비스를 지웠어요"

if [ "$ALL" = 1 ]; then
  rm -rf "$CONF"
  say "짝 정보도 지웠어요 ($CONF)"
elif [ -d "$CONF" ] && [ -t 0 ]; then
  read -r -p "짝 정보($CONF)도 지울까요? [y/N] " ans || ans=""
  if [[ "${ans:-n}" =~ ^[Yyㅛ] ]]; then rm -rf "$CONF"; say "짝 정보도 지웠어요"; fi
fi

if command -v rpi-usb-gadget >/dev/null 2>&1 && [ -t 0 ]; then
  read -r -p "USB 케이블 연결(rpi-usb-gadget)도 끌까요? [y/N] " ans || ans=""
  if [[ "${ans:-n}" =~ ^[Yyㅛ] ]]; then
    sudo rpi-usb-gadget off && echo "다시 시작하면 꺼져요."
  fi
fi
