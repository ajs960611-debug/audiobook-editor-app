"""고른 조각을 대본 순서대로 놓고 간격을 맞춘다."""
import numpy as np
from .audio import SR, FR

# 완성본 3개 화(121·138·142화)에서 잰 중앙값(초). 장면 전환은 * * *가 있는 완성본 7개 화에서 쟀다 (2.30~4.35초).
# “……” 호흡 앞뒤는 완성본 10개 화의 41곳에서,
# 효과음 앞뒤는 완성본 20여 개 화의 효과음 82곳에서 쟀다
GAPS = dict(
    narr_sent=(0.85, "나레이션 안에서 문장 사이"),
    narr_narr=(1.07, "나레이션 문단 → 문단"),
    narr_dlg=(1.08, "나레이션 → 대사"),
    dlg_narr=(1.10, "대사 → 나레이션"),
    dlg_dlg=(0.98, "인물 → 다른 인물"),
    dlg_sent=(0.50, "대사 안의 마침표(. ? !) 뒤"),
    pause=(0.50, "문장 안의 쉼 (이보다 길면 줄임)"),
    dots=(0.70, "문장 안의 “……” 쉼 (이보다 길면 줄임)"),
    silent=(1.04, "“……” 자리 (호흡을 찾지 못한 곳)"),
    breath_lead=(0.95, "말 → “……” 호흡"),
    breath_tail=(0.95, "“……” 호흡 → 말"),
    sfx=(2.35, "효과음 자리 (소리를 넣지 않은 곳)"),
    fx_lead=(0.87, "말 → 효과음"),
    fx_tail=(0.90, "효과음 → 말"),
    title=(5.57, "화 제목 → 본문"),
    scene=(3.0, "장면 전환 (* * *)"),
    head=(3.88, "맨 앞 무음"),
    tail=(6.42, "맨 뒤 무음"),
)
DEFAULTS = {k: v[0] for k, v in GAPS.items()}


def gap_type(a, b, between):
    if a["kind"] == "title":
        return "title"
    if any(m["kind"] == "scene" for m in between):
        return "scene"
    if any(m["kind"] == "sfx" for m in between):
        return "sfx"
    if any(m["kind"] in ("silent", "mark") for m in between):
        return "silent"
    if b["brk"] or any(m["brk"] for m in between):
        return "scene"
    if "silent" in (a["kind"], b["kind"]):
        return "breath_lead" if b["kind"] == "silent" else "breath_tail"
    if a["u"] == b["u"]:
        return "narr_sent" if a["kind"] == "narr" else "dlg_sent"
    x, y = (("dlg" if u["kind"] == "dlg" else "narr") for u in (a, b))
    return "dlg_dlg" if x == y == "dlg" and a["spk"] != b["spk"] else \
        "dlg_sent" if x == y == "dlg" else f"{x}_{y}"


def _join(y, i, j, fade):
    """y에서 i~j 샘플을 덜어 낸다. fade초 동안 앞소리는 서서히 줄이고 뒷소리는 서서히 올려 겹친다."""
    h = min(int(fade * SR) // 2, i, len(y) - j, (j - i) // 2)
    if h < 1:
        return np.concatenate([y[:i], y[j:]])
    r = np.linspace(1, 0, 2 * h, dtype=np.float32)[:, None]
    return np.concatenate([y[:i - h], y[i - h:i + h] * r + y[j - h:j + h] * r[::-1], y[j + h:]])


def _cut(x, env, s, e, tight_s, tight_e, cuts=(), fade=.05, dry=False, tail=.12, out=.1, room=1e9, lead=0.):
    """앞뒤 여유(숨/잔향)를 조금 남겨 자르고 페이드. out: 끝에서 서서히 줄이는 시간(초). 말이 아니라 말이 끝난 뒤의 여운에 건다.
    room: 말끝에서 다음 소리까지의 시간, lead: 말 앞에 남길 숨의 길이. returns 소리, 앞여유 샘플, 뒤여유 샘플"""
    def quiet(t):                               # 이어 말한 곳은 근처에서 가장 조용한 지점
        a, b = max(0, int((t - .12) * FR)), min(len(env), int((t + .12) * FR))
        return (a + int(np.argmin(env[a:b]))) / FR if b > a else t
    s, e = quiet(s) if tight_s else s, quiet(e) if tight_e else e
    ps, pe = (0 if tight_s else .04 + lead), (0 if tight_e else max(tail, min(out + .02, room)))
    i0, i1 = max(0, int((s - ps) * SR)), min(len(x), int((e + pe) * SR))
    if dry:                                     # 길이만 필요할 때
        y = range(i1 - i0 - sum(int(b * SR) - int(a * SR) for a, b in cuts))
        return y, int(s * SR) - i0, i1 - int(e * SR)
    y = np.asarray(x[i0:i1], np.float32) / 2147483648
    fi, fo = min(len(y), int((.005 if tight_s else .03) * SR)), min(len(y), int(max(.008, min(out, .03 if tight_e else pe)) * SR))      # 이어 말한 곳은 말이 깎이지 않게 짧게만
    if fi:
        y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]
    if fo:
        y[-fo:] *= (.5 + .5 * np.cos(np.linspace(0, np.pi, fo, dtype=np.float32)))[:, None]     # 시작과 끝이 모두 부드러운 곡선
    for a, b in sorted(cuts, reverse=True):     # 문장 안의 긴 쉼. 페이드를 꺼도 '틱' 소리는 나지 않게 2ms는 겹친다
        y = _join(y, int(a * SR) - i0, int(b * SR) - i0, fade or .002)
    return y, int(s * SR) - i0, i1 - int(e * SR)


