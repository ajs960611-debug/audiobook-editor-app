"""음악 자리와 곡 고르기. 오프닝과 엔딩은 완성본에서 잰 대로, 중간은 문맥으로 자리와 분위기를 제안한다."""
import os, re
import numpy as np
from . import audio
from .audio import SR, FR

# 분위기: 이름, 폴더 이름, 대본에 나오는 말. 폴더 이름이 겹치면 위에 있는 것이 먼저다
MOODS = dict(
    battle=("전투", r"전투|싸움|공격|battle|fight|combat", r"휘두르|휘둘|베어|베었|찔렀|찌르|공격|폭발|충격|부딪|튕겨|막아|막았|초식|비명|쓰러|덮쳐|날아들|쏟아|몰아쳐|몰아쳤|터져|일격|피를|검기|굉음"),
    grand=("웅장", r"웅장|훈련|epic|grand|heroic", r"훈련|수련|대군|천하|거대|출정|위풍|깃발|선봉|맹세|명령|중원|최강|하늘을 찌"),
    chase=("추적", r"추적|chase|pursuit", r"쫓|추적|도망|달아나|달아났|뒤를 따|놓치|흔적|서둘러|급히"),
    mystery=("신비", r"미스터리|신비|조사|myster|enigma", r"정체|비밀|의문|수상|이상한|이상했|알 수 없|기억|궁금|소문|전설"),
    tense=("긴장", r"긴장|텐션|tension|suspense|dark", r"살기|위험|긴장|노려|숨어|함정|포위|서늘|차가운|위협|죽일|죽이|기운이|인질|침묵|굳은|굳었"),
    sad=("슬픔", r"슬픔|슬픈|아련|로맨스|\bsad|emotional|romantic", r"눈물|울음|울었|슬픈|슬프|슬픔|죽음|그리워|미안|가슴이|떠나|이별|사랑|추억|주검|마지막|원망|숨을 거"),
    fun=("장난", r"장난|재미|농담|\bfun|comic|quirky", r"장난|농담|투덜|황당|엉뚱|킥킥|낄낄|머쓱|멋쩍"),
    bright=("밝음", r"기쁜|밝은|화사|happy|joy|bright", r"기뻐|기뻤|반가|즐거|환하게|환한|축하|행복|신이 나|웃음꽃"),
    calm=("평화", r"평화|잔잔|peace|calm|gentle|relax", r"차를 마|찻잔|햇살|햇빛|편안|평온|마을|아침|식사|산책|느긋|고요"),
)
SOUND = (".mp3", ".wav", ".aif", ".aiff", ".flac", ".m4a", ".ogg")
OPEN = re.compile(r"(^|[^a-z])(op|opening)([^a-z]|$)|오프닝", re.I)
NOT = re.compile(r"whoosh|효과음|전환|(^|[^a-z])(sfx|efx|sting|stinger)([^a-z]|$)", re.I)
FIRST, AFTER, SPARE = 1.1, 9., 2.5      # 오프닝이 들리기 시작하는 곳, 마지막 대사 뒤 엔딩이 이어지는 길이, 그 뒤의 무음 (초)
RISE, OPENING = 10., 0.                 # 마지막 대사가 끝난 뒤 엔딩을 키우는 만큼, 오프닝의 가장 큰 곳 (말소리 대비 dB)


def songs(folders):
    """[(경로, 분위기)]"""
    out = []
    for root in folders:
        try:
            os.listdir(root)
        except OSError:
            raise ValueError(f"음악 폴더를 열 수 없습니다: {root} (디스크가 연결됐는지, 맥에서는 시스템 설정 > 개인정보 보호 및 보안 > 파일 및 폴더에서 이 앱을 허용했는지 확인해 주세요.)")
        for d, ds, fs in os.walk(root):
            ds[:] = sorted(x for x in ds if not x.startswith("."))
            for f in sorted(fs):
                if f.lower().endswith(SOUND) and not f.startswith("._"):
                    out.append((os.path.join(d, f), mood_of(os.path.relpath(d, os.path.dirname(root)))))
    if not out and folders:
        raise ValueError("음악 폴더에서 소리 파일을 찾지 못했습니다.")
    return out


