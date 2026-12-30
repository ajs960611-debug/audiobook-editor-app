"""대본과 다르게 읽은 곳 찾기. 음성인식이 잘못 들은 것과 가리려고 소리 나는 대로 견주고, 다시 들어서 또 다를 때만 남긴다."""
import re
import numpy as np
from . import audio
from .match import _num, absent, both, norm

CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONG = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"
LAX = dict(zip("ㄲㄸㅃㅆㅉ", "ㄱㄷㅂㅅㅈ"))
VOW = dict(zip("ㅔㅒㅖㅙㅞㅢ", "ㅐㅐㅐㅚㅚㅣ"))
END = dict(zip("ㄲㄳㄵㄶㄺㄻㄼㄽㄾㄿㅀㅄㅅㅆㅈㅊㅋㅌㅍㅎ", "ㄱㄱㄴㄴㄱㅁㄹㄹㄹㅂㄹㅂㄷㄷㄷㄷㄱㄷㅂㄷ"))
LIKE = [set(g) for g in ("ㄱㅋ", "ㄷㅌ", "ㅂㅍ", "ㅈㅊ", "ㄴㅁㅇ", "ㄴㄹ", "ㄱㄷㅂ", "ㅓㅗ", "ㅓㅕ", "ㅗㅛ", "ㅜㅠ", "ㅏㅑ", "ㅜㅡ", "ㅡㅣ", "ㅐㅣ", "ㅏㅘ", "ㅓㅝ", "ㅚㅐ", "ㅟㅣ", "ㅗㅜ")]
DEL = .8


