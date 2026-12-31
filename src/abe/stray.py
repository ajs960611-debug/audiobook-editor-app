"""대본의 문장과 짝을 짓지 못한 소리 정리. 연기로 보이면 제 대사에 붙이고, 엔지니어에게 한 말로 보이면 무슨 말인지 짐작해 알려 준다."""
import re
import numpy as np
from .audio import SR, FR
from .check import sounds
from .match import norm, sim

NEAR = 2.5                                      # 제 대사에서 이만큼(초) 안에 난 소리는 그 대사의 연기로 본다
TALK, LEFT, ADDED, PLAY, SLOT = "엔지니어에게 한 말로 보임", "뺀 소리", "대본에 없지만 넣은 말", "대사에 붙은 소리", "효과음 글자를 읽은 소리"
FAINT = "아주 작은 소리"                        # 헤드폰이나 옆 마이크로 새어 든 소리
# 위에서부터 먼저 맞는 것으로 본다. 글자는 띄어쓰기를 뺀 것
SAYS = [(re.compile(p), w) for p, w in (
    (r"다시(할|한|읽|갈|가|해|들|하|부탁)|^(아|네|예|어|음)*다시(요|네)?$|한번(만)?더|처음부터|틀렸|틀린|죄송|미안합|실수|씹[혔었]|꼬였|잘못(읽|했|봤)", "틀렸거나 마음에 들지 않아 다시 읽겠다는 말"),
    (r"(맞나|맞아|맞죠|맞습니까|인가|일까|될까|할까|갈까|되나|하나|읽나|거죠|건가|건데|괜찮나|괜찮아|어때|들리)요?$|맞습니까|어떻게(할|읽|해|하)|뭐라고(하|읽|해|요)|이거(어떻게|뭐|맞)|발음|오타|대본", "읽는 법이나 연기, 대본에 대해 묻는 말"),
    (r"잠깐만|잠시만|물(좀|한)|쉬었다|목이", "잠깐 멈추자는 말"),
    (r"(갈|할|읽을|시작할|이어갈)게요|가겠습니다|시작하겠|읽겠습니다|이어서(갈|할|가|하)|여기(서)?부터", "이제 읽기 시작하겠다는 말"),
    (r"^(아|어|음)*(네|넵|넹|예|옙|알겠습니다|알겠어요|오케이|좋아요|좋습니다|괜찮습니다|괜찮아요|감사합니다|수고하셨습니다)+$", "엔지니어의 말에 대답한 말"))]


def meaning(text):
    t = norm(text)
    return next((w for p, w in SAYS if p.search(t)), "") if t else ""


def top(f, s, e):
    """그 소리의 가장 큰 크기(dB)"""
    return float(max(f["env"][int(s * FR):int(e * FR) + 1], default=-99.))