def mood_of(folder):
    import unicodedata
    for part in reversed(unicodedata.normalize("NFC", folder).split(os.sep)):
        for k, (_, p, _) in MOODS.items():
            if re.search(p, part, re.I):
                return k
    return None


def feel(units):
    """문장들의 분위기 [(점수, 분위기)] 높은 것부터"""
    t = " ".join(u["t"] for u in units)
    return sorted(((len(re.findall(p, t)) / max(6, len(units)), k) for k, (_, _, p) in MOODS.items()), reverse=True)


def clear(units):
    """분위기를 나타내는 말이 충분하고 한쪽으로 뚜렷한지"""
    (a, _), (b, _) = feel(units)[:2]
    n = max(6, len(units))
    return a * n > 2.5 and (a - b) * n > 1.5


def length(path):
    """곡 길이(초). 알 수 없으면 0"""
    import subprocess
    r = subprocess.run([audio.ffmpeg(), "-nostdin", "-i", path], capture_output=True, **({"creationflags": 0x08000000} if os.name == "nt" else {}))
    m = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.


def opening(lib):
    """오프닝으로 이름 붙인 파일. 여러 개면 오프닝 길이에 가까운 것"""
    ps = [p for p, _ in lib if OPEN.search(os.path.splitext(os.path.basename(p))[0])]
    return sorted(ps, key=lambda p: (round(abs(length(p) - 12.5)), not p.lower().endswith(".wav")))[:8]


def pick(lib, moods, used, turn, n=10):
    """분위기에 맞는 곡들. 이 화에서 이미 쓴 곡은 뒤로, 화마다 다른 곡부터"""
    out = []
    for m in moods:
        ps = [p for p, k in lib if k == m and not NOT.search(os.path.basename(p))]
        ps = ps[turn % len(ps):] + ps[:turn % len(ps)] if ps else []
        ps = sorted((p for p in ps if p not in out), key=lambda p: p in used)
        out += ps[:n if len(moods) == 1 else 4]         # 첫 분위기가 틀릴 수 있어 다음 분위기의 곡도 섞어 보여 준다
    return out[:12]


def places(script, rows):
    """음악을 넣을 만한 자리 [dict(role, a, b, mood)]. rows: 줄별 배치표 (최종 오디오 시간)"""
    at = {r["id"]: r for r in rows if r["type"] != "효과음"}
    us = [u for u in script if u["id"] in at and u["kind"] != "title"]
    if len(us) < 8:
        return []
    S, E = [at[u["id"]]["s"] for u in us], [at[u["id"]]["e"] for u in us]
    cut = {u["id"] for u in script if u["kind"] == "scene" or u["brk"]}             # 장면이 바뀌는 곳
    turn = [k for k in range(1, len(us)) if any(i in cut for i in range(us[k - 1]["id"] + 1, us[k]["id"] + 1))]
    head = [k for k in range(1, len(us)) if us[k]["u"] != us[k - 1]["u"]]           # 문단이 시작하는 곳
    end = E[-1]

    def stop(k, long):
        """k에서 시작한 음악이 끝날 문장: 장면이 바뀌기 전, 문단 끝"""
        lim = next((t for t in turn if t > k), len(us))
        ok = [h - 1 for h in head + [len(us)] if k < h <= lim and 35 <= E[h - 1] - S[k] <= long]
        return ok[-1] if ok else lim - 1

    def worth(k, j):
        new, old = feel(us[k:j + 1]), feel(us[max(0, k - 12):k])
        narr = np.mean([u["kind"] == "narr" for u in us[k:j + 1]])
        return new[0][0] + .3 * (new[0][0] - dict((m, v) for v, m in old).get(new[0][1], 0)) + .15 * narr + (.2 if k in turn else 0) + (.3 if clear(us[k:j + 1]) else 0)
    out = []
    last = [k for k in head if 50 <= end - S[k] <= 130 and not any(t > k for t in turn)] or [k for k in head if end - S[k] <= 130][:1]
    if last:
        z = max(last, key=lambda k: worth(k, len(us) - 1) - abs(end - S[k] - 95) / 200)
        out.append(dict(role="end", a=us[z]["id"], b=us[-1]["id"], mood=[m for _, m in feel(us[z:])]))
    else:
        z = len(us)
    lim, had = S[z] if z < len(us) else end, []
    for k in sorted((k for k in head if S[k] > S[0] + 20), key=lambda k: -worth(k, stop(k, 100))):
        j = stop(k, 100)
        if len(had) < 3 and E[j] - S[k] >= 25 and E[j] < lim - 25 and all(E[j] + 40 < S[a] or S[k] > E[b] + 40 for a, b in had):
            had.append((k, j))
    out += [dict(role="mid", a=us[k]["id"], b=us[j]["id"], mood=[m for _, m in feel(us[k:j + 1])], clear=clear(us[k:j + 1])) for k, j in had]
    return sorted(out, key=lambda c: c["a"])


