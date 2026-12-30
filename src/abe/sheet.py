"""검수표 PDF: 만들기 전에 확인할 곳(오독, 누락, 중복)을 표로. 맥에 들어 있는 글꼴과 그리기 기능을 쓴다."""

W, H, M = 595.28, 841.89, 34.                   # A4 세로, 여백
COLS = [("번호", 28), ("시간", 54), ("종류", 38), ("인물", 66), ("대본과 들린 말", 0), ("쪽", 30), ("처리", 70)]
COLS = [(n, w or W - 2 * M - sum(c[1] for c in COLS)) for n, w in COLS]
COLOR = {"오독": (1., .87, .25), "중복": (.55, .77, 1.), "누락": (1., .55, .52), "대화": (.78, .7, 1.), "소리": (.7, .88, .68)}
NAMES = {"대화": "엔지니어와 대화", "소리": "확인할 소리"}


def write(path, title, issues):
    """issues: [dict(t, kind, spk, text, a, b, heard, note, page, do)]"""
    import AppKit as K
    import Quartz as Q
    from Foundation import NSMutableData, NSMakeRect, NSMakeSize, NSAutoreleasePool
    pool = NSAutoreleasePool.alloc().init()
    try:
        ink, gray = K.NSColor.colorWithSRGBRed_green_blue_alpha_(.1, .12, .11, 1), K.NSColor.colorWithSRGBRed_green_blue_alpha_(.4, .43, .41, 1)
        color = lambda k: K.NSColor.colorWithSRGBRed_green_blue_alpha_(*COLOR[k], 1)

        def rich(*bits):
            """[(글, 크기, 굵게, 글자색, 바탕색)]"""
            out = K.NSMutableAttributedString.alloc().init()
            for t, size, bold, fg, bg in bits:
                f = (K.NSFont.fontWithName_size_("AppleSDGothicNeo-Bold" if bold else "AppleSDGothicNeo-Regular", size)
                     or K.NSFont.systemFontOfSize_(size))
                a = {K.NSFontAttributeName: f, K.NSForegroundColorAttributeName: fg}
                if bg is not None:
                    a[K.NSBackgroundColorAttributeName] = bg
                out.appendAttributedString_(K.NSAttributedString.alloc().initWithString_attributes_(t, a))
            return out
        opt = K.NSStringDrawingUsesLineFragmentOrigin | K.NSStringDrawingUsesFontLeading
        tall = lambda s, w: s.boundingRectWithSize_options_(NSMakeSize(w, 9999), opt).size.height
        box = lambda s, x, y, w, h: s.drawWithRect_options_(NSMakeRect(x, y, w, h), opt)

        def cells(n, i):
            bg, body, at = color(i["kind"]), [], 0
            for a, b in i.get("spans") or [(i["a"], i["b"])]:
                body += [(i["text"][at:a], 9.5, False, ink, None), (i["text"][a:b], 9.5, True, ink, bg)]
                at = b
            body.append((i["text"][at:], 9.5, False, ink, None))
            more = " ".join(x for x in (i["note"], f"들린 말: “{i['heard']}”" if i["heard"] else "") if x)
            if more:
                body.append(("\n" + more, 8.5, False, gray, None))
            own = i["kind"] in NAMES
            used = own and i["used"]
            do = {"keep": "그대로 두기 " + ("(넣음)" if used else "(뺌)"), "fix": "빼기" if used else "결과에 넣기"}.get(i["do"], "넣음" if used else "뺌") if own else {"keep": "그대로 두기", "fix": "고치기 (직접 고름)" if i["kind"] == "중복" else "고치기 (다시 녹음)"}.get(i["do"], "아직 안 고름")
            one = lambda t, bold=False, bg=None: rich((t, 9.5, bold, ink, bg))
            return [one(str(n)), one(f"{int(i['t'] // 60)}분 {int(i['t'] % 60)}초", True), one(f" {i['kind']} ", True, bg), one(i["spk"]),
                    rich(*[x for x in body if x[0]]), one(str(i["page"])), one(do, i["do"] == "fix")]

        rect = Q.CGRectMake(0, 0, W, H)
        data = NSMutableData.data()             # 파일 이름의 한글이 풀어져 저장되지 않게 쓰기는 파이썬이 한다
        ctx = Q.CGPDFContextCreate(Q.CGDataConsumerCreateWithCFData(data), rect, {Q.kCGPDFContextTitle: title})
        if ctx is None:
            raise RuntimeError("검수표를 쓸 수 없습니다: " + path)
        page = [0]

        def line(y, w=.5):
            gray.colorWithAlphaComponent_(.5).set()
            K.NSRectFill(NSMakeRect(M, y, W - 2 * M, w))

        def end():
            if page[0]:
                box(rich((f"{title}  ·  {page[0]}", 8, False, gray, None)), M, H - 26, W - 2 * M, 14)
                K.NSGraphicsContext.restoreGraphicsState()
                Q.CGPDFContextEndPage(ctx)

        def begin():
            end()
            page[0] += 1
            Q.CGPDFContextBeginPage(ctx, None)
            Q.CGContextTranslateCTM(ctx, 0, H)
            Q.CGContextScaleCTM(ctx, 1, -1)
            K.NSGraphicsContext.saveGraphicsState()
            K.NSGraphicsContext.setCurrentContext_(K.NSGraphicsContext.graphicsContextWithCGContext_flipped_(ctx, True))
            y = M
            if page[0] == 1:
                box(rich((title, 17, True, ink, None)), M, y, W - 2 * M, 26)
                bits = []
                for k in COLOR:
                    if k in NAMES and not any(i["kind"] == k for i in issues):
                        continue
                    bits += [(f" {NAMES.get(k, k)} ", 10, True, ink, color(k)), (f" {sum(i['kind'] == k for i in issues)}곳     ", 10, False, ink, None)]
                box(rich(*bits), M, y + 28, W - 2 * M, 18)
                box(rich(("시간은 최종 오디오 기준입니다. 자동으로 들은 것이라 틀릴 수 있으니 들어 보고 확인해 주세요.", 8.5, False, gray, None)), M, y + 46, W - 2 * M, 16)
                y += 70
            x = M
            for n, w in COLS:
                box(rich((n, 8.5, True, gray, None)), x + 3, y, w - 6, 14)
                x += w
            line(y + 15, 1)
            return y + 20
        y = begin()
        for n, i in enumerate(issues, 1):
            c = cells(n, i)
            h = max(tall(s, w - 6) for s, (_, w) in zip(c, COLS)) + 9
            if y + h > H - 40:
                y = begin()
            x = M
            for s, (_, w) in zip(c, COLS):
                box(s, x + 3, y, w - 6, h)
                x += w
            line(y + h - 5)
            y += h
        if not issues:
            box(rich(("오독, 누락, 중복 대사를 찾지 못했습니다.", 10, False, ink, None)), M + 3, y + 4, W - 2 * M, 18)
        end()
        Q.CGPDFContextClose(ctx)
        with open(path, "wb") as f:
            f.write(bytes(data))
    finally:
        del pool
