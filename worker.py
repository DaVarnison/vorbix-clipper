"""Background processing: the clipping pipeline and the render queue."""
import json
import os
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import db
from engine import analyze, broll, chat, gpu, ingest, llm, notify, plans, reframe, render, transcribe

STAGES = [("download", "Uploading video"), ("prepare", "Preparing video"), ("transcribe", "Transcribing"),
          ("analyze", "Finding the best moments"), ("score", "Scoring virality"),
          ("reframe", "Auto Reframe: tracking speakers"), ("finish", "Polishing clips")]

render_pool = ThreadPoolExecutor(max_workers=int(os.environ.get("VORBIX_RENDER_WORKERS", "1")))
_render_futures = {}
_lock = threading.Lock()
_loud_locks = {}


def loudness_of(pid):
    """A video's measured loudness in LUFS (None if silent), measured once and kept in its options."""
    with _lock:
        lk = _loud_locks.setdefault(pid, threading.Lock())
    with lk:  # clip cards load together; measure once, the rest wait for it
        p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
        if not p:
            return None
        opts = db.jload(p["options"], {})
        if "loudness" in opts:
            return opts["loudness"]
        pieces = opts.get("footage")
        if pieces:
            files = [(w.get("proxy"), w["b"] - w["a"]) for w in pieces]
        else:
            files = [(p["proxy_path"], p["duration"])]
        files = [(f, d) for f, d in files if f and os.path.exists(f)]
        if not files:
            return None
        import math
        vals = []
        for f, d in files[:10]:
            v = ingest.loudness(f, d, windows=max(1, 10 // len(files)))
            if v is not None:
                vals.append(v)
        lufs = round(10 * math.log10(sum(10 ** (v / 10) for v in vals) / len(vals)), 1) if vals else None
        opts = db.jload(db.q1("SELECT options FROM projects WHERE id=?", (pid,))["options"], {})
        opts["loudness"] = lufs
        db.update("projects", pid, options=json.dumps(opts))
        return lufs


def project_dir(pid):
    d = os.path.join(db.DATA_DIR, "projects", str(pid))
    os.makedirs(d, exist_ok=True)
    return d


def _set(pid, stage=None, progress=None, **kw):
    if stage:
        kw["stage"] = stage
    if progress is not None:
        kw["progress"] = round(progress, 3)
    kw["updated_at"] = time.time()
    db.update("projects", pid, **kw)


def _ptitle(pid):
    r = db.q1("SELECT title FROM projects WHERE id=?", (pid,))
    return (r and r["title"]) or f"Video {pid}"


def process(pid):
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    opts = db.jload(p["options"], {})
    d = project_dir(pid)
    try:
        _set(pid, "download", 0.02, status="processing")
        src = p["file_path"]
        tf = opts.get("timeframe")
        if p["source_type"] == "link" and opts.get("downloaded") and src and os.path.exists(src):
            if "source_offset" in opts:  # a retry: the section was already fetched
                tf = None
        elif p["source_type"] == "link":
            src, title, offset = ingest.download(p["source_url"], d, lambda f: _set(pid, progress=0.02 + 0.12 * f),
                                                 section=tf)
            opts["downloaded"] = True
            if offset or (tf and float(tf[0]) == 0 and float(tf[1]) < 1e9):
                # only the requested section was downloaded: its t=0 is the timeframe start, so the whole local
                # file is the processing range. Keep the offset so times can be mapped back to the source.
                opts["source_offset"] = offset
                tf = None
            db.update("projects", pid, options=json.dumps(opts))
            _set(pid, file_path=src, title=p["title"] or title)
        info = ingest.probe(src, require_audio=not opts.get("edit_only"))
        _set(pid, "prepare", 0.15, duration=info["duration"], width=info["width"], height=info["height"],
             fps=info["fps"])
        if tf:
            tf = [max(0.0, float(tf[0])), min(info["duration"], float(tf[1]))]
        span = (tf[1] - tf[0]) if tf else info["duration"]
        if opts.get("edit_only"):  # uploaded in the Editor: just make the preview, no clip finding
            proxy = os.path.join(d, "proxy.mp4")
            ingest.make_proxy(src, proxy, duration=info["duration"],
                              progress_cb=lambda f: _set(pid, progress=0.15 + 0.8 * f))
            thumb = ingest.make_thumb(proxy, os.path.join(d, "thumb.jpg"), min(5, info["duration"] / 3))
            _set(pid, proxy_path=proxy, thumb_path=thumb)
            loudness_of(pid)
            _set(pid, "done", 1.0, status="done")
            return
        if not p["credits_used"]:  # a retry of an already-charged project isn't charged again
            if plans.credits_left() < plans.credits_for(span):
                raise RuntimeError(f"Not enough credits: this video needs {plans.credits_for(span)}, "
                                   f"you have {plans.credits_left()}. Upgrade or pick a shorter processing timeframe.")
            used = plans.charge(pid, span)
            _set(pid, credits_used=used)
        proxy = os.path.join(d, "proxy.mp4")
        if not (p["proxy_path"] and os.path.exists(proxy) and os.path.getsize(proxy) > 0):
            ingest.make_proxy(src, proxy, duration=info["duration"],
                              progress_cb=lambda f: _set(pid, progress=0.15 + 0.1 * f))
        thumb = ingest.make_thumb(proxy, os.path.join(d, "thumb.jpg"), min(5, info["duration"] / 3))
        _set(pid, proxy_path=proxy, thumb_path=thumb, progress=0.25)
        loudness_of(pid)

        _set(pid, "transcribe", 0.27)
        llm.warm_up()  # load the local AI model (if one is on) while transcription runs
        wav = ingest.extract_audio(src, os.path.join(d, "audio.wav"), tf[0] if tf else None, tf[1] if tf else None)
        sidecar = opts.get("sidecar")
        res, engine = transcribe.transcribe(wav, p["language"], sidecar,
                                            lambda f: _set(pid, progress=0.27 + 0.3 * f))
        words = res["words"]
        if tf:
            for w in words:
                w["s"] = round(w["s"] + tf[0], 3)
                w["e"] = round(w["e"] + tf[0], 3)
        if not words:
            raise RuntimeError("No speech was found in this video.")
        db.conn().execute("INSERT OR REPLACE INTO transcripts(project_id, words, language) VALUES(?,?,?)",
                          (pid, json.dumps(words), res.get("language")))
        db.conn().commit()
        _set(pid, "analyze", 0.6, asr_engine=engine, language=res.get("language") or p["language"])

        length = opts.get("clip_length", "auto")
        prompt = opts.get("prompt", "")
        trends = [t.strip().lower() for t in (db.get_setting("trends") or "").split(",") if t.strip()] or None
        clips, ai = [], "heuristic"
        # "find where I say ..." prompts: a clip for every time the phrase is said, ranked first
        pinned, not_heard = analyze.phrase_clips(words, analyze.wanted_phrases(prompt), length, tf)
        opts["notice"] = ("Didn't hear " + " or ".join(f'"{x}"' for x in not_heard) + " anywhere in the video's "
                          "speech, so clips were picked as usual. Speech under loud game audio can be missed."
                          ) if not_heard else ""
        db.update("projects", pid, options=json.dumps(opts))
        if llm.reads_full_transcript():
            try:
                clips = analyze.llm_clips(words, info["duration"], length, opts.get("max_clips"), tf, prompt,
                                          opts.get("genre", ""), trends)
                ai = llm.engine_name()
            except Exception:
                traceback.print_exc()
        if not clips:
            try:
                energy = analyze.loudness(wav, offset=tf[0] if tf else 0.0)
            except Exception:
                traceback.print_exc()
                energy = None
            chat_prof = _chat_profile(p, opts, d, info["duration"])
            clips = analyze.find_clips(words, info["duration"], length, opts.get("max_clips"), tf, trends, prompt,
                                       energy, chat_prof)
        clips = analyze.merge_pinned(pinned, clips)
        if not clips:
            raise RuntimeError("Couldn't find any complete moments in the requested clip length. "
                               "Try a shorter clip length.")
        if llm.engine_name() == "ollama" and ai == "heuristic":
            # local AI: grade the picks and write their copy (llm.py explains why it doesn't pick)
            _set(pid, "score", 0.62)
            try:
                if analyze.llm_grade(clips, words, opts.get("genre", ""), prompt,
                                     lambda f: _set(pid, progress=0.62 + 0.08 * f)):
                    ai = "ollama:" + llm.ollama_model()
            except Exception:
                traceback.print_exc()  # Ollama not running or model missing: keep the heuristic's clips
        _set(pid, "score", 0.7, ai_engine=ai)

        _set(pid, "reframe", 0.72)
        samples = []
        for k, c in enumerate(clips):
            samples += reframe.analyze_range(proxy, max(0, c["start"] - 0.5), c["end"] + 0.5,
                                             info["width"], info["height"])
            _set(pid, progress=0.72 + 0.23 * (k + 1) / len(clips))
        samples.sort(key=lambda s: s["t"])
        clips = analyze.streamer_adjust(clips, samples)  # streamer on cam vs game dialogue / cutscenes
        clips.sort(key=lambda c: not c.get("pinned"))  # requested phrases stay on top
        db.conn().execute("UPDATE transcripts SET faces=? WHERE project_id=?", (json.dumps(samples), pid))
        db.conn().commit()

        _set(pid, "finish", 0.96)
        brand = _brand(opts.get("brand_kit_id"))
        want_broll = bool(opts.get("broll", brand.get("broll")))
        for rank, c in enumerate(clips, 1):
            i0, i1 = render.clip_word_range(words, c["start"], c["end"])
            edits = {
                "brand_kit_id": opts.get("brand_kit_id"),
                "keywords_idx": analyze.keyword_flags(words, i0, i1, c["keywords"]),
                "broll_enabled": want_broll,
                "broll": broll.plan_spots(words, i0, i1, c["keywords"]),
                "remove_fillers": bool(opts.get("remove_fillers", brand.get("remove_fillers"))),
                "remove_silences": bool(opts.get("remove_silences", brand.get("remove_silences"))),
                "aspect": opts.get("aspect") or brand.get("aspect", "9:16"),
                "layout": brand.get("layout", "auto"),
                "headline": brand.get("headline", True),
            }
            db.insert("clips", project_id=pid, rank=rank, start=c["start"], end=c["end"], title=c["title"],
                      description=c["description"], hashtags=json.dumps(c["hashtags"]), score=c["score"],
                      breakdown=json.dumps(c["breakdown"]), reason=(c.get("asked", "") + " " + c["reason"]).strip(), keywords=json.dumps(c["keywords"]),
                      edits=json.dumps(edits), created_at=time.time(), updated_at=time.time())
        _set(pid, "done", 1.0, status="done")
        try:
            os.remove(wav)
        except OSError:
            pass
        best = clips[0]
        n = f"{len(clips)} clip{'s' if len(clips) != 1 else ''}"
        notify.send(f"{n} ready", f"{_ptitle(pid)}: {n} {'are' if len(clips) != 1 else 'is'} ready. "
                    f"Top clip ({best['score']}): {best['title']}")
    except Exception as e:
        traceback.print_exc()
        _set(pid, status="failed", error=str(e)[:1500])
        notify.send("Processing failed", f"{_ptitle(pid)} couldn't be processed: {str(e)[:300]}",
                    failure=True)


# ---------------------------------------------------------------- save space
# Once clips are picked, only the footage around them is needed. "Save space" (on by default, Settings) replaces
# the full source and proxy with short re-encoded pieces around each clip, so a 16 GB stream drops to ~1 GB.
FOOTAGE_PAD = 60.0  # seconds kept either side of each clip (the editor's extend/trim range)


def save_space_on():
    """Automatic Save space (Settings). Off by default: each project offers a "Free up space" button instead,
    because the Editor and extending clips need the full video."""
    return (db.get_setting("save_space") or "0") == "1"


def space_info(p):
    """Disk use of a project's video and what Free up space would leave."""
    opts = db.jload(p["options"], {})
    if opts.get("footage"):
        return {"state": "saved", "saved": opts.get("footage_saved", 0)}
    files = [x for x in (p["file_path"], p["proxy_path"]) if x and os.path.exists(x)]
    if not files or p["status"] != "done":
        return {"state": "none"}
    size = sum(os.path.getsize(x) for x in files)
    ranges = []
    for c in db.q("SELECT start, end, edits FROM clips WHERE project_id=?", (p["id"],)):
        e = db.jload(c["edits"], {})
        ranges.append((min(c["start"], float(e.get("start", c["start"]))), max(c["end"], float(e.get("end", c["end"])))))
    kept = sum(b - a for a, b in footage_windows(ranges, p["duration"] or 0)) if ranges else 0
    worth = ranges and kept < 0.75 * (p["duration"] or 1)
    state = "working" if opts.get("compact_requested") and not opts.get("compact_checked") else "full"
    return {"state": state if worth else "small", "size": size,
            "after": int(size * kept / max(1.0, p["duration"] or 1) * 0.6)}


def footage_windows(ranges, duration, pad=None):
    pad = FOOTAGE_PAD if pad is None else pad
    out = []
    for s, e in sorted(ranges):
        a, b = max(0.0, s - pad), min(duration, e + pad)
        if out and a <= out[-1][1] + 5:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def source_for(p, start, end):
    """(file, offset) holding source time [start, end]: the full source, or the kept piece around a clip."""
    pieces = db.jload(p["options"], {}).get("footage")
    if not pieces:
        return p["file_path"], 0.0
    for w in pieces:
        if start >= w["a"] - 0.05 and end <= w["b"] + 0.05:
            return w["src"], w["a"]
    raise RuntimeError("That part of the video was removed to save space: only the minute either side of each "
                       "clip is kept. Trim the clip back inside that range, or process the video again.")


def kept_range(p, t):
    """(a, b): the stretch of source time the editor may use around source time t. With Save space that's the
    kept piece holding t (a clip can't grow past footage that was deleted); otherwise the whole video."""
    for w in db.jload(p["options"], {}).get("footage") or []:
        if w["a"] - 0.05 <= t <= w["b"] + 0.05:
            return w["a"], w["b"]
    return 0.0, float(p["duration"] or 0)


def proxy_for(p, t):
    """(url, offset) of the browser proxy that covers source time t."""
    pieces = db.jload(p["options"], {}).get("footage")
    if not pieces:
        return f"/api/projects/{p['id']}/proxy", 0.0
    k = min(range(len(pieces)), key=lambda i: 0 if pieces[i]["a"] <= t <= pieces[i]["b"]
            else min(abs(t - pieces[i]["a"]), abs(t - pieces[i]["b"])))
    return f"/api/projects/{p['id']}/proxy?w={k}", pieces[k]["a"]


def _try_remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
        return True
    except OSError:  # still open (a render is reading it); the next sweep retries
        return False


def compact(pid):
    """Keep only the footage around this project's clips. Safe to call repeatedly."""
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    if not p or p["status"] != "done":
        return
    opts = db.jload(p["options"], {})
    if opts.get("footage"):  # done before: finish deleting anything a render had open
        _try_remove(p["file_path"])
        _try_remove(p["proxy_path"])
        return
    src, prox = p["file_path"], p["proxy_path"]
    if opts.get("compact_checked") or not (src and os.path.exists(src) and prox and os.path.exists(prox)):
        return
    ranges = []
    for c in db.q("SELECT start, end, edits FROM clips WHERE project_id=?", (pid,)):
        e = db.jload(c["edits"], {})
        ranges.append((min(c["start"], float(e.get("start", c["start"]))), max(c["end"], float(e.get("end", c["end"])))))
    wins = footage_windows(ranges, p["duration"])
    if not ranges or sum(b - a for a, b in wins) > 0.75 * p["duration"]:
        opts["compact_checked"] = True  # clips cover most of the video: nothing worth trimming
        db.update("projects", pid, options=json.dumps(opts))
        return
    d = project_dir(pid)
    before = os.path.getsize(src) + os.path.getsize(prox)
    pieces, made = [], []
    t0 = time.time()
    try:
        for k, (a, b) in enumerate(wins):
            f, px = os.path.join(d, f"footage_{k}.mp4"), os.path.join(d, f"proxy_{k}.mp4")
            made += [f, px]
            # exports are 30 fps, so the kept footage is too (halves size and encode time for 60 fps streams)
            tail = ["-map", "0:v:0", "-map", "0:a:0"] + gpu.archive() + \
                ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", f]
            cut = ["-ss", f"{a:.3f}", "-to", f"{b:.3f}"]
            cmds = [["ffmpeg", "-y", "-v", "error"] + pre + cut + ["-i", src, "-vf", vf] + tail
                    for pre, vf in gpu.decode_attempts("fps='min(30,source_fps)'")]
            for i, cmd in enumerate(cmds):
                try:
                    ingest.run_ffmpeg(cmd)
                    break
                except Exception:
                    if i == len(cmds) - 1:
                        raise
            # the browser preview of this piece: 720p H.264 (plays everywhere), lighter than the full proxy
            ingest.run_ffmpeg(["ffmpeg", "-y", "-v", "error"] + cut + ["-i", prox, "-map", "0:v:0", "-map", "0:a:0"]
                              + gpu.h264(28) + ["-g", "30", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", px])
            for path in (f, px):
                got = ingest.probe(path)["duration"]
                if abs(got - (b - a)) > 1.5:
                    raise RuntimeError(f"{os.path.basename(path)} is {got:.1f}s, expected {b - a:.1f}s")
            pieces.append({"a": round(a, 3), "b": round(b, 3), "src": f, "proxy": px})
    except Exception:
        traceback.print_exc()
        for f in made:
            _try_remove(f)
        opts["compact_checked"] = True  # don't retry forever; the full files are untouched
        db.update("projects", pid, options=json.dumps(opts))
        return
    after = sum(os.path.getsize(x) for w in pieces for x in (w["src"], w["proxy"]))
    opts.update(footage=pieces, footage_saved=before - after)
    db.update("projects", pid, options=json.dumps(opts))
    _try_remove(src)
    _try_remove(prox)
    print(f"project {pid}: kept {len(pieces)} pieces, {before / 1e9:.2f} GB -> {after / 1e9:.2f} GB "
          f"in {time.time() - t0:.0f}s")


def _next_to_compact():
    for p in db.q("SELECT id, options, file_path, proxy_path FROM projects WHERE status='done' ORDER BY id"):
        o = db.jload(p["options"], {})
        if o.get("footage"):
            if any(x and os.path.exists(x) for x in (p["file_path"], p["proxy_path"])):
                return p["id"]  # leftover delete (a file that was open when the pieces were made)
        elif not o.get("compact_checked") and not o.get("edit_only") and (o.get("compact_requested") or save_space_on()):
            return p["id"]
    return None


def _chat_profile(p, opts, d, duration):
    """Chat activity for the project's timeline: an uploaded chat log, else chat yt-dlp can fetch for the link.
    Never fails the job; a video without chat is scored on the other signals."""
    try:
        path = opts.get("chat_file")
        if not path and p["source_type"] == "link":
            path = chat.fetch(p["source_url"], d, ingest._ytdlp_cmd())
        if not path or not os.path.exists(path):
            return None
        msgs = chat.parse(path)
        # a section download starts at the timeframe start; chat times are from the start of the source video
        offset = float(opts.get("source_offset") or 0.0)
        prof = chat.profile(msgs, offset=offset, duration=duration)
        print(f"project {p['id']}: chat {len(msgs)} messages, {prof['messages'] if prof else 0} in range")
        return prof
    except Exception:
        traceback.print_exc()
        return None


def _brand(bid):
    row = db.q1("SELECT * FROM brand_kits WHERE id=?", (bid,)) if bid else None
    row = row or db.q1("SELECT * FROM brand_kits WHERE is_default=1") or db.q1("SELECT * FROM brand_kits")
    b = db.jload(row["settings"], {}) if row else {}
    b["_logo"] = row["logo_path"] if row else None
    b["_id"] = row["id"] if row else None
    return b


def brand_for_clip(clip):
    edits = db.jload(clip["edits"], {})
    return _brand(edits.get("brand_kit_id"))


class PipelineWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.wake = threading.Event()

    def run(self):
        # resume anything interrupted by a restart
        for p in db.q("SELECT id FROM projects WHERE status='processing'"):
            db.update("projects", p["id"], status="queued")
        while True:
            p = db.q1("SELECT id FROM projects WHERE status='queued' ORDER BY id LIMIT 1")
            if p:
                process(p["id"])
                continue
            c = _next_to_compact()  # idle: shrink finished projects (runs between jobs, never during one)
            if c:
                try:
                    compact(c)
                except Exception:
                    traceback.print_exc()
            self.wake.wait(2)
            self.wake.clear()


# ---------------------------------------------------------------- rendering
def do_render(clip_id, quality="1080p"):
    clip = db.q1("SELECT * FROM clips WHERE id=?", (clip_id,))
    p = db.q1("SELECT * FROM projects WHERE id=?", (clip["project_id"],))
    tr = db.q1("SELECT * FROM transcripts WHERE project_id=?", (p["id"],))
    words = db.jload(tr["words"], [])
    faces = db.jload(tr["faces"], [])
    edits = db.jload(clip["edits"], {})
    brand = brand_for_clip(clip)
    plan = plans.current_plan()
    db.update("clips", clip_id, render_status="rendering", render_progress=0, render_error=None)
    try:
        files = []
        if edits.get("broll_enabled") and plan["broll"]:
            cache = os.path.join(db.DATA_DIR, "broll")
            orient = {"9:16": "portrait", "1:1": "square", "16:9": "landscape"}.get(edits.get("aspect", "9:16"))
            for spot in edits.get("broll") or []:
                if spot.get("enabled", True):
                    path, _ = broll.fetch(spot.get("query") or spot["keyword"], cache, orient)
                    files.append((spot, path))
        wd = os.path.join(project_dir(p["id"]), f"clip_{clip_id}")
        if os.path.isdir(wd):
            shutil.rmtree(wd, ignore_errors=True)
        src, off = source_for(p, float(edits.get("start", clip["start"])), float(edits.get("end", clip["end"])))
        out, dur = render.render_clip(src, p["width"], p["height"], words, clip, edits, brand, faces, wd,
                                      quality, plan["watermark"], files, brand.get("_logo"),
                                      lambda f: db.update("clips", clip_id, render_progress=round(f, 3)),
                                      src_offset=off, genre=db.jload(p["options"], {}).get("genre", ""))
        db.update("clips", clip_id, render_status="done", render_path=out, render_progress=1.0,
                  updated_at=time.time())
        return out
    except Exception as e:
        traceback.print_exc()
        db.update("clips", clip_id, render_status="failed", render_error=str(e)[-1500:])
        raise


def edit_ranges(pid):
    """Source footage of a project the Editor can use: [(a, b), ...], or None if it isn't usable."""
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    if not p or p["status"] != "done" or not p["duration"]:
        return None
    pieces = db.jload(p["options"], {}).get("footage")
    if pieces:
        return [(w["a"], w["b"]) for w in pieces]
    if not (p["file_path"] and os.path.exists(p["file_path"])):
        return None
    return [(0.0, float(p["duration"]))]


def do_render_edit(edit_id, quality="1080p"):
    from engine import editor
    e = db.q1("SELECT * FROM edits WHERE id=?", (edit_id,))
    tl = db.jload(e["timeline"], {})
    db.update("edits", edit_id, render_status="rendering", render_progress=0, render_error=None)
    try:
        def src(pid, s, en):
            return source_for(db.q1("SELECT * FROM projects WHERE id=?", (pid,)), s, en)

        def asset(aid):
            return db.q1("SELECT path FROM assets WHERE id=?", (aid,))["path"]
        wd = os.path.join(db.DATA_DIR, "edits", str(edit_id))
        if os.path.isdir(wd):
            shutil.rmtree(wd, ignore_errors=True)
        out, _ = editor.render_edit(tl, src, asset, wd, quality,
                                    lambda f: db.update("edits", edit_id, render_progress=round(f, 3)),
                                    words_for=transcript_words)
        db.update("edits", edit_id, render_status="done", render_path=out, render_progress=1.0)
        return out
    except Exception as ex:
        traceback.print_exc()
        db.update("edits", edit_id, render_status="failed", render_error=str(ex)[-1500:])
        raise


_words_cache = {}


def transcript_words(pid):
    """A project's transcript words [{w, s, e}] in source seconds (cached; transcripts don't change)."""
    if pid not in _words_cache:
        tr = db.q1("SELECT words FROM transcripts WHERE project_id=?", (pid,))
        _words_cache[pid] = [{"w": w["w"], "s": float(w["s"]), "e": float(w["e"])}
                             for w in (db.jload(tr["words"], []) if tr else []) if w.get("w")]
    return _words_cache[pid]


def _proxy_file(p, k):
    """(file, source time where it starts) of a project's preview piece k (k is 0 for a whole proxy)."""
    pieces = db.jload(p["options"], {}).get("footage")
    if pieces:
        if not 0 <= k < len(pieces):
            return None, 0.0
        return pieces[k].get("proxy"), pieces[k]["a"]
    return p["proxy_path"], 0.0


def frame_jpg(pid, k, t):
    """A small still of preview piece k at whole second t (source time), for the timeline filmstrip."""
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    if not p:
        return None
    f, a = _proxy_file(p, k)
    if not f or not os.path.exists(f):
        return None
    d = os.path.join(db.DATA_DIR, "projects", str(pid), "frames")
    os.makedirs(d, exist_ok=True)
    out = os.path.join(d, f"{k}_{int(t)}.jpg")
    if not os.path.exists(out):
        import subprocess
        tmp = out + ".tmp.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, t - a):.2f}", "-i", f, "-frames:v", "1",
                        "-vf", "scale=-2:72", "-q:v", "6", tmp], capture_output=True, timeout=60)
        if not os.path.exists(tmp):
            return None
        os.replace(tmp, out)
    return out


PEAKS_PER_SEC = 20
_peak_jobs = set()


def peaks_file(pid, k):
    """Path of preview piece k's waveform (one byte per 1/20 s, 0..255), or None while it's being made."""
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    if not p:
        return None
    f, _ = _proxy_file(p, k)
    if not f or not os.path.exists(f):
        return None
    out = f + f".peaks{k}"
    if os.path.exists(out):
        return out
    key = (pid, k)
    with _lock:
        if key in _peak_jobs:
            return None
        _peak_jobs.add(key)

    def make():
        import subprocess
        import numpy as np
        try:
            r = subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-map", "0:a:0", "-ac", "1", "-ar", "2000", "-f", "s16le",
                                "-"], capture_output=True, timeout=3600)
            x = np.abs(np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32))
            per = 2000 // PEAKS_PER_SEC
            n = len(x) // per
            pk = x[:n * per].reshape(n, per).max(axis=1) if n else np.zeros(0, np.float32)
            top = max(1.0, float(np.percentile(pk, 99.5)) if n else 1.0)
            # loudness-ish curve so quiet talk still shows
            v = np.sqrt(np.clip(pk / top, 0, 1)) * 255
            tmp = out + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(v.astype(np.uint8).tobytes())
            os.replace(tmp, out)
        except Exception:
            traceback.print_exc()
        finally:
            with _lock:
                _peak_jobs.discard(key)
    threading.Thread(target=make, daemon=True).start()
    return None


def queue_edit_render(edit_id, quality="1080p"):
    key = f"edit{edit_id}"
    with _lock:
        f = _render_futures.get(key)
        if f and not f.done():
            return f
        db.update("edits", edit_id, render_status="queued", render_progress=0)
        f = render_pool.submit(do_render_edit, edit_id, quality)
        _render_futures[key] = f
        return f


def queue_render(clip_id, quality="1080p"):
    with _lock:
        f = _render_futures.get(clip_id)
        if f and not f.done():
            return f
        db.update("clips", clip_id, render_status="queued", render_progress=0)
        f = render_pool.submit(do_render, clip_id, quality)
        _render_futures[clip_id] = f
        return f


def ensure_render(clip_id):
    clip = db.q1("SELECT * FROM clips WHERE id=?", (clip_id,))
    if clip["render_status"] == "done" and clip["render_path"] and os.path.exists(clip["render_path"]):
        return clip["render_path"]
    return queue_render(clip_id).result()
