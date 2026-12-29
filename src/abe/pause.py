"""한 문장 안의 긴 쉼 찾기. 말끝의 여운과 다음 말 앞의 숨은 살리고 가장 조용한 가운데만 덜어 낸다."""
import difflib, re
import numpy as np
from .audio import FR
from .match import norm

SLACK = .1      # 이만큼도 안 넘치면 그대로 둔다


def where(text, words, t):
    """대본에서 시각 t의 쉼이 있는 곳. returns (앞 글자까지의 위치, 다음 글자의 위치)"""
    idx = [i for i, c in enumerate(text) if norm(c)]
    a, b = norm("".join(w["w"] for w in words)), "".join(text[i] for i in idx)
    n = len(norm("".join(w["w"] for w in words if w["s"] < t)))
    m = n
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, False).get_opcodes():
        if i1 <= n <= i2:
            m = j1 + n - i1 if op == "equal" else j2 if n == i2 else j1
            break
    m = min(max(m, 0), len(idx))
    return idx[m - 1] + 1 if m else 0, idx[m] if m < len(idx) else len(text)


def trim(env, th, a, b, keep, low=3):
    """쉼 [a, b]초를 keep초로 줄이려면 덜어 낼 구간. 소리가 섞여 있으면 건드리지 않는 만큼만. 없으면 None"""
    keep = max(.12, keep)
    i, j = int(a * FR), int(b * FR)
    e = np.maximum(env[i:j], -90)
    n, lead, tail = len(e), int(min(.1, keep * .4) * FR), int(min(.06, keep * .3) * FR)
    h = max(1, int(.025 * FR))
    loud = np.array([e[max(0, k - h):k + h].max() for k in range(n)]) if n else e
    hit = np.r_[0, np.cumsum(e > th - low)]
    r = n - int(keep * FR)
    while r >= .08 * FR:
        c = np.arange(lead, n - tail - r)
        c = c[hit[c + r] == hit[c]] if len(c) else c
        if len(c):                              # 두 이음 자리가 모두 조용한 곳, 비슷하면 뒤쪽 숨을 더 남기는 곳
            cost = np.maximum(loud[c], loud[c + r]) + 2 * np.abs(c / max(1, n - r) - .4)
            k = int(c[np.argmin(cost)])
            return (i + k) / FR, (i + k + r) / FR
        r -= 3
    return None


def find(script, clips, recs, envs, gaps):
    """returns [dict(key, u, n, file, s, e, was, now, a, b, cut)] 줄일 쉼들. n = 그 문장의 몇 번째 조각"""
    out = []
    for u in script:
        if u["kind"] == "silent":               # 호흡 연기는 줄이지 않는다
            continue
        for n, c in enumerate(clips.get(u["id"], [])):
            rec = recs.get(c["file"])
            if not rec:
                continue
            runs = [r for r in rec["runs"] if r[1] > c["s"] and r[0] < c["e"]]
            words = None
            for (_, a), (b, _) in zip(runs, runs[1:]):
                if a < c["s"] or b > c["e"] or b - a <= min(gaps["pause"], gaps["dots"]) + SLACK:
                    continue
                if words is None:
                    words = [w for w in rec["words"] if c["s"] - .05 <= w["s"] < c["e"]]
                p, q = where(u["t"], words, (a + b) / 2)
                keep = gaps["dots" if re.search(r"…|\.\.", u["t"][p:q]) else "pause"]
                if b - a <= keep + SLACK:
                    continue
                cut = trim(envs[c["file"]], rec["th"], a, b, keep, 9 if u["kind"] == "dlg" else 3)      # 대사는 작게 잦아드는 소리도 남긴다
                if cut:
                    out.append(dict(key=f"{c['file']}:{a:.2f}", u=u["id"], n=n, file=c["file"], s=c["s"], e=c["e"],
                                    was=b - a, now=b - a - cut[1] + cut[0], a=p, b=q, cut=cut))
    return out
