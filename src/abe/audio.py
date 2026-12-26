"""오디오 읽기/쓰기, 음성인식, 말소리 구간 찾기."""
import os, json, hashlib, subprocess, threading
import numpy as np

SR = 44100
FR = 300  # 레벨 측정 단위: 초당 300칸 (44100/147, 나누어떨어져야 시간이 밀리지 않음)
ASR_SR = 16000


def ffmpeg():
    if os.environ.get("ABE_FFMPEG"):
        return os.environ["ABE_FFMPEG"]
    from shutil import which
    if which("ffmpeg"):
        return "ffmpeg"
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(cmd, data=None):
    r = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        raise RuntimeError("오디오 변환 실패: " + r.stderr.decode("utf-8", "replace")[-400:])
    return r.stdout


def to_pcm(path, out):
    """어떤 형식이든 44.1kHz 스테레오 32bit PCM 파일로. 긴 녹음도 메모리를 쓰지 않게 디스크에 둔다."""
    _run([ffmpeg(), "-v", "error", "-nostdin", "-y", "-i", path, "-vn", "-ac", "2", "-ar", str(SR), "-f", "s32le", out])
    if os.path.getsize(out) < 8:
        raise RuntimeError("소리가 없는 파일입니다.")


def open_pcm(pcm):
    return np.memmap(pcm, np.int32, "r").reshape(-1, 2)


def load16k(path):
    return np.frombuffer(_run([ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1", "-ar",
                               str(ASR_SR), "-f", "f32le", "-"]), np.float32)


def save(path, x, bitrate="320k", mono=False):
    if mono:                                    # 좌우 평균. 좌우가 같은 녹음이면 크기도 그대로다
        x = x.mean(1)
    codec = ["-c:a", "libmp3lame", "-b:a", bitrate] if path.lower().endswith(".mp3") else ["-c:a", "pcm_s24le"]
    _run([ffmpeg(), "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1" if mono else "2", "-i", "-"] + codec + [path],
         memoryview(np.ascontiguousarray(x, np.float32)).cast("B"))


def envelope(x):
    """x: int32 (n,2). 1/300초마다의 레벨(dB)"""
    h, out = SR // FR, []
    n = len(x) // h
    for i in range(0, n, 30000):
        y = np.asarray(x[i * h:min(n, i + 30000) * h], np.float32) / 2147483648
        out.append((y ** 2).mean(1).reshape(-1, h).mean(1))
    return 20 * np.log10(np.sqrt(np.concatenate(out)) + 1e-9) if out else np.zeros(0)


def speech_runs(env):
    """말소리 구간 [[시작,끝],...]과 기준 레벨. 녹음 레벨과 바닥 소음에 맞춰 기준을 정한다."""
    if not len(env) or env.max() < -70:
        return [], -45.0
    loud = np.percentile(env[env > env.max() - 40], 75)
    floor = np.percentile(env, 5)
    th = float(np.clip(max(loud - 28, floor + 8), -80, loud - 12))
    q = env > th
    d = np.diff(np.r_[0, q.astype(int), 0])
    runs = []
    for s, e in zip(np.where(d == 1)[0] / FR, np.where(d == -1)[0] / FR):
        if runs and s - runs[-1][1] < .12:
            runs[-1][1] = float(e)
        else:
            runs.append([float(s), float(e)])
    return [r for r in runs if r[1] - r[0] > .05], th


# ---------- 음성인식 (들리는 그대로 적는 CTC 방식: 더듬거나 다시 읽은 것도 지우지 않는다) ----------
HOME = os.environ.get("ABE_DATA") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(HOME, "models", "sensevoice")
MODEL_URL = "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/"
MODEL_FILES = {"model.int8.onnx": 200_000_000, "tokens.txt": 100_000}
_model, _lock = None, threading.Lock()


def model_ready():
    return all(os.path.exists(os.path.join(MODEL_DIR, f)) and os.path.getsize(os.path.join(MODEL_DIR, f)) > n
               for f, n in MODEL_FILES.items())


def download_model(progress=lambda f: None):
    import ssl, certifi, urllib.request
    ctx = ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or certifi.where())
    os.makedirs(MODEL_DIR, exist_ok=True)
    for f, least in sorted(MODEL_FILES.items(), key=lambda t: t[1]):
        dst = os.path.join(MODEL_DIR, f)
        if os.path.exists(dst) and os.path.getsize(dst) > least:
            continue
        with urllib.request.urlopen(MODEL_URL + f, context=ctx, timeout=60) as r, open(dst + ".part", "wb") as o:
            total, got = int(r.headers.get("Content-Length") or 0), 0
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                o.write(b)
                got += len(b)
                if total:
                    progress(got / total)
        if total and got != total:
            raise RuntimeError("인식 모델 내려받기가 중간에 끊겼습니다. 다시 시도해 주세요.")
        os.replace(dst + ".part", dst)


def _recognizer():
    global _model
    if _model is None:
        import sherpa_onnx
        _model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=os.path.join(MODEL_DIR, "model.int8.onnx"), tokens=os.path.join(MODEL_DIR, "tokens.txt"),
            num_threads=max(1, min(4, os.cpu_count() or 2)), language="ko", use_itn=False)
    return _model


def _chunks(runs, gap, limit=25.):
    out = []
    for a, b in runs:
        if out and a - out[-1][1] < gap and b - out[-1][0] < limit:
            out[-1][1] = b
        else:
            out.append([a, b])
    return out


def transcribe(path, env, cache_dir, progress=lambda f: None):
    """returns dict(words, runs, th, dur, loud). words = 소리 조각별 글자와 시각"""
    h = hashlib.sha1(b"sensevoice-1")
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    cache = os.path.join(cache_dir, h.hexdigest()[:20] + ".json")
    if os.path.exists(cache):
        progress(1)
        with open(cache, encoding="utf-8") as f:
            return json.load(f)
    runs, th = speech_runs(env)
    x = load16k(path)
    words, pad = [], np.zeros(int(.2 * ASR_SR), np.float32)
    ch = _chunks(runs, .35)
    with _lock:
        r = _recognizer()
        for n, (a, b) in enumerate(ch):
            a0 = max(0, a - .1)
            st = r.create_stream()
            st.accept_waveform(ASR_SR, np.r_[pad, x[int(a0 * ASR_SR):int((b + .15) * ASR_SR)], pad])
            r.decode_stream(st)
            tk, ts = st.result.tokens, [float(t) - .2 + a0 for t in st.result.timestamps]
            for k, (w, t) in enumerate(zip(tk, ts)):
                t = min(max(t, a), b - .02)
                nx = ts[k + 1] if k + 1 < len(ts) else b
                words.append(dict(w=w, s=t, e=max(t + .02, min(nx, t + .4, b)), c=n))
            progress((n + 1) / len(ch))
    res = dict(words=words, runs=runs, th=th, dur=len(x) / ASR_SR,
               loud=float(np.percentile(env[env > th], 75)) if (env > th).any() else -90.)
    os.makedirs(cache_dir, exist_ok=True)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    return res
