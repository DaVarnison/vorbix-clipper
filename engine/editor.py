"""Video editor timelines: cleaning them up and rendering them with ffmpeg.

A timeline (the `timeline` JSON of an edit) is:
  aspect   "16:9" | "9:16" | "1:1"            output shape
  fit      "fit" | "fill"                     default framing: letterbox each video, or crop it to fill the frame
  video    main track, played one after another (s/e are source seconds):
           {id, project_id, s, e, volume,
            speed     0.25..4               playback speed (sound keeps its pitch)
            fit       null | "fit" | "fill" this piece's framing (null = the timeline's)
            z0, z1    1..3                  zoom at the piece's start and end (equal = steady zoom)
            px, py    0..100                where the zoom is centred, % across / down the frame
            color     {b, c, s, w}          brightness, contrast, saturation, warmth: -100..100 (0 = unchanged)
            fade_in, fade_out  seconds      from / to black, sound too
            tr        {type, d}             transition into the next piece; "cut" or an ffmpeg xfade name}
  text     [{id, t0, t1, text, size, color, bg, x, y, font, outline, anim}]  titles over the output
           (t0/t1 output seconds, size % of frame height, x/y % of frame, bg "" = none, anim "none" | "fade")
  audio    [{id, asset_id, name, t0, s, e, volume, fade_in, fade_out}]  music: asset seconds s..e at output time t0
  duck     bool                           lower the music while people talk
  captions {on, style, y, scale}          captions from the transcript, in the clipper's caption styles

Output timing: a piece lasts (e - s) / speed; a transition overlaps a piece with the next by its d seconds.
"""
import json
import os
import subprocess
import uuid

from engine import captions as capmod
from engine import gpu, render

ASPECTS = ("16:9", "9:16", "1:1")
MIN_LEN = 0.3          # seconds: the shortest piece a timeline keeps
MAX_ITEMS = 400
TRANSITIONS = ("cut", "fade", "fadeblack", "fadewhite", "wipeleft", "wiperight", "wipeup", "wipedown", "slideleft",
               "slideright", "slideup", "slidedown", "circleopen", "circleclose", "zoomin", "smoothleft", "pixelize",
               "radial", "hblur")
FONTS = {"Poppins": "Poppins-Bold.ttf", "Montserrat": "Montserrat-Variable.ttf", "Anton": "Anton-Regular.ttf",
         "Inter": "Inter-Black.otf", "Archivo Black": "ArchivoBlack-Regular.ttf"}
_audio_cache = {}


def _f(x, default=0.0):
    try:
        x = float(x)
        return x if x == x and abs(x) < 1e7 else default
    except (TypeError, ValueError):
        return default


def _clamp(x, lo, hi, default=0.0):
    return max(lo, min(hi, _f(x, default)))


def _id():
    return uuid.uuid4().hex[:8]


def _color(c, default):
    c = str(c or "")
    return c if len(c) in (4, 7) and c.startswith("#") and all(ch in "0123456789abcdefABCDEF" for ch in c[1:]) \
        else default


def plen(v):
    """A piece's length on the output timeline."""
    return (v["e"] - v["s"]) / v.get("speed", 1.0)


def layout(tl):
    """[(output start, output end, transition-out seconds)] per video piece."""
    vids = tl.get("video") or []
    out, o = [], 0.0
    for k, v in enumerate(vids):
        n = plen(v)
        d = v.get("tr", {}).get("d", 0.0) if k + 1 < len(vids) and v.get("tr", {}).get("type", "cut") != "cut" else 0.0
        out.append((o, o + n, d))
        o += n - d
    return out


def duration(tl):
    lay = layout(tl)
    return round(lay[-1][1], 3) if lay else 0.0


