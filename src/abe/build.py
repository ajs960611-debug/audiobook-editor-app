"""고른 조각을 대본 순서대로 놓고 간격을 맞춘다."""
import numpy as np
from .audio import SR, FR

# 완성본 3개 화(121·138·142화)에서 잰 중앙값(초)
GAPS = dict(
    narr_sent=(0.85, "나레이션 안에서 문장 사이"),
    narr_narr=(1.07, "나레이션 문단 → 문단"),
    narr_dlg=(1.08, "나레이션 → 대사"),
    dlg_narr=(1.10, "대사 → 나레이션"),
    dlg_dlg=(0.98, "인물 → 다른 인물"),
    dlg_sent=(0.54, "한 인물 대사 안에서 문장 사이"),
    pause=(0.50, "문장 안의 쉼 (이보다 길면 줄임)"),
    dots=(0.70, "문장 안의 “……” 쉼 (이보다 길면 줄임)"),
    silent=(1.04, "“……” 무음 대사 자리"),
    sfx=(2.35, "효과음 자리"),
    title=(5.57, "화 제목 → 본문"),
    scene=(2.00, "장면 전환 (빨간 가로줄, 측정값 없음)"),
    head=(3.88, "맨 앞 무음"),
    tail=(6.42, "맨 뒤 무음"),
)
DEFAULTS = {k: v[0] for k, v in GAPS.items()}


def gap_type(a, b, between):
    if a["kind"] == "title":
        return "title"
    if any(m["kind"] == "sfx" for m in between):
        return "sfx"
    if any(m["kind"] == "silent" for m in between):
        return "silent"
    if b["brk"] or any(m["brk"] for m in between):
        return "scene"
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


def _cut(x, env, s, e, tight_s, tight_e, cuts=(), fade=.05):
    """앞뒤 여유(숨/잔향)를 조금 남겨 자르고 페이드. returns 소리, 앞여유 샘플, 뒤여유 샘플"""
    def quiet(t):                               # 이어 말한 곳은 근처에서 가장 조용한 지점
        a, b = max(0, int((t - .12) * FR)), min(len(env), int((t + .12) * FR))
        return (a + int(np.argmin(env[a:b]))) / FR if b > a else t
    s, e = quiet(s) if tight_s else s, quiet(e) if tight_e else e
    ps, pe = (0 if tight_s else .04), (0 if tight_e else .12)
    i0, i1 = max(0, int((s - ps) * SR)), min(len(x), int((e + pe) * SR))
    y = np.asarray(x[i0:i1], np.float32) / 2147483648
    fi, fo = min(len(y), int((.005 if tight_s else .03) * SR)), min(len(y), int((.008 if tight_e else .1) * SR))
    if fi:
        y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]
    if fo:
        y[-fo:] *= np.linspace(1, 0, fo, dtype=np.float32)[:, None]
    for a, b in sorted(cuts, reverse=True):     # 문장 안의 긴 쉼. 페이드를 꺼도 '틱' 소리는 나지 않게 2ms는 겹친다
        y = _join(y, int(a * SR) - i0, int(b * SR) - i0, fade or .002)
    return y, int(s * SR) - i0, i1 - int(e * SR)


def render(script, clips, gaps, sfx, get_audio, fade=.05):
    """
    clips: {문장id: [dict(file,s,e,tight_s,tight_e,cuts)]}, sfx: {문장id: 파일}
    returns 배치된 소리 [(시작 샘플, 소리, 화자)], 전체 샘플 수, 줄별 배치표
    """
    g = dict(DEFAULTS, **{k: float(v) for k, v in gaps.items()})
    place, rows = [], []
    t = int(g["head"] * SR)
    prev, between = None, []
    for u in script:
        if not clips.get(u["id"]):
            between.append(u)
            continue
        if prev is not None:
            kind = gap_type(prev, u, between)
            gap = g[kind]
            fx = [(m, np.asarray(get_audio(sfx[m["id"]])[0], np.float32) / 2147483648) for m in between if m["id"] in sfx]
            if fx:
                need = sum(len(y) for _, y in fx) / SR + .3 * (len(fx) + 1)
                gap = max(gap, need)
                at = t + int((gap - need) / 2 * SR) + int(.3 * SR)
                for m, y in fx:
                    place.append((at, y, "효과음"))
                    rows.append(dict(id=m["id"], s=at / SR, e=(at + len(y)) / SR, gap=None, type="효과음"))
                    at += len(y) + int(.3 * SR)
            t += int(round(gap * SR))
        else:
            kind, gap = None, None
        s0 = t
        for k, c in enumerate(clips[u["id"]]):
            x, env = get_audio(c["file"])
            y, a, b = _cut(x, env, c["s"], c["e"], c.get("tight_s"), c.get("tight_e"), c.get("cuts", ()), fade)
            if k:
                t += int(.18 * SR)              # 이어붙인 자리
            place.append((t - a, y, u["spk"]))
            t += len(y) - a - b
        rows.append(dict(id=u["id"], s=s0 / SR, e=t / SR, gap=gap, type=kind))
        prev, between = u, []
    return place, t + int(g["tail"] * SR), rows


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
