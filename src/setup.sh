#!/bin/bash
# 앱이 쓸 파이썬 부품 준비. 앱 전용 폴더에만 설치하고 시스템은 건드리지 않는다.
SRC="$(cd "$(dirname "$0")" && pwd)"
export ABE_DATA="${ABE_DATA:-$HOME/Library/Application Support/AudiobookEditor}"
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:/usr/bin:/bin:/usr/sbin:/sbin"
mkdir -p "$ABE_DATA" || exit 1
WANT="$(cksum < "$SRC/requirements.txt")"
use() { printf '%s' "$1" > "$ABE_DATA/venv_path"; exit 0; }
# 부품 목록마다 폴더를 따로 써서, 새 버전 준비가 실패해도 쓰던 것은 그대로 남는다
NEW="$ABE_DATA/venv-${WANT%% *}"
for V in "$NEW" "$ABE_DATA/venv"; do
  [ "$(cat "$V/ok" 2>/dev/null)" = "$WANT" ] && "$V/bin/python" -c "" 2>/dev/null && use "$V"
done
PY=""
for v in python3.13 python3.12 python3.11 python3.10 python3; do
  p="$(command -v $v)" || continue
  # 개발자 도구가 없는 맥의 /usr/bin/python3 은 설치 창만 띄우므로 건너뛴다
  if [ "$p" = /usr/bin/python3 ] && [ "$(uname)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
  "$p" -c 'import sys;sys.exit(sys.version_info<(3,9))' 2>/dev/null && PY="$p" && break
done
[ -n "$PY" ] || exit 3
echo "부품을 준비합니다. 몇 분 걸릴 수 있습니다. ($PY)"
osascript -e 'display notification "부품을 준비합니다. 몇 분 뒤 창이 열립니다." with title "오디오북 편집기"' >/dev/null 2>&1
rm -rf "$NEW"
"$PY" -m venv "$NEW" && "$NEW/bin/python" -m pip install -q --disable-pip-version-check --upgrade pip \
 && "$NEW/bin/python" -m pip install -q --disable-pip-version-check -r "$SRC/requirements.txt" || exit 4
printf '%s' "$WANT" > "$NEW/ok"
use "$NEW"