def clean(tl, ranges_for, asset_len):
    """Validate a timeline from the browser. ranges_for(project_id) -> [(a, b), ...] source footage that exists,
    or None for an unknown project; asset_len(asset_id) -> seconds or None."""
    tl = tl if isinstance(tl, dict) else {}
    cap = tl.get("captions") if isinstance(tl.get("captions"), dict) else {}
    out = {"aspect": tl.get("aspect") if tl.get("aspect") in ASPECTS else "16:9",
           "fit": "fill" if tl.get("fit") == "fill" else "fit", "video": [], "text": [], "audio": [],
           "duck": bool(tl.get("duck")),
           "captions": {"on": bool(cap.get("on")),
                        "style": cap.get("style") if cap.get("style") in capmod.CAPTION_STYLES else "karaoke",
                        "y": _clamp(cap.get("y"), 5, 95, 72), "scale": _clamp(cap.get("scale"), 0.4, 2.0, 1.0)}}
    for v in (tl.get("video") or [])[:MAX_ITEMS]:
        try:
            pid = int(v.get("project_id"))
        except (TypeError, ValueError):
            continue
        ranges = ranges_for(pid)
        if not ranges:
            continue
        s, e = _f(v.get("s")), _f(v.get("e"))
        # keep it inside the stretch of footage that holds its start
        a, b = next(((a, b) for a, b in ranges if a - 0.05 <= s <= b + 0.05), min(ranges, key=lambda r: abs(r[0] - s)))
        s, e = max(a, min(s, b)), max(a, min(e, b))
        speed = _clamp(v.get("speed"), 0.25, 4.0, 1.0)
        if (e - s) / speed < MIN_LEN:
            continue
        col = v.get("color") if isinstance(v.get("color"), dict) else {}
        tr = v.get("tr") if isinstance(v.get("tr"), dict) else {}
        n = (e - s) / speed
        item = {"id": str(v.get("id") or _id())[:16], "project_id": pid, "s": round(s, 3), "e": round(e, 3),
                "volume": _clamp(v.get("volume"), 0.0, 2.0, 1.0), "speed": round(speed, 3),
                "fit": v.get("fit") if v.get("fit") in ("fit", "fill") else None,
                "z0": round(_clamp(v.get("z0"), 1.0, 3.0, 1.0), 3), "z1": round(_clamp(v.get("z1"), 1.0, 3.0, 1.0), 3),
                "px": round(_clamp(v.get("px"), 0, 100, 50), 2), "py": round(_clamp(v.get("py"), 0, 100, 50), 2),
                "color": {k: round(_clamp(col.get(k), -100, 100, 0)) for k in ("b", "c", "s", "w")},
                "fade_in": round(_clamp(v.get("fade_in"), 0, n / 2, 0), 2),
                "fade_out": round(_clamp(v.get("fade_out"), 0, n / 2, 0), 2),
                "tr": {"type": tr.get("type") if tr.get("type") in TRANSITIONS else "cut",
                       "d": round(_clamp(tr.get("d"), 0.1, 3.0, 0.5), 2)}}
        out["video"].append(item)
    # a transition can't be longer than half of either piece it joins
    vids = out["video"]
    for k, v in enumerate(vids):
        if k + 1 == len(vids):
            v["tr"]["type"] = "cut"
        if v["tr"]["type"] != "cut":
            v["tr"]["d"] = round(min(v["tr"]["d"], plen(v) / 2 - 0.05, plen(vids[k + 1]) / 2 - 0.05), 2)
            if v["tr"]["d"] < 0.1:
                v["tr"]["type"] = "cut"
    total = duration(out)
    for t in (tl.get("text") or [])[:MAX_ITEMS]:
        t0, t1 = max(0.0, _f(t.get("t0"))), _f(t.get("t1"))
        text = str(t.get("text") or "")[:300]
        if t1 - t0 < MIN_LEN or not text.strip() or t0 >= total:
            continue
        out["text"].append({"id": str(t.get("id") or _id())[:16], "t0": round(t0, 3), "t1": round(min(t1, total), 3),
                            "text": text, "size": _clamp(t.get("size"), 2.0, 30.0, 7.0),
                            "color": _color(t.get("color"), "#ffffff"), "bg": _color(t.get("bg"), "") if t.get("bg") else "",
                            "x": _clamp(t.get("x"), 0, 100, 50), "y": _clamp(t.get("y"), 0, 100, 15),
                            "font": t.get("font") if t.get("font") in FONTS else "Poppins",
                            "outline": bool(t.get("outline")), "anim": "fade" if t.get("anim") == "fade" else "none"})
    for m in (tl.get("audio") or [])[:MAX_ITEMS]:
        try:
            aid = int(m.get("asset_id"))
        except (TypeError, ValueError):
            continue
        n = asset_len(aid)
        if not n:
            continue
        s, e = max(0.0, _f(m.get("s"))), min(n, _f(m.get("e"), n))
        t0 = max(0.0, _f(m.get("t0")))
        if e - s < MIN_LEN or t0 >= total:
            continue
        out["audio"].append({"id": str(m.get("id") or _id())[:16], "asset_id": aid, "name": str(m.get("name") or "")[:120],
                             "t0": round(t0, 3), "s": round(s, 3), "e": round(e, 3),
                             "volume": _clamp(m.get("volume"), 0.0, 2.0, 0.5),
                             "fade_in": round(_clamp(m.get("fade_in"), 0, (e - s) / 2, 0), 2),
                             "fade_out": round(_clamp(m.get("fade_out"), 0, (e - s) / 2, 0), 2)})
    return out