def fade_end(env, th, e, stop, most=.8):
    """e초에 끝난 말의 여운이 잦아드는 데 걸리는 시간(초). 기준보다 작아져도 끊기지 않고 이어지는 소리는 말끝으로 본다."""
    a, b = int(e * FR), int(min(e + most, stop) * FR)
    near = env[a:int((e + 1.5) * FR)]
    if b <= a or not len(near):
        return .12
    low = max(th - 18, float(np.percentile(near, 5)) + 6)       # 녹음에 깔린 잡음보다는 커야 한다
    q = np.flatnonzero(env[a:b] > low)
    n = 0
    for k in q:
        if k - n > .05 * FR:                    # 끊겼다가 다시 나는 것은 다음 말 앞의 숨
            break
        n = k
    return float(max(.12, min(most, n / FR + .05)))


def _slots(items, gap, g, sfx, get_audio, dry, body={}):
    """효과음과 장면 전환 자리를 간격 안에 나눠 놓는다. returns 간격, [(문장, 시작 초, 길이 초, 소리)]"""
    fx = {m["id"]: get_audio(sfx[m["id"]])[0] for m in items if m["id"] in sfx}
    if fx:                                      # 소리를 넣은 곳: 앞뒤 간격은 정해진 만큼, 긴 잔향은 다음 말 밑으로
        lead, tail = g["fx_lead"], g["fx_tail"]
        long = [body.get(m["id"], len(fx[m["id"]]) / SR) if m["id"] in fx else
                max(.5, g["sfx" if m["kind"] == "sfx" else "scene"] - lead - tail) for m in items]
        need = lead + sum(long) + .3 * (len(items) - 1) + tail
        gap = max(need, g["scene"]) if any(m["kind"] == "scene" for m in items) else need
        at, out = lead + (gap - need) / 2, []
        for m, n in zip(items, long):
            y = fx.get(m["id"])
            out.append((m, at, n if y is None else len(y) / SR, y if y is None or dry else np.asarray(y, np.float32) / 2147483648))
            at += n + .3
        return gap, out
    used = sum(len(x) for x in fx.values()) / SR
    empty, pad = len(items) - len(fx), .3 * (len(items) + 1)
    gap = max(gap, used + .5 * empty + pad)
    most = lambda m: max(.5, g["sfx" if m["kind"] == "sfx" else "scene"] - .6)
    long = [len(fx[m["id"]]) / SR if m["id"] in fx else min(most(m), (gap - used - pad) / empty) for m in items]
    at, out = (gap - sum(long) - .3 * (len(items) - 1)) / 2, []
    for m, n in zip(items, long):
        y = fx.get(m["id"])
        out.append((m, at, n, y if y is None or dry else np.asarray(y, np.float32) / 2147483648))
        at += n + .3
    return gap, out


