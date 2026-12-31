"""작업 하나의 상태: 대본, 녹음, 선택, 결과."""
import os, re, csv, json, time, wave, shutil, hashlib, difflib, unicodedata
import numpy as np
from . import script as SC, audio, match, build, pause, breath, stray, check, effects, loud, music, sheet


def base(n):
    return re.sub(r"\(.*?\)|\s", "", n)


def said(text, gone):
    """빠진 말을 그대로 적은 글"""
    bits = [text[a:b].strip(" “”‘’\"'") for a, b in gone]
    return "누락된 대사: " + " / ".join(f"“{x}”" for x in bits if x) if any(bits) else ""


def actor(name):
    """파일 이름 속 '성우명(성별)'. 예: 작품_민수(남)_01.wav -> 민수(남). 없으면 None"""
    m = re.search(r"([0-9A-Za-z가-힣]+)\s*\(\s*(남자?|여자?|남성|여성)\s*\)", unicodedata.normalize("NFC", name))
    return f"{m[1]}({m[2]})" if m else None


class OtherBook(ValueError):
    """프로젝트의 책과 제목이 다른 대본"""


ROLE = dict(open="오프닝", mid="중간 음악", end="엔딩")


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
        self.no_sfx()
        self.gaps, self.first = dict(build.DEFAULTS), False
        self.decide = {}                        # 확인할 곳마다 고른 것: keep(그대로) / fix(고치기)
        self.shorten, self.fade = True, True    # 문장 안의 긴 쉼 줄이기, 줄인 자리에 50ms 페이드
        self.prefs = os.path.join(work, "설정.json")
        self.diary_file = os.path.join(work, "음악기록.json")   # 곡마다 어떤 분위기로 몇 화에 썼는지 (이 컴퓨터에만 둔다)
        self.table = self.review = True         # 편집표와 검수표를 뽑을지
        self.out_fade = .1                      # 대사 끝을 서서히 줄이는 시간(초)
        self.lift = 3.                          # 작은 문장을 많아야 몇 dB까지 올릴지. 0이면 그대로
        self.music_on, self.music_mix, self.music_under, self.music_folders = True, True, 21., []   # 음악 넣기, 마스터에도 섞기, 말소리보다 얼마나 작게
        self.music_fade = False                 # 음악 끝을 서서히 줄일지. 끄면 직접 페이더로 줄일 수 있게 같은 크기로 끝난다
        self.fx_on, self.folders = True, []     # 문맥에 맞는 효과음 넣기, 효과음을 찾을 폴더 (이 컴퓨터의 모든 프로젝트에 같이 쓴다)
        try:                                    # 다음에 켜도 고른 대로
            with open(self.prefs, encoding="utf-8") as f:
                d = json.load(f)
                self.narr_mono, self.cast_mono = d.get("narr_mono", True) is True, d.get("cast_mono", True) is True
                self.fx_on, self.folders = d.get("fx_on", True) is True, [str(p) for p in d.get("folders", [])]
                self.table, self.review = d.get("table", True) is True, d.get("review", True) is True
                self.out_fade = min(1., max(0., float(d.get("out_fade", .1))))
                self.lift, self.music_under = float(d.get("lift", 3)), float(d.get("music_under", 21))
                self.music_on, self.music_mix = d.get("music_on", True) is True, d.get("music_mix", True) is True
                self.music_fade = d.get("music_fade", False) is True
                self.music_folders = [str(p) for p in d.get("music_folders", [])]
        except (OSError, ValueError, AttributeError, TypeError):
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
        old = d.get("gaps", {})
        if d.get("gapver", 1) < 2 and old.get("scene") == 2:    # 재기 전의 임시 값이 저장된 것
            old.pop("scene")
        if d.get("gapver", 1) < 3 and (old.get("breath_lead"), old.get("breath_tail")) == (1.0, 1.1):    # 더 재기 전의 처음 값
            del old["breath_lead"], old["breath_tail"]
        if d.get("gapver", 1) < 5 and old.get("scene") == 3.45:         # 3초로 바꾸기 전의 처음 값
            old.pop("scene")
        if d.get("gapver", 1) < 4 and old.get("dlg_sent") == .54:       # 여운까지 넣어 재던 때의 처음 값
            del old["dlg_sent"]
        self.gaps.update({k: float(v) for k, v in old.items() if k in self.gaps})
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
        d = dict(name=self.name, title=self.title, versions=self.versions, cast=self.cast, gaps=self.gaps, gapver=5,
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
        self.along = {}                         # {따로 찾지 못한 문장: 그 말까지 이어 읽은 앞 문장}
        self.wrong = {}                         # {(문장, 테이크 번호): 다르게 읽은 곳들}
        self.unlift = set()                      # 올리지 않기로 한 문장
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
        self.no_sfx()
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
        self.decide = self.decide if keep else {}
        if not self.book:
            raise ValueError("대본 PDF를 먼저 올려 주세요.")
        ep = int(ep)
        self.script, self.ep, self.ep_by = SC.parse(self.book, ep), ep, by
        self.no_sfx()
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
                               spk=[], by=None, match=None, no=None, quiet=not audio.speech_runs(env)[0]))
        self.relink()
        self.reset()
        self.find_ep()

    def set_no(self, i, no):
        """녹음에 붙인 순번. 그 녹음을 쓴 트랙 파일 이름 앞에 붙는다. 이미 만든 파일은 이름만 바꾼다."""
        self.files[i]["no"] = None if no in (None, "") else min(999, max(1, int(no)))
        r = self.result
        if not r or self.missing():
            return
        d = os.path.join(self.out, r["folder"])
        for o in r["owners"]:
            new = self.prefix(o["files"]) + o["base"]
            if new != o["name"]:
                os.replace(os.path.join(d, o["name"]), os.path.join(d, new))
                r["mono"] = [new if m == o["name"] else m for m in r["mono"]]
                o["name"] = new
        r["tracks"] = self.in_order(r["owners"]) + r["tracks"][len(r["owners"]):]

    def prefix(self, files):
        n = [self.files[i]["no"] for i in files if self.files[i]["no"]]
        return f"{min(n):02d}_" if n else ""

    def in_order(self, owners):
        """순번대로, 순번이 없는 것은 뒤에 원래 순서대로"""
        no = lambda o: min([self.files[i]["no"] for i in o["files"] if self.files[i]["no"]], default=1000)
        return [o["name"] for o in sorted(owners, key=no)]

    def remove_audio(self, i):
        self.files.pop(i)
        if not self.files:                      # 다음 화 작업: 다시 묻는다
            self.ep_by = None
        self.reset()
        self.find_ep()

    # ---- 효과음
    def no_sfx(self):
        self.sfx, self.sfx_names, self.body = {}, {}, {}        # 넣은 소리, 이름, 잔향을 뺀 길이
        self.cues, self._cue = [], 0            # 음악 자리 [dict(id, role, a, b, mood, list, pick, on)]
        self.fx, self.blank = {}, set()         # 문맥으로 고른 것 {문장: dict(kind, why, list, pick)}, 비워 두기로 한 곳

    def add_sfx(self, sid, path, name):
        audio.to_pcm(path, path + ".pcm")
        self.sfx[sid], self.sfx_names[sid] = path + ".pcm", name
        self.body[sid] = effects.body(np.asarray(audio.open_pcm(path + ".pcm"), np.float32) / 2147483648)
        self.fx.get(sid, {}).update(pick=None)
        self.blank.discard(sid)
        self.result = None

    def drop_sfx(self, sid):
        for d in (self.sfx, self.sfx_names, self.body):
            d.pop(sid, None)
        self.fx.get(sid, {}).update(pick=None)
        self.blank.add(sid)

    def speech(self):
        """말소리 크기(dB). 효과음 크기를 여기에 맞춘다."""
        v = [f for f in self.files if SC.NARR in f["spk"] and not f["quiet"]] or [f for f in self.files if not f["quiet"]]
        q = [float(np.percentile(f["env"][f["env"] > f["env"].max() - 35], 75)) for f in v]
        return float(np.median(q)) if q else -20.

    def cut_fx(self, sid, n):
        f = self.fx[sid]
        _, _, _, _, _, length, many = effects.KINDS[f["kind"] or "swing"]
        y = effects.cut(f["list"][n], length, many, self.speech() + effects.LOUD.get(f["kind"], effects.LOUD[None]), f.get("far"))
        if y is None:
            raise ValueError("소리가 없는 파일입니다. 다른 것을 골라 주세요.")
        return y

    def use_fx(self, sid, n):
        """후보 가운데 n번째 소리를 넣는다."""
        y, p = self.cut_fx(sid, n), self.fx[sid]["list"][n]
        out = os.path.join(self.work, "files", f"고른효과음{sid}_{n}_{time.time_ns()}.pcm")
        (np.clip(y, -1, 1) * 2147483000).astype(np.int32).tofile(out)
        self.sfx[sid], self.sfx_names[sid], self.body[sid] = out, os.path.basename(p), effects.body(y)
        self.fx[sid]["pick"] = n
        self.blank.discard(sid)
        self.result = None

    def names(self, fresh=False, progress=lambda n: None):
        gone = [p for p in self.folders if not os.path.isdir(p)]
        if gone:
            raise ValueError(f"효과음 폴더를 찾을 수 없습니다. 디스크가 연결됐는지 확인해 주세요: {', '.join(gone)}")
        return effects.names(self.folders, os.path.join(self.work, "효과음목록.txt"), fresh, progress)

    def fill(self, progress=lambda f, m: None, fresh=False, again=False):
        """효과음과 장면 전환 자리마다 문맥에 맞는 소리를 찾아 넣는다. 직접 올렸거나 비운 곳은 그대로 둔다."""
        todo = [i for i, u in enumerate(self.script) if u["kind"] in ("sfx", "scene")]
        if not self.fx_on or not self.folders or not todo:
            return
        progress(0, "효과음 폴더를 읽는 중")
        names = self.names(fresh, lambda n: progress(0, f"효과음 폴더를 읽는 중: {n:,}개"))
        found, used = {}, set()
        for k, i in enumerate(todo):
            progress(k / len(todo), f"어울리는 효과음을 고르는 중: {self.script[i]['t']}")
            sid = self.script[i]["id"]
            mine = sid in self.sfx and self.fx.get(sid, {}).get("pick") is None
            if not again and self.fx.get(sid, {}).get("pick") is not None:
                used.add(self.fx[sid]["list"][self.fx[sid]["pick"]])
                continue
            kind, why = effects.guess(self.script, i)
            if kind and kind not in found:
                found[kind] = effects.pool(names, kind)
            t = effects.traits(self.script, i, kind) if kind else {}
            self.fx[sid] = dict(kind=kind, why=why, list=effects.rank(found.get(kind, []), t), pick=None, far=bool(t.get("far")), like=effects.tell(t))
            if mine or sid in self.blank or not kind:
                continue
            n = effects.best(self.fx[sid]["list"], kind, used, "!" in self.script[i]["t"])
            if n is not None:
                self.use_fx(sid, n)
                used.add(self.fx[sid]["list"][n])
        self.result = None

    def look(self, sid, text):
        """이름으로 직접 찾기. 쓰고 있는 소리는 목록에 남긴다."""
        f = self.fx.setdefault(sid, dict(kind=None, why="", list=[], pick=None))
        got = effects.search(self.names(), text)
        if not got:
            raise ValueError(f"이름에 ‘{text}’이(가) 들어간 소리를 찾지 못했습니다. 영어 이름이 많으니 sword, wind처럼 찾아 보세요.")
        keep = [f["list"][f["pick"]]] if f["pick"] is not None else []
        f["list"], f["pick"] = keep + [p for p in got if p not in keep], 0 if keep else None

    def set_fx(self, on=None, folders=None):
        if folders is not None:
            folders = list(dict.fromkeys(os.path.abspath(os.path.expanduser(p.strip())) for p in folders if p.strip()))
            for p in folders:
                if not os.path.isdir(p):
                    raise ValueError(f"폴더가 없습니다: {p}")
            self.folders = folders
        if on is not None:
            self.fx_on = bool(on)
        if not self.fx_on or not self.folders:  # 끄면 고른 것만 빼고, 직접 올린 것은 둔다
            for sid in [s for s, f in self.fx.items() if f["pick"] is not None]:
                self.drop_sfx(sid)
                self.blank.discard(sid)
            self.fx = {}
        self.result = None
        self.save_prefs()

    def save_prefs(self):                       # 새 프로젝트의 처음 값
        with open(self.prefs, "w", encoding="utf-8") as f:
            json.dump(dict(narr_mono=self.narr_mono, cast_mono=self.cast_mono, fx_on=self.fx_on, folders=self.folders,
                           table=self.table, review=self.review, lift=self.lift, out_fade=self.out_fade, music_on=self.music_on, music_mix=self.music_mix, music_fade=self.music_fade,
                           music_under=self.music_under, music_folders=self.music_folders), f, ensure_ascii=False)

    def set_mono(self, narr=None, cast=None):
        """나레이션과 캐릭터 트랙을 모노로 뽑을지. 마스터와 효과음은 늘 스테레오다."""
        self.narr_mono = self.narr_mono if narr is None else bool(narr)
        self.cast_mono = self.cast_mono if cast is None else bool(cast)
        self.result = None
        self.save_prefs()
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
        breath.settle(self.script, self.files, {fi: r for fi, r in recs.items() if self.files[fi]["spk"]}, self.takes, self.extras, self.first)
        progress(.955, "대본에 없는 소리를 다시 듣는 중")
        P = [dict(spk=f["spk"], pcm=audio.open_pcm(f["pcm"]), env=f["env"], th=recs.get(i, {}).get("th", 0), runs=recs.get(i, {}).get("runs", [])) for i, f in enumerate(self.files)]
        hear = lambda f, s, e, v: check._hear(P[f]["pcm"], s, e, v)
        stray.found(self.script, P, self.takes, self.extras, hear)
        self.along = stray.along(self.script, P, self.takes, hear)
        stray.sort(self.script, P, self.takes, self.extras, SC.NARR, hear)
        T = {u["id"]: u for u in self.script}
        for sid, ts in self.takes.items():      # 덜 읽은 문장은 어떤 말이 빠졌는지 찾아 둔다
            for t in ts if T[sid]["kind"] != "silent" else []:
                if t["cov"] < .8 or not t.get("guess"):
                    t["lost"] = check.lost(T[sid]["t"], t["text"], audio.open_pcm(self.files[t["file"]]["pcm"]), t["s"], t["e"], t["cov"])
                    first = min((w["s"] for w in recs[t["file"]]["words"] if w["e"] > t["s"] and w["s"] < t["e"] and match.norm(w["w"])), default=t["s"])
                    if first - t["s"] >= .4 and stray.top(P[t["file"]], t["s"], first - .25) > P[t["file"]]["th"] + 15:     # 첫 글자 앞에 또렷한 소리가 있으면 웃음은 읽은 것이다
                        t["lost"] = [x for x in t["lost"] if x[0] or not check.LAUGH.match(re.sub(r"[“”‘’\"'\[\]]", "", T[sid]["t"][x[0]:x[1]]))]
        items = [((sid, k), T[sid]["t"], t["text"], audio.open_pcm(self.files[t["file"]]["pcm"]), t["s"], t["e"])
                 for sid, ts in self.takes.items() for k, t in enumerate(ts)
                 if T[sid]["kind"] != "title" and t["cov"] >= .7 and not t.get("guess") and match.norm(t["text"])]
        self.wrong = check.misread(items, {base(s) for s in self.speakers()} | set(self.cast),
                                   lambda f: progress(.96 + .04 * f, "대본과 다르게 읽은 곳을 다시 듣는 중"))
        if low:
            self.hint(heard)
        self.keep = {x["id"]: x["keep"] for x in self.extras}
        T = {u["id"] for u in self.script}
        self.cues = [c for c in self.cues if c["a"] in T and c["b"] in T]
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
                   and (g[s] >= .3 * tot[s] or (g[s] >= .15 * n and g[s] >= 6))] \
                or [s for s in tot if s != "?" and g.get(s, 0) >= max(6, .6 * n)]     # 몇 문장만 다시 녹음한 파일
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

    def lost(self, u):
        """고른 소리에 빠져 있는 대사 [(시작, 끝)] 글자 위치"""
        parts, note, c = self.picked(u["id"])
        if note == "일부 누락":
            return parts[0].get("lost") or [(0, len(u["t"]))]
        if note == "이어붙임":
            gone = parts[0].get("lost", [])
            for p in parts[1:]:
                gone = match.both(gone, p.get("lost", []))
            return [(a, b) for a, b in gone if len(match.norm(u["t"][a:b])) >= 4]
        return parts[0].get("lost") or [] if c is not None and c >= 0 else []

    def clips(self):
        out = {}
        for u in self.script:
            parts, _, _ = self.picked(u["id"])
            if parts:
                out[u["id"]] = [dict(p) for p in parts]
        was = {(c["file"], c["e"]) for cs in out.values() for c in cs}
        block = [(x["file"], x["s"], x["e"]) for x in self.extras if not self.keep.get(x["id"])] \
            + [(t["file"], t["s"], t["e"]) for ts in self.takes.values() for t in ts]

        def joined(f, a, b):
            """a~b초 사이가 조용해서 원래 이어진 소리 그대로 쓸 수 있는지"""
            return 0 <= b - a < stray.NEAR and not any(g == f and s < b - .01 and e > a + .01 for g, s, e in block)
        for x in sorted(self.extras, key=lambda x: -x["s"] if x["side"] == "before" else x["s"]):      # 대사에 가까운 것부터 붙인다
            if not self.keep.get(x["id"]) or x["u"] not in out:
                continue
            c, piece = out[x["u"]], dict(file=x["file"], s=x["s"], e=x["e"])
            near = next((q for q in c[1:] if q["file"] == x["file"] and joined(x["file"], x["e"], q["s"])), None)
            if x["side"] == "before":
                if near:                        # 여러 조각을 이은 문장의 가운데 조각에 붙은 소리
                    near["s"], near["tight_s"] = x["s"], False
                elif c[0]["file"] == x["file"] and joined(x["file"], x["e"], c[0]["s"]):
                    c[0]["s"], c[0]["tight_s"] = x["s"], False      # 원래 이어진 소리 그대로
                else:
                    c.insert(0, piece)
            elif c[-1]["file"] == x["file"] and joined(x["file"], c[-1]["e"], x["s"]):
                c[-1]["e"], c[-1]["tight_e"] = x["e"], False
            else:
                c.append(piece)
        kind = {u["id"]: u["kind"] for u in self.script}
        for sid, cs in out.items():             # 간격은 실제 말소리에서 잰다. 앞뒤에 떨어진 작은 잡음까지 대사로 세면 그만큼 벌어진다
            for c in cs if kind[sid] != "silent" else []:
                self.trim(c, was)
        for cs in out.values():                 # 작아지며 끝나는 말과 숨이 잘리지 않게
            for c in cs:
                rec = self.recs.get(c["file"])
                if rec and not c.get("tight_e"):
                    stop = min((r[0] for r in rec["runs"] if r[0] > c["e"] + .01), default=1e9) - .04
                    c["tail"], c["room"] = build.fade_end(self.files[c["file"]]["env"], rec["th"], c["e"], stop), max(0., stop - c["e"])
        return out

    def trim(self, c, was):
        """조각의 앞뒤에서 말소리와 떨어진 아주 작은 소리를 뺀다. 말 바로 앞의 숨은 남기되 간격 안에서 들리게 한다(lead).
        뒤에 일부러 붙인 소리(was에 없는 끝)와 두 글자 넘게 들린 곳은 건드리지 않는다."""
        rec = self.recs.get(c["file"])
        if not rec:
            return
        env = self.files[c["file"]]["env"]
        rs = [(max(a, c["s"]), min(b, c["e"])) for a, b in rec["runs"] if min(b, c["e"]) - max(a, c["s"]) > .02]
        lv = [float(env[int(a * audio.FR):int(b * audio.FR) + 1].max()) for a, b in rs]
        said = lambda r: len(match.norm("".join(w["w"] for w in rec["words"] if r[0] - .05 <= (w["s"] + w["e"]) / 2 <= r[1] + .05))) >= 2
        whole = lambda a, b: len(match.norm("".join(w["w"] for w in rec["words"] if a <= w["s"] and w["e"] <= b))) >= 2      # 말에 걸친 글자는 시각이 밀린 것이다
        faint = [v < max(lv) - 25 and (v < rec["th"] + 8 or not said(r)) for v, r in zip(lv, rs)]      # 잡음도 가끔 글자로 적힌다
        if all(faint):
            return
        i, j = faint.index(False), len(faint) - 1 - faint[::-1].index(False)
        if not c.get("tight_s"):
            s, k = rs[i][0], int(rs[i][0] * audio.FR)       # 첫 소리가 숨으로 시작해 말로 이어지면, 말만큼 커지는 곳이 시작이다
            on = (k + int(np.argmax(env[k:int(rs[i][1] * audio.FR) + 1] > max(lv) - 25))) / audio.FR
            if on - s > .35 and not whole(s - .05, on):
                s = on - .06
            a = rs[i][0]
            for r, v in zip(rs[:i][::-1], lv[:i][::-1]):
                if v < rec["th"] + 6 or a - r[1] > .3:
                    break
                a = r[0]
            if i or s > rs[i][0]:
                c["s"], c["lead"] = s, min(.45, s - a)
        if j < len(rs) - 1 and (c["file"], c["e"]) in was and not c.get("tight_e"):
            c["e"] = rs[j][1]
        if not c.get("tight_e") and abs(c["e"] - rs[j][1]) < .02:      # 말이 끝나고 길게 새는 숨은 여운으로 들려준다
            a, b = int(rs[j][0] * audio.FR), int(rs[j][1] * audio.FR) + 1
            off = (a + int(np.flatnonzero(env[a:b] > max(lv) - 25)[-1]) + 1) / audio.FR
            if c["e"] - off > .35 and not whole(off, c["e"] + .05):
                c["e"] = off + .06

    def listen_clip(self, file, s, e):
        """녹음의 한 부분. 최종 오디오처럼 여운까지 남기고 서서히 줄여서 들려준다."""
        f, rec = self.files[file], self.recs.get(file)
        e = min(e, s + 120)
        stop = min((r[0] for r in rec["runs"] if r[0] > e + .01), default=1e9) - .04 if rec else 1e9
        tail = build.fade_end(f["env"], rec["th"], e, stop) if rec else .12
        return build._cut(audio.open_pcm(f["pcm"]), f["env"], s, e, False, False, tail=tail, out=self.out_fade, room=max(0., stop - e))[0]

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
                          cuts, .05 if self.fade else 0, tail=c.get("tail", .12), out=self.out_fade, room=c.get("room", 1e9))[0]

    def lifts(self, clips):
        """올릴 작은 문장들. on=False는 그대로 두기로 한 것"""
        if not self.lift:
            return []
        ls = loud.find(self.script, clips, [f["env"] for f in self.files], self.lift)
        return [dict(x, key=(k := f"{x['file']}:{x['s']:.2f}"), on=k not in self.unlift) for x in ls]

    def place(self, dry=False):
        """returns 배치된 소리, 전체 샘플 수, 줄별 배치표, 효과음 자리, 쓴 조각들"""
        clips = self.clips()
        for x in self.lifts(clips):
            if x["on"]:
                clips[x["u"]][x["n"]]["up"] = x["up"]
        for p in self.pauses(clips):
            if p["on"]:
                clips[p["u"]][p["n"]].setdefault("cuts", []).append(p["cut"])
        seen = {}

        def get(k):
            if k not in seen:
                seen[k] = (audio.open_pcm(self.files[k]["pcm"]), self.files[k]["env"]) if isinstance(k, int) else (audio.open_pcm(k), None)
            return seen[k]
        return *build.render(self.script, clips, self.gaps, self.sfx, get, .05 if self.fade else 0, dry=dry, body=self.body, out=self.out_fade), clips

    def plan(self):
        """소리를 읽지 않고 최종 오디오의 시간만 셈한다. returns 줄별 배치표, 효과음 자리"""
        return self.place(dry=True)[2:4] if self.clips() else ([], [])

    # ---- 만들기 전에 마스터 들어 보기
    def draft(self, full):
        """지금 고른 대로의 마스터를 가리키는 열쇠. 소리가 달라질 만한 것이 바뀌면 열쇠도 바뀐다. full: place(dry=True)"""
        tunes = [c for c in self.cues if c["on"]] if self.music_on and self.music_mix else []
        return hashlib.sha1(repr((full[2:], sorted(self.sfx.items()), self.fade, self.out_fade, [f["pcm"] for f in self.files],
                                  tunes, self.music_under, self.music_fade)).encode("utf-8", "surrogateescape")).hexdigest()[:16]

    def preview(self, key=None):
        """마스터를 들어 볼 WAV로 만들어 둔다. 결과 폴더에는 넣지 않는다. returns 파일 위치"""
        at = lambda k: os.path.join(self.work, "files", f"미리듣기_{k}.wav")
        if key and re.fullmatch(r"[0-9a-f]{16}", key) and os.path.exists(at(key)):
            return at(key)
        path = at(self.draft(self.place(dry=True)))
        if not os.path.exists(path):
            place, n, rows, _, clips = self.place()
            tunes = self.sing(rows, clips) if self.music_mix else []
            if tunes:
                n = max(n, max(a + len(y) for a, y, _ in tunes) + int(music.SPARE * audio.SR))
            y = build.mix(place + tunes, n)
            del place, tunes
            y *= 32767 * min(1., .98 / max(1e-6, float(np.abs(y).max())))
            for f in os.listdir(os.path.dirname(path)):
                if f.startswith("미리듣기_") or unicodedata.normalize("NFC", f).startswith("미리듣기_"):
                    try:
                        os.remove(os.path.join(os.path.dirname(path), f))
                    except OSError:             # 아직 듣고 있는 파일
                        pass
            with wave.open(path + ".tmp", "wb") as w:
                w.setnchannels(2); w.setsampwidth(2); w.setframerate(audio.SR)
                w.writeframes(y.astype(np.int16).tobytes())
            os.replace(path + ".tmp", path)
        return path

    # ---- 음악
    def suggest(self, progress=lambda f, m: None, again=False):
        """오프닝과 엔딩은 넣고, 중간 음악은 자리와 곡만 제안한다. 이미 만들어 둔 것이 있으면 그대로 둔다."""
        if not self.music_on or not self.music_folders or not self.analyzed or (self.cues and not again):
            return
        progress(.96, "음악을 고르는 중")
        lib, used, rows = music.songs(self.music_folders), set(), self.plan()[0]
        body = [r["id"] for r in rows if r["type"] != "효과음" and self.script[r["id"]]["kind"] != "title"]
        self.cues, op = [], music.opening(lib)
        if op and body:
            self.cue(role="open", a=body[0], b=body[0], mood=None, list=op, pick=0, on=True)
        t, diary = {r["id"]: r for r in rows}, self.diary()
        read = [c for c in self.flow() if c["a"] in t and c["b"] in t]
        for c in read or music.places(self.script, rows):
            ls = music.pick(lib, c["mood"][:3], used, self.ep, diary=diary)
            fit = set(music.pick(lib, c["mood"][:1], used, self.ep, 99, diary))         # 그 분위기의 곡 가운데 끝까지 이어질 만큼 긴 것부터
            want = t[c["b"]]["e"] + (music.AFTER if c["role"] == "end" else 0) - t[c["a"]]["s"]
            ls.sort(key=lambda p: (p not in fit, music.length(p) < want) if read else (music.length(p) < want, p not in fit) if c["role"] == "end" else 0)
            self.cue(**dict(c, mood=c["mood"][0]), list=ls, pick=0 if ls else None, on=bool(ls) and (c["role"] == "end" or c["clear"]))
            used |= set(ls[:1])
        self.result = None

    def diary(self):
        """{곡 이름: dict(moods, eps)}"""
        try:
            with open(self.diary_file, encoding="utf-8") as f:
                d = json.load(f)
            return {k: dict(moods=[m for m in v.get("moods", []) if m in music.MOODS], eps=[int(e) for e in v.get("eps", [])]) for k, v in d.items()}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def note(self):
        """이 화에 쓴 곡을 적어 둔다. 다음 화에서 같은 곡이 잇달아 나오지 않게 한다."""
        d = self.diary()
        for v in d.values():
            v["eps"] = [e for e in v["eps"] if e != self.ep]
        for c in self.cues:
            if c["on"] and c["pick"] is not None and c["role"] != "open":
                v = d.setdefault(music.key(c["list"][c["pick"]]), dict(moods=[], eps=[]))
                v["moods"], v["eps"] = v["moods"] or [c["mood"]], sorted({*v["eps"], self.ep})
        with open(self.diary_file + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(self.diary_file + ".tmp", self.diary_file)

    def flow(self):
        """이 화의 감정 흐름을 미리 적어 둔 것이 프로젝트 폴더에 있으면 읽는다."""
        try:
            with open(os.path.join(self.home or "", "음악흐름.json"), encoding="utf-8") as f:
                return [dict(c, read=True) for c in music.flow(self.script, json.load(f).get(str(self.ep), []))]
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            return []

    def cue(self, **c):
        self._cue += 1
        self.cues = sorted(self.cues + [dict(c, id=self._cue)], key=lambda c: (c["role"] != "open", c["a"], c["role"] == "end"))
        return self.cues

    def set_music(self, d):
        """음악 설정과 자리마다 고른 것을 바꾼다."""
        if "folders" in d:
            ps = list(dict.fromkeys(os.path.abspath(os.path.expanduser(str(p).strip())) for p in d["folders"] if str(p).strip()))
            for p in ps:
                if not os.path.isdir(p):
                    raise ValueError(f"폴더가 없습니다: {p}")
            self.music_folders = ps
        self.music_on, self.music_mix = bool(d.get("on", self.music_on)), bool(d.get("mix", self.music_mix))
        self.music_fade = bool(d.get("fade", self.music_fade))
        self.music_under = min(40., max(6., float(d.get("under", self.music_under))))
        ids = [u["id"] for u in self.script if u["kind"] in ("narr", "dlg")]
        if d.get("add") and ids:
            lib = music.songs(self.music_folders)
            a = int(d["add"]) if int(d["add"]) in ids else ids[0]
            us = [u for u in self.script if u["id"] in ids and u["id"] >= a][:15]
            m = music.feel(us)[0][1]
            ls = music.pick(lib, [m], (), self.ep, diary=self.diary())
            self.cue(role="mid", a=a, b=us[-1]["id"], mood=m, list=ls, pick=0 if ls else None, on=bool(ls))
        if "cue" in d:
            c = next((c for c in self.cues if c["id"] == int(d["cue"])), None)
            if c is None:
                raise ValueError("없는 음악 자리입니다.")
            if d.get("remove"):
                self.cues.remove(c)
            for k in ("a", "b"):
                if k in d and int(d[k]) in ids:
                    c[k] = int(d[k])
            if c["b"] < c["a"]:
                c["a" if "b" in d else "b"] = c["b" if "b" in d else "a"]
            if "use" in d:
                c["on"] = bool(d["use"]) and c["pick"] is not None
            if "n" in d and 0 <= int(d["n"]) < len(c["list"]):
                c["pick"], c["on"] = int(d["n"]), True
            if d.get("mood") in music.MOODS or d.get("find"):
                lib, now = music.songs(self.music_folders), [c["list"][c["pick"]]] if c["pick"] is not None and d.get("find") else []
                if d.get("find"):
                    q = effects.clean(str(d["find"])).split()
                    got = [p for p, _ in lib if q and all(w in effects.clean(p) for w in q)][:20]
                    if not got:
                        raise ValueError(f"이름에 ‘{d['find']}’이(가) 들어간 곡을 찾지 못했습니다.")
                else:
                    c["mood"] = d["mood"]
                    got = music.pick(lib, [d["mood"]], {x["list"][x["pick"]] for x in self.cues if x is not c and x["pick"] is not None}, self.ep, diary=self.diary())
                    if not got:
                        raise ValueError(f"‘{music.MOODS[d['mood']][0]}’ 분위기의 폴더를 찾지 못했습니다. 곡 이름으로 찾아 주세요.")
                c["list"], c["pick"] = now + [p for p in got if p not in now], 0
            self.cues.sort(key=lambda c: (c["role"] != "open", c["a"], c["role"] == "end"))
        self.result = None
        self.save_prefs()

    def spans(self, rows):
        """{음악 id: (시작, 끝)} 최종 오디오에서의 초"""
        ls = [r for r in rows if r["type"] != "효과음"]
        if not ls:
            return {}
        s = lambda i: next((r["s"] for r in ls if r["id"] >= i), ls[-1]["s"])
        e = lambda i: next((r["e"] for r in reversed(ls) if r["id"] <= i), ls[0]["e"])
        out = {}
        for c in self.cues:
            if c["role"] == "open":
                out[c["id"]] = (music.FIRST, s(c["a"]) + 1)
            elif c["role"] == "end":
                out[c["id"]] = (s(c["a"]) - .5, ls[-1]["e"] + music.AFTER)
            else:
                out[c["id"]] = (s(c["a"]) - .5, max(e(c["b"]), s(c["a"]) + 5) + 2.5)
        return out

    def talk(self, clips):
        """이 화 말소리의 크기(dB). 음악 크기를 여기에 맞춘다."""
        q = [self.files[c["file"]]["env"][int(c["s"] * audio.FR):int(c["e"] * audio.FR)] + c.get("up", 0) for cs in clips.values() for c in cs]
        q = np.concatenate(q) if q else np.zeros(0)
        return float(np.median(q[q > np.percentile(q, 95) - 28])) if len(q) else -20.

    def song(self, path):
        import hashlib
        return music.load(path, os.path.join(self.work, "files", "음악_" + hashlib.sha1(path.encode("utf-8", "surrogateescape")).hexdigest()[:16] + ".pcm"))

    def sing(self, rows, clips, only=None):
        """넣기로 한 음악 [(시작 샘플, 소리, "음악")]"""
        if not self.music_on:
            return []
        at, talk, out = self.spans(rows), self.talk(clips), []
        last = max((r["e"] for r in rows if r["type"] != "효과음"), default=0)
        for c in self.cues:
            if (c["id"] in only if only else c["on"]) and c["pick"] is not None and c["id"] in at:
                s, e = at[c["id"]]
                out.append((*music.lay(c["role"], self.song(c["list"][c["pick"]]), max(0., s), e, talk, self.music_under, last, self.music_fade), "음악"))
        return out

    def listen_cue(self, i, talk):
        """음악이 깔린 구간 전체. talk=True면 최종 오디오처럼 말과 함께, 아니면 곡만 듣기 좋은 크기로. 둘의 시간은 똑같다."""
        if talk:
            place, _, rows, _, clips = self.place()
        else:
            place, rows, clips = [], self.plan()[0], self.clips()
        s, e = self.spans(rows)[i]
        a, b = int(max(0, s) * audio.SR), int(e * audio.SR)
        place += self.sing(rows, clips, [i])
        y = build.mix([(at - a, y, w) for at, y, w in place if at < b and at + len(y) > a], b - a)
        return np.clip(y if talk else y * min(30., .5 / max(1e-6, float(np.abs(y).max()))), -1, 1)

    def listen_song(self, i, n):
        c = next(c for c in self.cues if c["id"] == i)
        x = np.asarray(self.song(c["list"][n])[:60 * audio.SR], np.float32) / 2147483648
        return x * min(4., .5 / max(1e-6, float(np.abs(x).max())))

    def issues(self, plan=None):
        """만들기 전에 물어볼 곳: 누락, 중복, 오독. t = 최종 오디오에서의 초"""
        if not self.analyzed:
            return []
        rows = {r["id"]: r for r in (plan or self.plan())[0]}
        out, end = [], max((r["e"] for r in rows.values()), default=0)
        after, nxt = {}, end                    # 빠진 문장은 다음 문장이 시작하는 자리로 알려 준다
        for u in reversed(self.script):
            nxt = rows[u["id"]]["s"] if u["id"] in rows else nxt
            after[u["id"]] = nxt

        def add(kind, u, key, **k):
            key = f"{kind}:{u['id']}:{key}"
            out.append(dict(dict(key=key, kind=kind, u=u["id"], spk=u["spk"], text=u["t"], page=u["page"], a=0, b=0, heard="", note="",
                                 t=after[u["id"]], do=self.decide.get(key)), **k))
        T = {u["id"]: u for u in self.script}
        for u in self.script:
            if u["kind"] not in ("narr", "dlg", "title", "silent"):
                continue
            ts = self.takes.get(u["id"], [])
            parts, note, c = self.picked(u["id"])
            if not ts and u["id"] in self.along:
                continue
            if not ts:
                add("누락", u, "없음", a=0, b=len(u["t"]), note="“……” 자리의 호흡을 녹음에서 찾지 못했습니다." if u["kind"] == "silent" else "녹음에서 이 문장을 찾지 못했습니다.")
                continue
            gone = self.lost(u)
            if gone:
                add("누락", u, "일부", a=gone[0][0], b=gone[0][1], spans=gone, heard=" … ".join(p["text"] for p in parts), note=said(u["t"], gone), **{k: parts[0][k] for k in ("file", "s", "e")})
            if len(ts) > 1:
                add("중복", u, len(ts), b=len(u["t"]), note=f"같은 문장을 {len(ts)}번 읽었습니다.")
            for m in self.wrong.get((u["id"], c), []) if c is not None and c >= 0 else []:
                p = parts[0]
                if any(a < max(m["b"], m["a"] + 1) and m["a"] < b for a, b in gone):
                    continue                    # 이미 누락으로 알린 곳
                at = rows[u["id"]]["s"] + (rows[u["id"]]["e"] - rows[u["id"]]["s"]) * m["a"] / max(1, len(u["t"])) if u["id"] in rows else after[u["id"]]
                add("오독", u, f"{m['a']}:{m['heard']}", a=m["a"], b=m["b"], heard=m["heard"], t=at,
                    file=p["file"], s=p["s"], e=p["e"])
        for x in self.extras:
            if x["u"] in T and x["like"] is not None and not x["keep"]:
                u = T[x["u"]]
                add("중복", u, f"{x['file']}:{x['s']:.1f}", b=len(u["t"]), heard=x["text"], extra=x["id"], file=x["file"], s=x["s"], e=x["e"],
                    note="말하다 다시 시작한 부분이라 뺐습니다.")
            elif x["u"] in T and x["kind"] in (stray.TALK, stray.LEFT, stray.ADDED):
                u, r = T[x["u"]], rows.get(x["u"])
                add("대화" if x["kind"] == stray.TALK else "소리", u, f"{x['file']}:{x['s']:.1f}", heard=x["text"], extra=x["id"], used=x["keep"], file=x["file"], s=x["s"], e=x["e"],
                    t=after[u["id"]] if not r else r["s"] if x["side"] == "before" else r["e"], note=f"이 문장 {'앞' if x['side'] == 'before' else '뒤'}: {x['why']}")
        return sorted(out, key=lambda i: i["t"])

    # ---- 결과
    def tracks(self):
        """[(캐릭터, {대본 표기들})] 나레이션, 등장 순. '노인(20대)'는 '노인' 트랙에 넣는다."""
        out = {base(SC.NARR): {SC.NARR}}
        for s in self.speakers():
            out.setdefault(base(s), set()).add(s)
        return list(out.items())

    def render(self, wav=False, fmt="wav", progress=lambda f, m: None):
        clips = self.clips()
        if not clips:
            raise ValueError("배치할 소리가 없습니다. 먼저 분석을 실행하세요.")
        short, up = [p for p in self.pauses(clips) if p["on"]], [x for x in self.lifts(clips) if x["on"]]
        place, n, rows, marks, clips = self.place()
        progress(.02, "음악을 맞추는 중")
        tunes = self.sing(rows, clips)
        if tunes:                               # 엔딩이 마지막 대사 뒤로 이어질 만큼
            n = max(n, max(at + len(y) for at, y, _ in tunes) + int(music.SPARE * audio.SR))
        fmt = "mp3" if fmt == "mp3" else "wav"
        self.last = (wav, fmt)
        folder = f"{self.ep}화"
        d = os.path.join(self.out, folder)
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):                 # 이전에 만든 같은 화의 결과만 지운다
            if re.fullmatch(rf"((\d+_)?{self.ep}화_.*|.*_{self.ep}화)\.(wav|mp3|csv|txt|pdf)", unicodedata.normalize("NFC", f)):
                os.remove(os.path.join(d, f))
        progress(.05, "마스터 만드는 중")
        y = build.mix(place + (tunes if self.music_mix else []), n)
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
        owners, monos = [], []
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
            f = f"{self.ep}화_{'&'.join(acts)}_{c}.{fmt}" if acts else os.path.basename(out(c, fmt))
            own = sorted({q["file"] for sid, cs in clips.items() if spk[sid] in w for q in cs})
            owners.append(dict(base=f, files=own, name=self.prefix(own) + f))
            f = os.path.join(d, owners[-1]["name"])
            mono = self.narr_mono if SC.NARR in w else self.cast_mono
            audio.save(f, build.mix(place, n, w, gain), mono=mono)
            if mono:
                monos.append(os.path.basename(f))
        made = self.in_order(owners)
        f = out("효과음구간", fmt)               # 고른 효과음, 소리가 없는 자리에는 사인파. 사인파는 마스터에 넣지 않는다
        empty, sound = [m for m in marks if not m["sound"]], any(m["sound"] for m in marks)
        y = build.tone(empty, n)
        if sound:
            y += build.mix(place, n, {"효과음"}, gain)
        audio.save(f, y, mono=not sound)
        del y
        made.append(os.path.basename(f))
        if not sound:
            monos.append(os.path.basename(f))
        if tunes:
            f = out("음악", fmt)
            audio.save(f, build.mix(tunes, n, None, gain))
            made.append(os.path.basename(f))
        self.result = dict(music=len(tunes), mixed=bool(tunes) and self.music_mix, up=len(up), mono=monos, marks=len(marks), tones=len(empty), short=len(short), files=[os.path.basename(f) for f in names],
                           tracks=made, folder=folder, dur=n / audio.SR, placed=rows, marked=marks, owners=owners)
        self.sheets()
        if tunes:
            self.note()
        return self.result

    def set_sheets(self, table=None, review=None):
        """편집표와 검수표를 뽑을지. 이미 만든 결과가 있으면 표만 넣거나 뺀다."""
        self.table = self.table if table is None else bool(table)
        self.review = self.review if review is None else bool(review)
        self.save_prefs()
        self.sheets()

    def sheets(self):
        """만든 오디오 옆에 재녹음목록, 편집표, 검수표를 지금 고른 대로 다시 적는다."""
        r = self.result
        if not r:
            return
        d, rows, marks = os.path.join(self.out, r["folder"]), r["placed"], r["marked"]
        if not os.path.isdir(d):
            return
        out = lambda k, ext: os.path.join(d, f"{k}_{self.ep}화.{ext}")
        old = [out("재녹음목록", "txt"), out("편집표", "csv"), out("검수표", "pdf")]
        for f in old:                           # 편집표는 고른 것과 상관없으니, 직접 손본 것이 있으면 그대로 둔다
            if os.path.exists(f) and not (f == old[1] and self.table):
                os.remove(f)
        names, issues = [], self.issues((rows, marks))
        redo = [i for i in issues if i["do"] == "fix" and i["kind"] in ("오독", "누락")]
        if redo:
            names.append(old[0])
            with open(old[0], "w", encoding="utf-8-sig") as o:
                o.write(f"{self.name} {self.ep}화 다시 녹음할 곳 {len(redo)}곳\n\n")
                for i in redo:
                    o.write(f"{int(i['t'] // 60)}분 {int(i['t'] % 60)}초  {i['spk']}  [{i['kind']}]\n  대본: {i['text']}\n"
                            + (f"  {i['note']}\n" if i["kind"] == "누락" and i["heard"] else "")
                            + (f"  들린 말: {i['heard']}\n" if i["heard"] else "") + "\n")
        if self.table:
            names.append(old[1])
            if not os.path.exists(old[1]):
                self.write_table(old[1], rows, marks)
        if self.review:
            names.append(old[2])
            self.write_review(old[2], issues)
        r["redo"] = len(redo)
        r["files"] = [f for f in r["files"] if f not in [os.path.basename(p) for p in old]] + [os.path.basename(f) for f in names]

    def write_review(self, path, issues=None):
        sheet.write(path, f"{self.name} {self.ep}화 검수표".strip(), self.issues() if issues is None else issues)

    def write_table(self, path, rows, marks):
        by = {m["id"]: dict(m, gap=None, type="장면 전환" if m["kind"] == "scene" else "효과음") for m in marks}
        by.update({r["id"]: r for r in rows})
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["시작", "끝", "앞 간격(초)", "간격 유형", "화자", "대본", "쪽", "상태", "효과음 파일"])
            for r in self.rows():
                p = by.get(r["id"])
                tm = lambda t: "%d:%05.2f" % (t // 60, t % 60)
                label = build.GAPS[p["type"]][1] if p and p["type"] in build.GAPS else (p or {}).get("type") or ""
                w.writerow([tm(p["s"]) if p else "", tm(p["e"]) if p else "",
                            "" if not p or p["gap"] is None else round(p["gap"], 2), label,
                            r["spk"], r["t"], r["page"], said(r["t"], r["lost"]) or r["status"], r["sfx"] or ""])
            at = self.spans(rows)
            for c in self.cues if self.music_on else []:
                if c["on"] and c["pick"] is not None:
                    w.writerow([*map(tm, at[c["id"]]), "", "음악", "", "", "", ROLE[c["role"]], os.path.basename(c["list"][c["pick"]])])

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
            if self.analyzed and u["kind"] in ("narr", "dlg", "title", "silent") and not ts:
                st = "호흡 없음" if u["kind"] == "silent" else "앞 문장에 이어 읽음" if u["id"] in self.along else "녹음 없음"
            elif u["kind"] == "silent" and parts:
                st = "호흡"
            elif len(ts) > 1 and not st:
                st = f"중복 {len(ts)}번"
            gone = self.lost(u) if ts else []
            out.append(dict(id=u["id"], kind=u["kind"], spk=u["spk"], t=u["t"], page=u["page"], status=st, pick=c, lost=gone,
                            sfx=self.sfx_names.get(u["id"]), fx=self.fx_row(u["id"]),
                            parts=[dict(file=p["file"], s=p["s"], e=p["e"]) for p in parts],
                            takes=[dict(file=t["file"], s=t["s"], e=t["e"], cov=min(1, t["cov"]), text=t["text"]) for t in ts]))
        return out

    def fx_row(self, sid):
        f = self.fx.get(sid)
        return f and dict(name=effects.KINDS[f["kind"]][0] if f["kind"] else "", why=f["why"], like=f.get("like", ""), pick=f["pick"],
                          list=[os.path.basename(p) for p in f["list"]])

    def state(self):
        n = {}
        for u in self.script:
            if u["kind"] in ("narr", "dlg", "title"):
                n[u["spk"]] = n.get(u["spk"], 0) + 1
        fresh = [s for s in dict.fromkeys(base(s) for s in self.speakers() if s != "?")
                 if set(self.cast.get(s, {}).get("eps", [])) <= {self.ep}] \
            if any(set(c["eps"]) - {self.ep} for c in self.cast.values()) else []
        full = self.place(dry=True) if self.analyzed and self.clips() else None
        plan = full[2:4] if full else ([], [])
        at, clips = self.spans(plan[0]), self.clips() if self.analyzed else {}
        diary = self.diary()
        return dict(master=full and dict(k=self.draft(full), dur=full[1] / audio.SR, at=[[r["id"], round(r["s"], 2), round(r["e"], 2)] for r in plan[0] if r["type"] != "효과음"]),
                    out_fade=self.out_fade, lift=self.lift, lifts=self.lifts(clips), music=dict(on=self.music_on, mix=self.music_mix, fade=self.music_fade, under=self.music_under, folders=self.music_folders,
                                moods={k: v[0] for k, v in music.MOODS.items()},
                                cues=[dict({k: c[k] for k in ("id", "role", "a", "b", "mood", "pick", "on")}, clear=c.get("clear", True), read=c.get("read", False), s=at[c["id"]][0], e=at[c["id"]][1],
                                           list=[os.path.basename(p) for p in c["list"]], moods=[music.MOODS[m][0] if (m := music.mood_of(os.path.dirname(p)) or next(iter(diary.get(music.key(p), {}).get("moods", [])), None)) else "" for p in c["list"]]) for c in self.cues if c["id"] in at]),
                    name=self.name, title=self.title, cast=self.cast, fresh=fresh, changes=self.changes(),
                    versions=[dict(name=v["name"], at=v["at"]) for v in self.versions], pdf=self.pdf_name, ver=os.environ.get("ABE_BUILD", ""), ep=self.ep, ep_by=self.ep_by,
                    range=[self.book.first[0], self.book.last[0]] if self.book else None, speakers=n, first=self.first, narr_mono=self.narr_mono, cast_mono=self.cast_mono, shorten=self.shorten, fade=self.fade,
                    issues=self.issues(plan), marks=plan[1], fx_on=self.fx_on, folders=self.folders, table=self.table, review=self.review,
                    pauses=[{k: v for k, v in p.items() if k != "cut"} for p in self.pauses(self.clips())] if self.analyzed else [], analyzed=self.analyzed,
                    files=[dict(name=f["name"], dur=f["dur"], spk=f["spk"], quiet=f["quiet"], by=f["by"], match=f["match"], no=f["no"],
                                ep=SC.episode_in_name(f["name"], self.book) if self.book else None) for f in self.files],
                    gaps=[dict(k=k, name=v[1], v=self.gaps[k], d=v[0]) for k, v in build.GAPS.items()],
                    rows=self.rows(), extras=[dict(x, keep=self.keep.get(x["id"], False)) for x in self.extras],
                    warn=self.warn, result=self.result and {k: v for k, v in self.result.items() if k not in ("placed", "marked", "owners")} | dict(missing=self.missing()))
