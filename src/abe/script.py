"""대본 PDF 읽기: 형광펜 색 + 왼쪽 이름표 -> 화자, 취소선 삭제, 빨간 박스 수정문 반영."""
import os, re, collections, unicodedata
import pdfplumber, pypdfium2

NARR = "나레이션"
SFX = re.compile(r"^([가-힣]{1,6}[.!…]+\s*){1,3}$")
# 말끝, 장소나 사람 이름의 끝 글자, 이어 주는 말(하지만, 그런데…)은 소리를 흉내 낸 글자가 아니라 읽는 문장이다
NOT_SFX = re.compile(r"(다|요|까|죠|군|네|검|라|상|정|잔|궁|산|인|가|전|약|문|맹|관|원|협|봉|만|데|나|고|서|자)[.!…]+$")


def hangul(t):
    return re.sub(r"[^가-힣]", "", t)


def is_sfx(t):
    return bool(SFX.match(t)) and not NOT_SFX.search(t)


SCENE = re.compile(r"^[*＊\s]*[*＊][*＊\s]*$")          # * * * 장면 전환
TITLE = re.compile(r"@[^\r\n]*?(\d+)\s*화")


class Book:
    """여러 화가 든 대본 PDF. 전체를 훑지 않고 필요한 쪽만 읽는다."""

    def __init__(self, path):
        self.path, self._t = path, {}
        d = pypdfium2.PdfDocument(path)
        self.pages = len(d)
        d.close()
        first, last = self._next(0, 1), self._next(self.pages - 1, -1)
        if not first:
            raise ValueError("대본에서 '@제목 000화' 표시를 찾지 못했습니다.")
        self.first, self.last = first, last          # (화, 쪽)
        m = re.search(r"@\s*([^\r\n@]*?)\s*\d+\s*화", self.text(first[1]))
        self.title = unicodedata.normalize("NFC", re.sub(r"\s+", " ", m[1])).strip() if m else ""

    def text(self, i):
        if i not in self._t:                         # 앞뒤 몇 쪽을 묶어서 읽는다
            d = pypdfium2.PdfDocument(self.path)
            try:
                for k in range(max(0, i - 2), min(self.pages, i + 3)):
                    self._t.setdefault(k, d[k].get_textpage().get_text_range())
            finally:
                d.close()
        return self._t[i]

    def _next(self, i, step):
        """i쪽부터 step 방향으로 처음 만나는 화 제목 (화, 쪽)"""
        while 0 <= i < self.pages:
            m = TITLE.search(self.text(i))
            if m:
                return int(m.group(1)), i
            i += step

    def has(self, ep):
        return self.first[0] <= ep <= self.last[0]

    def locate(self, ep):
        """그 화의 (시작 쪽, 끝 쪽). 쪽 번호로 어림잡아 가까운 곳부터 찾는다."""
        (e0, p0), (e1, p1) = self.first, self.last
        if self.has(ep):
            at = self._next(p0 + (p1 - p0) * (ep - e0) // max(1, e1 - e0), 1) or self.last
            step = 1 if at[0] < ep else -1
            while at and at[0] != ep and (at[0] < ep) == (step > 0):
                at = self._next(at[1] + step, step)
            if at and at[0] == ep:
                end = self._next(at[1] + 1, 1)
                return at[1], end[1] if end else self.pages - 1
        raise ValueError(f"대본에서 {ep}화를 찾지 못했습니다. 이 대본에는 {e0}~{e1}화가 있습니다.")

    def match(self, ep, heard):
        """들린 내용의 5글자 조각이 그 화에 얼마나 나오는지 0~1"""
        h = hangul(heard)
        grams = {h[i:i + 5] for i in range(len(h) - 4)}
        if len(grams) < 40:
            return 0.
        a, b = self.locate(ep)
        t = hangul("".join(self.text(i) for i in range(a, b + 1)))
        return len(grams & {t[i:i + 5] for i in range(len(t) - 4)}) / len(grams)


def episode_in_name(name, book):
    """파일 이름 속 화 번호. 예: 121화_민수.wav, 지영_EP121_DX.wav, a01_138_DX.wav"""
    n = unicodedata.normalize("NFC", os.path.splitext(name)[0])
    for pat in (r"(?<!\d)(\d{1,4})\s*(?:화|회)", r"(?i)(?<![a-z])ep?[\s._-]*(\d{1,4})(?!\d)",
                r"(?<![0-9A-Za-z])(\d{1,4})(?![0-9A-Za-z])"):
        hit = {int(x) for x in re.findall(pat, n)}
        hit = {x for x in hit if book.has(x)}
        if hit:
            return hit.pop() if len(hit) == 1 else None
    return None


def _rgb(k):
    return isinstance(k, (tuple, list)) and len(k) == 3


def _red(k):
    return _rgb(k) and k[0] > .8 and k[1] < .45 and k[2] < .45


def _mid(c):
    return (c["top"] + c["bottom"]) / 2


def _label(t):
    """이름표 글. '아버지 / =민수 / *이하 민수로 표기' 처럼 고쳐 적은 것은 '='뒤 이름을 쓴다."""
    ls = [x.strip() for x in re.split(r"[\r\n]+", t) if x.strip()]
    alias = next((x.lstrip("= ") for x in ls[1:] if x.startswith("=")), None)
    return alias or (ls[0] if ls else "")


def _notes(pg):
    """PDF 편집기의 주석(형광펜, 취소선, 글상자, 선)으로 표시한 대본. 없으면 None"""
    n, H = dict(hl=[], strikes=[], breaks=[], names=[], fixes=[], boxes=[]), pg.height
    seen = False
    for a in pg.annots:
        d = a["data"]
        kind = str(d.get("Subtype") or "").strip("/'")
        if kind in ("Highlight", "StrikeOut"):
            seen = True
            q = [float(v) for v in d.get("QuadPoints") or []]
            for k in range(0, len(q) - 7, 8):
                xs, ys = q[k:k + 8:2], [H - v for v in q[k + 1:k + 8:2]]
                b = dict(x0=min(xs), x1=max(xs), top=min(ys), bottom=max(ys))
                if kind == "Highlight":
                    n["hl"].append((tuple(round(float(v), 1) for v in d.get("C") or (1, 1, 0)), b))
                else:
                    n["strikes"].append(dict(b, top=(b["top"] + b["bottom"]) / 2))
        elif kind == "FreeText":
            seen = True
            t = unicodedata.normalize("NFC", a.get("contents") or "")
            if a["x1"] < 88:
                if _label(t):
                    n["names"].append(dict(y=a["top"] + 9, t=_label(t), x0=a["x0"], x1=a["x1"]))
            else:                               # 본문을 덮은 수정문
                n["boxes"].append(dict(x0=a["x0"], x1=a["x1"], top=a["top"] + 2, bottom=a["bottom"] - 2))
                n["fixes"].append(dict(y=(a["top"] + a["bottom"]) / 2, x0=a["x0"], x1=a["x1"], tall=a["bottom"] - a["top"] > 40,
                                       t=re.sub(r"\s+", " ", t).strip()))
        elif kind == "Line" and a["x1"] - a["x0"] > 430:
            seen = True
            n["breaks"].append((a["top"] + a["bottom"]) / 2)
    return n if seen else None


def _page_units(pg, pn, cur):
    units = []
    notes = _notes(pg)
    left = 75 if notes else 88                  # 주석식 대본은 이름표가 본문 글자와 섞이지 않는다
    shapes = pg.rects + pg.curves
    boxes = [r for r in pg.rects if _red(r.get("stroking_color")) and r["height"] < 40]
    hl = [(tuple(round(v, 1) for v in c["non_stroking_color"]), c) for c in shapes
          if c["fill"] and _rgb(c.get("non_stroking_color")) and 8 < c["height"] < 30 and c["width"] > 15]
    hors = [l for l in pg.lines + shapes if l["height"] < 3 and l["width"] > 4]
    wide = lambda l: l["width"] > 430 or (l["x0"] < 60 and l["width"] > 300)
    breaks = [l["top"] for l in hors if wide(l)]
    strikes = [l for l in hors if not wide(l)]
    if notes:
        hl, boxes = hl + notes["hl"], boxes + notes["boxes"]
        breaks, strikes = breaks + notes["breaks"], strikes + notes["strikes"]
    if not pg.chars:
        return units
    font = collections.Counter(c["fontname"] for c in pg.chars).most_common(1)[0][0]
    size = next(c["size"] for c in pg.chars if c["fontname"] == font)
    body, other = [], []
    for c in pg.chars:
        (body if abs(c["size"] - size) < .3 and c["x0"] > left else other).append(c)
    rows = []
    for c in sorted(body, key=_mid):
        if rows and abs(rows[-1][0] - _mid(c)) < 6:
            rows[-1][1].append(c)
        else:
            rows.append([_mid(c), [c]])
    labels = []
    for c in sorted(other, key=lambda c: (round(_mid(c) / 4), c["x0"])):
        if labels and abs(labels[-1]["y"] - _mid(c)) < 4 and c["x0"] - labels[-1]["x1"] < 15:
            labels[-1]["t"] += c["text"]
            labels[-1]["x1"] = c["x1"]
        else:
            labels.append(dict(y=_mid(c), t=c["text"], x0=c["x0"], x1=c["x1"]))
    isname = lambda l: l["x0"] < 60 and len(l["t"].strip()) <= 12
    names = [l for l in labels if isname(l)]
    fixes = [l for l in labels if not isname(l)]
    if notes:
        names, fixes = names + notes["names"], fixes + notes["fixes"]

    def color(x, y):
        for q, r in hl:
            if r["x0"] - 1 <= x <= r["x1"] + 1 and r["top"] - 1 <= y <= r["bottom"] + 1:
                return q

    home = {}                                   # 수정문이 들어갈 줄. 여러 줄을 덮은 상자의 가운데는 줄과 줄 사이에 놓이기도 한다
    for f in fixes:
        near = min(rows, key=lambda r: abs(r[0] - f["y"]), default=None)
        if near and abs(near[0] - f["y"]) < 16:
            home.setdefault(near[0], []).append(f)
    for y, cs in rows:
        cs.sort(key=lambda c: c["x0"])
        raw = "".join(c["text"] for c in cs)
        if "@" in raw:  # 화 제목 줄 (빨간 상자의 화 번호와 겹쳐 있을 수 있음)
            units.append(dict(title=True, page=pn))
            continue
        items = []
        for c in cs:
            x = (c["x0"] + c["x1"]) / 2
            if any(r["x0"] <= x <= r["x1"] and r["top"] - 2 <= y <= r["bottom"] + 2 for r in boxes):
                continue
            if any(l["x0"] - 1 <= x <= l["x1"] + 1 and abs(l["top"] - y) < 5.5 for l in strikes):
                continue
            items.append((c["x0"], c["text"], color(x, y)))
        for f in home.get(y, []):
            items.append((f["x0"], " " + f["t"] + " ", color(f["x0"] + 2, y)))
        items.sort(key=lambda t: t[0])
        if any(y - 28 < b < y for b in breaks):
            units.append(dict(brk=True, page=pn))
        if not items:
            continue
        runs = []
        for _, t, k in items:
            if runs and (runs[-1][1] == k or not t.strip()):
                runs[-1][0] += t
            else:
                runs.append([t, k])
        near = [n for n in names if abs(n["y"] - y) < 11]
        if near:
            ks = [k for _, k in runs if k]
            cur[str(ks[0]) if ks else "None"] = near[0]["t"].strip()
        full = max(c["x1"] for c in cs) > 498 and not any(f.get("tall") for f in home.get(y, []))
        for t, k in runs:
            tail = " " if t.endswith(" ") else ""
            t = re.sub(r"\s+", " ", t).strip()
            if t:
                units.append(dict(page=pn, t=t, k=str(k), full=full, tail=tail,
                                  spk=cur.get(str(k))))
    return units


def parse(book, ep):
    """한 화의 문장 목록. 각 항목: id,u(문단),kind(narr/dlg/sfx/silent/mark/title),spk,t,page,brk"""
    pdf = book.path
    a, b = book.locate(ep)
    cur, units = {}, []
    with pdfplumber.open(pdf, pages=list(range(a + 1, b + 2))) as P:
        for pg in P.pages:
            units += _page_units(pg, pg.page_number, cur)
    ts = [i for i, u in enumerate(units) if "title" in u]
    s = next((i for i in ts if units[i]["page"] == a + 1), -1)
    e = next((i for i in ts if i > s), len(units))
    units = [u for u in units[s + 1:e] if not re.fullmatch(rf"{ep}\s*화", u.get("t", ""))]  # 제목은 따로 넣는다

    paras, brk = [], False
    for u in units:
        if u.get("brk") and "t" not in u:
            brk = True
            continue
        p = paras[-1] if paras else None
        openq = p and ((p["t"][0] == "“" and "”" not in p["t"]) or (p["t"][0] == "‘" and "’" not in p["t"]))
        cont = (p and not brk and u["k"] == p["k"] and p["full"]
                and not re.match(r"[“‘\-]", u["t"]) and not (p["t"][0] in "“‘" and not openq))
        if cont and u["k"] == "None" and (is_sfx(p["t"]) or (is_sfx(u["t"]) and p["t"][-1] in ".!?…")):
            cont = False
        if SCENE.match(u["t"]) or (p and SCENE.match(p["t"])):
            cont = False
        if cont:
            p["t"] += (" " if p["tail"] or p["t"][-1] in ".?!…" else "") + u["t"]
            p["full"], p["tail"] = u["full"], u["tail"]
            continue
        dlg = not SCENE.match(u["t"]) and (u["k"] != "None" or re.match(r"[“‘'\-]", u["t"]))
        paras.append(dict(u, dlg=bool(dlg), brk=brk))
        brk = False
    for i, p in enumerate(paras):
        if p["dlg"] and not p["spk"] and p["k"] == "None" and p["t"][0] == "-":
            p["dlg"] = False                    # 색도 이름표도 없는 '-' 문장은 나레이션이 읽는다
        if p["dlg"] and not p["spk"]:
            p["spk"] = next((q["spk"] for q in paras[i:] if q["dlg"] and q["k"] == p["k"] and q["spk"]), "?")
    out = [dict(id=0, u=-1, kind="title", spk=NARR, t=f"{ep}화", page=a + 1, brk=False)]
    for ui, p in enumerate(paras):
        spk = p["spk"] if p["dlg"] else NARR
        if SCENE.match(p["t"]):
            parts, kind = [p["t"]], "scene"
        elif not hangul(p["t"]):
            parts, kind = [p["t"]], "silent" if re.search(r"…|\.\.", p["t"]) else "mark"     # 호흡, 읽지 않는 장 번호(二)
        elif not p["dlg"] and is_sfx(p["t"]):
            parts, kind = [p["t"]], "sfx"
        else:
            kind = "dlg" if p["dlg"] else "narr"
            parts = []
            for q in re.split(r"(?<=[.?!])\s*(?=[^.?!”’'\s])", p["t"]):
                if hangul(q) or not parts:
                    parts.append(q)
                else:
                    parts[-1] += q
        for q in parts:
            out.append(dict(id=len(out), u=ui, kind=kind, spk=spk, t=q, page=p["page"], brk=p["brk"] and q is parts[0]))
    return out
