"""맥 앱: 자체 창으로 연다. (앱 묶음의 launch 가 실행)"""
import fcntl, os, subprocess, sys, threading

DATA = os.environ["ABE_DATA"]
NAME = "오디오북 편집기"


def alert(msg):
    if sys.platform == "darwin":
        subprocess.run(["osascript", "-e", "on run a", "-e",
                        'display alert (item 1 of a) message (item 2 of a)', "-e", "end run", NAME, msg])
    print(msg, flush=True)


def dress():
    """독과 메뉴에 파이썬 대신 앱 이름과 아이콘을 보인다."""
    if sys.platform != "darwin":
        return
    try:
        import AppKit
        from PyObjCTools import AppHelper
        icon = os.environ.get("ABE_ICON", "")

        def go():
            img = AppKit.NSImage.alloc().initWithContentsOfFile_(icon)
            if img:
                AppKit.NSApplication.sharedApplication().setApplicationIconImage_(img)
        AppHelper.callAfter(go)
    except Exception as e:
        print("아이콘 표시 실패:", e, flush=True)


def main():
    lock = open(os.path.join(DATA, "lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:                             # 두 번 켜면 작업 파일이 섞이므로 막는다
        return alert("이미 켜져 있습니다. 열려 있는 창을 확인해 주세요.")
    lock.truncate(0)
    lock.write(str(os.getpid()))                # launch 가 켜져 있는지 확인하는 데 쓴다
    lock.flush()
    if sys.platform == "darwin":
        try:
            from Foundation import NSBundle
            info = NSBundle.mainBundle().infoDictionary()
            info["CFBundleName"] = NAME
        except Exception as e:
            print("이름 표시 실패:", e, flush=True)
    import webview
    import app
    srv, url = app.server()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    webview.create_window(NAME, url, width=1180, height=860, min_size=(760, 560), confirm_close=True)
    ko = {"global.quitConfirmation": "편집기를 끌까요? 화면의 작업 내용은 사라지고, 만든 결과 파일은 남습니다.",
          "global.ok": "확인", "global.quit": "끄기", "global.cancel": "취소",
          "cocoa.menu.about": "정보", "cocoa.menu.quit": "종료", "cocoa.menu.edit": "편집", "cocoa.menu.view": "보기",
          "cocoa.menu.hide": "가리기", "cocoa.menu.copy": "복사", "cocoa.menu.paste": "붙여넣기"}
    webview.start(dress, localization=ko)
    os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        alert(f"앱을 여는 중 문제가 생겼습니다: {e}\n\n기록: {os.path.join(DATA, 'log.txt')}")
        sys.exit(1)
