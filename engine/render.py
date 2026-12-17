"""Clip rendering with ffmpeg.

Pass 1 cuts the kept ranges (after transcript edits, filler-word and silence removal) out of the original source
and joins them. Pass 2 applies the layout (Fill / Fit / Split, per shot), B-roll, logo, auto headline,
animated captions (libass), emoji, and the plan watermark, then encodes H.264/AAC for social upload."""
import os
import re
import subprocess

from engine import analyze, captions, gpu, reframe

FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts")
EMOJI_FONTS = ["/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "/usr/share/fonts/noto/NotoColorEmoji.ttf",
               "/System/Library/Fonts/Apple Color Emoji.ttc", os.path.join(FONT_DIR, "NotoColorEmoji.ttf")]
SIZES = {"9:16": {"1080p": (1080, 1920), "720p": (720, 1280)},
         "1:1": {"1080p": (1080, 1080), "720p": (720, 720)},
         "16:9": {"1080p": (1920, 1080), "720p": (1280, 720)}}


class RenderError(Exception):
    pass


# ---------------------------------------------------------------- timeline
def clip_word_range(words, start, end):
    i0 = next((i for i, w in enumerate(words) if w["e"] > start + 0.01), len(words) - 1)
    i1 = i0
    for i in range(i0, len(words)):
        if words[i]["s"] < end - 0.01:
            i1 = i
        else:
            break
    return i0, i1


def timeline(words, start, end, edits):
    """Return (segments, out_words). segments: [(src_s, src_e)] to keep; out_words: words re-timed onto the
    edited output timeline, with their absolute index `i`."""
    i0, i1 = clip_word_range(words, start, end)
    deleted = set(int(x) for x in edits.get("deleted", []))
    if edits.get("remove_fillers"):
        deleted |= {i for i in range(i0, i1 + 1) if analyze.is_filler(words, i)}
    overrides = {int(k): v for k, v in (edits.get("word_text") or {}).items()}
    keep = [i for i in range(i0, i1 + 1) if i not in deleted]
    if not keep:
        return [], []
    silences = bool(edits.get("remove_silences"))
    segs = []
    seg_s = words[keep[0]]["s"] - 0.06
    prev = keep[0]
    for i in keep[1:]:
        gap = words[i]["s"] - words[prev]["e"]
        if i != prev + 1 or (silences and gap > 0.6):
            segs.append((seg_s, words[prev]["e"] + (0.12 if silences else 0.08)))
            seg_s = words[i]["s"] - (0.08 if silences else 0.05)
        prev = i
    segs.append((seg_s, min(end + 0.3, words[prev]["e"] + 0.25)))
    # merge overlaps
    merged = []
    for s, e in segs:
        s = max(0, s)
        if merged and s <= merged[-1][1] + 0.01:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    out_words = []
    for i in keep:
        w = words[i]
        ts_ = map_time(merged, w["s"])
        te = map_time(merged, w["e"])
        if ts_ is None:
            continue
        out_words.append({"i": i, "w": overrides.get(i, w["w"]), "s": round(ts_, 3),
                          "e": round(te if te is not None else ts_ + (w["e"] - w["s"]), 3)})
    return merged, out_words


def map_time(segs, t):
    acc = 0.0
    for s, e in segs:
        if t < s - 0.001:
            return acc if acc else None
        if t <= e + 0.001:
            return acc + (min(t, e) - s)
        acc += e - s
    return None


def seg_duration(segs):
    return sum(e - s for s, e in segs)


def map_interval(segs, a, b):
    """Map a source interval onto output intervals (it may be split by cuts)."""
    out, acc = [], 0.0
    for s, e in segs:
        lo, hi = max(a, s), min(b, e)
        if hi > lo:
            out.append((acc + lo - s, acc + hi - s))
        acc += e - s
    return out