def sounds(text):
    """소리 나는 대로 [(소리, 글자 위치)]. 받침은 뒤 모음으로 넘긴다."""
    syl = [(i, ord(c) - 0xAC00) for i, c in enumerate(text) if "가" <= c <= "힣"]
    out, carry = [], ""
    for k, (i, n) in enumerate(syl):
        a, b, c = CHO[n // 588], JUNG[n % 588 // 28], JONG[n % 28]
        if a == "ㅇ":
            a = carry
        carry = ""
        nxt = CHO[syl[k + 1][1] // 588] if k + 1 < len(syl) else ""
        if nxt == "ㅇ" and c not in " ㅇ":
            c, carry = " ", "" if c == "ㅎ" else c if c in CHO else END[c]
        if a:
            out.append((LAX.get(a, a), i))
        out.append((VOW.get(b, b), i))
        if c != " ":
            out.append((END.get(c, c), i))
    return out


def _cost(a, b):
    return 0. if a == b else .35 if any(a in g and b in g for g in LIKE) else 1.


def diff(text, heard):
    """returns [(대본 시작, 끝, 들린 시작, 끝, 크기)] 소리가 다른 덩어리들 (글자 위치)"""
    A, B = sounds(text), sounds(heard)
    n, m = len(A), len(B)
    D = np.zeros((n + 1, m + 1))
    D[:, 0], D[0] = np.arange(n + 1) * DEL, np.arange(m + 1) * DEL
    for i in range(n):
        for j in range(m):
            D[i + 1, j + 1] = min(D[i, j] + _cost(A[i][0], B[j][0]), D[i, j + 1] + DEL, D[i + 1, j] + DEL)
    ops, i, j = [], n, m
    while i or j:
        if i and j and abs(D[i, j] - D[i - 1, j - 1] - _cost(A[i - 1][0], B[j - 1][0])) < 1e-9:
            i, j = i - 1, j - 1
            ops.append((i, i + 1, j, j + 1, _cost(A[i][0], B[j][0])))
        elif i and abs(D[i, j] - D[i - 1, j] - DEL) < 1e-9:
            i -= 1
            ops.append((i, i + 1, j, j, DEL))
        else:
            j -= 1
            ops.append((i, i, j, j + 1, DEL))
    out, same = [], 9
    for o in reversed(ops):
        if not o[4]:
            same += 1
            continue
        if out and same <= 2:                   # 가까운 차이는 한 덩어리로
            p = out[-1]
            out[-1] = (p[0], o[1], p[2], o[3], p[4] + o[4])
        else:
            out.append(o)
        same = 0
    at = lambda X, k, t: X[k][1] if k < len(X) else len(t)
    res = []
    for a, b, c, d, w in out:
        s, e = at(A, a, text), (A[b - 1][1] + 1 if b > a else at(A, a, text))
        u, v = at(B, c, heard), (B[d - 1][1] + 1 if d > c else at(B, c, heard))
        res.append((s, e, u, v, w))
    return res


def plain(t):
    return re.sub(r"\([^)]*\)|[一-鿿]+", "", re.sub(r"\d+", _num, t))


LEAST = 1.35    # 이보다 작은 차이는 발음이 비슷해서 다르게 들린 것으로 본다
LAUGH = re.compile(r"^[\s.…!,?]*([허하후흐히호크쯔쯧쩝푸흠]+[\s.…!,?~]*)+$")


def _hear(pcm, s, e, speed):
    """그 문장만 따로, 빠르기를 조금 바꿔 다시 듣는다."""
    x = np.asarray(pcm[max(0, int((s - .1) * audio.SR)):int((e + .15) * audio.SR)], np.float32).mean(1) / 2147483648
    if len(x) < 800:
        return ""
    x = np.convolve(x, np.ones(3, np.float32) / 3, "same")
    n = int(len(x) / audio.SR * audio.ASR_SR / speed)
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    pad = np.zeros(int(.3 * audio.ASR_SR), np.float32)
    with audio._lock:
        r = audio._recognizer()
        st = r.create_stream()
        st.accept_waveform(audio.ASR_SR, np.r_[pad, y, pad])
        r.decode_stream(st)
    return "".join(st.result.tokens).replace("▁", " ")


def lost(text, heard, pcm, s, e, cov):
    """덜 읽은 문장에서 빠진 말 [(시작, 끝)]. 다시 들어서 한 번이라도 들린 말은 빼고 알려 준다. cov: 대본에서 들린 범위의 비율"""
    def gaps(h):
        g = absent(text, h)
        if cov >= .8:                           # 거의 다 읽은 문장: 그만큼 글자 수도 모자라야 한다. 이름처럼 다르게 들린 것은 빠진 것이 아니다
            g = [x for x in g if len(norm(text[x[0]:x[1]])) >= 3]
            short = len(norm(text)) - len(norm(h))
            g = g if sum(len(norm(text[a:b])) for a, b in g) <= max(short + 2, short / .7) else []
        return g
    first = gone = gaps(heard)
    for v in (1., .92, 1.08) if gone else ():
        gone = both(gone, gaps(_hear(pcm, s, e, v)))
    return gone or (first if cov < .7 else [])


DENY = set("못안않불비무미")              # 한 글자로 뜻이 뒤집히는 말


def _word(t, i):
    """i번째 글자가 든 이어진 한글의 길이"""
    return len(re.search(r"[가-힣]*$", t[:i])[0]) + len(re.match(r"[가-힣]*", t[i:])[0])


def slight(t, heard, d):
    """한 글자만 비슷한 소리로 바뀌었거나, 긴 낱말에서 한 글자가 빠지거나 겹쳐 들린 것인지.
    성우의 발음이나 억양, 받침에 따라 이만큼은 다르게 들린다."""
    A, B = [[(i, c) for i, c in enumerate(x[a:b], a) if "가" <= c <= "힣"] for x, a, b in ((t, d[0], d[1]), (heard, d[2], d[3]))]
    if B and B[0][0] and d[0] and B[0][1] == t[d[0] - 1] and not (A and A[0][1] == B[0][1]):       # 받침이 넘어가며 앞 글자까지 물린 것
        B = B[1:]
    while A and B and A[0][1] == B[0][1]:
        A, B = A[1:], B[1:]
    while A and B and A[-1][1] == B[-1][1]:
        A, B = A[:-1], B[:-1]
    if len(A) > 1 or len(B) > 1 or DENY & {c for _, c in A + B}:
        return False
    if not A or not B:
        return all(_word(x, k[0][0]) >= 3 for x, k in ((t, A), (heard, B)) if k)
    n = _word(t, A[0][0])
    if n < 2:                                   # 한 글자짜리 낱말이 통째로 바뀌었으면 다른 말이다
        return False
    x, y = [(LAX.get(CHO[q // 588], CHO[q // 588]).replace("ㅎ", "ㅇ"), VOW.get(JUNG[q % 588 // 28], JUNG[q % 588 // 28]), END.get(JONG[q % 28], JONG[q % 28]))
            for q in (ord(k[0][1]) - 0xAC00 for k in (A, B))]
    return sum(_cost(p, q) < 1 for p, q in zip(x, y)) >= (2 if n == 2 else 1)      # 첫소리, 가운뎃소리, 받침 가운데 닮은 수


def _stem(text, i):
    """i번째 글자가 든 어절의 앞 두 글자와 그 자리"""
    a = max(text.rfind(c, 0, i + 1) for c in " “‘\"'(-…") + 1
    w = re.match(r"[가-힣]*", text[a:])[0]
    return (w[:2], a) if len(w) >= 2 else ("", a)


def misread(items, names, progress=lambda f: None):
    """
    items: [(열쇠, 대본, 들린 말, pcm, 시작, 끝)], names: 인물 이름들 (인식기가 자주 틀리므로 이름이 다르게 들린 것은 뺀다)
    returns {열쇠: [dict(a, b, heard)]} a~b = 대본에서 다르게 읽은 글자 위치
    """
    names = sorted({n for n in names if len(n) >= 2}, key=len, reverse=True)
    todo, seen, bad = [], {}, {}
    for key, text, heard, pcm, s, e in items:
        t, heard = plain(text), plain(heard)    # '3보'와 '삼 보'처럼 적는 법만 다른 것은 같은 말이다. 띄어쓰기는 견주지 않는다
        ds = diff(t, heard)
        for w in {_stem(t, m.start())[0] for m in re.finditer(r"[가-힣]{2,}", t)} - {""}:
            seen[w] = seen.get(w, 0) + 1
        for w in {_stem(t, d[0])[0] for d in ds if d[1] > d[0]} - {""}:
            bad[w] = bad.get(w, 0) + 1
        todo.append((key, text, t, heard, pcm, s, e, ds))
    odd = {w for w, n in bad.items() if n >= 2 and n >= .5 * seen.get(w, n)}  # 나올 때마다 다르게 들리는 낱말

    def skip(t, d):
        a, b = d[0], max(d[1], d[0] + 1)
        if any(m.start() < b and a < m.end() + 1 and d[1] > d[0] for n in names for m in re.finditer(re.escape(n), t)):
            return True
        w, at = _stem(t, a)
        return (w in odd and a < at + 2 and d[1] > d[0]) or bool(LAUGH.match(t[d[0]:d[1]] or "-"))
    out = {}
    todo = [(*x[:7], [d for d in x[7] if d[4] >= 1. and not skip(x[2], d)]) for x in todo]
    todo = [x for x in todo if x[7]]
    for k, (key, text, t, heard, pcm, s, e, ds) in enumerate(todo):
        progress(k / len(todo))
        said = [plain(_hear(pcm, s, e, v)) for v in (.92, 1.08)]
        more = [diff(t, h) for h in said]
        for d in ds:
            same = [next((q for q in m if q[0] <= d[1] and q[1] >= d[0]), None) for m in more]
            if not all(same) or min([d[4]] + [q[4] for q in same]) < LEAST:
                continue
            if sum(slight(t, h, q) for h, q in zip([heard] + said, [d] + same)) >= 2:
                continue
            a, b = d[0], d[1]
            if t != text:                       # 숫자나 한자를 뺀 글에서 찾은 자리를 원래 글로 옮긴다
                bit = t[a:b] or t[max(0, a - 3):a]
                p = text.find(bit) if bit else -1
                a, b = (p, p + len(bit)) if p >= 0 else (0, len(text))
            if a == b:                          # 말이 덧붙은 곳은 그 어절을 짚는다. 어절 사이면 양쪽 모두
                a = text.rfind(" ", 0, max(0, a - 1)) + 1 if a and text[a - 1] == " " else text.rfind(" ", 0, a) + 1
                b = text.find(" ", b)
                b = b if b > 0 else len(text)
            u = heard.rfind(" ", 0, d[2]) + 1 if d[2] else 0
            v = heard.find(" ", max(d[3], d[2] + 1))
            out.setdefault(key, []).append(dict(a=a, b=b, heard=heard[u:v if v > 0 else len(heard)].strip()))
    return out
