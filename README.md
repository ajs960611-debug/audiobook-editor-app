# 오디오북 편집기

대본 PDF와 캐릭터별 녹음을 넣으면, 대본과 대조해 중복과 대본에 없는 말을 찾고 간격을 맞춘 캐릭터별 전체 길이 트랙을 만드는 맥 앱.

- `src/` 프로그램
- `mac/` 앱 묶음과 자동 업데이트. `mac/build.sh`를 실행하면 `dist/`에 설치 zip, `update/`에 업데이트 파일이 생긴다.
- `update/` 앱이 켜질 때 확인하는 최신 버전

새 버전 내기: `src/BUILD` 숫자를 1 올리고 `bash mac/build.sh`를 실행한 뒤 커밋해서 `main`에 올린다.

음성인식은 SenseVoice / sherpa-onnx를 쓴다. 모델 이용 조건: https://github.com/modelscope/FunASR#license