# ---------------------------------------------------------------- helpers
def _run(cmd, progress_cb=None, total=None):
    p = subprocess.Popen(cmd + ["-progress", "pipe:1", "-nostats"], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    err_lines = []
    import threading

    def _drain():
        for line in p.stderr:
            err_lines.append(line)
            if len(err_lines) > 200:
                del err_lines[:100]
    th = threading.Thread(target=_drain, daemon=True)
    th.start()
    for line in p.stdout:
        if progress_cb and total and line.startswith("out_time_ms="):
            try:
                progress_cb(min(1.0, int(line.split("=")[1]) / 1e6 / total))
            except ValueError:
                pass
    p.wait()
    th.join(timeout=2)
    if p.returncode != 0:
        raise RenderError("".join(err_lines)[-2500:])


def _piecewise(intervals, values, default):
    """Flat expression: sum of value*gte(t,a)*lt(t,b) with a default for uncovered time."""
    if not intervals:
        return str(default)
    terms = [f"{v}*gte(t,{a:.3f})*lt(t,{b:.3f})" for (a, b), v in zip(intervals, values)]
    cover = "+".join(f"gte(t,{a:.3f})*lt(t,{b:.3f})" for a, b in intervals)
    return f"({'+'.join(terms)}+{default}*(1-min(1,{cover})))"


def _fpath(p):
    """Escape a path for use inside a filtergraph option."""
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def emoji_font():
    return next((f for f in EMOJI_FONTS if os.path.exists(f)), None)


def _emoji_png(ch, dest, px):
    from PIL import Image, ImageDraw, ImageFont
    f = emoji_font()
    font = ImageFont.truetype(f, 109)
    img = Image.new("RGBA", (136, 128), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((0, 0), ch, font=font, embedded_color=True)
    img = img.crop(img.getbbox() or (0, 0, 128, 128)).resize((px, px))
    img.save(dest)
    return dest


# ---------------------------------------------------------------- main
def render_clip(src, src_w, src_h, words, clip, edits, brand, faces, workdir, quality="1080p",
                watermark=False, broll_files=None, logo_path=None, progress_cb=None, src_offset=0.0, genre=""):
    os.makedirs(workdir, exist_ok=True)
    aspect = edits.get("aspect") or brand.get("aspect") or "9:16"
    layout = edits.get("layout") or brand.get("layout") or "auto"
    W, H = SIZES.get(aspect, SIZES["9:16"])[quality if quality in ("1080p", "720p") else "1080p"]
    start = float(edits.get("start", clip["start"]))
    end = float(edits.get("end", clip["end"]))
    segs, out_words = timeline(words, start, end, edits)
    if not segs:
        raise RenderError("Every word in this clip is deleted. Restore some words first.")
    dur = seg_duration(segs)
    cb = progress_cb or (lambda x: None)

    # ---- pass 1: cut and join
    cut = os.path.join(workdir, "cut.mp4")
    # input seeking to near the first kept range keeps long sources fast
    seek = max(0, segs[0][0] - 2)
    shifted = [(s - seek, e - seek) for s, e in segs]
    parts = []
    for k, (s, e) in enumerate(shifted):
        parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{k}];"
                     f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d=0.02,afade=t=out:st={max(0, e - s - 0.03):.3f}:d=0.03[a{k}]")
    fc = ";".join(parts) + ";" + "".join(f"[v{k}][a{k}]" for k in range(len(segs))) + \
        f"concat=n={len(segs)}:v=1:a=1[cv][ca];[cv]fps=30,format=yuv420p[ov]"
    # src_offset: the source time where src starts (footage kept around clips after "save space")
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, seek - src_offset):.3f}",
          "-to", f"{segs[-1][1] + 0.5 - src_offset:.3f}", "-i", src,
          "-filter_complex", fc, "-map", "[ov]", "-map", "[ca]"] + gpu.h264(17) +
         ["-c:a", "aac", "-b:a", "192k", cut], lambda p: cb(p * 0.35), dur)

    # ---- camera plan (source time) mapped to output time
    shots = edits.get("camera")
    manual = reframe.is_manual(shots)
    if manual:
        shots = reframe.clean_manual(shots, start, end)
    if not shots:
        shots = reframe.plan_camera(faces or [], start, end, aspect, layout, src_w / src_h, genre)
    shot_out = []  # (a, b, layout, x, x2, shot)
    for sh in shots:
        for a, b in map_interval(segs, sh["t0"], sh["t1"]):
            shot_out.append((a, b, sh["layout"], sh.get("x", 0.5), sh.get("x2"), sh))
    if not shot_out:
        shot_out = [(0, dur, "fit" if layout in ("fit", "auto") else "fill", 0.5, None, {})]
    if aspect == "16:9" and src_w / src_h >= 1.7 and not manual:
        shot_out = [(a, b, "fill", x, None, sh) for a, b, lay, x, x2, sh in shot_out]
        if layout == "fit":
            shot_out = [(a, b, "fit", x, None, sh) for a, b, lay, x, x2, sh in shot_out]
    out_aspect = W / H
    used = {s[2] for s in shot_out}

    inputs = ["-i", cut]
    fg = []
    frames = []  # manual shots: (shot, [output intervals])
    for a, b, lay, x, x2, sh in shot_out:
        if lay == "frame":
            if frames and frames[-1][0] is sh:
                frames[-1][1].append((a, b))
            else:
                frames.append((sh, [(a, b)]))
    n_split = 1 + ('fill' in used) + 2 * ('split' in used) + 2 * ('stream' in used) + \
        sum(len(sh["panels"]) for sh, _ in frames)
    fg.append(f"[0:v]split={n_split}" + "".join(f"[s{k}]" for k in range(n_split)))
    sidx = 0
    # Fit (also the base canvas): blurred cover background + whole frame fitted
    fg.append(f"[s{sidx}]split[fb][ff];[fb]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"gblur=sigma=30,eq=brightness=-0.08[bg];[ff]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2[base]")
    sidx += 1
    cur = "base"
    if "fill" in used:
        ints = [(a, b) for a, b, lay, *_ in shot_out if lay == "fill"]
        xs = []
        cw = min(src_w, int(src_h * out_aspect / 2) * 2)
        ch = src_h if cw < src_w else min(src_h, int(src_w / out_aspect / 2) * 2)
        for a, b, lay, x, *_ in shot_out:
            if lay == "fill":
                xs.append(max(0, min(src_w - cw, int(x * src_w - cw / 2))))
        xexpr = _piecewise(ints, xs, (src_w - cw) // 2)
        en = "+".join(f"between(t,{a:.3f},{b - 0.001:.3f})" for a, b in ints)
        fg.append(f"[s{sidx}]crop=w={cw}:h={ch}:x='{xexpr}':y={(src_h - ch) // 2},scale={W}:{H},setsar=1[fill]")
        fg.append(f"[{cur}][fill]overlay=0:0:enable='{en}'[afill]")
        cur = "afill"
        sidx += 1
    if "split" in used:
        sp = [(a, b, x, x2, sh) for a, b, lay, x, x2, sh in shot_out if lay == "split"]
        ints = [(a, b) for a, b, *_ in sp]
        hh = H // 2
        ar = W / hh
        # zoom so each face fills a good part of its half: crop height ~3.4x face height
        fhs = [sh.get("fh") for *_, sh in sp if sh.get("fh")]
        fh = sorted(fhs)[len(fhs) // 2] if fhs else 0.3
        ch = int(min(src_h, max(src_h * 0.4, fh * src_h * 3.4)) / 2) * 2
        cw = int(min(src_w, ch * ar) / 2) * 2
        ch = int(min(ch, cw / ar) / 2) * 2

        def cx(v):
            return max(0, min(src_w - cw, int(v * src_w - cw / 2)))

        def cy(v):
            return max(0, min(src_h - ch, int(v * src_h - ch * 0.42)))
        xa = [cx(x) for a, b, x, x2, sh in sp]
        xb = [cx(x2 or x) for a, b, x, x2, sh in sp]
        ya = [cy(sh.get("y", 0.4)) for *_, sh in sp]
        yb = [cy(sh.get("y2", sh.get("y", 0.4))) for *_, sh in sp]
        en = "+".join(f"between(t,{a:.3f},{b - 0.001:.3f})" for a, b in ints)
        fg.append(f"[s{sidx}]crop=w={cw}:h={ch}:x='{_piecewise(ints, xa, 0)}':y='{_piecewise(ints, ya, 0)}',"
                  f"scale={W}:{hh},setsar=1[top]")
        fg.append(f"[s{sidx + 1}]crop=w={cw}:h={ch}:x='{_piecewise(ints, xb, src_w - cw)}':"
                  f"y='{_piecewise(ints, yb, 0)}',scale={W}:{H - hh},setsar=1[bot]")
        fg.append(f"[top][bot]vstack,drawbox=x=0:y={hh - 2}:w={W}:h=4:color=black@0.8:t=fill[split]")
        fg.append(f"[{cur}][split]overlay=0:0:enable='{en}'[asplit]")
        cur = "asplit"
        sidx += 2
    if "stream" in used:
        # streamer layout: facecam panel on top, gameplay below; one steady framing per clip
        st = next(sh for a, b, lay, x, x2, sh in shot_out if lay == "stream")
        ints = [(a, b) for a, b, lay, *_ in shot_out if lay == "stream"]
        th = int(H * float(st.get("top", 0.4)) / 2) * 2

        def px(r):
            x0, y0 = int(r[0] * src_w / 2) * 2, int(r[1] * src_h / 2) * 2
            return x0, y0, max(2, int((r[2] - r[0]) * src_w / 2) * 2), max(2, int((r[3] - r[1]) * src_h / 2) * 2)
        cx0, cy0, cw_, ch_ = px(st["cam"])
        gx0, gy0, gw_, gh_ = px(st["game"])
        en = "+".join(f"between(t,{a:.3f},{b - 0.001:.3f})" for a, b in ints)
        fg.append(f"[s{sidx}]crop={cw_}:{ch_}:{cx0}:{cy0},scale={W}:{th},setsar=1[stop]")
        fg.append(f"[s{sidx + 1}]crop={gw_}:{gh_}:{gx0}:{gy0},scale={W}:{H - th},setsar=1[sbot]")
        fg.append(f"[stop][sbot]vstack,drawbox=x=0:y={th - 2}:w={W}:h=4:color=black@0.8:t=fill[stream]")
        fg.append(f"[{cur}][stream]overlay=0:0:enable='{en}'[astream]")
        cur = "astream"
        sidx += 2

    for k, (sh, ints) in enumerate(frames):
        # manual framing: each panel is a fixed crop, stacked top to bottom
        ars, top = reframe.panel_aspects(sh, out_aspect)
        hs = [int(H * top / 2) * 2] if len(ars) > 1 else []
        hs.append(H - sum(hs))
        labels = []
        for j, (panel, par, ph) in enumerate(zip(sh["panels"], ars, hs)):
            x0, y0, x1, y1 = reframe.frame_rect(panel, par, src_w / src_h)
            pw_, ph_ = max(2, int((x1 - x0) * src_w / 2) * 2), max(2, int((y1 - y0) * src_h / 2) * 2)
            px0, py0 = min(int(x0 * src_w / 2) * 2, src_w - pw_), min(int(y0 * src_h / 2) * 2, src_h - ph_)
            fg.append(f"[s{sidx}]crop={pw_}:{ph_}:{px0}:{py0},scale={W}:{ph},setsar=1[fr{k}p{j}]")
            labels.append(f"[fr{k}p{j}]")
            sidx += 1
        if len(labels) > 1:
            fg.append(f"{''.join(labels)}vstack=inputs={len(labels)},"
                      f"drawbox=x=0:y={hs[0] - 2}:w={W}:h=4:color=black@0.8:t=fill[fr{k}]")
        else:
            fg.append(f"{labels[0]}null[fr{k}]")
        en = "+".join(f"between(t,{a:.3f},{b - 0.001:.3f})" for a, b in ints)
        fg.append(f"[{cur}][fr{k}]overlay=0:0:enable='{en}'[afr{k}]")
        cur = f"afr{k}"

    # ---- B-roll
    n_in = 1
    for spot, path in (broll_files or []):
        for a, b in map_interval(segs, spot["s"], spot["e"])[:1]:
            inputs += ["-stream_loop", "-1", "-i", path]
            d = b - a
            fg.append(f"[{n_in}:v]trim=duration={d:.3f},setpts=PTS-STARTPTS+{a:.3f}/TB,"
                      f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=yuv420p,"
                      f"fade=t=in:st={a:.3f}:d=0.15:alpha=1,fade=t=out:st={b - 0.15:.3f}:d=0.15:alpha=1[br{n_in}]")
            fg.append(f"[{cur}][br{n_in}]overlay=0:0:eof_action=pass:enable='between(t,{a:.3f},{b:.3f})'[abr{n_in}]")
            cur = f"abr{n_in}"
            n_in += 1

    # ---- logo
    if logo_path and os.path.exists(logo_path):
        inputs += ["-loop", "1", "-i", logo_path]
        lw = int(W * float(brand.get("logo_size", 14)) / 100)
        op = float(brand.get("logo_opacity", 90)) / 100
        m = int(W * 0.04)
        pos = {"top-left": f"{m}:{m}", "top-right": f"W-w-{m}:{m}", "bottom-left": f"{m}:H-h-{m}",
               "bottom-right": f"W-w-{m}:H-h-{m}"}.get(brand.get("logo_pos", "top-right"), f"W-w-{m}:{m}")
        fg.append(f"[{n_in}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa={op:.2f}[logo]")
        fg.append(f"[{cur}][logo]overlay={pos}:shortest=1[alogo]")
        cur = "alogo"
        n_in += 1

    # ---- captions + headline (libass)
    kw = set(edits.get("keywords_idx") or [])
    cap_words = [dict(w, kw=w["i"] in kw) for w in out_words]
    ovr = edits.get("captions") or {}
    ass = captions.build_ass(cap_words, brand, W, H, overrides=ovr)
    head_on = edits.get("headline", brand.get("headline", True))
    head_text = (edits.get("headline_text") or clip.get("title") or "") if head_on else ""
    if head_text:
        hs, hd = captions.build_headline_ass(head_text, brand, W, H, float(brand.get("headline_secs", 3)))
        if ass is None:
            ass = captions.build_ass([{"w": " ", "s": 0, "e": 0.01}], dict(brand, captions_enabled=True), W, H) or ""
        ass = ass.replace("\n\n[Events]", "\n" + hs + "\n\n[Events]") + hd + "\n"
    if ass:
        ass_path = os.path.join(workdir, "captions.ass")
        open(ass_path, "w", encoding="utf-8").write(ass)
        fg.append(f"[{cur}]ass='{_fpath(ass_path)}':fontsdir='{_fpath(FONT_DIR)}'[acap]")
        cur = "acap"

    # ---- emoji (needs a colour emoji font)
    b_all, st = captions.merged_style(brand, ovr)
    if b_all.get("emoji") and b_all.get("captions_enabled") and emoji_font():
        px = int(W * 0.12)
        y = int(H * b_all["caption_y"] / 100 - st["size"] * W / 1080 * 0.6 - px)
        used_em = 0
        last_t = -10
        for w in out_words:
            em = analyze.emoji_for(w["w"])
            if not em or w["s"] - last_t < 2.5 or used_em >= 8:
                continue
            png = os.path.join(workdir, f"emoji_{used_em}.png")
            try:
                _emoji_png(em, png, px)
            except Exception:
                break
            inputs += ["-loop", "1", "-i", png]
            a, b = w["s"], min(dur, w["s"] + 1.2)
            fg.append(f"[{cur}][{n_in}:v]overlay=(W-w)/2:{y}:shortest=1:enable='between(t,{a:.3f},{b:.3f})'[aem{n_in}]")
            cur = f"aem{n_in}"
            n_in += 1
            used_em += 1
            last_t = w["s"]

    # ---- watermark (Free plan)
    if watermark:
        font = os.path.join(FONT_DIR, "Poppins-Bold.ttf")
        fg.append(f"[{cur}]drawtext=fontfile='{_fpath(font)}':text='Made with Vorbix Clipper':fontsize={int(W * 0.03)}:"
                  f"fontcolor=white@0.75:x=(w-text_w)/2:y=h-text_h-{int(H * 0.04)}:shadowcolor=black@0.5:"
                  f"shadowx=2:shadowy=2[awm]")
        cur = "awm"
    fg.append(f"[{cur}]format=yuv420p[vout]")
    afilter = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000" if edits.get("enhance_audio", True) else "anull"
    fg.append(f"[0:a]{afilter}[aout]")
    out = os.path.join(workdir, f"clip_{quality}.mp4")
    _run(["ffmpeg", "-y", "-v", "error"] + inputs + ["-filter_complex", ";".join(fg), "-map", "[vout]",
          "-map", "[aout]", "-t", f"{dur:.3f}"] + gpu.h264(20) + ["-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "160k",
          "-movflags", "+faststart", out], lambda p: cb(0.35 + p * 0.65), dur)
    try:
        os.remove(cut)
    except OSError:
        pass
    return out, dur


# ---------------------------------------------------------------- exports
def srt(out_words, per_line=7):
    def t(x):
        h, r = divmod(x, 3600)
        m, s = divmod(r, 60)
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s % 1) * 1000)):03d}"
    lines = []
    for n, g in enumerate(captions.chunk(out_words, per_line), 1):
        a, b = out_words[g[0]]["s"], out_words[g[-1]]["e"]
        lines.append(f"{n}\n{t(a)} --> {t(b)}\n{' '.join(out_words[i]['w'] for i in g)}\n")
    return "\n".join(lines)


