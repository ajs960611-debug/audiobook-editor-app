"""“…….” 대사의 호흡 찾기. 글자로 들리지 않으므로 앞뒤 대사 사이라는 '자리'로 찾는다.
성우별 녹음의 시간이 서로 맞물려 있으면 다른 인물의 앞뒤 대사 시간까지 써서 자리를 좁힌다."""
import bisect
import numpy as np
from .audio import FR
from .match import PACE, norm, choose
from .stray import meaning

SHORT = 10                                      # 이보다 긴 대사는 글자로 찾은 것만 믿는다


def doubtful(ts):
    """글자가 아니라 소리만으로 어림한 대사인지"""
    return all(t.get("guess") and t["score"] <= .5 for t in ts)


def _order(xs):
    """[(차례, 시작, 끝)]에서 시간이 거꾸로 가지 않는 가장 긴 줄기"""
    tail, at, back = [], [], []
    for k, x in enumerate(xs):
        p = bisect.bisect_right(tail, x[1])
        tail[p:p + 1], at[p:p + 1] = [x[1]], [k]
        back.append(at[p - 1] if p else -1)
    out, k = [], at[-1] if at else -1
    while k >= 0:
        out.append(xs[k])
        k = back[k]
    return out[::-1]


def _sounds(env, th, used, words):
    """이미 쓴 말소리와 그 여운을 뺀 나머지 소리 [(시작, 끝, 말소리만큼 큰지)]"""
    low = float(np.clip(np.percentile(env, 5) + 10, -62, max(-55, min(th, -50))))
    on, block = env > low, np.zeros(len(env), bool)
    for s, e in used:
        i, j = max(0, int((s - .04) * FR)), int(e * FR)
        z = min(len(env), j + int(.7 * FR))
        rest = np.flatnonzero(~on[j:z])
        block[i:j + (int(rest[0]) if len(rest) else z - j)] = True
    d = np.diff(np.r_[0, (on & ~block).astype(int), 0])
    runs = []
    for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
        if runs and a - runs[-1][1] < .25 * FR and not block[runs[-1][1]:a].any():
            runs[-1][1] = int(b)
        else:
            runs.append([int(a), int(b)])
    out, talk = [], -1e9
    for a, b in runs:
        near = bool(block[b:b + int(.3 * FR)].any())        # 바로 다음 말을 위해 들이쉰 숨은 호흡 연기가 아니다
        said = norm("".join(w["w"] for w in words if w["s"] < b / FR and w["e"] > a / FR))
        said = 9 if len(said) >= 3 and meaning(said) else len(said)       # 엔지니어에게 한 말은 대사 자리에 넣지 않는다
        if said > 4 or a - talk < .5 * FR:      # 대본에 없는 말과 그 말의 뒷부분
            talk = b
            continue
        if b - a < (.5 if near else .15) * FR or env[a:b].max() < low + 10:
            continue
        out.append((a / FR, b / FR, bool((env[a:b] > th).sum() > .1 * FR), b >= len(env) or bool(block[b])))
    return out


def _share(ps, k, talk):
    """소리들을 k개의 대사에 차례대로 나눈다. 모자라면 있는 만큼만"""
    gs = []
    for p in ps:
        if gs and p[0] - gs[-1][-1][1] < 1.2:
            gs[-1].append(p)
        else:
            gs.append([p])
    size = lambda g: (any(p[2] for p in g), sum(p[1] - p[0] for p in g))      # 다른 사람 말이 새어 든 작은 소리보다 또렷한 소리가 먼저다
    if len(gs) > k:
        gs = sorted(sorted(gs, key=size)[-k:])
    if len(gs) < k:                             # 여운으로 이어진 소리는 말소리 사이의 틈에서도 나눈다
        gs = [[q for p in g for q in _split(p, talk)] for g in gs]
    while len(gs) < k:
        cut = max(((g[i][0] - g[i - 1][1], n, i) for n, g in enumerate(gs) for i in range(1, len(g))), default=None)
        if not cut:
            break
        _, n, i = cut
        gs[n:n + 1] = [gs[n][:i], gs[n][i:]]
    return gs


def _split(p, talk):
    rs = [r for r in talk if r[1] > p[0] and r[0] < p[1]]
    at = [p[0]] + [b[0] - .05 for a, b in zip(rs, rs[1:]) if b[0] - a[1] >= .2] + [p[1]]
    return [(a, b, p[2], p[3] and b == p[1]) for a, b in zip(at, at[1:])]