def tone(marks, n, hz=1000., level=.1):
    """효과음 넣을 구간에만 사인파가 나는 소리"""
    out = np.zeros((n, 2), np.float32)
    for m in marks:
        a, b = int(m["s"] * SR), min(n, int(m["e"] * SR))
        y = level * np.sin(2 * np.pi * hz * np.arange(b - a) / SR)
        k = min(len(y) // 2, int(.01 * SR))
        if k:
            y[:k] *= np.linspace(0, 1, k)
            y[-k:] *= np.linspace(1, 0, k)
        out[a:b] = y[:, None]
    return out


def render(script, clips, gaps, sfx, get_audio, fade=.05, dry=False, body={}, out=.1):
    """
    clips: {문장id: [dict(file,s,e,tight_s,tight_e,cuts)]}, sfx: {문장id: 파일}, body: {문장id: 잔향을 뺀 길이 초}
    returns 배치된 소리 [(시작 샘플, 소리, 화자)], 전체 샘플 수, 줄별 배치표, 효과음 자리 [dict(id,kind,s,e)]
    dry=True면 소리는 읽지 않고 시간만 셈한다
    """
    g = dict(DEFAULTS, **{k: float(v) for k, v in gaps.items()})
    place, rows, marks = [], [], []
    t = int(g["head"] * SR)
    prev, between, rest = None, [], 0

    def put(slots):
        for m, at, n, y in slots:
            s, e = t / SR + at, t / SR + at + n
            marks.append(dict(id=m["id"], kind=m["kind"], s=s, e=e, sound=m["id"] in sfx))
            if m["id"] in sfx:
                if y is not None:
                    place.append((int(s * SR), y, "효과음"))
                rows.append(dict(id=m["id"], s=s, e=e, gap=None, type="효과음"))
    for u in script:
        if not clips.get(u["id"]):
            between.append(u)
            continue
        if prev is not None:
            kind = gap_type(prev, u, between)
            gap = g[kind]
            items = [m for m in between if m["kind"] in ("sfx", "scene")]
            if not any(m["kind"] == "scene" for m in items) and (u["brk"] or any(m["brk"] for m in between)):
                items.append(dict(id=None, kind="scene"))
            if items:
                if len({m["kind"] for m in items}) > 1:     # 장면이 바뀌는 곳에 효과음도 있으면 둘 다 들어갈 만큼
                    gap = max(gap, g["scene"]) + g["sfx"]
                gap, slots = _slots(items, gap, g, sfx, get_audio, dry, body)
                put(slots)
            if kind == "dlg_sent":              # 여운이 끝난 뒤부터 다음 소리까지를 잰다
                t += rest + (0 if clips[u["id"]][0].get("tight_s") else int(.04 * SR))
            t += int(round(gap * SR))
        else:
            kind, gap = None, None
        s0 = t
        for k, c in enumerate(clips[u["id"]]):
            x, env = get_audio(c["file"])
            y, a, b = _cut(x, env, c["s"], c["e"], c.get("tight_s"), c.get("tight_e"), c.get("cuts", ()), fade, dry, c.get("tail", .12), out, c.get("room", 1e9), c.get("lead", 0.))
            if c.get("up") and not dry:         # 작은 소리만 조금 올린다
                y *= 10 ** (c["up"] / 20)
            if k:
                t += int(.18 * SR)              # 이어붙인 자리
            place.append((t - a, y, u["spk"]))
            t += len(y) - a - b
            rest = min(b, int(min(.25, c.get("tail", .12)) * SR))    # 페이드를 길게 해도 다음 말까지의 간격은 그대로. 방 안의 잔잔한 소음까지 여운으로 세지 않는다
        rows.append(dict(id=u["id"], s=s0 / SR, e=t / SR, gap=gap, type=kind))
        prev, between = u, []
    last = [m for m in between if m["kind"] == "sfx"] if prev is not None else []
    if last:                                    # 마지막 대사 뒤의 효과음
        gap, slots = _slots(last, g["sfx"], g, sfx, get_audio, dry, body)
        put(slots)
        t += int(gap * SR)
    return place, t + int(g["tail"] * SR), rows, marks


def mix(place, n, who=None, gain=1.):
    """전체 길이 n짜리 소리. who를 주면 그 화자들만 놓고 나머지는 완전한 무음으로 둔다."""
    out = np.zeros((n, 2), np.float32)
    for at, y, spk in place:
        if who is not None and spk not in who:
            continue
        if at < 0:
            y, at = y[-at:], 0
        y = y[:n - at]
        out[at:at + len(y)] += y
    if gain != 1.:
        out *= gain
    return out