def has_audio(path):
    if path not in _audio_cache:
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                  "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60).stdout
            _audio_cache[path] = bool(out.strip())
        except Exception:
            _audio_cache[path] = False
    return _audio_cache[path]


def caption_words(tl, words_for):
    """Transcript words placed on the output timeline: [{w, s, e}] (output seconds). words_for(project_id) ->
    the project's transcript words in source seconds."""
    out = []
    lay = layout(tl)
    for k, v in enumerate(tl.get("video") or []):
        o0, o1, d = lay[k]
        end = o1 - d  # during a transition the next piece's words take over
        sp = v.get("speed", 1.0)
        for w in words_for(v["project_id"]) or []:
            if w["s"] < v["s"] - 0.01 or w["e"] > v["e"] + 0.2:
                continue
            s = o0 + (w["s"] - v["s"]) / sp
            if s >= end:
                continue
            out.append({"w": w["w"], "s": round(s, 3), "e": round(min(o0 + (w["e"] - v["s"]) / sp, end), 3)})
    return out


def _atempo(speed):
    """atempo only takes 0.5..2 per filter, so chain them."""
    parts, x = [], speed
    while x > 2.0:
        parts.append("atempo=2.0")
        x /= 2.0
    while x < 0.5:
        parts.append("atempo=0.5")
        x /= 0.5
    parts.append(f"atempo={x:.4f}")
    return ",".join(parts)


def _color_filter(c):
    b, ct, s, w = (c.get(k, 0) for k in ("b", "c", "s", "w"))
    out = []
    if b or ct or s:
        out.append(f"eq=brightness={b / 400:.3f}:contrast={1 + ct / 100:.3f}:saturation={max(0.0, 1 + s / 100):.3f}")
    if w:
        k = w / 300
        out.append(f"colorbalance=rs={k:.3f}:gs={k / 4:.3f}:bs={-k:.3f}:rm={k:.3f}:bm={-k:.3f}:rh={k / 2:.3f}:bh={-k / 2:.3f}")
    return out


