"""오디오북 편집기: python app.py -> 브라우저 화면이 열립니다. 모든 처리는 이 컴퓨터 안에서만 합니다."""
import io, json, os, re, secrets, shutil, subprocess, sys, threading, traceback, unicodedata, wave, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
import numpy as np

HOME = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOME)
from abe import audio  # noqa: E402
from abe.project import Project, OtherBook  # noqa: E402
from abe.script import Book  # noqa: E402

DATA = os.environ.get("ABE_DATA") or HOME
OUT = os.environ.get("ABE_OUT") or os.path.join(HOME, "결과")
WORK, BOOKS = os.path.join(DATA, "작업"), os.path.join(DATA, "프로젝트")
P = None                                        # 열려 있는 프로젝트
shutil.rmtree(os.path.join(WORK, "files"), ignore_errors=True)
os.makedirs(os.path.join(WORK, "files"))
os.makedirs(BOOKS, exist_ok=True)
LOCK = threading.RLock()
TUNES, TUNING = {}, threading.Lock()          # 음악 구간 듣기: 재생바로 옮겨 다녀도 다시 만들지 않게 최근 것만 남겨 둔다
JOB = dict(run=False, f=0, msg="", err="", note="", n=0)


def start(fn, msg):
    with LOCK:
        if JOB["run"]:
            raise ValueError("이미 작업이 진행 중입니다.")
        JOB.update(run=True, f=0, msg=msg, err="", note="", n=JOB["n"] + 1)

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


def ask_folder(what="효과음이"):
    """폴더 고르는 창을 띄운다. 취소하면 빈 문자열"""
    if sys.platform == "darwin":
        cmd = ["osascript", "-e", 'POSIX path of (choose folder with prompt "' + what + ' 들어 있는 폴더를 골라 주세요")']
    elif sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-STA", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;Add-Type -A System.Windows.Forms;"
               "$d=New-Object Windows.Forms.FolderBrowserDialog;if($d.ShowDialog() -eq 'OK'){$d.SelectedPath}"]
    else:
        raise ValueError("폴더 주소를 직접 적어 주세요.")
    return subprocess.run(cmd, capture_output=True).stdout.decode("utf-8", "replace").strip()


def safe(name):
    return re.sub(r"\s+", " ", re.sub(r'[/\\:*?"<>|\x00-\x1f]+', " ", unicodedata.normalize("NFC", name))).strip(" .")[:60]


def books():
    """프로젝트 목록, 최근에 연 것부터"""
    out = []
    for i in os.listdir(BOOKS):
        try:
            with open(os.path.join(BOOKS, i, "project.json"), encoding="utf-8") as f:
                d = json.load(f)
            v, cast = d.get("versions", []), d.get("cast", {})
            out.append(dict(id=i, name=d["name"], title=d.get("title", ""), range=d.get("range"), people=len(cast),
                            pdf=v[-1]["name"] if v else None, versions=len(v), opened=d.get("opened", 0),
                            eps=sorted({e for c in cast.values() for a in c["actors"].values() for e in a})))
        except (OSError, ValueError, KeyError):
            continue
    return sorted(out, key=lambda b: -b["opened"])


def book_name(name, but=None):
    name = safe(name)
    if not name:
        raise ValueError("프로젝트 이름을 넣어 주세요.")
    if any(b["id"] != but and safe(b["name"]).casefold() == name.casefold() for b in books()):
        raise ValueError(f"‘{name}’ 프로젝트가 이미 있습니다.")
    return name


def open_book(i):
    global P
    if i not in [b["id"] for b in books()]:
        raise ValueError("프로젝트를 찾지 못했습니다.")
    home = os.path.join(BOOKS, i)
    with open(os.path.join(home, "project.json"), encoding="utf-8") as f:
        name = json.load(f)["name"]
    P = Project(WORK, os.path.join(OUT, safe(name)), home)
    P.save()                                    # 연 시각


def new_book(name):
    name, i = book_name(name), secrets.token_hex(4)
    os.makedirs(os.path.join(BOOKS, i))
    with open(os.path.join(BOOKS, i, "project.json"), "w", encoding="utf-8") as f:
        json.dump(dict(name=name), f, ensure_ascii=False)
    open_book(i)


