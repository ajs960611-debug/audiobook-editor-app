"""한 사람의 녹음을 대본과 맞춰 본다: 다시 읽은 곳(중복), 대본에 없는 말, 빠진 문장, 이어 읽은 곳."""
import re
import numpy as np

DIG = "영일이삼사오육칠팔구"
PACE = .09                                      # 아무리 빨리 말해도 한 글자에 이만큼(초)은 걸린다


def _num(m):
    n = int(m.group(0))
    if n == 0 or n > 99999999:
        return "".join(DIG[int(c)] for c in m.group(0))

    def four(k):
        s = ""
        for d, u in ((1000, "천"), (100, "백"), (10, "십"), (1, "")):
            q = k // d % 10
            if q:
                s += ("" if q == 1 and u else DIG[q]) + u
        return s
    return (four(n // 10000) + "만" if n >= 10000 else "") + four(n % 10000)


def norm(t):
    return re.sub(r"[^가-힣]", "", re.sub(r"\d+", _num, t))


def jamo(t):
    r = []
    for c in t:
        n = ord(c) - 0xAC00
        r.append((n // 588, n % 588 // 28, n % 28))
    return np.array(r, np.int16).reshape(-1, 3)


W = np.array([.4, .35, .25], np.float32)


def sim(a, b):
    """a가 b 안 어딘가와 얼마나 닮았는지 0~1 (편집거리, 시작/끝 자유)"""
    A, B = jamo(a), jamo(b)
    if not len(A) or not len(B):
        return 0.
    prev = np.zeros(len(B) + 1)
    for i in range(len(A)):
        c = 1 - ((B == A[i]) * W).sum(1)
        cur = np.empty(len(B) + 1)
        cur[0] = i + 1
        for j in range(len(B)):
            cur[j + 1] = min(prev[j] + c[j], prev[j + 1] + 1, cur[j] + 1)
        prev = cur
    return float(max(0, 1 - prev.min() / len(A)))


def viterbi(A, B, sent, wstart):
    """A 대본 음절, B 들린 음절. 뒤로 돌아가 다시 읽는 것을 허용한다. returns 들린 음절별 대본 위치(-1=없음)"""
    n, m = len(A), len(B)
    if not n or not m:
        return np.full(m, -1)
    INS0, INS, DEL = .55, .25, .5
    jump = np.full(n, 99., np.float32)
    jump[wstart] = 5.5
    jump[sent] = 4.
    idx = np.arange(n, dtype=np.float32) * DEL
    neg = np.float32(-1e6)
    fromM = np.zeros((m, n), np.int32)      # M 상태의 이전: +i+1 = P[i], 음수면 I[i]
    fromI = np.zeros((m, n), bool)          # True: 직전이 M
    M = I = None
    for j in range(m):
        s = ((A == B[j]) * W).sum(1).astype(np.float32) * 2 - 1
        if M is None:
            M = s - np.minimum(idx, 3.)
            I = np.full(n, -INS0, np.float32) - np.minimum(idx, 3.)
            continue
        P = np.maximum(M, I)
        useI = I > M
        lin = P + idx
        acc = np.maximum.accumulate(lin)
        arg = np.maximum.accumulate(np.where(lin >= acc, np.arange(n), 0))
        step = np.full(n, neg)
        step[1:] = acc[:-1] - idx[1:] + DEL
        src = np.zeros(n, np.int64)
        src[1:] = arg[:-1]
        k = int(P.argmax())
        jb = P[k] - jump
        uj = jb > step
        src = np.where(uj, k, src)
        nm = s + np.where(uj, jb, step)
        fromM[j] = np.where(useI[src], -(src + 1), src + 1)
        ni = np.maximum(M - INS0, I - INS)
        fromI[j] = M - INS0 >= I - INS
        M, I = nm, ni
    out = np.full(m, -1)
    i = int(np.maximum(M, I).argmax())
    st = M[i] >= I[i]
    for j in range(m - 1, -1, -1):
        if st:
            out[j] = i
            if j:
                q = int(fromM[j, i])
                st, i = q > 0, abs(q) - 1
        elif j:
            st = bool(fromI[j, i])
    return out


def _text(words, ids):
    t = ""
    for a in ids:
        w = words[a]["w"].replace("▁", " ")
        t += (" " if t and words[a].get("c") != words[a - 1].get("c") else "") + w
    return re.sub(r"\s+", " ", t).strip()


def analyze(rec, units):
    """
    rec: audio.transcribe 결과, units: 이 녹음에 들어 있어야 할 대본 문장들(순서대로)
    returns dict(takes={units 번호:[take]}, extras=[...], rate, heard)
    take = dict(s,e,p0,p1,cov,score,text)
    """
    words, runs = rec["words"], [tuple(r) for r in rec["runs"]]
    # 대본 음절열
    A, own, pos, sent, ws = [], [], [], [], []
    for ui, u in enumerate(units):
        k = 0
        for w in re.split(r"\s+", u["t"]):
            t = norm(w)
            if not t:
                continue
            (sent if k == 0 else ws).append(len(own))
            for c in t:
                A.append(c); own.append(ui); pos.append(k); k += 1
        u["n"] = k
    B, bw, bt = [], [], []
    wi = 0
    while wi < len(words):
        w, to = words[wi], wi + 1
        if w["w"].strip(" ▁").isdigit():        # 숫자는 '1 5 0'처럼 한 자씩 적힌다. 묶어서 읽어야 '백오십'이 된다
            while to < len(words) and words[to]["w"].isdigit() and words[to].get("c") == w.get("c"):
                to += 1
        t = norm("".join(x["w"] for x in words[wi:to]))
        for q, c in enumerate(t):
            d = (words[to - 1]["e"] - w["s"]) / len(t)
            B.append(c); bw.append(range(wi, to)); bt.append((w["s"] + q * d, w["s"] + (q + 1) * d))
        wi = to
    JA, JB = jamo("".join(A)), jamo("".join(B))
    path = viterbi(JA, JB, sent, ws)
    same = np.array([float(((JA[p] == JB[j]) * W).sum()) if p >= 0 else 0 for j, p in enumerate(path)])

    # 문장별로 이어진 묶음(occurrence) 만들기
    groups = []
    for j, p in enumerate(path):
        u = own[p] if p >= 0 else None
        g = groups[-1] if groups else None
        if g and u is not None and g["u"] == u and pos[p] > g["last"]:
            g["j"].append(j); g["last"] = pos[p]
        elif g and u is None and g["u"] is None:
            g["j"].append(j)
        else:
            groups.append(dict(u=u, j=[j], last=pos[p] if u is not None else 0))
    # 음성인식이 한 글자를 두 번 적어(었 었다) 이어진 한 문장이 둘로 나뉜 것은 다시 잇는다. 나눈 채로 두면 뒤쪽 말끝이 버려진다
    k = 1
    while k < len(groups):
        a, m = groups[k - 1], int(groups[k]["u"] is None and len(groups[k]["j"]) <= 2)      # 사이에 낀 한두 글자까지
        b = groups[k + m] if k + m < len(groups) else None
        js = a["j"] + (groups[k]["j"] if m else []) + (b["j"] if b else [])
        if b and a["u"] is not None and a["u"] == b["u"] and b["last"] > a["last"] and len(a["j"]) >= len(b["j"]) and same[js].mean() >= .8 and a["last"] - pos[path[b["j"][0]]] <= 1 \
                and all(bt[y][0] - bt[x][1] < .12 for x, y in zip(js[len(a["j"]) - 1:], js[len(a["j"]):len(js) - len(b["j"]) + 1])):
            a["j"], a["last"] = js, b["last"]
            del groups[k:k + m + 1]
        else:
            k += 1
    # 억지로 맞춘 묶음은 '대본에 없음'으로
    for g in groups:
        if g["u"] is None:
            continue
        n = units[g["u"]]["n"]
        if same[g["j"]].mean() < (.62 if len(g["j"]) > 3 else .72) or (len(g["j"]) <= 2 and n >= 6):
            g["u"] = None
    # 온전히 읽은 곳이 따로 있는데 어설프게만 닮은 것은 그 문장의 중복이 아니다
    full = {g["u"] for g in groups if g["u"] is not None and len(g["j"]) >= .8 * units[g["u"]]["n"]
            and same[g["j"]].mean() >= .8}
    for g in groups:
        if g["u"] in full and same[g["j"]].mean() < .78:
            g["u"] = None
    # 문장 중간의 짧은 군더더기(인식 오차)는 흡수
    k = 1
    while k < len(groups) - 1:
        a, x, b = groups[k - 1:k + 2]
        if x["u"] is None and a["u"] is not None and a["u"] == b["u"] and pos[path[b["j"][0]]] > a["last"]:
            missing = pos[path[b["j"][0]]] - a["last"] - 1
            txt = "".join(B[j] for j in x["j"])
            t = "".join(A[i] for i in range(len(A)) if own[i] == a["u"])
            again = len(txt) >= 3 and sim(txt, t) > .72
            if len(x["j"]) <= max(2, missing + 2) or (len(x["j"]) < 5 and not again):
                a["j"] += x["j"] + b["j"]; a["last"] = b["last"]
                del groups[k:k + 2]
                continue
        k += 1
    merged = []
    for g in groups:
        if merged and g["u"] is None and merged[-1]["u"] is None:
            merged[-1]["j"] += g["j"]
        elif g["u"] is None and len(g["j"]) <= 2 and merged and merged[-1]["u"] is not None \
                and bt[g["j"][0]][0] - bt[merged[-1]["j"][-1]][1] < .15:
            merged[-1]["j"] += g["j"]         # 어미가 조금 다르게 들린 정도
        else:
            merged.append(g)
    for k in range(len(merged) - 2, -1, -1):  # 문장 첫 음절이 다르게 들린 정도
        g, q = merged[k:k + 2]
        if g["u"] is None and q["u"] is not None and len(g["j"]) <= 2 and bt[q["j"][0]][0] - bt[g["j"][-1]][1] < .15:
            q["j"] = g["j"] + q["j"]
            del merged[k]

    # 한 문장 안에서 몇 초씩 떨어진 것은 다른 소리가 딸려 들어온 것이다. 나눠서, 문장답게 읽은 쪽만 그 문장으로 본다
    parts = []
    for g in merged:
        js, cut = g["j"], [0]
        cut += [k for k in range(1, len(js)) if bt[js[k]][0] - bt[js[k - 1]][1] > 4]
        bits = [js[a:b] for a, b in zip(cut, cut[1:] + [len(js)])]
        big = max(bits, key=len)
        for b in bits:
            own_it = g["u"] is not None and any(path[j] >= 0 and own[path[j]] == g["u"] for j in b) \
                and (b is big or (len(b) >= 4 and same[b].mean() >= .8))
            parts.append(dict(g, j=b, u=g["u"] if own_it else None))
    merged = parts

    items = []
    for g in merged:
        js = g["j"]
        it = dict(u=g["u"], s=bt[js[0]][0], e=bt[js[-1]][1], js=js,
                  text=_text(words, sorted({i for j in js for i in bw[j]})))
        if g["u"] is not None:
            ps = [pos[path[j]] for j in js if path[j] >= 0 and own[path[j]] == g["u"]]
            it.update(p0=min(ps), p1=max(ps), score=float(same[js].mean()))
        items.append(it)

    # 글자로 인식되지 않은 소리 (웃음, 감탄사 등)
    loud = rec["loud"]
    cov = [(w["s"], w["e"]) for w in words if norm(w["w"])]
    snd = []
    for a, b in runs:
        if any(x < b and y > a for x, y in cov):
            continue
        if snd and a - snd[-1][1] < .3:
            snd[-1][1] = b
        else:
            snd.append([a, b])
    for a, b in snd:
        if b - a >= .2:
            items.append(dict(u=None, s=a, e=b, js=[], text="", sound=True))
    items.sort(key=lambda t: t["s"])
    _place_sounds(items, units)
    _boundaries(items, runs)

    takes = {}
    for it in items:
        if it["u"] is not None:
            u = units[it["u"]]
            it["cov"] = (it["p1"] - it["p0"] + 1) / u["n"] if u["n"] else 1.
            takes.setdefault(it["u"], []).append(it)
    heard = sum(1 for j, p in enumerate(path) if p >= 0 and same[j] > .7)
    extras = []
    for k, it in enumerate(items):
        if it["u"] is not None:
            continue
        before = next((t["u"] for t in reversed(items[:k]) if t["u"] is not None), None)
        after = next((t["u"] for t in items[k + 1:] if t["u"] is not None), None)
        kind, like = "대본에 없는 말", None
        t = norm(it["text"])
        if it.get("sound"):
            kind = "글자로 인식 안 된 소리"
        elif len(t) >= 3:
            near = [q for q in range(max(0, (before or 0) - 2), min(len(units), (after or before or 0) + 3))]
            best = max(((sim(t, norm(units[q]["t"])), q) for q in near if units[q]["n"]), default=(0, 0))
            if best[0] >= .7:
                kind, like = "중복(말하다 다시 시작)", best[1]
        # 바로 옆 문장에 붙은 짧은 추임새는 연기의 일부로 보고 남긴다 (화면에서 끌 수 있음)
        q = items[k + 1] if k + 1 < len(items) else None
        p = items[k - 1] if k else None
        dq = q["s"] - it["e"] if q and q["u"] is not None else 99
        dp = it["s"] - p["e"] if p and p["u"] is not None else 99
        keep = 0 < len(t) <= 3 and like is None and min(dq, dp) < .6
        if keep:
            kind = "추임새 (대본에 없음)"
        elif it.get("sound") and min(dq, dp) < .5:
            keep = True                       # 문장에 바로 붙은 웃음·숨소리 연기
        side = "before" if dq <= dp and after is not None else "after"
        u = after if side == "before" else before
        extras.append(dict(kind=kind, s=it["s"], e=it["e"], text=it["text"], u=u if u is not None else after,
                           side=side if u is not None else "before", like=like, keep=keep))
    return dict(takes=takes, extras=extras, rate=heard / max(1, len(B)), heard="".join(B))


def _place_sounds(items, units):
    """인식 안 된 소리를, 바로 옆 문장의 빠진 앞/뒤 음절이나 통째로 빠진 짧은 대사에 연결."""
    have = {i["u"] for i in items if i["u"] is not None}
    k = 0
    while k < len(items):
        it = items[k]
        short = it["u"] is None and len(it["js"]) <= 3      # 웃음·감탄사는 "아", "하"처럼 엉뚱한 글자로 들린다
        if not (it.get("sound") or short) or it["u"] is not None:
            k += 1
            continue
        p = items[k - 1] if k else None
        q = items[k + 1] if k + 1 < len(items) else None
        if p and p["u"] is None and len(p["js"]) >= 4 and it["s"] - p["e"] < .5:        # 대본에 없는 말을 하던 중
            k += 1
            continue
        if q and q["u"] is not None and 0 < q["p0"] <= 6 and q["s"] - it["e"] < 1.5:
            q["s"], q["p0"], q["guess"] = it["s"], 0, True
            del items[k]
            continue
        if p and p["u"] is not None and 0 < units[p["u"]]["n"] - 1 - p["p1"] <= 6 and it["s"] - p["e"] < 1.5:
            p["e"], p["p1"], p["guess"] = it["e"], units[p["u"]]["n"] - 1, True
            del items[k]
            continue
        lo = next((i["u"] for i in reversed(items[:k]) if i["u"] is not None), -1)      # 사이에 다른 소리가 끼어 있어도 앞뒤 대사 사이에서만 찾는다
        hi = next((i["u"] for i in items[k + 1:] if i["u"] is not None), len(units))
        miss = [u for u in range(lo + 1, hi) if u not in have and units[u]["n"]]
        if miss and units[miss[0]]["kind"] != "title" and units[miss[0]]["n"] <= (10 if it.get("sound") else 5) and PACE * units[miss[0]]["n"] <= it["e"] - it["s"] < 1.2 + .4 * units[miss[0]]["n"]:      # 그 글자 수를 말할 만한 길이일 때만
            u = miss[0]
            it.update(u=u, p0=0, p1=units[u]["n"] - 1, score=.5, guess=True)
            have.add(u)
        k += 1


def _boundaries(items, runs):
    """이웃한 묶음 사이의 실제 무음에서 자르도록 시작/끝을 옮긴다 (순서를 지키는 최적 배정)."""
    if not items:
        return
    was = [(i["s"], i["e"]) for i in items]
    if runs:
        a = [r for r in runs if r[1] > items[0]["s"]]
        # 작은 웃음처럼 글자로 안 들린 소리로 시작하기도 한다. 이어진 소리의 한가운데서 자르면 뚝 끊겨 들린다
        items[0]["s"] = min(items[0]["s"], a[0][0]) if a and a[0][0] > items[0]["s"] - 2.5 else items[0]["s"]
        z = [r for r in runs if r[0] < items[-1]["e"]]
        items[-1]["e"] = z[-1][1] if z and z[-1][1] < items[-1]["e"] + 2.5 else items[-1]["e"]
    gaps = [(runs[k][1], runs[k + 1][0]) for k in range(len(runs) - 1) if runs[k + 1][0] - runs[k][1] >= .12]
    K, N = len(gaps), len(items) - 1
    G = np.array(gaps).reshape(-1, 2)
    best, trace = np.zeros(K + 1), []
    for x, y in zip(items, items[1:]):
        sc = np.full(K, -1e9)
        for k in np.where((G[:, 1] > x["e"] - .8) & (G[:, 0] < y["s"] + .8))[0]:
            dist = max(0, G[k, 0] - y["s"], x["e"] - G[k, 1])
            if G[k, 1] <= x["s"] or G[k, 0] >= y["e"]:
                continue
            sc[k] = min(G[k, 1] - G[k, 0], 1.2) - 1.6 * dist + .6
        tot = best[:-1] + sc
        cur, ch, run, rk = best.copy(), np.full(K + 1, -1), -1e9, -1
        for k in range(K):
            if tot[k] > run:
                run, rk = tot[k], k
            if run > cur[k + 1]:
                cur[k + 1], ch[k + 1] = run, rk
        trace.append(ch)
        best = cur
    p = K
    for i in range(N - 1, -1, -1):
        k = trace[i][p]
        x, y = items[i], items[i + 1]
        if k >= 0:
            x["e"], y["s"] = float(G[k, 0]), float(G[k, 1])
            p = k
        else:                                   # 쉬지 않고 이어 말한 곳
            m = (x["e"] + y["s"]) / 2
            x["e"] = y["s"] = m
            x["tight_e"] = y["tight_s"] = True
    for it, (s, e) in zip(items, was):          # 말과 한참 떨어진 작은 소리까지 딸려 들어오지 않게
        for (_, a), (b, _) in zip(runs, runs[1:]):
            if b - a > 1.5 and it["s"] < a and b <= s + .3:
                it["s"], it["tight_s"] = b, False
        for (_, a), (b, _) in zip(runs[::-1][1:], runs[::-1]):
            if b - a > 1.5 and b < it["e"] and a >= e - .3:
                it["e"], it["tight_e"] = a, False


def choose(ts, n, first):
    """쓸 테이크 고르기: 온전한 것 중 마지막(또는 첫) 것, 없으면 이어붙임."""
    ok = [t for t in ts if t["cov"] >= .8 and t["score"] >= max(x["score"] for x in ts) - .2]
    if ok:
        t = ok[0] if first else ok[-1]
        return [t], ("소리로 추정" if t.get("guess") and t["score"] <= .5 else "")
    parts, need = [], n
    for t in reversed(ts):
        if t["p0"] < need and (not parts or t["p0"] <= need - 2):
            parts.insert(0, dict(t, stop=need if parts else None))
            need = t["p0"]
        if need <= 1:
            break
    single = max(ts, key=lambda t: t["cov"])
    got = sum(min(p["p1"] + 1, p["stop"] or n) - p["p0"] for p in parts) / max(1, n)
    if len(parts) > 1 and got > single["cov"] + .1:
        for p in parts:                         # 뒤 조각과 겹치는 꼬리는 자른다
            if p["stop"] is not None and p["p1"] >= p["stop"]:
                f = (p["stop"] - p["p0"]) / (p["p1"] - p["p0"] + 1)
                p["e"], p["tight_e"] = p["s"] + (p["e"] - p["s"]) * f, True
        return parts, "이어붙임"
    return [single], "일부 누락" if single["cov"] < .7 else ""


def absent(text, heard):
    """대본 문장에서 말하지 않은 어절들. returns [(시작, 끝)] 글자 위치. 다르게 들렸을 뿐인 어절은 넣지 않는다."""
    words = [(m.start(), m.end(), norm(m[0])) for m in re.finditer(r"\S+", text)]
    own = [k for k, w in enumerate(words) for _ in w[2]]
    A, B = jamo("".join(w[2] for w in words)), jamo(norm(heard))
    n, m = len(A), len(B)
    if not n:
        return []
    # 들린 말은 대본에서 이어진 덩어리이므로, 건너뛰기를 새로 시작할 때마다 값을 물린다. 상태 0=맞춤, 1=대본 건너뜀, 2=들린 말 건너뜀
    D = np.full((n + 1, m + 1, 3), -1e9)
    D[0, 0, 0] = 0
    D[1:, 0, 1], D[0, 1:, 2] = 0, -.4 * np.arange(1, m + 1)
    S = np.array([((B == a) * W).sum(1) * 2 - 1 for a in A]).reshape(n, m)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            D[i, j, 0] = D[i - 1, j - 1].max() + S[i - 1, j - 1]
            D[i, j, 1] = max(D[i - 1, j, 1], max(D[i - 1, j, 0], D[i - 1, j, 2]) - (.8 if j < m else 0)) - (.02 if j < m else 0)
            D[i, j, 2] = max(D[i, j - 1, 2], max(D[i, j - 1, 0], D[i, j - 1, 1])) - .4
    said, i, j, st = [0] * len(words), n, m, int(D[n, m].argmax())
    while i and j:
        if st == 0:
            said[own[i - 1]] += S[i - 1, j - 1] >= 0
            i, j = i - 1, j - 1
            st = int(D[i, j].argmax())
        elif st == 1:
            g = .8 if j < m else 0
            i -= 1
            st = int((D[i, j] - [g, 0, g]).argmax())
        else:
            j -= 1
            st = int(D[i, j].argmax())
    out, on = [], False
    for (s, e, w), k in zip(words, said):
        if w and k < len(w) / 2:
            if on:
                out[-1][1] = e
            else:
                out.append([s, e])
            on = True
        elif w:
            on = False
    return [tuple(x) for x in out]


def both(X, Y):
    """두 목록에 다 들어 있는 자리"""
    return [(max(a, c), min(b, d)) for a, b in X for c, d in Y if max(a, c) < min(b, d)]