def load(path, out):
    """곡을 읽어 두고 다시 쓴다. returns (n,2) float32"""
    if not os.path.exists(out):
        audio.to_pcm(path, out + ".tmp")
        os.replace(out + ".tmp", out)
    x = audio.open_pcm(out)
    if not len(x):
        raise ValueError(f"소리가 없는 곡입니다: {os.path.basename(path)}")
    return x


def _tile(x, n):
    """곡이 짧으면 3초 겹쳐 이어 붙인다."""
    y = np.asarray(x[:n], np.float32) / 2147483648
    k = min(3 * SR, len(x) // 4)
    while len(y) < n and k:
        z = np.asarray(x[:n - len(y) + k], np.float32) / 2147483648
        r = np.linspace(0, 1, k, dtype=np.float32)[:, None]
        y = np.concatenate([y[:-k], y[-k:] * np.sqrt(1 - r) + z[:k] * np.sqrt(r), z[k:]])
    return y[:n]


def lay(role, x, s, e, talk, under, last=None):
    """곡을 s~e초 자리에 맞춘다. talk = 말소리 크기(dB), under = 그보다 얼마나 작게. returns 시작 샘플, 소리"""
    if role == "open":
        env = audio.envelope(x[:30 * SR])
        on = np.flatnonzero(env > env.max() - 40)
        s = s - (on[0] / FR if len(on) else 0)          # 앞에 무음이 든 파일도 같은 때에 들리게
        a = max(0, int(-s * SR))
        y = np.array(np.asarray(x[a:a + int((e - max(0, s)) * SR)], np.float32) / 2147483648)
        w = np.convolve(10 ** (env / 10), np.ones(FR) / FR, "valid") if len(env) > FR else 10 ** (env / 10)
        g, fo, s = talk + OPENING - 10 * np.log10(w.max() + 1e-18), min(len(y), int(1.5 * SR)), max(0, s)
    else:
        y = _tile(x, int((e - s) * SR))
        env = audio.envelope((y * 2147483000).astype(np.int32))
        g = talk - under - float(np.median(env[env > env.max() - 40]))
        fo = min(len(y), int((2.5 if role == "end" else 4.) * SR))
    y *= 10 ** (g / 20)
    fi = min(len(y), int(.3 * SR)) if role != "open" else 0
    y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]
    if role == "end" and last is not None:              # 마지막 대사가 끝나면 앞으로 나온다
        t = np.clip((np.arange(len(y), dtype=np.float32) / SR + s - last - .3) / 1.5, 0, 1)
        y *= (10 ** (RISE * t / 20)).astype(np.float32)[:, None]
    if fo:
        y[-fo:] *= (np.linspace(1, 0, fo, dtype=np.float32) ** 1.5)[:, None]
    top = float(np.abs(y).max()) if len(y) else 0
    return int(s * SR), y * min(1., .8 / top) if top else y