def book_for(path, name):
    """첫 화면에 놓은 대본: 같은 책의 프로젝트가 있으면 열고, 없으면 책 제목으로 만든다."""
    t = Book(path).title or safe(re.split(r"[(\[]", os.path.splitext(name)[0])[0]) or "새 책"
    have = next((b["id"] for b in books() if t in (b["title"], b["name"])), None)
    open_book(have) if have else new_book(t)


def edit_book(d):
    global P
    if "new" in d:
        new_book(d["new"])
    elif "open" in d:
        if not P or os.path.basename(P.home) != d["open"]:     # 이미 열려 있으면 올린 녹음을 그대로 둔다
            open_book(d["open"])
    elif "close" in d:
        P = None
        shutil.rmtree(os.path.join(WORK, "files"), ignore_errors=True)
        os.makedirs(os.path.join(WORK, "files"))
    elif "rename" in d and P:
        name = book_name(d["rename"], os.path.basename(P.home))
        new = os.path.join(OUT, safe(name))
        if os.path.isdir(P.out) and not os.path.exists(new):
            os.rename(P.out, new)
        P.name, P.out = name, new
        P.save()
    elif "remove" in d and d["remove"] in [b["id"] for b in books()] and not P:
        bin_ = os.path.join(DATA, "지운 프로젝트")    # 바로 없애지 않고 옮겨 둔다
        os.makedirs(bin_, exist_ok=True)
        os.rename(os.path.join(BOOKS, d["remove"]), os.path.join(bin_, d["remove"]))


def volume(v=None):
    """듣기 소리 크기 0~100. 결과 파일에는 영향이 없다."""
    f = os.path.join(DATA, "음량")
    if v is not None:
        with open(f, "w") as o:
            o.write(str(max(0, min(100, int(v)))))
    try:
        with open(f) as o:
            return max(0, min(100, int(o.read())))
    except (OSError, ValueError):
        return 100


def state():
    if not P:
        return dict(project=None, ver=os.environ.get("ABE_BUILD", ""), projects=books(), job=JOB)
    return dict(P.state(), project=os.path.basename(P.home), job=JOB)


def save_copy(names, folder=None, src=None):
    """만든 파일을 다운로드 폴더에 복사한다. 이미 있는 파일은 덮어쓰지 않는다."""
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
        shutil.copyfile(os.path.join(src or os.path.join(P.out, P.result["folder"]), n), last)
    return os.path.basename(dst if folder else last)