def premiere_xml(name, src_path, src_dur, fps, src_w, src_h, segs):
    """Final Cut Pro 7 XML (xmeml) — opens in Premiere Pro and DaVinci Resolve."""
    from xml.sax.saxutils import escape
    tb = int(round(fps)) or 30
    items, rec = [], 0
    for k, (s, e) in enumerate(segs):
        fi, fo = int(s * tb), int(e * tb)
        items.append(f"""<clipitem id="clip-{k}"><name>{escape(name)}</name><duration>{int(src_dur * tb)}</duration>
<rate><timebase>{tb}</timebase></rate><start>{rec}</start><end>{rec + fo - fi}</end><in>{fi}</in><out>{fo}</out>
<file id="file-1"><name>{escape(os.path.basename(src_path))}</name><pathurl>file://{escape(src_path)}</pathurl>
<rate><timebase>{tb}</timebase></rate><duration>{int(src_dur * tb)}</duration>
<media><video><samplecharacteristics><width>{src_w}</width><height>{src_h}</height></samplecharacteristics></video>
<audio/></media></file></clipitem>""")
        rec += fo - fi
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="4"><sequence id="seq-1"><name>{escape(name)}</name><duration>{rec}</duration>
<rate><timebase>{tb}</timebase></rate><media><video><track>{''.join(items)}</track></video>
<audio><track>{''.join(i.replace('<clipitem id="clip-', '<clipitem id="aclip-') for i in items)}</track></audio></media></sequence></xmeml>
"""
