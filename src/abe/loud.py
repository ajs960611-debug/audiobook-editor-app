"""작은 소리만 조금 올리기. 문장마다 한 가지 크기로만 올리고, 큰 소리는 줄이지 않는다."""
import numpy as np
from .audio import FR

NEAR = 2.       # 납품본에서 문장 대부분이 이 안에 모여 있다. 이보다 덜 작은 문장은 건드리지 않는다


def level(env, s, e):
    """말하는 부분만의 평균 크기(dB). 너무 짧으면 None"""
    p = 10 ** (env[int(s * FR):int(e * FR)] / 10)
    return float(10 * np.log10(p[p >= p.mean() / 10].mean() + 1e-18)) if len(p) >= .2 * FR else None


def find(script, clips, envs, most):
    """returns [dict(u, n, file, s, e, low, up)] 올릴 조각들. low = 가운데 크기보다 얼마나 작은지, up = 올릴 만큼(dB)"""
    got = [(u["id"], n, c, level(envs[c["file"]], c["s"], c["e"])) for u in script if u["kind"] in ("narr", "dlg")
           for n, c in enumerate(clips.get(u["id"], []))]
    got = [g for g in got if g[3] is not None]
    if not got or most <= 0:
        return []
    mid, out = float(np.median([g[3] for g in got])), []
    for u, n, c, l in got:
        peak = float(envs[c["file"]][int(c["s"] * FR):int(c["e"] * FR)].max())
        up = min(most, mid - l - NEAR, -9 - peak)       # 순간 크기가 넘치지 않는 만큼만
        if up >= .5:
            out.append(dict(u=u, n=n, file=c["file"], s=c["s"], e=c["e"], low=mid - l, up=up))
    return out
