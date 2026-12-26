"""작업 하나의 상태: 대본, 녹음, 선택, 결과."""
import os, re, csv, json, shutil, unicodedata
import numpy as np
from . import script as SC, audio, match, build


def base(n):
    return re.sub(r"\(.*?\)|\s", "", n)


def actor(name):
    """파일 이름 속 '성우명(성별)'. 예: 작품_민수(남)_01.wav -> 민수(남). 없으면 None"""
    m = re.search(r"([0-9A-Za-z가-힣]+)\s*\(\s*(남자?|여자?|남성|여성)\s*\)", unicodedata.normalize("NFC", name))
    return f"{m[1]}({m[2]})" if m else None


class Project:
    def __init__(self, work, out):
        self.work, self.out = work, out
        shutil.rmtree(os.path.join(work, "files"), ignore_errors=True)
        os.makedirs(os.path.join(work, "files"))
        self.book = self.pdf_name = self.ep = self.ep_by = None
        self.script, self.files = [], []
        self.sfx, self.sfx_names = {}, {}
        self.gaps, self.first = dict(build.DEFAULTS), False
        self.prefs = os.path.join(work, "설정.json")
        try:                                    # 다음에 켜도 고른 대로
            with open(self.prefs, encoding="utf-8") as f:
                self.narr_mono = json.load(f).get("narr_mono") is True
        except (OSError, ValueError, AttributeError):
            self.narr_mono = False
        self.reset()

    def reset(self):
        self.takes, self.extras, self.warn, self.chosen, self.keep = {}, [], [], {}, {}
        self.analyzed, self.result = False, None

    # ---- 입력
    def set_pdf(self, path, name):
        self.book, self.pdf_name = SC.Book(path), name
        self.script, self.ep, self.ep_by = [], None, None
        self.sfx, self.sfx_names = {}, {}
        self.reset()
        for f in self.files:
            f["spk"], f["by"], f["match"] = [], None, None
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

    def set_ep(self, ep, by="user"):
        if not self.book:
            raise ValueError("대본 PDF를 먼저 올려 주세요.")
        ep = int(ep)
        self.script, self.ep, self.ep_by = SC.parse(self.book, ep), ep, by
        self.sfx, self.sfx_names = {}, {}
        self.reset()
        for f in self.files:
            f["by"] = f["match"] = None
        self.relink()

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

    def set_narr_mono(self, on):
        self.narr_mono, self.result = bool(on), None
        with open(self.prefs, "w", encoding="utf-8") as f:
            json.dump(dict(narr_mono=self.narr_mono), f)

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
        self.analyzed = True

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
        place, n, rows = build.render(self.script, clips, self.gaps, self.sfx, get)
        fmt = "mp3" if fmt == "mp3" else "wav"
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
        made, narr = [], None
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
            if SC.NARR in w:
                narr = os.path.basename(f)
            audio.save(f, build.mix(place, n, w, gain), mono=self.narr_mono and SC.NARR in w)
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
        self.result = dict(narr=narr, narr_mono=self.narr_mono, files=[os.path.basename(f) for f in names], tracks=made, folder=folder,
                           dur=n / audio.SR, placed=rows)
        return self.result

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
        return dict(pdf=self.pdf_name, ver=os.environ.get("ABE_BUILD", ""), ep=self.ep, ep_by=self.ep_by,
                    range=[self.book.first[0], self.book.last[0]] if self.book else None, speakers=n, first=self.first, narr_mono=self.narr_mono, analyzed=self.analyzed,
                    files=[dict(name=f["name"], dur=f["dur"], spk=f["spk"], quiet=f["quiet"], by=f["by"], match=f["match"],
                                ep=SC.episode_in_name(f["name"], self.book) if self.book else None) for f in self.files],
                    gaps=[dict(k=k, name=v[1], v=self.gaps[k], d=v[0]) for k, v in build.GAPS.items()],
                    rows=self.rows(), extras=[dict(x, keep=self.keep.get(x["id"], False)) for x in self.extras],
                    warn=self.warn, result=self.result and {k: v for k, v in self.result.items() if k != "placed"})