def settle(script, files, recs, takes, extras, first=False):
    """takes와 extras를 고쳐 쓴다. 자리가 틀린 어림짐작은 버리고, 앞뒤 대사 사이의 소리를 제 대사에 붙인다.
    files: [dict(spk, env)], returns 녹음끼리 시간이 맞물리는지"""
    sure, n = {}, {u["id"]: len(norm(u["t"])) for u in script}
    for k, u in enumerate(script):
        ts = takes.get(u["id"])
        if ts and not doubtful(ts):
            c, _ = choose(ts, ts[0]["n"], first)
            sure[k] = (c[0]["file"], c[0]["s"], c[-1]["e"])
    ks = sorted(sure)
    pairs = [(sure[a], sure[b]) for a, b in zip(ks, ks[1:]) if sure[a][0] != sure[b][0]]
    synced = len(pairs) >= 8 and sum(-.5 <= b[1] - a[1] and b[1] - a[2] < 30 for a, b in pairs) >= .9 * len(pairs)
    line = {None: _order([(k, *sure[k][1:]) for k in ks])} if synced else \
        {f: _order([(k, *sure[k][1:]) for k in ks if sure[k][0] == f]) for f in recs}

    def room(k, f):
        l = line[None if synced else f]
        return (max((x[2] for x in l if x[0] < k), default=0.), min((x[1] for x in l if x[0] > k), default=1e9))
    free = {}
    for f, r in recs.items():
        used = [(t["s"], t["e"]) for ts in takes.values() if not doubtful(ts) for t in ts if t["file"] == f] \
            + [(x["s"], x["e"]) for x in extras if x["file"] == f and x["like"] is not None]
        free[f] = _sounds(files[f]["env"], r["th"], used, r["words"])
    groups = {}
    for k, u in enumerate(script):
        ts = takes.get(u["id"])
        if u["kind"] == "silent" or (u["kind"] == "dlg" and n[u["id"]] <= SHORT and (not ts or doubtful(ts))):
            for f in recs:
                if u["spk"] in files[f]["spk"]:
                    groups.setdefault((f, *room(k, f)), []).append(u)
    new = {}
    for (f, lo, hi), us in groups.items():
        us = [u for u in us if u["id"] not in new]
        if not us or not (synced or any(u["kind"] == "silent" for u in us)):
            continue                            # 시간이 맞물리지 않으면 “…….”이 있는 곳만 다시 본다
        ps = [p for p in free[f] if lo - .2 <= (p[0] + p[1]) / 2 <= hi + .2]
        if all(u["kind"] == "dlg" for u in us):
            ps = [p for p in ps if p[2]]
        gs = _share(ps, len(us), recs[f]["runs"])
        while len(us) > len(gs):                # 소리가 모자라면 글자가 있는 대사가 먼저다
            us.remove(next((u for u in reversed(us) if u["kind"] == "silent"), us[-1]))
        for u, g in zip(us, gs):
            s, e, old = g[0][0], g[-1][1], takes.get(u["id"])
            if u["kind"] == "dlg":
                if old and old[0]["file"] == f and old[0]["s"] < e and old[0]["e"] > s:
                    rs = [r for r in recs[f]["runs"] if r[1] > s and r[0] < e]     # 이미 제자리에 있던 어림. 이어진 앞뒤 소리까지 넣는다
                    new[u["id"]] = dict(old[0], s=min([old[0]["s"]] + [r[0] for r in rs]), e=max([old[0]["e"]] + [r[1] for r in rs]))
                    continue
                rs = [r for r in recs[f]["runs"] if r[1] > s and r[0] < e]
                s, e = (max(s, rs[0][0]), min(e, rs[-1][1])) if rs else (s, e)
                if e - s < PACE * n[u["id"]]:   # 그 글자 수를 말하기에는 너무 짧다. 빠진 대사로 알리는 편이 낫다
                    continue
            new[u["id"]] = dict(s=s, e=e, p0=0, p1=max(0, n[u["id"]] - 1), cov=1., score=.5, guess=True, file=f, n=max(1, n[u["id"]]),
                                tight_s=False, tight_e=g[-1][3], text="".join(w["w"] for w in recs[f]["words"] if w["s"] < e and w["e"] > s).strip())
    hit = lambda a, b: a["file"] == b["file"] and a["s"] < b["e"] and b["s"] < a["e"]
    loose = []
    for k, u in enumerate(script):
        ts = takes.get(u["id"])
        if u["id"] in new or not ts or not doubtful(ts):
            continue
        t = ts[0]
        lo, hi = room(k, t["file"])
        if any(hit(t, x) for x in new.values()) or (synced and not lo - .2 <= (t["s"] + t["e"]) / 2 <= hi + .2):
            loose.append(dict(t, u=u["id"]))
            del takes[u["id"]]
    for sid, t in new.items():
        loose += [dict(x, u=sid) for x in takes.get(sid, []) if not any(hit(x, y) for y in new.values())]
        takes[sid] = [t]
    left = []
    for x in extras:                            # 제자리를 찾은 소리는 '대본에 없음'에서 뺀다
        if not any(hit(x, t) for t in new.values()):
            left.append(x)
            continue
        loose += [dict(file=x["file"], s=a, e=b, u=x["u"]) for a, b in recs[x["file"]]["runs"] if a >= x["s"] - .01 and b <= x["e"] + .01]
    for x in loose:
        if x["e"] - x["s"] >= .2 and not any(hit(x, t) for t in list(new.values()) + left):
            left.append(dict(kind="글자로 인식 안 된 소리", s=x["s"], e=x["e"], text="", u=x["u"], side="after", like=None, keep=False, file=x["file"]))
    extras[:] = [dict(x, id=i) for i, x in enumerate(left)]
    return synced