def render_edit(tl, source_for, asset_path, workdir, quality="1080p", progress_cb=None, words_for=None):
    """Render a cleaned timeline to MP4. source_for(project_id, s, e) -> (file, offset of the file in source time);
    asset_path(asset_id) -> file; words_for(project_id) -> transcript words, for captions. Returns (path, seconds)."""
    os.makedirs(workdir, exist_ok=True)
    vids = tl.get("video") or []
    if not vids:
        raise render.RenderError("The timeline is empty. Add a video first.")
    W, H = render.SIZES[tl.get("aspect", "16:9")]["720p" if quality == "720p" else "1080p"]
    lay = layout(tl)
    total = lay[-1][1]
    inputs, fg = [], []
    for k, v in enumerate(vids):
        src, off = source_for(v["project_id"], v["s"], v["e"])
        inputs += ["-ss", f"{max(0.0, v['s'] - off):.3f}", "-t", f"{v['e'] - v['s']:.3f}", "-i", src]
        sp, n = v.get("speed", 1.0), plen(v)
        fill = (v.get("fit") or tl.get("fit")) == "fill"
        chain = [f"setpts=(PTS-STARTPTS)/{sp:.4f}",
                 f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}" if fill else
                 f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black",
                 "setsar=1"]
        z0, z1 = v.get("z0", 1.0), v.get("z1", 1.0)
        if z0 > 1.001 or z1 > 1.001:
            px, py = v.get("px", 50) / 100, v.get("py", 50) / 100
            z = f"({z0:.4f}+({z1 - z0:.4f})*t/{n:.4f})" if abs(z1 - z0) > 0.001 else f"{z0:.4f}"
            chain += [f"scale=w='ceil({W}*{z}/2)*2':h='ceil({H}*{z}/2)*2':eval=frame:flags=bicubic",
                      f"crop={W}:{H}:x='(iw-{W})*{px:.4f}':y='(ih-{H})*{py:.4f}'"]
        chain += _color_filter(v.get("color") or {})
        if v.get("fade_in"):
            chain.append(f"fade=t=in:st=0:d={v['fade_in']:.3f}")
        if v.get("fade_out"):
            chain.append(f"fade=t=out:st={n - v['fade_out']:.3f}:d={v['fade_out']:.3f}")
        chain += ["fps=30", "format=yuv420p", f"trim=duration={n:.3f}", "setpts=PTS-STARTPTS", "settb=AVTB"]
        fg.append(f"[{k}:v]" + ",".join(chain) + f"[v{k}]")
        if has_audio(src):
            a = [f"aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo", f"volume={v['volume']:.2f}",
                 f"atrim=0:{v['e'] - v['s']:.3f}", "asetpts=PTS-STARTPTS"]
            if abs(sp - 1) > 0.001:
                a.append(_atempo(sp))
            if v.get("fade_in"):
                a.append(f"afade=t=in:st=0:d={v['fade_in']:.3f}")
            if v.get("fade_out"):
                a.append(f"afade=t=out:st={n - v['fade_out']:.3f}:d={v['fade_out']:.3f}")
            a += [f"apad=whole_dur={n:.3f}", f"atrim=0:{n:.3f}", "asetpts=PTS-STARTPTS"]
            fg.append(f"[{k}:a]" + ",".join(a) + f"[a{k}]")
        else:
            fg.append(f"anullsrc=r=48000:cl=stereo,aformat=sample_fmts=fltp,atrim=0:{n:.3f}[a{k}]")
    # join the pieces: plain cuts in one concat, transitions with xfade / acrossfade
    groups, cur = [], [0]
    for k in range(1, len(vids)):
        if vids[k - 1]["tr"]["type"] == "cut":
            cur.append(k)
        else:
            groups.append(cur)
            cur = [k]
    groups.append(cur)
    labels = []
    for gi, g in enumerate(groups):
        if len(g) == 1:
            labels.append((f"v{g[0]}", f"a{g[0]}"))
        else:
            fg.append("".join(f"[v{k}][a{k}]" for k in g) + f"concat=n={len(g)}:v=1:a=1[gv{gi}][ga{gi}]")
            fg.append(f"[gv{gi}]settb=AVTB[gvt{gi}]")
            labels.append((f"gvt{gi}", f"ga{gi}"))
    cv, ca = labels[0]
    for gi in range(1, len(groups)):
        prev_last = groups[gi - 1][-1]
        first = groups[gi][0]
        tr = vids[prev_last]["tr"]
        offset = lay[first][0]
        nv, na = labels[gi]
        fg.append(f"[{cv}][{nv}]xfade=transition={tr['type']}:duration={tr['d']:.3f}:offset={offset:.3f},settb=AVTB[xv{gi}]")
        fg.append(f"[{ca}][{na}]acrossfade=d={tr['d']:.3f}:c1=tri:c2=tri[xa{gi}]")
        cv, ca = f"xv{gi}", f"xa{gi}"
    cur = cv
    # captions from the transcript
    cap = tl.get("captions") or {}
    if cap.get("on") and words_for:
        words = caption_words(tl, words_for)
        brand = {"captions_enabled": True, "caption_style": cap.get("style", "karaoke"), "caption_y": cap.get("y", 72),
                 "caption_scale": cap.get("scale", 1.0), "emoji": False, "keyword_highlight": False}
        ass = capmod.build_ass([dict(w, kw=False) for w in words], brand, W, H) if words else None
        if ass:
            ap = os.path.join(workdir, "captions.ass")
            with open(ap, "w", encoding="utf-8") as fh:
                fh.write(ass)
            fg.append(f"[{cur}]ass='{render._fpath(ap)}':fontsdir='{render._fpath(render.FONT_DIR)}'[cap]")
            cur = "cap"
    for j, t in enumerate(tl.get("text") or []):
        tf = os.path.join(workdir, f"text_{j}.txt")
        with open(tf, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(t["text"])
        font = os.path.join(render.FONT_DIR, FONTS.get(t.get("font"), FONTS["Poppins"]))
        px = max(8, int(H * t["size"] / 100))
        box = (f":box=1:boxcolor={t['bg']}@0.85:boxborderw={int(px * 0.35)}" if t.get("bg") else
               ":shadowcolor=black@0.6:shadowx=2:shadowy=2")
        if t.get("outline"):
            box += f":borderw={max(2, int(px * 0.08))}:bordercolor=black"
        alpha = ""
        if t.get("anim") == "fade":
            fd = min(0.35, (t["t1"] - t["t0"]) / 3)
            alpha = (f":alpha='if(lt(t,{t['t0'] + fd:.3f}),(t-{t['t0']:.3f})/{fd:.3f},"
                     f"if(gt(t,{t['t1'] - fd:.3f}),({t['t1']:.3f}-t)/{fd:.3f},1))'")
        fg.append(f"[{cur}]drawtext=fontfile='{render._fpath(font)}':textfile='{render._fpath(tf)}':fontsize={px}:"
                  f"fontcolor={t['color']}:line_spacing={int(px * 0.15)}:text_align=C{box}{alpha}:"
                  f"x=(w-text_w)*{t['x'] / 100:.4f}:y=(h-text_h)*{t['y'] / 100:.4f}:"
                  f"enable='between(t,{t['t0']:.3f},{t['t1']:.3f})'[tx{j}]")
        cur = f"tx{j}"
    fg.append(f"[{cur}]format=yuv420p[vout]")
    music = []
    base = len(vids)
    for j, m in enumerate(tl.get("audio") or []):
        inputs += ["-ss", f"{m['s']:.3f}", "-t", f"{m['e'] - m['s']:.3f}", "-i", asset_path(m["asset_id"])]
        ms, ln = int(m["t0"] * 1000), m["e"] - m["s"]
        f = [f"aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo", f"volume={m['volume']:.2f}"]
        if m.get("fade_in"):
            f.append(f"afade=t=in:st=0:d={m['fade_in']:.3f}")
        if m.get("fade_out"):
            f.append(f"afade=t=out:st={ln - m['fade_out']:.3f}:d={m['fade_out']:.3f}")
        f.append(f"adelay={ms}|{ms}")
        fg.append(f"[{base + j}:a]" + ",".join(f) + f"[m{j}]")
        music.append(f"[m{j}]")
    level = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
    if music:
        if len(music) > 1:
            fg.append("".join(music) + f"amix=inputs={len(music)}:duration=longest:normalize=0[mus]")
        else:
            fg.append(f"{music[0]}anull[mus]")
        if tl.get("duck"):
            fg.append(f"[{ca}]asplit=2[sp][sc]")
            fg.append("[mus][sc]sidechaincompress=threshold=0.02:ratio=8:attack=30:release=600:makeup=1[mduck]")
            fg.append(f"[sp][mduck]amix=inputs=2:duration=first:normalize=0,{level}[aout]")
        else:
            fg.append(f"[{ca}][mus]amix=inputs=2:duration=first:normalize=0,{level}[aout]")
    else:
        fg.append(f"[{ca}]{level}[aout]")
    out = os.path.join(workdir, f"edit_{quality}.mp4")
    render._run(["ffmpeg", "-y", "-v", "error"] + inputs + ["-filter_complex", ";".join(fg), "-map", "[vout]",
                 "-map", "[aout]", "-t", f"{total:.3f}"] + gpu.h264(20) +
                ["-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out],
                progress_cb, total)
    return out, total


def initial(project_id, s, e, aspect="16:9"):
    return {"aspect": aspect, "fit": "fit", "text": [], "audio": [], "duck": False,
            "captions": {"on": False, "style": "karaoke", "y": 72, "scale": 1.0},
            "video": [{"id": _id(), "project_id": project_id, "s": s, "e": e, "volume": 1.0}]}


def dumps(tl):
    return json.dumps(tl, separators=(",", ":"))
