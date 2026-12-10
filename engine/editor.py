"""Video editor timelines: cleaning them up and rendering them with ffmpeg.

A timeline (the `timeline` JSON of an edit) is:
  aspect  "16:9" | "9:16" | "1:1"            output shape
  fit     "fit" | "fill"                     letterbox each video, or crop it to fill the frame
  video   [{id, project_id, s, e, volume}]   main track, played one after another; s/e are source seconds
  text    [{id, t0, t1, text, size, color, bg, x, y}]  titles over the output (t0/t1 output seconds,
                                                       size % of frame height, x/y % of frame, bg "" = none)
  audio   [{id, asset_id, name, t0, s, e, volume}]     music: asset seconds s..e placed at output time t0
"""
import json
import os
import subprocess
import uuid

from engine import gpu, render

ASPECTS = ("16:9", "9:16", "1:1")
MIN_LEN = 0.3          # seconds: the shortest piece a timeline keeps
MAX_ITEMS = 400
_audio_cache = {}


def _f(x, default=0.0):
    try:
        x = float(x)
        return x if x == x and abs(x) < 1e7 else default
    except (TypeError, ValueError):
        return default


def _id():
    return uuid.uuid4().hex[:8]


def _color(c, default):
    c = str(c or "")
    return c if len(c) in (4, 7) and c.startswith("#") and all(ch in "0123456789abcdefABCDEF" for ch in c[1:]) \
        else default


def clean(tl, ranges_for, asset_len):
    """Validate a timeline from the browser. ranges_for(project_id) -> [(a, b), ...] source footage that exists,
    or None for an unknown project; asset_len(asset_id) -> seconds or None."""
    tl = tl if isinstance(tl, dict) else {}
    out = {"aspect": tl.get("aspect") if tl.get("aspect") in ASPECTS else "16:9",
           "fit": "fill" if tl.get("fit") == "fill" else "fit", "video": [], "text": [], "audio": []}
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
        if e - s < MIN_LEN:
            continue
        out["video"].append({"id": str(v.get("id") or _id())[:16], "project_id": pid, "s": round(s, 3),
                             "e": round(e, 3), "volume": max(0.0, min(2.0, _f(v.get("volume"), 1.0)))})
    total = duration(out)
    for t in (tl.get("text") or [])[:MAX_ITEMS]:
        t0, t1 = max(0.0, _f(t.get("t0"))), _f(t.get("t1"))
        text = str(t.get("text") or "")[:300]
        if t1 - t0 < MIN_LEN or not text.strip() or t0 >= total:
            continue
        out["text"].append({"id": str(t.get("id") or _id())[:16], "t0": round(t0, 3), "t1": round(min(t1, total), 3),
                            "text": text, "size": max(2.0, min(30.0, _f(t.get("size"), 7.0))),
                            "color": _color(t.get("color"), "#ffffff"), "bg": _color(t.get("bg"), "") if t.get("bg") else "",
                            "x": max(0.0, min(100.0, _f(t.get("x"), 50.0))), "y": max(0.0, min(100.0, _f(t.get("y"), 15.0)))})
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
                             "volume": max(0.0, min(2.0, _f(m.get("volume"), 0.5)))})
    return out


def duration(tl):
    return round(sum(v["e"] - v["s"] for v in tl.get("video") or []), 3)


def has_audio(path):
    if path not in _audio_cache:
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                  "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60).stdout
            _audio_cache[path] = bool(out.strip())
        except Exception:
            _audio_cache[path] = False
    return _audio_cache[path]


def render_edit(tl, source_for, asset_path, workdir, quality="1080p", progress_cb=None):
    """Render a cleaned timeline to MP4. source_for(project_id, s, e) -> (file, offset of the file in source time);
    asset_path(asset_id) -> file. Returns (path, seconds)."""
    os.makedirs(workdir, exist_ok=True)
    vids = tl.get("video") or []
    if not vids:
        raise render.RenderError("The timeline is empty. Add a video first.")
    W, H = render.SIZES[tl.get("aspect", "16:9")]["720p" if quality == "720p" else "1080p"]
    total = duration(tl)
    fill = tl.get("fit") == "fill"
    inputs, fg = [], []
    for k, v in enumerate(vids):
        src, off = source_for(v["project_id"], v["s"], v["e"])
        inputs += ["-ss", f"{max(0.0, v['s'] - off):.3f}", "-t", f"{v['e'] - v['s']:.3f}", "-i", src]
        size = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}" if fill else
                f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black")
        fg.append(f"[{k}:v]{size},setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[v{k}]")
        d = v["e"] - v["s"]
        if has_audio(src):
            fg.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,volume={v['volume']:.2f},"
                      f"atrim=0:{d:.3f},apad=whole_dur={d:.3f},asetpts=PTS-STARTPTS[a{k}]")
        else:
            fg.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{d:.3f}[a{k}]")
    n = len(vids)
    fg.append("".join(f"[v{k}][a{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=1[cv][ca]")
    cur = "cv"
    font = os.path.join(render.FONT_DIR, "Poppins-Bold.ttf")
    for j, t in enumerate(tl.get("text") or []):
        tf = os.path.join(workdir, f"text_{j}.txt")
        with open(tf, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(t["text"])
        px = max(8, int(H * t["size"] / 100))
        box = (f":box=1:boxcolor={t['bg']}@0.85:boxborderw={int(px * 0.35)}" if t.get("bg") else
               ":shadowcolor=black@0.6:shadowx=2:shadowy=2")
        fg.append(f"[{cur}]drawtext=fontfile='{render._fpath(font)}':textfile='{render._fpath(tf)}':fontsize={px}:"
                  f"fontcolor={t['color']}:line_spacing={int(px * 0.15)}:text_align=C{box}:"
                  f"x=(w-text_w)*{t['x'] / 100:.4f}:y=(h-text_h)*{t['y'] / 100:.4f}:"
                  f"enable='between(t,{t['t0']:.3f},{t['t1']:.3f})'[tx{j}]")
        cur = f"tx{j}"
    fg.append(f"[{cur}]format=yuv420p[vout]")
    mix = ["[ca]"]
    for j, m in enumerate(tl.get("audio") or []):
        idx = n + j
        inputs += ["-ss", f"{m['s']:.3f}", "-t", f"{m['e'] - m['s']:.3f}", "-i", asset_path(m["asset_id"])]
        ms = int(m["t0"] * 1000)
        fg.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={m['volume']:.2f},"
                  f"adelay={ms}|{ms}[m{j}]")
        mix.append(f"[m{j}]")
    if len(mix) > 1:
        fg.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0[aout]")
    else:
        fg.append("[ca]anull[aout]")
    out = os.path.join(workdir, f"edit_{quality}.mp4")
    render._run(["ffmpeg", "-y", "-v", "error"] + inputs + ["-filter_complex", ";".join(fg), "-map", "[vout]",
                 "-map", "[aout]", "-t", f"{total:.3f}"] + gpu.h264(20) +
                ["-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out],
                progress_cb, total)
    return out, total


def initial(project_id, s, e, aspect="16:9"):
    return {"aspect": aspect, "fit": "fit", "text": [], "audio": [],
            "video": [{"id": _id(), "project_id": project_id, "s": s, "e": e, "volume": 1.0}]}


def dumps(tl):
    return json.dumps(tl, separators=(",", ":"))
