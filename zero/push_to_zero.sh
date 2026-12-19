#!/usr/bin/env bash
# Pi 4에서 제로로 에이전트를 보내고 설치까지 (SSH).
#   bash zero/push_to_zero.sh pi@zero.local          (물어보면서 설치)
#   bash zero/push_to_zero.sh pi@zero.local --usb    (USB 케이블 연결도 켜기)
#   bash zero/push_to_zero.sh pi@zero.local --yes    (묻지 않고 기본값으로)
# 처음 한 번은 제로의 비밀번호를 물어요. 제로에서 SSH가 켜져 있어야 해요
# (Raspberry Pi Imager의 설정 → 서비스 → SSH 켜기).
# LCD만 쓰려면: 메뉴 → 제로 → 제로 연결 → SSH로 설치 (같은 일을 해요).
set -euo pipefail

if [ $# -lt 1 ] || [[ "$1" == -* ]]; then
  sed -n '2,8p' "$0"
  exit 2
fi
TARGET="$1"
shift
for a in "$@"; do                          # 틀린 옵션은 제로에 가기 전에 알려 준다
  case "$a" in
    --usb|--no-usb|--yes|-y|--no-admin|--admin) ;;
    *) echo "모르는 옵션: $a  (쓸 수 있는 것: --usb --no-usb --yes --no-admin)" >&2; exit 2 ;;
  esac
done
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SSH_OPTS=(-o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=4)

fail() {
  echo >&2
  echo "✗ $1" >&2
  echo "  - 주소 확인: ping ${TARGET#*@}   (안 되면 이름.local 대신 IP 주소로)" >&2
  echo "  - 제로에서 SSH가 켜져 있는지 (Imager 설정 → 서비스 → SSH)" >&2
  echo "  - SD를 새로 구웠다면: ssh-keygen -R ${TARGET#*@}" >&2
  exit 1
}

echo "→ $TARGET 에 연결 확인"
ssh "${SSH_OPTS[@]}" "$TARGET" 'mkdir -p ~/soundclock-zero-setup' || fail "SSH로 들어가지 못했어요"
echo "→ 파일 보내기"
scp -q "${SSH_OPTS[@]}" "$HERE/soundclock_zero.py" "$HERE/install_zero.sh" "$HERE/uninstall_zero.sh" \
  "$TARGET:soundclock-zero-setup/" || fail "파일을 보내지 못했어요"
echo "→ 설치"
ssh -t "${SSH_OPTS[@]}" "$TARGET" "bash ~/soundclock-zero-setup/install_zero.sh $*"
