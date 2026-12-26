"""오디오북 편집기: python app.py -> 브라우저 화면이 열립니다. 모든 처리는 이 컴퓨터 안에서만 합니다."""
import io, json, os, re, shutil, subprocess, sys, threading, traceback, wave, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
import numpy as np

HOME = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOME)
from abe import audio  # noqa: E402
from abe.project import Project  # noqa: E402

DATA = os.environ.get("ABE_DATA") or HOME
OUT = os.environ.get("ABE_OUT") or os.path.join(HOME, "결과")
P = Project(os.path.join(DATA, "작업"), OUT)
LOCK = threading.RLock()
JOB = dict(run=False, f=0, msg="", err="", n=0)


def start(fn, msg):
    with LOCK:
        if JOB["run"]:
            raise ValueError("이미 작업이 진행 중입니다.")
        JOB.update(run=True, f=0, msg=msg, err="", n=JOB["n"] + 1)

    def go():
        try:
            fn(lambda f, m=msg: JOB.update(f=f, msg=m))
        except Exception as e:
            traceback.print_exc()
            JOB["err"] = str(e) or type(e).__name__
        finally:
            JOB["run"] = False
    threading.Thread(target=go, daemon=True).start()


def open_folder(p):
    if sys.platform == "win32":
        os.startfile(p)
    else:
        try:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", p])
        except OSError:
            raise ValueError("폴더를 직접 열어 주세요: " + p)