def wav(x):
    """x: int32 (n,2) -> 16bit WAV"""
    o = io.BytesIO()
    with wave.open(o, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(audio.SR)
        w.writeframes((np.asarray(x) >> 16).astype(np.int16).tobytes())
    return o.getvalue()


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
        with open(path, "rb") as f:
            self.send_part(f, os.path.getsize(path), n[-3:], n, play)

    def send_part(self, f, size, kind, n, play):
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        a, b = (int(m[1]), min(size - 1, int(m[2] or size - 1))) if m else (0, size - 1)
        if a > b:
            return self.send(b"", code=416, extra=[("Content-Range", f"bytes */{size}")])
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", {"mp3": "audio/mpeg", "wav": "audio/wav"}.get(kind, "application/octet-stream"))
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if m:
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.send_header("Content-Disposition", ("inline" if play else "attachment") + "; filename*=UTF-8''" + quote(n))
        self.end_headers()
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
            if u.path == "/volume":
                return self.send(dict(v=volume()))
            if u.path == "/state":
                return self.send(state())
            if u.path == "/job":
                return self.send(JOB)
            if not P:
                raise ValueError("프로젝트를 먼저 열어 주세요.")
            if u.path in ("/clip", "/pause", "/effect", "/sfx", "/song"):
                if u.path == "/sfx":                # 넣어 둔 효과음
                    x = audio.open_pcm(P.sfx[int(q["id"])])
                    a, b = 0, min(len(x), 30 * audio.SR)
                elif u.path != "/clip":
                    x = P.listen_pause(q["key"]) if u.path == "/pause" else P.cut_fx(int(q["id"]), int(q["n"])) if u.path == "/effect" else \
                        P.listen_song(int(q["id"]), int(q["n"]))
                    x = (x * 2147483000.).astype(np.int32)
                    a, b = 0, len(x)
                else:
                    x = P.listen_clip(int(q["file"]), float(q["s"]), float(q["e"]))
                    if q.get("up"):                 # 올린 뒤의 크기로
                        x = x * 10 ** (min(12., float(q["up"])) / 20)
                    x = (np.clip(x, -1, 1).astype(np.float64) * 2147483000).astype(np.int32)
                    a, b = 0, len(x)
                return self.send(wav(x[a:b]), "audio/wav")
            if u.path == "/tune":                   # 음악이 깔린 구간. 재생바로 건너뛸 수 있게 요청한 부분만 보낸다
                with TUNING:
                    if u.query not in TUNES:
                        x = wav((P.listen_cue(int(q["id"]), q.get("kind") == "mix") * 2147483000.).astype(np.int32))
                        while len(TUNES) > 3:
                            TUNES.pop(next(iter(TUNES)))
                        TUNES[u.query] = x
                    x = TUNES[u.query]
                return self.send_part(io.BytesIO(x), len(x), "wav", "음악.wav", True)
            if u.path == "/master":                 # 트랙을 만들기 전에 듣는 마스터
                with TUNING:
                    f = P.preview(q.get("k"))
                return self.send_file(f, "마스터.wav", True)
            if u.path == "/download":
                n = q["f"]
                if not P.result or n not in P.result["files"] + P.result["tracks"]:
                    raise ValueError("파일이 없습니다.")
                return self.send_file(os.path.join(P.out, P.result["folder"], n), n, q.get("play"))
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
        path = None
        try:
            if u.path == "/upload":
                name = os.path.basename(q["name"].replace("\\", "/"))
                ext = re.sub(r"[^A-Za-z0-9.]", "", os.path.splitext(name)[1])[:8]
                k = 0
                while os.path.exists(path := os.path.join(WORK, "files", f"{q['kind']}{k}{ext}")):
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
                    if not P:
                        if q["kind"] != "pdf":
                            raise ValueError("프로젝트를 먼저 만들거나 열어 주세요.")
                        tmp = os.path.join(WORK, "new.pdf")     # 프로젝트를 열면 files 폴더가 비워진다
                        os.replace(path, tmp)
                        book_for(tmp, name)
                        P.set_pdf(tmp, name)
                    elif q["kind"] == "pdf":
                        P.set_pdf(path, name, bool(q.get("force")))
                    elif q["kind"] == "sfx":
                        P.add_sfx(int(q["id"]), path, name)
                    else:
                        P.add_audio(path, name)
                    path = None
                return self.send(state())
            d = json.loads(self.rfile.read(n) or b"{}")
            if u.path == "/volume":             # 만드는 중에도 바꿀 수 있다
                return self.send(dict(v=volume(d["v"])))
            if u.path == "/folder":             # 폴더 고르는 창. 고르는 동안 다른 요청을 막지 않는다
                return self.send(dict(path=ask_folder("음악이" if d.get("music") else "효과음이")))
            with LOCK:
                self.idle()
                if u.path == "/project":
                    edit_book(d)
                    return self.send(state())
                if not P:
                    raise ValueError("프로젝트를 먼저 만들거나 열어 주세요.")
                if u.path == "/analyze":
                    if not P.files:
                        raise ValueError("녹음 파일을 올려 주세요.")

                    def go(pr):
                        P.analyze(pr)
                        try:
                            P.fill(pr)
                        except (OSError, ValueError, RuntimeError) as e:   # 효과음을 못 찾아도 분석은 살린다
                            P.warn.append(f"효과음을 넣지 못했습니다. {e}")
                        try:
                            P.suggest(pr)
                        except (OSError, ValueError, RuntimeError) as e:
                            P.warn.append(f"음악을 고르지 못했습니다. {e}")
                    start(go, "준비 중")
                elif u.path == "/effects":
                    if d.get("find"):
                        P.look(int(d["id"]), str(d["find"]))
                    else:
                        if "on" in d or "folders" in d:
                            P.set_fx(d.get("on"), d.get("folders"))
                        if P.fx_on and P.folders and P.script:
                            start(lambda pr: P.fill(pr, "folders" in d or bool(d.get("fresh")), bool(d.get("again"))), "효과음을 고르는 중")
                elif u.path == "/music":
                    P.set_music(d)
                    if d.get("again") or ("folders" in d or "on" in d) and not P.cues:
                        start(lambda pr: P.suggest(pr, bool(d.get("again"))), "음악을 고르는 중")
                elif u.path == "/match":
                    start(P.match, "캐릭터를 찾는 중")
                elif u.path == "/render":
                    start(lambda pr: P.render(bool(d.get("wav")), d.get("fmt"), pr), "만드는 중")
                elif u.path == "/open":
                    if not P.result:
                        raise ValueError("먼저 트랙을 만들어 주세요.")
                    if not os.path.isdir(os.path.join(P.out, P.result["folder"])):
                        raise ValueError("결과 폴더가 옮겨지거나 지워졌습니다. 다운로드를 누르면 다시 만듭니다.")
                    open_folder(os.path.join(P.out, P.result["folder"]))
                elif u.path == "/save":
                    if not P.result or (d.get("f") and d["f"] not in P.result["tracks"] + P.result["files"]):
                        raise ValueError("파일이 없습니다. 트랙을 다시 만들어 주세요.")

                    def copy():
                        n = save_copy([d["f"]]) if d.get("f") else \
                            save_copy(P.result["tracks"], f"{safe(P.name)} {P.ep}화 캐릭터별 오디오")
                        return f"다운로드 폴더에 저장했습니다: {n}"
                    if not P.missing():
                        return self.send(dict(state(), note=copy()))

                    def again(pr):              # 결과 폴더에서 파일이 사라졌으면 다시 만들어 저장한다
                        P.render(*P.last, pr)
                        JOB["note"] = copy()
                    start(again, "결과 파일이 옮겨지거나 지워져 다시 만드는 중")
                elif u.path == "/review":           # 트랙을 만들기 전에도 검수표만 받을 수 있게
                    if not P.analyzed:
                        raise ValueError("먼저 분석을 실행하세요.")
                    n = f"검수표_{P.ep}화.pdf"
                    P.write_review(os.path.join(WORK, "files", n))
                    return self.send(dict(state(), note="다운로드 폴더에 저장했습니다: " + save_copy([n], src=os.path.join(WORK, "files"))))
                elif u.path == "/set":
                    self.apply(d)
                else:
                    return self.send(dict(error="없는 주소"), code=404)
            self.send(state())
        except OtherBook as e:
            self.send(dict(error=str(e), ask=True), code=400)
        except Exception as e:
            traceback.print_exc()
            self.close_connection = True
            self.send(dict(error=str(e)), code=400)
        finally:
            if path and os.path.exists(path):   # 받아들이지 못한 파일
                os.remove(path)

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
        for k in ("shorten", "fade"):
            if k in d:
                setattr(P, k, bool(d[k]))
        if "decide" in d:                       # {열쇠: keep/fix}. 고른 것만 적고 만든 결과는 그대로 둔다
            P.decide.update({str(k): v for k, v in d["decide"].items() if v in ("keep", "fix")})
            if "keep" not in d or P.keep.get(int(d["keep"])) == bool(d["on"]):
                P.sheets()
                return                          # 소리를 넣거나 뺐으면 다시 만들어야 하므로 아래로
        if "number" in d:                       # 순번과 표는 소리를 바꾸지 않으므로 만든 결과를 버리지 않는다
            return P.set_no(int(d["number"]), d.get("no"))
        if "table" in d or "review" in d:
            return P.set_sheets(d.get("table"), d.get("review"))
        if "lift" in d:
            P.lift = min(9., max(0., float(d["lift"])))
            P.save_prefs()
        if "out_fade" in d:
            P.out_fade = min(1., max(0., float(d["out_fade"])))
            P.save_prefs()
        if "raise" in d:
            (P.unlift.discard if d["on"] else P.unlift.add)(str(d["raise"]))
        if "pause" in d:
            (P.uncut.discard if d["on"] else P.uncut.add)(str(d["pause"]))
        if "narr_mono" in d or "cast_mono" in d:
            P.set_mono(d.get("narr_mono"), d.get("cast_mono"))
        if "pick" in d:
            P.chosen[int(d["pick"])] = int(d["take"]) if d["take"] is not None else None
        if "keep" in d:
            P.keep[int(d["keep"])] = bool(d["on"])
        if "nosfx" in d:
            P.drop_sfx(int(d["nosfx"]))
        if "fx" in d:
            P.use_fx(int(d["fx"]), int(d["n"]))
        P.result = None
        P.save()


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
