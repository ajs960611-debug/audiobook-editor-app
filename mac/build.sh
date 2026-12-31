#!/bin/bash
# 맥 앱 묶음과 업데이트 파일을 만든다. 새 버전을 낼 때: src/BUILD 숫자를 올리고 실행한 뒤 update/ 를 커밋한다.
set -e
R="$(cd "$(dirname "$0")/.." && pwd)"; BUILD="$(cat "$R/src/BUILD")"
URL=https://raw.githubusercontent.com/ajs960611-debug/audiobook-editor-app/main/update
D="$R/dist/오디오북편집기_맥설치"; A="$D/오디오북 편집기.app/Contents"
rm -rf "$R/dist"; mkdir -p "$A/MacOS" "$A/Resources/src/abe"
cp "$R/mac/icon.icns" "$A/Resources/"; cp "$R"/src/{app.py,desktop.py,setup.sh,requirements.txt,BUILD} "$A/Resources/src/"; cp "$R"/src/abe/*.py "$R/src/abe/ui.html" "$A/Resources/src/abe/"
cp "$R/mac/update.sh" "$A/Resources/"; cp "$R/mac/launch" "$A/MacOS/"; printf '%s' "$URL" > "$A/Resources/UPDATE_URL"
printf 'APPL????' > "$A/PkgInfo"
cat > "$A/Info.plist" <<E
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>오디오북 편집기</string>
<key>CFBundleDisplayName</key><string>오디오북 편집기</string>
<key>CFBundleIdentifier</key><string>local.audiobook.editor</string>
<key>CFBundleExecutable</key><string>launch</string>
<key>CFBundleIconFile</key><string>icon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>3.0</string>
<key>CFBundleVersion</key><string>$BUILD</string>
<key>CFBundleDevelopmentRegion</key><string>ko</string>
<key>LSMinimumSystemVersion</key><string>11.0</string>
<key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
E
cat > "$D/바탕화면에 설치.command" <<'E'
#!/bin/bash
cd "$(dirname "$0")" || exit 1
APP="오디오북 편집기.app"; DST="$HOME/Desktop/$APP"
stop() { echo; echo "$1"; echo "엔터를 누르면 닫힙니다."; read -r; exit 1; }
[ -d "$APP" ] || stop "설치할 앱을 찾지 못했습니다. 압축을 모두 푼 폴더에서 실행해 주세요."
echo "오디오북 편집기를 바탕화면에 설치합니다."
if [ -e "$DST" ]; then
  grep -q "local.audiobook.editor" "$DST/Contents/Info.plist" 2>/dev/null || stop "바탕화면에 이름이 같은 다른 항목이 있어 멈췄습니다: $DST"
  rm -rf "$DST"
fi
cp -R "$APP" "$DST" || stop "바탕화면에 복사하지 못했습니다. 터미널의 바탕화면 접근을 허용했는지 확인해 주세요."
xattr -dr com.apple.quarantine "$DST" 2>/dev/null
touch "$DST"
/bin/bash "$DST/Contents/Resources/src/setup.sh"; r=$?
if [ $r = 3 ]; then open "https://www.python.org/downloads/"; stop "Python이 필요합니다. 열린 페이지에서 설치한 뒤 이 파일을 다시 실행해 주세요."; fi
[ $r = 0 ] || stop "부품을 받지 못했습니다. 인터넷 연결을 확인하고 다시 실행해 주세요."
echo; echo "설치가 끝났습니다. 앱을 엽니다. 이 창은 닫아도 됩니다."
open "$DST"
E
chmod +x "$A/MacOS/launch" "$A/Resources/src/setup.sh" "$A/Resources/update.sh" "$D/바탕화면에 설치.command"
cat > "$D/사용법.txt" <<'E'
오디오북 편집기 (맥 앱) 사용법

[설치]
1. "바탕화면에 설치.command"를 더블클릭합니다. 바탕화면에 아이콘이 생기고 앱이 열립니다.
   막히면 시스템 설정 > 개인정보 보호 및 보안 > 그래도 열기
2. 다음부터는 바탕화면의 "오디오북 편집기" 아이콘만 더블클릭합니다.
* 처음 분석할 때 한 번만 인식 모델(약 230MB)을 받습니다. 대본과 녹음은 컴퓨터 밖으로 나가지 않습니다.

[업데이트]  앱을 껐다 켜면 새 버전을 자동으로 받아 적용합니다. 인터넷이 없으면 쓰던 버전으로 열립니다.

[만들기]
0. 처음 열면 책 이름으로 프로젝트를 만들거나, 대본 PDF를 창에 끌어다 놓습니다. 다음부터는 목록에서 엽니다.
   같은 책의 대본을 다시 올리면 수정본으로 보고, 바뀐 곳을 보여 줍니다. 녹음은 앱을 끄거나 프로젝트를 나가면 비워집니다.
* 대본과 녹음은 창에 끌어다 놓아도 됩니다. 한꺼번에 놓거나 폴더째 놓아도 됩니다.
1. 대본 PDF를 올립니다. 여러 화가 들어 있어도 됩니다.
2. 성우별 녹음을 모두 올립니다. 올리면 대사 내용을 듣고 어떤 캐릭터인지 바로 찾아 일치율을 보여 줍니다. (한 파일에 여러 캐릭터가 있어도 됩니다)
   화 번호는 파일 이름(예: 121화_민수.wav)에서 찾습니다. 못 찾으면 "몇 화인가요?"에 숫자를 넣고 확인을 누릅니다.
   대본은 그 화가 있는 쪽만 읽습니다.
3. "분석 시작"이 끝나면 오독 / 누락 / 중복 대사를 최종 오디오 기준 분, 초로 보여 줍니다. 들어 보고 "그대로 두기"나 "고치기"를 고릅니다.
   문장의 일부만 녹음됐으면 빠진 대사를 그대로 적고 빨갛게 표시합니다. 편집표와 검수표에도 적힙니다.
   "고치기"를 고른 오독과 누락은 "재녹음목록" 파일에 적힙니다. 다시 녹음한 파일을 올리고 분석하면 새로 읽은 것을 씁니다.
   대사 가까이에서 난 소리와 "……" 호흡은 연기로 보고 그 대사에 붙입니다.
   성우가 엔지니어에게 한 말로 보이는 부분은 빼고, 무슨 말이었는지 짐작해서 "대화"로 알려 줍니다. 결과에 넣도록 바꿀 수 있습니다.
   대본에 없음 / 확인 필요 탭도 들어 봅니다.
   한 문장 안에서 너무 길게 쉰 곳은 자동으로 줄입니다. "줄인 쉼" 탭에서 전후를 들어 보고, 원래대로 둘 곳은 체크를 끕니다.
   얼마나 줄일지는 "간격"의 "문장 안의 쉼" 칸에서, 50ms 페이드 아웃은 그 아래에서 고릅니다.
   "만들기 전에 확인할 곳"의 재생바로 마스터를 미리 듣습니다. 항목의 "듣기"를 누르면 그 자리로 가서 들려줍니다.
   간격은 실제 말소리에서 잽니다. 말과 떨어진 작은 잡음은 빼고, 말 앞의 숨은 간격 안에서 들립니다.
   대사 끝은 0.1초 동안 서서히 줄입니다. 길이는 "간격" 아래의 "대사 끝 페이드" 칸에서 0~1초로 바꿉니다.
4. "캐릭터별 트랙 만들기" > "캐릭터별 오디오 모두 다운로드"
   "나레이션"과 "캐릭터" 칸에서 스테레오나 모노를 고릅니다. 처음 값은 모노입니다. 고른 것은 다음에 켜도 남습니다.
   만든 뒤에 바꾸면 바로 다시 만듭니다. 마스터는 늘 스테레오입니다.
   캐릭터마다 파일이 하나씩 나옵니다. (파일 이름 예: 철수_121화.wav)
   "효과음구간" 파일은 길이가 같고, 효과음과 장면 전환(* * *) 자리에만 소리가 납니다.
   "효과음" 칸에 효과음 폴더를 추가하면 앞뒤 문맥에 맞는 소리를 찾아 넣고, 찾지 못한 자리에는 사인파를 넣습니다.
   고른 소리는 "효과음" 탭에서 듣고 바꿉니다. 말과 효과음 사이의 간격은 "간격"에서 바꿉니다.
   녹음 앞의 "순번" 칸에 번호를 적으면 그 순서로 놓이고, 뽑은 파일 이름 맨 앞에도 01_, 02_처럼 붙습니다.
   "음악" 칸에 음악 폴더를 넣으면 오프닝과 엔딩을 넣고, 중간 음악은 분위기가 뚜렷한 곳에 넣습니다(나머지는 제안만). 음악 트랙도 따로 나옵니다.
   자리마다 "곡만"과 "곡+대사"로 음악이 깔린 구간 전체를 듣고, 재생바를 눌러 원하는 곳으로 바로 옮겨 갑니다.
   오른쪽 아래 볼륨바는 듣기 소리 크기만 바꿉니다. 결과 파일의 크기는 그대로입니다.
   "음악 끝 페이드아웃"은 처음에 꺼져 있습니다. 끄면 음악이 같은 크기로 끝나 페이드를 직접 걸 수 있고, 켜면 끝을 서서히 줄입니다.
   "볼륨" 칸에서 눈에 띄게 작은 문장만 조금 올릴지 고릅니다.
   편집표와 검수표(확인할 곳을 모은 PDF)는 아래쪽 체크로 켜고 끕니다.
   올린 파일 이름에 "성우명(성별)"이 있으면 회차_성우명(성별)_캐릭터로 만듭니다. (예: 121화_민수(남)_철수.wav)

[DAW에 올리기]
1. 프로젝트를 44.1kHz로 엽니다.
2. 캐릭터별 파일을 트랙마다 하나씩, 모두 같은 시작 지점에 놓고 재생합니다.
   리퍼: 모두 선택해 0초에 끌어다 놓고 "Separate tracks"를 고릅니다.
3. "마스터"는 확인용입니다. 같이 재생하면 소리가 겹치니 음소거하세요.

[결과 위치]  홈 폴더 > 오디오북편집기 결과 > 책 이름 > 121화
[지우기]  바탕화면의 앱과, 홈 폴더의 라이브러리 > Application Support > AudiobookEditor 폴더를 지웁니다.

음성인식: SenseVoice / sherpa-onnx. 모델 이용 조건: https://github.com/modelscope/FunASR#license
E
for f in "$A/MacOS/launch" "$A/Resources/src/setup.sh" "$A/Resources/update.sh" "$D/바탕화면에 설치.command"; do bash -n "$f"; done
python3 -c "import plistlib,sys;print(plistlib.load(open(sys.argv[1],'rb'))['CFBundleExecutable'])" "$A/Info.plist"
rm -f "$R"/update/*; python3 "$R/mac/pack.py" "$A/Resources/src" "$R/update" "$BUILD"
(cd "$R/dist" && python3 -c "import os,zipfile
z=zipfile.ZipFile('오디오북편집기_맥앱.zip','w',zipfile.ZIP_DEFLATED)
[z.write(os.path.join(d,f)) for d,_,fs in os.walk('오디오북편집기_맥설치') for f in fs]")
