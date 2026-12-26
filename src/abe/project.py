"""작업 하나의 상태: 대본, 녹음, 선택, 결과."""
import os, re, csv, json, time, shutil, hashlib, difflib, unicodedata
import numpy as np
from . import script as SC, audio, match, build, pause


def base(n):
    return re.sub(r"\(.*?\)|\s", "", n)


def actor(name):
    """파일 이름 속 '성우명(성별)'. 예: 작품_민수(남)_01.wav -> 민수(남). 없으면 None"""
    m = re.search(r"([0-9A-Za-z가-힣]+)\s*\(\s*(남자?|여자?|남성|여성)\s*\)", unicodedata.normalize("NFC", name))
    return f"{m[1]}({m[2]})" if m else None


class OtherBook(ValueError):
    """프로젝트의 책과 제목이 다른 대본"""


class Project:
    """책 하나. home 폴더에 대본(수정본 포함), 인물, 설정을 남긴다. 녹음은 무거워서 작업하는 동안만 둔다."""

    def __init__(self, work, out, home=None):
        self.work, self.out, self.home = work, out, home
        self.name, self.title, self.versions, self.cast, self.last = "", "", [], {}, (False, "wav")
        self._diff = {}
        shutil.rmtree(os.path.join(work, "files"), ignore_errors=True)
        os.makedirs(os.path.join(work, "files"))
        self.book = self.pdf_name = self.ep = self.ep_by = None
        self.script, self.files = [], []
        self.sfx, self.sfx_names = {}, {}
        self.gaps, self.first = dict(build.DEFAULTS), False
        self.shorten, self.fade = True, True    # 문장 안의 긴 쉼 줄이기, 줄인 자리에 50ms 페이드
        self.prefs = os.path.join(work, "설정.json")
        try:                                    # 다음에 켜도 고른 대로
            with open(self.prefs, encoding="utf-8") as f:
                d = json.load(f)
                self.narr_mono, self.cast_mono = d.get("narr_mono", True) is True, d.get("cast_mono", True) is True
        except (OSError, ValueError, AttributeError):
            self.narr_mono = self.cast_mono = True
        self.reset()
        if home:
            self.load()

    # ---- 저장
    def load(self):
        with open(os.path.join(self.home, "project.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.name, self.title = d["name"], d.get("title", "")
        self.versions, self.cast = d.get("versions", []), d.get("cast", {})
        self.gaps.update({k: float(v) for k, v in d.get("gaps", {}).items() if k in self.gaps})
        self.first, self.narr_mono = d.get("first") is True, d.get("narr_mono", self.narr_mono) is True
        self.cast_mono = d.get("cast_mono", self.cast_mono) is True
        self.shorten, self.fade = d.get("shorten", True) is True, d.get("fade", True) is True
        if self.versions:
            p = os.path.join(self.home, self.versions[-1]["file"])
            if os.path.exists(p):
                self.book, self.pdf_name = SC.Book(p), self.versions[-1]["name"]

    def save(self):
        if not self.home:
            return
        p = os.path.join(self.home, "project.json")
        d = dict(name=self.name, title=self.title, versions=self.versions, cast=self.cast, gaps=self.gaps,
                 first=self.first, narr_mono=self.narr_mono, cast_mono=self.cast_mono, shorten=self.shorten, fade=self.fade, opened=time.time(),
                 range=[self.book.first[0], self.book.last[0]] if self.book else None)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(p + ".tmp", p)

    def keep_script(self, path, name, book):
        """올린 대본을 프로젝트에 남긴다. 이미 대본이 있으면 수정본으로 쌓는다."""
        with open(path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        if not (self.versions and self.versions[-1]["sha"] == sha
                and os.path.exists(os.path.join(self.home, self.versions[-1]["file"]))):
            f = f"대본{len(self.versions) + 1}.pdf"
            shutil.copyfile(path, os.path.join(self.home, f))
            self.versions.append(dict(file=f, name=name, sha=sha, title=book.title, at=time.strftime("%Y-%m-%d %H:%M")))
        self.versions[-1]["name"] = name
        self.title = book.title or self.title
        self._diff = {}
        return SC.Book(os.path.join(self.home, self.versions[-1]["file"]))

    def changes(self):
        """바로 앞 대본과 견줘 이 화에서 바뀐 곳 [{was, now, page}]"""
        v = self.versions
        if not self.ep or len(v) < 2 or v[-1].get("title") != v[-2].get("title"):
            return []
        if self.ep not in self._diff:
            out = []
            try:
                old = SC.Book(os.path.join(self.home, v[-2]["file"]))
                old = SC.parse(old, self.ep) if old.has(self.ep) else []
            except (OSError, ValueError):
                old = []
            if old:
                key = lambda u: (u["spk"], re.sub(r"\s", "", u["t"]))
                new = self.script
                line = lambda u: dict(spk=u["spk"], t=u["t"])
                for op, a, b, c, d in difflib.SequenceMatcher(None, [key(u) for u in old], [key(u) for u in new], False).get_opcodes():
                    if op != "equal":
                        out.append(dict(was=[line(u) for u in old[a:b]], now=[line(u) for u in new[c:d]],
                                        page=(new[c:d] or old[a:b])[0]["page"]))
            self._diff[self.ep] = out
        return self._diff[self.ep]

    def meet(self):
        """이 화의 인물과 성우를 프로젝트 인물표에 적는다. 성우가 지난 화와 다르면 알린다."""
        for s in self.speakers():
            if s != "?":
                c = self.cast.setdefault(base(s), dict(eps=[], actors={}))
                if self.ep not in c["eps"]:
                    c["eps"] = sorted(c["eps"] + [self.ep])
        here = {base(s) for s in self.speakers()}
        for s, c in list(self.cast.items()):    # 수정본에서 빠졌거나 이름이 고쳐진 인물
            if s not in here and self.ep in c["eps"]:
                c["eps"].remove(self.ep)
                c["actors"] = {a: q for a, eps in c["actors"].items() if (q := [e for e in eps if e != self.ep])}
                if not c["eps"]:
                    del self.cast[s]
        if self.analyzed:
            now = {}
            for f in self.files:
                a = actor(f["name"])
                for s in f["spk"] if a else []:
                    now.setdefault(base(s), set()).add(a)
            for s, who in now.items():
                acts = self.cast.setdefault(s, dict(eps=[self.ep], actors={}))["actors"]
                past = {a for a, eps in acts.items() if set(eps) - {self.ep}}
                if past and not past & who:
                    self.warn.append(f"‘{s}’의 성우가 다른 화와 다릅니다. 다른 화: {', '.join(sorted(past))} / 이번: {', '.join(sorted(who))}")
                for a in list(acts):            # 이 화를 다시 분석한 것이면 새로 적는다
                    acts[a] = [e for e in acts[a] if e != self.ep]
                    if not acts[a]:
                        del acts[a]
                for a in who:
                    acts[a] = sorted(set(acts.get(a, [])) | {self.ep})
        self.save()

    def reset(self):
        self.takes, self.extras, self.warn, self.chosen, self.keep = {}, [], [], {}, {}
        self.analyzed, self.result = False, None
        self.recs, self.uncut = {}, set()       # 들은 내용, 줄이지 않기로 한 쉼

    # ---- 입력
    def set_pdf(self, path, name, force=False):
        book, ep, by = SC.Book(path), self.ep, self.ep_by
        if self.home:
            if self.versions and not force and book.title and self.title and book.title != self.title:
                raise OtherBook(f"이 프로젝트의 책은 ‘{self.title}’인데, 올린 대본은 ‘{book.title}’입니다.")
            book = self.keep_script(path, name, book)
        self.book, self.pdf_name = book, name
        self.script, self.ep, self.ep_by = [], None, None
        self.sfx, self.sfx_names = {}, {}
        self.reset()
        self.save()
        for f in self.files:
            f["match"] = None
            if f["by"] != "user":
                f["spk"] = []
        if ep and book.has(ep):                 # 수정본: 하던 화와 직접 고른 인물을 그대로 둔다
            self.set_ep(ep, by, keep=True)
        else:
            self.find_ep()

    def find_ep(self):
        """녹음 파일 이름에서 화 번호를 찾는다. 직접 입력한 번호는 바꾸지 않는다."""
        if not self.book or self.ep_by == "user":
            return
        eps = {e for e in (SC.episode_in_name(f["name"], self.book) for f in self.files) if e}
        if len(eps) == 1:
            if self.ep not in eps:
                self.set_ep(eps.pop(), "name")
        elif len(eps) > 1 or (self.ep and not eps):      # 서로 다르면 묻는다
            self.script, self.ep, self.ep_by = [], None, None
            self.reset()

    def set_ep(self, ep, by="user", keep=False):
        if not self.book:
            raise ValueError("대본 PDF를 먼저 올려 주세요.")
        ep = int(ep)
        self.script, self.ep, self.ep_by = SC.parse(self.book, ep), ep, by
        self.sfx, self.sfx_names = {}, {}
        self.reset()
        for f in self.files:
            f["match"] = None
            if keep and f["by"] == "user":
                f["spk"] = [s for s in f["spk"] if s in self.speakers()]
            if not (keep and f["by"] == "user" and f["spk"]):
                f["by"] = None
        self.relink()
        self.meet()

    def by_name(self):
        """파일 이름으로 어림잡은 인물. 여러 파일에 똑같이 든 이름은 작품 제목으로 보고 뺀다."""
        g = [self.guess(f["name"]) for f in self.files]
        common = {s for h in g for s in h if len(g) > 2 and sum(s in q for q in g) > len(g) / 2}
        return [[] if f["quiet"] else [s for s in h if s not in common] for f, h in zip(self.files, g)]

    def relink(self):
        for f, h in zip(self.files, self.by_name()):
            if f["by"] != "user" and not f["match"]:
                f["spk"] = h

    def speakers(self):
        out = []
        for u in self.script:
            if u["spk"] not in out:
                out.append(u["spk"])
        return out

    def guess(self, name):
        n = re.sub(r"\s", "", unicodedata.normalize("NFC", os.path.splitext(name)[0])).lower()
        hit = [s for s in self.speakers() if s != "?" and base(s).lower() in n]
        # '장요'와 '장요사형'처럼 겹치면 긴 이름만
        return [s for s in hit if not any(base(s) != base(t) and base(s) in base(t) for t in hit)]

    def add_audio(self, path, name):
        pcm = path + ".pcm"
        audio.to_pcm(path, pcm)
        x = audio.open_pcm(pcm)
        env = audio.envelope(x)
        self.files.append(dict(name=name, path=path, pcm=pcm, env=env, dur=len(x) / audio.SR,
                               spk=[], by=None, match=None, quiet=not audio.speech_runs(env)[0]))
        self.relink()
        self.reset()
        self.find_ep()

    def remove_audio(self, i):
        self.files.pop(i)
        if not self.files:                      # 다음 화 작업: 다시 묻는다
            self.ep_by = None
        self.reset()
        self.find_ep()

    def add_sfx(self, sid, path, name):
        audio.to_pcm(path, path + ".pcm")
        self.sfx[sid], self.sfx_names[sid] = path + ".pcm", name
        self.result = None

    def set_mono(self, narr=None, cast=None):
        """나레이션과 캐릭터 트랙을 모노로 뽑을지. 마스터와 효과음은 늘 스테레오다."""
        self.narr_mono = self.narr_mono if narr is None else bool(narr)
        self.cast_mono = self.cast_mono if cast is None else bool(cast)
        self.result = None
        with open(self.prefs, "w", encoding="utf-8") as f:
            json.dump(dict(narr_mono=self.narr_mono, cast_mono=self.cast_mono), f)    # 새 프로젝트의 처음 값
        self.save()

    def set_speaker(self, sid, spk):
        self.script[sid]["spk"] = spk
        self.reset()

    # ---- 분석
    def listen(self, progress):
        """녹음을 받아쓴다. 한 번 들은 파일은 저장해 둔 것을 쓴다. returns {파일 번호: 받아쓴 내용}"""
        if not self.script:
            raise ValueError("몇 화인지 먼저 알려 주세요.")
        self.reset()
        if not audio.model_ready():
            audio.download_model(lambda f: progress(f, "음성인식 모델 내려받는 중 (처음 한 번, 약 230MB)"))
        for f in self.files:
            if f["quiet"]:
                self.warn.append(f"‘{f['name']}’에는 소리가 없어 뺐습니다.")
        used = [f for f in self.files if not f["quiet"] and (f["spk"] or f["by"] != "user")]
        total, done, recs = sum(f["dur"] for f in used) or 1, 0, {}
        for fi, f in enumerate(self.files):
            if not any(f is q for q in used):
                continue
            recs[fi] = audio.transcribe(f["path"], f["env"], os.path.join(self.work, "cache"),
                                        lambda p: progress(.9 * (done + p * f["dur"]) / total, f"듣는 중: {f['name']}"))
            done += f["dur"]
        progress(.9, "캐릭터를 찾는 중")
        return recs

    def match(self, progress):
        """올리자마자 하는 일: 파일마다 어떤 캐릭터인지 찾는다."""
        heard = self.link(self.listen(progress))
        if heard:
            self.hint(heard)

    def hint(self, heard):
        """잘 안 맞을 때만 앞뒤 두 화와 견줘 본다"""
        txt = "".join(heard)
        sc = {e: self.book.match(e, txt) for e in range(self.ep - 2, self.ep + 3) if self.book.has(e)}
        top = max(sc, key=sc.get)
        if top != self.ep and sc[top] > 1.5 * sc[self.ep] and sc[top] > .15:
            self.warn.insert(0, f"녹음 내용이 {self.ep}화가 아니라 {top}화 대본과 비슷합니다. 화 번호를 {top}로 바꿔 주세요.")

    def analyze(self, progress):
        recs = self.listen(progress)
        heard = self.link(recs)
        low = bool(heard)
        for k, (fi, rec) in enumerate(recs.items()):
            f = self.files[fi]
            progress(.95 + .05 * k / len(recs), "대본과 맞추는 중")
            if not f["spk"]:
                continue
            units = [dict(u) for u in self.script if u["spk"] in f["spk"] and u["kind"] in ("narr", "dlg", "title")]
            r = match.analyze(rec, units)
            heard.append(r["heard"])
            for k, ts in r["takes"].items():
                self.takes.setdefault(units[k]["id"], []).extend(
                    dict({q: t.get(q) for q in ("s", "e", "p0", "p1", "cov", "score", "text", "guess", "tight_s", "tight_e")},
                         file=fi, n=units[k]["n"]) for t in ts)
            for x in r["extras"]:
                self.extras.append(dict(x, id=len(self.extras), file=fi,
                                        u=units[x["u"]]["id"] if x["u"] is not None else None,
                                        like=units[x["like"]]["id"] if x["like"] is not None else None))
            if r["rate"] < .5:
                low = True
                self.warn.append(f"‘{f['name']}’은 지정한 인물({', '.join(f['spk'])})의 대본과 {r['rate']:.0%}만 맞습니다. "
                                 "인물 지정이나 화 번호를 확인하세요.")
        if low:
            self.hint(heard)
        n = sum(x["kind"].startswith("글자로") and not x["keep"] for x in self.extras)
        if n:
            self.warn.append(f"글자로 인식되지 않은 소리 {n}개를 빼 두었습니다. 웃음이나 감탄사 연기일 수 있으니 ‘대본에 없음’에서 들어 보세요.")
        self.keep = {x["id"]: x["keep"] for x in self.extras}
        self.recs = {fi: {k: r[k] for k in ("words", "runs", "th")} for fi, r in recs.items()}
        self.analyzed = True
        self.meet()

    def link(self, recs):
        """녹음 내용을 화 전체 대사와 견줘 파일마다 들어 있는 캐릭터를 찾는다. 한 파일에 여러 명이어도 된다.
        직접 고른 파일은 그대로 둔다. returns 캐릭터를 찾지 못한 파일에서 들린 글자들"""
        units = [u for u in self.script if u["kind"] in ("narr", "dlg", "title")]
        got, tot, res = {}, {}, {}
        for u in units:
            tot[u["spk"]] = tot.get(u["spk"], 0) + len(match.norm(u["t"]))
        for fi, rec in recs.items():
            us = [dict(u) for u in units]
            res[fi] = r = match.analyze(rec, us)
            got[fi] = {}
            for k, ts in r["takes"].items():
                v = us[k]["n"] * max(min(1, t["cov"]) * t["score"] for t in ts)
                got[fi][us[k]["spk"]] = got[fi].get(us[k]["spk"], 0) + v
        for fi, g in got.items():               # 화면에 보일 일치율: 그 캐릭터 대사 가운데 이 녹음에서 들린 비율
            self.files[fi]["match"] = {s: min(1., v / max(1, tot[s])) for s, v in g.items()}
        got = {fi: g for fi, g in got.items() if self.files[fi]["by"] != "user"}
        best = {s: max(g.get(s, 0) for g in got.values()) for s in tot} if got else {}
        lost, names = [], self.by_name()
        for fi, g in got.items():
            f, n = self.files[fi], max(1, len(res[fi]["heard"]))
            hit = [s for s in tot if s != "?" and g.get(s, 0) >= .5 * best[s] > 0
                   and (g[s] >= .3 * tot[s] or (g[s] >= .15 * n and g[s] >= 6))]
            if hit:
                f["spk"] = hit
            else:                               # 들어서 못 찾으면 파일 이름을 따른다
                f["spk"] = names[fi]
                a = actor(f["name"])
                if not f["spk"] and a and len(res[fi]["heard"]) < 20:   # 웃음처럼 글자가 거의 없으면 이 성우가 맡아 온 인물
                    f["spk"] = [s for s in self.speakers() if a in self.cast.get(base(s), {}).get("actors", {})
                                and best.get(s, 0) < .3 * max(1, tot.get(s, 0))]
            if not f["spk"]:
                lost.append(res[fi]["heard"])
                self.warn.append(f"‘{f['name']}’에서 캐릭터를 찾지 못했습니다. 화 번호를 확인하거나 인물을 직접 골라 주세요.")
        return lost

    def picked(self, sid):
        """returns 조각 목록, 메모, 고른 테이크 번호(-1=자동 이어붙임, -2=뺌)"""
        ts = self.takes.get(sid)
        if not ts:
            return [], "", None
        c = self.chosen.get(sid)
        if c == -2:
            return [], "직접 뺌", -2
        if c is not None and 0 <= c < len(ts):
            return [ts[c]], "", c
        parts, note = match.choose(ts, ts[0]["n"], self.first)
        return parts, note, ts.index(parts[0]) if len(parts) == 1 else -1

    def clips(self):
        out = {}
        for u in self.script:
            parts, _, _ = self.picked(u["id"])
            if parts:
                out[u["id"]] = [dict(p) for p in parts]
        for x in sorted(self.extras, key=lambda x: -x["s"]):
            if not self.keep.get(x["id"]) or x["u"] not in out:
                continue
            c, piece = out[x["u"]], dict(file=x["file"], s=x["s"], e=x["e"])
            if x["side"] == "before":
                if c[0]["file"] == x["file"] and 0 <= c[0]["s"] - x["e"] < 1.2:
                    c[0]["s"], c[0]["tight_s"] = x["s"], False      # 원래 이어진 소리 그대로
                else:
                    c.insert(0, piece)
            elif c[-1]["file"] == x["file"] and 0 <= x["s"] - c[-1]["e"] < 1.2:
                c[-1]["e"], c[-1]["tight_e"] = x["e"], False
            else:
                c.append(piece)
        return out

    def pauses(self, clips):
        """줄일 쉼 목록. on=False는 원래대로 두기로 한 것"""
        if not self.shorten:
            return []
        ps = pause.find(self.script, clips, self.recs, [f["env"] for f in self.files], self.gaps)
        return [dict(p, on=p["key"] not in self.uncut) for p in ps]

    def listen_pause(self, key):
        """쉼을 줄인 그 문장 소리"""
        clips = self.clips()
        p = next(p for p in self.pauses(clips) if p["key"] == key)
        c, f = clips[p["u"]][p["n"]], self.files[p["file"]]
        cuts = [q["cut"] for q in self.pauses(clips) if (q["u"], q["n"]) == (p["u"], p["n"]) and (q["on"] or q["key"] == key)]
        return build._cut(audio.open_pcm(f["pcm"]), f["env"], c["s"], c["e"], c.get("tight_s"), c.get("tight_e"),
                          cuts, .05 if self.fade else 0)[0]

    # ---- 결과
    def tracks(self):
        """[(캐릭터, {대본 표기들})] 나레이션, 등장 순. '노인(20대)'는 '노인' 트랙에 넣는다."""
        out = {base(SC.NARR): {SC.NARR}}
        for s in self.speakers():
            out.setdefault(base(s), set()).add(s)
        return list(out.items()) + [("효과음", {"효과음"})]

    def render(self, wav=False, fmt="wav", progress=lambda f, m: None):
        cache = {}

        def get(k):
            if k not in cache:
                cache[k] = (audio.open_pcm(self.files[k]["pcm"]), self.files[k]["env"]) if isinstance(k, int) \
                    else (audio.open_pcm(k), None)
            return cache[k]
        clips = self.clips()
        if not clips:
            raise ValueError("배치할 소리가 없습니다. 먼저 분석을 실행하세요.")
        short = [p for p in self.pauses(clips) if p["on"]]
        for p in short:
            clips[p["u"]][p["n"]].setdefault("cuts", []).append(p["cut"])
        place, n, rows = build.render(self.script, clips, self.gaps, self.sfx, get, .05 if self.fade else 0)
        fmt = "mp3" if fmt == "mp3" else "wav"
        self.last = (wav, fmt)
        folder = f"{self.ep}화"
        d = os.path.join(self.out, folder)
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):                 # 이전에 만든 같은 화의 결과만 지운다
            if re.fullmatch(rf"({self.ep}화_.*|.*_{self.ep}화)\.(wav|mp3|csv)", unicodedata.normalize("NFC", f)):
                os.remove(os.path.join(d, f))
        progress(.05, "마스터 만드는 중")
        y = build.mix(place, n)
        pk = float(np.abs(y).max())
        gain = min(1., .98 / pk) if pk > .98 else 1.   # 넘칠 때만, 모든 트랙을 똑같이 줄인다
        if gain != 1.:
            y *= gain
        out = lambda k, ext: os.path.join(d, f"{k}_{self.ep}화.{ext}")
        names = [out("마스터", "mp3")] + ([out("마스터", "wav")] if wav else [])
        for f in names:
            audio.save(f, y)
        del y
        used = {s for _, _, s in place}
        todo = [(k, w) for k, w in self.tracks() if w & used]
        made, monos = [], []
        spk = {u["id"]: u["spk"] for u in self.script}
        who = {}                                # 화자별로 실제 쓴 녹음의 성우 이름
        for sid, cs in clips.items():
            for c in cs:
                a = actor(self.files[c["file"]]["name"])
                if a and a not in who.setdefault(spk[sid], []):
                    who[spk[sid]].append(a)
        for i, (k, w) in enumerate(todo):
            progress(.1 + .9 * i / len(todo), f"트랙 만드는 중: {k}")
            c = re.sub(r"[^0-9A-Za-z가-힣&]+", "_", k).strip("_") or "화자모름"
            acts = list(dict.fromkeys(a for s in w for a in who.get(s, [])))
            f = os.path.join(d, f"{self.ep}화_{'&'.join(acts)}_{c}.{fmt}") if acts else out(c, fmt)
            mono = self.narr_mono if SC.NARR in w else self.cast_mono and k != "효과음"
            audio.save(f, build.mix(place, n, w, gain), mono=mono)
            if mono:
                monos.append(os.path.basename(f))
            made.append(os.path.basename(f))
        names.append(out("편집표", "csv"))
        by = {r["id"]: r for r in rows}
        with open(names[-1], "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["시작", "끝", "앞 간격(초)", "간격 유형", "화자", "대본", "쪽", "상태"])
            for r in self.rows():
                p = by.get(r["id"])
                tm = lambda t: "%d:%05.2f" % (t // 60, t % 60)
                label = build.GAPS[p["type"]][1] if p and p["type"] in build.GAPS else (p or {}).get("type") or ""
                w.writerow([tm(p["s"]) if p else "", tm(p["e"]) if p else "",
                            "" if not p or p["gap"] is None else round(p["gap"], 2), label,
                            r["spk"], r["t"], r["page"], r["status"]])
        self.result = dict(mono=monos, short=len(short), files=[os.path.basename(f) for f in names], tracks=made, folder=folder,
                           dur=n / audio.SR, placed=rows)
        return self.result

    def missing(self):
        """만든 파일이 옮겨지거나 지워졌는지"""
        r = self.result
        return bool(r) and not all(os.path.exists(os.path.join(self.out, r["folder"], f)) for f in r["tracks"] + r["files"])

    def rows(self):
        out = []
        for u in self.script:
            parts, note, c = self.picked(u["id"])
            ts = self.takes.get(u["id"], [])
            st = note
            if self.analyzed and u["kind"] in ("narr", "dlg", "title") and not ts:
                st = "녹음 없음"
            elif len(ts) > 1 and not st:
                st = f"중복 {len(ts)}번"
            out.append(dict(id=u["id"], kind=u["kind"], spk=u["spk"], t=u["t"], page=u["page"], status=st, pick=c,
                            sfx=self.sfx_names.get(u["id"]),
                            parts=[dict(file=p["file"], s=p["s"], e=p["e"]) for p in parts],
                            takes=[dict(file=t["file"], s=t["s"], e=t["e"], cov=min(1, t["cov"]), text=t["text"]) for t in ts]))
        return out

    def state(self):
        n = {}
        for u in self.script:
            if u["kind"] in ("narr", "dlg", "title"):
                n[u["spk"]] = n.get(u["spk"], 0) + 1
        fresh = [s for s in dict.fromkeys(base(s) for s in self.speakers() if s != "?")
                 if set(self.cast.get(s, {}).get("eps", [])) <= {self.ep}] \
            if any(set(c["eps"]) - {self.ep} for c in self.cast.values()) else []
        return dict(name=self.name, title=self.title, cast=self.cast, fresh=fresh, changes=self.changes(),
                    versions=[dict(name=v["name"], at=v["at"]) for v in self.versions], pdf=self.pdf_name, ver=os.environ.get("ABE_BUILD", ""), ep=self.ep, ep_by=self.ep_by,
                    range=[self.book.first[0], self.book.last[0]] if self.book else None, speakers=n, first=self.first, narr_mono=self.narr_mono, cast_mono=self.cast_mono, shorten=self.shorten, fade=self.fade,
                    pauses=[{k: v for k, v in p.items() if k != "cut"} for p in self.pauses(self.clips())] if self.analyzed else [], analyzed=self.analyzed,
                    files=[dict(name=f["name"], dur=f["dur"], spk=f["spk"], quiet=f["quiet"], by=f["by"], match=f["match"],
                                ep=SC.episode_in_name(f["name"], self.book) if self.book else None) for f in self.files],
                    gaps=[dict(k=k, name=v[1], v=self.gaps[k], d=v[0]) for k, v in build.GAPS.items()],
                    rows=self.rows(), extras=[dict(x, keep=self.keep.get(x["id"], False)) for x in self.extras],
                    warn=self.warn, result=self.result and {k: v for k, v in self.result.items() if k != "placed"} | dict(missing=self.missing()))