def save_copy(names, folder=None):
    """만든 파일을 다운로드 폴더에 복사한다. 이미 있는 파일은 덮어쓰지 않는다."""
    if not P.result or not names or not all(n in P.result["tracks"] + P.result["files"] for n in names):
        raise ValueError("파일이 없습니다. 트랙을 다시 만들어 주세요.")
    dst = os.environ.get("ABE_DOWNLOADS") or os.path.join(os.path.expanduser("~"), "Downloads")

    def free(path):
        a, b = os.path.splitext(path)
        k = 1
        while os.path.exists(path):
            k += 1
            path = f"{a} ({k}){b}"
        return path
    if folder:
        dst = free(os.path.join(dst, folder))
    os.makedirs(dst, exist_ok=True)
    for n in names:
        last = free(os.path.join(dst, n))
        shutil.copyfile(os.path.join(OUT, P.result["folder"], n), last)
    return os.path.basename(dst if folder else last)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json; charset=utf-8", code=200, extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, default=float).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, n, play):
        """긴 WAV도 바로 들을 수 있게 요청한 구간만 보낸다."""
        size = os.path.getsize(path)
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        a, b = (int(m[1]), min(size - 1, int(m[2] or size - 1))) if m else (0, size - 1)
        if a > b:
            return self.send(b"", code=416, extra=[("Content-Range", f"bytes */{size}")])
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", {"mp3": "audio/mpeg", "wav": "audio/wav"}.get(n[-3:], "application/octet-stream"))
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if m:
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.send_header("Content-Disposition", ("inline" if play else "attachment") + "; filename*=UTF-8''" + quote(n))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(a)
            left = b - a + 1
            while left > 0 and (x := f.read(min(1 << 20, left))):
                self.wfile.write(x)
                left -= len(x)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True        # 듣기를 중간에 멈춘 경우

    def local(self):
        return re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", self.headers.get("Host", "")) is not None

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not self.local():
            return self.send(dict(error="거부"), code=403)
        try:
            if u.path == "/":
                with open(os.path.join(HOME, "abe", "ui.html"), "rb") as f:
                    return self.send(f.read(), "text/html; charset=utf-8")
            if u.path == "/state":
                return self.send(dict(P.state(), job=JOB))
            if u.path == "/job":
                return self.send(JOB)
            if u.path == "/clip":
                f = P.files[int(q["file"])]
                x = audio.open_pcm(f["pcm"])
                a = max(0, int((float(q["s"]) - .05) * audio.SR))
                b = min(len(x), int((float(q["e"]) + .15) * audio.SR), a + 120 * audio.SR)
                o = io.BytesIO()
                with wave.open(o, "wb") as w:
                    w.setnchannels(2); w.setsampwidth(2); w.setframerate(audio.SR)
                    w.writeframes((np.asarray(x[a:b]) >> 16).astype(np.int16).tobytes())
                return self.send(o.getvalue(), "audio/wav")
            if u.path == "/download":
                n = q["f"]
                if not P.result or n not in P.result["files"] + P.result["tracks"]:
                    raise ValueError("파일이 없습니다.")
                return self.send_file(os.path.join(OUT, P.result["folder"], n), n, q.get("play"))
            self.send(dict(error="없는 주소"), code=404)
        except Exception as e:
            self.send(dict(error=str(e)), code=400)

    def do_POST(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        n = int(self.headers.get("Content-Length") or 0)
        # 다른 웹사이트가 이 주소로 몰래 요청하지 못하게 막는다
        if not self.local() or self.headers.get("X-ABE") != "1":
            self.close_connection = True
            return self.send(dict(error="거부"), code=403)
        try:
            if u.path == "/upload":
                name = os.path.basename(q["name"].replace("\\", "/"))
                ext = re.sub(r"[^A-Za-z0-9.]", "", os.path.splitext(name)[1])[:8]
                k = 0
                while os.path.exists(path := os.path.join(P.work, "files", f"{q['kind']}{k}{ext}")):
                    k += 1
                with open(path, "wb") as o:
                    left = n
                    while left:
                        b = self.rfile.read(min(1 << 20, left))
                        if not b:
                            raise ValueError("업로드가 끊겼습니다.")
                        o.write(b)
                        left -= len(b)
                with LOCK:
                    self.idle()
                    if q["kind"] == "pdf":
                        P.set_pdf(path, name)
                    elif q["kind"] == "sfx":
                        P.add_sfx(int(q["id"]), path, name)
                    else:
                        P.add_audio(path, name)
                return self.send(P.state())
            d = json.loads(self.rfile.read(n) or b"{}")
            with LOCK:
                self.idle()
                if u.path == "/analyze":
                    if not P.files:
                        raise ValueError("녹음 파일을 올려 주세요.")
                    start(P.analyze, "준비 중")
                elif u.path == "/match":
                    start(P.match, "캐릭터를 찾는 중")
                elif u.path == "/render":
                    start(lambda pr: P.render(bool(d.get("wav")), d.get("fmt"), pr), "만드는 중")
                elif u.path == "/open":
                    if not P.result:
                        raise ValueError("먼저 트랙을 만들어 주세요.")
                    open_folder(os.path.join(OUT, P.result["folder"]))
                elif u.path == "/save":
                    if d.get("f"):
                        note = save_copy([d["f"]])
                    else:
                        note = save_copy(P.result and P.result["tracks"], f"{P.ep}화 캐릭터별 오디오")
                    return self.send(dict(P.state(), job=JOB, note=f"다운로드 폴더에 저장했습니다: {note}"))
                elif u.path == "/set":
                    self.apply(d)
                else:
                    return self.send(dict(error="없는 주소"), code=404)
            self.send(dict(P.state(), job=JOB))
        except Exception as e:
            traceback.print_exc()
            self.close_connection = True
            self.send(dict(error=str(e)), code=400)

    def idle(self):
        if JOB["run"]:
            raise ValueError("작업이 끝난 뒤에 바꿀 수 있습니다.")

    def apply(self, d):
        if "ep" in d:
            P.set_ep(d["ep"])
        if "file" in d:
            i = int(d["file"])
            if d.get("remove"):
                P.remove_audio(i)
            else:
                P.files[i].update(spk=[s for s in d["spk"] if s in P.speakers()], by="user")
                P.reset()
        if "speaker" in d:
            P.set_speaker(int(d["speaker"]), d["name"])
        if "gaps" in d:
            for k, v in d["gaps"].items():
                if k in P.gaps:
                    P.gaps[k] = min(60., max(0., float(v)))
        if "first" in d:
            P.first = bool(d["first"])
        if "narr_mono" in d:
            P.set_narr_mono(d["narr_mono"])
        if "pick" in d:
            P.chosen[int(d["pick"])] = int(d["take"]) if d["take"] is not None else None
        if "keep" in d:
            P.keep[int(d["keep"])] = bool(d["on"])
        if "nosfx" in d:
            P.sfx.pop(int(d["nosfx"]), None)
            P.sfx_names.pop(int(d["nosfx"]), None)
        P.result = None


def server():
    port = int(os.environ.get("ABE_PORT", 8765))
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), H)
            break
        except OSError:
            continue
    else:
        sys.exit("빈 포트를 찾지 못했습니다.")
    return srv, f"http://127.0.0.1:{p}/"


def main():
    srv, url = server()
    print(f"\n오디오북 편집기가 켜졌습니다: {url}\n이 창을 닫으면 프로그램이 꺼집니다.\n", flush=True)
    if not os.environ.get("ABE_NO_BROWSER"):
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
