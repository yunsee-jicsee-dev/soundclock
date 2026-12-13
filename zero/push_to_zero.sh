#!/usr/bin/env bash
# Pi 4에서 제로로 에이전트를 보내고 설치까지 (SSH).
#   bash zero/push_to_zero.sh pi@zero.local          (물어보면서 설치)
#   bash zero/push_to_zero.sh pi@zero.local --usb    (USB 케이블 연결도 켜기)
# 처음 한 번은 제로의 비밀번호를 물어요. 제로에서 SSH가 켜져 있어야 해요
# (Raspberry Pi Imager의 설정 → 서비스 → SSH 켜기).
set -euo pipefail

if [ $# -lt 1 ]; then
  sed -n '2,6p' "$0"
  exit 2
fi
TARGET="$1"
shift
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "→ $TARGET 에 보내는 중"
ssh "$TARGET" 'mkdir -p ~/soundclock-zero-setup'
scp -q "$HERE/soundclock_zero.py" "$HERE/install_zero.sh" "$HERE/uninstall_zero.sh" "$TARGET:soundclock-zero-setup/"
echo "→ 설치"
ssh -t "$TARGET" "bash ~/soundclock-zero-setup/install_zero.sh $*"
