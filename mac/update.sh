#!/bin/bash
# 새 버전이 있으면 받아 둔다. 실패하면 쓰던 버전으로 연다. 인자: 지금 버전
RES="$(cd "$(dirname "$0")" && pwd)"
URL="${ABE_UPDATE_URL:-$(cat "$RES/UPDATE_URL" 2>/dev/null)}"
[ -n "$URL" ] || exit 0
read -r N SUM <<< "$(curl -fsSL --connect-timeout 4 --max-time 8 "$URL/latest.txt")"
[[ "$N" =~ ^[0-9]{1,6}$ && "$SUM" =~ ^[0-9a-f]{64}$ ]] || { echo "업데이트 확인 실패"; exit 0; }
[ "$N" -gt "$1" ] || { echo "최신 버전입니다 ($1)"; exit 0; }
[ "$(cat "$ABE_DATA/app/$N/BAD" 2>/dev/null)" = "$SUM" ] && { echo "버전 $N 은 이 맥에서 열리지 않아 건너뜁니다"; exit 0; }
T="$(mktemp -d)" || exit 0
trap 'rm -rf "$T"' EXIT
curl -fsSL --connect-timeout 4 --max-time 60 -o "$T/a.zip" "$URL/app-$N.zip" || { echo "버전 $N 받기 실패"; exit 0; }
[ "$( (shasum -a 256 "$T/a.zip" 2>/dev/null || sha256sum "$T/a.zip") | cut -d' ' -f1)" = "$SUM" ] || { echo "받은 파일이 온전하지 않아 버립니다"; exit 0; }
mkdir -p "$T/x" "$ABE_DATA/app" && unzip -q "$T/a.zip" -d "$T/x" && [ "$(cat "$T/x/BUILD")" = "$N" ] || { echo "압축을 풀지 못했습니다"; exit 0; }
printf '%s' "$SUM" > "$T/x/SUM"
rm -rf "$ABE_DATA/app/$N"; mv "$T/x" "$ABE_DATA/app/$N" && echo "버전 $N 을 받았습니다"