def voiced(pcm, s, e):
    """목소리로 낸 소리의 비율 0~1. 숨소리는 인식기가 '예'처럼 엉뚱하게 적기도 해서 가려야 한다."""
    y = np.asarray(pcm[int(s * SR):int(e * SR)], np.float32).mean(1)[::4] / 2147483648
    n, sr, r = 440, SR // 4, []
    for i in range(0, len(y) - 2 * n, 110):
        w = y[i:i + 2 * n] - y[i:i + 2 * n].mean()
        p = float((w ** 2).mean())
        if p > 1e-9:
            c = np.fft.irfft(np.abs(np.fft.rfft(w, 4096)) ** 2)[:n]
            r.append((10 * np.log10(p), float(c[sr // 400:sr // 70].max() / c[0])))
    peak = max((a for a, _ in r), default=0)
    r = [b for a, b in r if a > peak - 20]
    return float(np.mean(np.array(r) > .6)) if r else 0.


def found(script, files, takes, extras, hear):
    """어느 녹음에서도 못 찾은 대사를, 그 성우의 녹음에서 앞뒤 대사 사이에 남은 소리와 짝짓는다.
    감탄사나 숨을 섞은 짧은 대사는 글자로 거의 안 들려서 '대본에 없는 소리'로 남곤 한다. extras에서 쓴 것은 뺀다."""
    at = {u["id"]: k for k, u in enumerate(script)}
    for u in script:
        want = norm(u["t"])
        if takes.get(u["id"]) or u["kind"] not in ("narr", "dlg", "title") or not want:
            continue
        best = None
        for fi, f in enumerate(files):
            if u["spk"] not in f["spk"]:
                continue
            lines = [(at[i], t["s"], t["e"]) for i, ts in takes.items() for t in ts if t["file"] == fi]
            lo = max((x for x in lines if x[0] < at[u["id"]]), default=(0, 0., 0.))[2]
            hi = min((x for x in lines if x[0] > at[u["id"]]), default=(0, 1e9, 0.))[1]
            for x in extras:
                if x["file"] != fi or x["s"] < lo - .1 or x["e"] > hi + .1:
                    continue
                bits = []                       # 딸려 들어온 잡음은 떼고 크게 난 소리만
                for a, b in f["runs"]:
                    a, b = max(a, x["s"]), min(b, x["e"])
                    if b - a > .05 and max(f["env"][int(a * FR):int(b * FR) + 1], default=-99.) >= f["th"] + 6:
                        if bits and a - bits[-1][1] < 1.2:
                            bits[-1][1] = b
                        else:
                            bits.append([a, b])
                for s, e in bits:
                    said = [norm(hear(fi, s, e, v)) for v in (1., .92, 1.08)]
                    like = max(sim(want, h) if h else 0. for h in said)
                    part = sorted(sim(h, want) if h else 0. for h in said)[1]
                    fits = .1 * len(want) <= e - s <= .45 * len(want) + 1. + .8 * u["t"].count("……")
                    talk = sum(bool(meaning(h)) for h in said) >= 2
                    if like >= .55 or (part >= .7 and fits and len(want) <= 10 and not talk):
                        best = max(best or (0,), (like + part, fi, s, e, x["id"], said[0]))
        if best:
            _, fi, s, e, k, text = best
            takes[u["id"]] = [dict(s=s, e=e, p0=0, p1=len(want) - 1, cov=1., score=.5, text=text, guess=True, tight_s=False, tight_e=False, file=fi, n=len(want))]
            extras[:] = [x for x in extras if x["id"] != k]
    for k, x in enumerate(extras):
        x["id"] = k


def along(script, files, takes, hear):
    """녹음에 따로 없는 짧은 말 가운데, 앞 문장에 붙여 쉬지 않고 읽은 것. returns {문장: 앞 문장}"""
    say, out = lambda t: "".join(s for s, _ in sounds(t)), {}
    for p, u in zip(script, script[1:]):
        want = say(u["t"])
        if takes.get(u["id"]) or u["kind"] not in ("narr", "dlg") or (p["u"], p["spk"]) != (u["u"], u["spk"]) or not 4 <= len(want) <= 14 or say(p["t"]).endswith(want):
            continue
        for t in takes.get(p["id"], []):
            e = max((b for a, b in files[t["file"]]["runs"] if a < t["e"] and b > t["s"] and b - a >= .15), default=t["e"])       # 뒤에 떨어진 잡음은 빼고 듣는다
            e = min(e, t["e"])
            if sum(say(hear(t["file"], s, e, v)).endswith(want) for s in (t["s"], max(t["s"], e - .5 - .15 * len(want) / 2)) for v in (1., .92, 1.08)) >= 2:
                out[u["id"]] = p["id"]
                break
    return out


def sort(script, files, takes, extras, narr, hear):
    """extras의 kind, keep, u, side, why를 고쳐 쓴다. files: [dict(spk, pcm, env, th)], hear(파일, 시작, 끝, 빠르기) -> 글자"""
    at = {u["id"]: k for k, u in enumerate(script)}
    ep = next((int(m[1]) for u in script if u["kind"] == "title" and (m := re.match(r"(\d+)", u["t"]))), None)
    for fi in {x["file"] for x in extras}:
        f = files[fi]
        lines = sorted((t["s"], t["e"], i) for i, ts in takes.items() for t in ts if t["file"] == fi)
        mine = sorted((x for x in extras if x["file"] == fi), key=lambda x: x["s"])
        for x in mine:
            if x["like"] is not None:           # 말하다 다시 시작한 곳
                continue
            s, e = x["s"], x["e"]
            p, q = max((l for l in lines if l[0] < s), default=None), min((l for l in lines if l[0] >= s), default=None)
            dp, dq = s - p[1] if p else 99., q[0] - e if q else 99.
            for o in mine:                      # 이미 붙인 소리에 이어진 소리는 거기서부터 잰다
                if o is not x and o["keep"] and "why" in o and o["side"] == "after" and p and o["u"] == p[2] and 0 <= s - o["e"] < dp:
                    dp = s - o["e"]
            x["why"] = ""
            if not p and not q:
                x["keep"] = False
                continue
            if max(f["env"][int(s * FR):int(e * FR) + 1], default=-99.) < f["th"] + 6:
                x.update(kind=FAINT, keep=False)
                continue
            side = "before" if q and dq <= dp else "after"
            x["u"], x["side"] = (q if side == "before" else p)[2], side
            near, t = min(dp, dq), norm(x["text"])
            if narr in f["spk"] and p and q and len(t) <= 6:
                lo, hi = sorted((at[p[2]], at[q[2]]))
                w = next((u["t"] for u in script[lo + 1:hi] if u["kind"] == "sfx"), None)
                if w:
                    x.update(kind=SLOT, keep=False, why=f"대본의 효과음 글자 “{w}” 자리에서 난 소리입니다. 그 자리에는 효과음을 넣습니다.")
                    continue
            said = [x["text"]] + [hear(fi, s, e, v) for v in (1., .92, 1.08)] if t else []
            if ep and sum(any(abs(int(n) - ep) <= 1 for n in re.findall(r"\d{2,}", h)) for h in said) >= 2:
                x.update(kind=TALK, keep=False, why="화 번호를 말한 소리로 보여 뺐습니다.")
                for o in mine:                  # 번호를 말하기 직전에 목을 가다듬은 소리
                    if o["e"] <= s and p and o["s"] >= p[1] and s - o["e"] < 1.5 and o["keep"] and not norm(o["text"]):
                        o.update(kind=LEFT, keep=False, why="화 번호를 말하기 바로 전에 난 소리라 뺐습니다.")
                continue
            means = [m for m in map(meaning, said) if m]
            mean = max(set(means), key=means.count) if len(means) >= 2 else ""
            if t and len(t) <= 2 and voiced(f["pcm"], s, e) < .3:
                mean = t = ""                   # 숨소리를 글자로 잘못 적은 것
            again = ""
            if q and (mean or len(t) >= 4):     # 바로 뒤에 앞에서 읽은 문장을 또 읽었으면 그 이야기였을 것이다
                b = [l for l in lines if l[2] == q[2] and l[0] < s]
                again = f" 바로 뒤에 “{script[at[q[2]]]['t'][:20]}”을(를) 다시 읽었습니다." if b else ""
            if mean and (near >= .6 or len(t) >= 4):
                x["text"] = next(h.strip() for h in said[1:] + said[:1] if meaning(h) == mean)      # 앞 문장의 말끝이 섞이지 않게 이 소리만 들은 글로
                x.update(kind=TALK, keep=False, why=f"{mean}로 보여 뺐습니다.{again}")
            elif len(t) >= 4:
                like, same = max(((sim(t, norm(script[k]["t"])), script[k]["id"]) for l in (p, q) if l for k in range(max(0, at[l[2]] - 1), min(len(script), at[l[2]] + 2)) if norm(script[k]["t"]) and takes.get(script[k]["id"])), default=(0, None))
                if like >= .55:
                    x.update(kind="중복(말하다 다시 시작)", like=same, keep=False)
                elif near >= 1.:
                    x.update(kind=TALK, keep=False, why="대본에 없는 말이고 대사와도 떨어져 있어, 엔지니어와 주고받은 말로 보고 뺐습니다. 무슨 뜻인지는 확실하지 않습니다." + again)
                else:
                    x.update(kind=ADDED, keep=True, why="대본에 없지만 대사에 바로 붙어 있어 연기로 보고 넣었습니다.")
            elif narr in f["spk"] and not t and (script[at[x["u"]]]["spk"] == narr or near >= NEAR or top(f, s, e) < top(f, *(q if side == "before" else p)[:2]) - 15):
                x.update(kind=LEFT, keep=False, why="글자로 들리지 않는 소리라 뺐습니다. 나레이션의 숨이나 잡음일 수 있습니다.")
            elif near < NEAR:
                x.update(kind=PLAY, keep=True, why="")
            else:
                x.update(kind=LEFT, keep=False, why=f"가장 가까운 자기 대사와 {near:.0f}초 떨어져 있어 어느 대사의 것인지 알 수 없어 뺐습니다. 대사나 호흡 연기일 수 있습니다.")
