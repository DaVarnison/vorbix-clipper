"""Vorbix Clipper - turn long videos into ranked, captioned, reframed short clips.
Run:  python3 app.py   (then open http://localhost:8080)"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import webbrowser

from flask import Flask, Response, abort, jsonify, request, send_file, send_from_directory
from werkzeug.utils import secure_filename

import db
import worker
from engine import (analyze, broll, captions, editor, gpu, gpupack, ingest, llm, localai, notify, plans, reframe,
                    render, social, storage, transcribe, updates)

ROOT = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 ** 3  # 10 GB uploads
SECRET = os.environ.get("VORBIX_SECRET") or hashlib.sha256(db.DB_PATH.encode()).hexdigest()
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")


def J(x, code=200):
    return jsonify(x), code


def err(msg, code=400):
    return jsonify({"error": msg}), code


# ------------------------------------------------------------------ static
@app.get("/")
def index():
    return send_from_directory(os.path.join(ROOT, "static"), "index.html")


@app.get("/static/<path:p>")
def static_files(p):
    return send_from_directory(os.path.join(ROOT, "static"), p)


@app.get("/fonts/<path:p>")
def fonts(p):
    return send_from_directory(os.path.join(ROOT, "fonts"), p)


# ------------------------------------------------------------------ meta
@app.get("/api/meta")
def meta():
    return J({
        "languages": transcribe.LANGUAGES,
        "sources": [s[0] for s in ingest.SUPPORTED_SOURCES] + ["Public video URL", "Local upload (up to 10 GB)"],
        "caption_styles": captions.CAPTION_STYLES, "default_brand": captions.DEFAULT_BRAND,
        "clip_lengths": list(analyze.CLIP_LENGTHS), "fillers": sorted(analyze.FILLERS),
        "emoji_map": analyze.EMOJI_MAP,
        "asr_backends": transcribe.available_backends(), "ai_engine": ("ollama: " + llm.ollama_model()) if llm.engine_name() == "ollama"
        else (llm.engine_name() or "heuristic"),
        "platforms": social.PLATFORMS, "platform_fields": social.MANUAL, "connectable": social.CONNECTABLE,
        "pexels": bool(os.environ.get("PEXELS_API_KEY")), "emoji_render": bool(render.emoji_font()),
        "public_base_url": PUBLIC_BASE_URL, "plan": plans.summary(),
        "trends": db.get_setting("trends", ""),
        "save_space": worker.save_space_on(), "gpu_encode": gpu.label(),
        "local_ai_offer": localai.should_offer(),
        "space_saved": sum(db.jload(r["options"], {}).get("footage_saved", 0)
                           for r in db.q("SELECT options FROM projects")),
    })


@app.get("/api/gpu-pack")
def gpu_pack_status():
    return J(gpupack.status())


@app.post("/api/gpu-pack")
def gpu_pack_start():
    s = gpupack.status()
    if not s["available"]:
        return err("The GPU pack needs an NVIDIA graphics card on Windows.")
    return J(gpupack.start())


@app.get("/api/plan")
def get_plan():
    return J(plans.summary())


@app.post("/api/plan")
def set_plan():
    key = (request.json or {}).get("plan")
    if key not in plans.PLANS:
        return err("Unknown plan")
    db.set_setting("plan", key)
    db.set_setting("cycle_start", time.time())  # demo: switching plans starts a fresh credit cycle
    return J(plans.summary())


@app.post("/api/settings")
def settings():
    body = request.json or {}
    if "trends" in body:
        db.set_setting("trends", body["trends"])
    if "save_space" in body:
        db.set_setting("save_space", "1" if body["save_space"] else "0")
        PIPE.wake.set()
    if "ollama_model" in body:
        db.set_setting("ollama_model", (body["ollama_model"] or "").strip())
    if "notify_urls" in body:
        lines = [u.strip() for u in (body["notify_urls"] or "").splitlines() if u.strip()]
        bad = notify.check([u for u in lines if not u.startswith("#")])
        if bad:
            return err("Not a notification URL Apprise understands: " + ", ".join(bad))
        db.set_setting("notify_urls", "\n".join(lines))
    if "notify_failures" in body:
        db.set_setting("notify_failures", "1" if body["notify_failures"] else "0")
    return J({"ok": True})


@app.get("/api/ollama")
def ollama_status():
    return J(llm.ollama_status())


@app.post("/api/ollama/pull")
def ollama_pull():
    name = ((request.json or {}).get("model") or "").strip()
    if not re.fullmatch(r"[\w.\-/]+(:[\w.\-]+)?", name):
        return err("Enter a model name like qwen2.5:3b")
    if not llm.ollama_status()["running"]:
        return err("Ollama isn't running. Install it from ollama.com and start it, then try again.")
    return J(llm.pull_model(name))


@app.get("/api/storage")
def storage_info():
    return J(storage.info())


@app.post("/api/storage")
def storage_change():
    """Settings > Storage. {"path": "...", "copy": true} or {"default": true}; takes effect on restart."""
    body = request.json or {}
    try:
        if body.get("default"):
            return J(storage.use_default())
        return J(storage.change(body.get("path"), bool(body.get("copy"))))
    except ValueError as e:
        return err(str(e))


@app.post("/api/storage/delete-old")
def storage_delete_old():
    try:
        return J(storage.delete_old())
    except ValueError as e:
        return err(str(e))


@app.get("/api/localai")
def localai_status():
    return J(localai.status())


@app.post("/api/localai/setup")
def localai_setup():
    """Set up the app's own Ollama and the default model (the first-launch prompt's Yes, or Settings)."""
    if not localai.asset():
        return err("Built-in local AI isn't available on this system. Install Ollama from ollama.com instead.")
    return J(localai.setup())


@app.post("/api/localai/answer")
def localai_answer():
    """The first-launch prompt: 'yes' starts setup, 'no' stops asking (Settings still offers it)."""
    yes = bool((request.json or {}).get("yes"))
    db.set_setting("local_ai_offer", "yes" if yes else "no")
    return J(localai.setup() if yes else localai.status())


@app.get("/api/notify")
def notify_settings():
    return J({"urls": "\n".join(notify.urls()), "failures": notify.on_failure(),
              "examples": [{"name": n, "url": u} for n, u in notify.EXAMPLES]})


@app.post("/api/notify/test")
def notify_test():
    body = request.json or {}
    targets = None
    if "urls" in body:
        targets = [u.strip() for u in (body["urls"] or "").splitlines() if u.strip() and not u.strip().startswith("#")]
    ok, msg = notify.send_now("test", "Notifications work. You'll get a message like this when clips are ready.",
                              targets)
    return J({"ok": ok, "message": msg}) if ok else err(msg)


# ------------------------------------------------------------------ projects
def _project_out(p, with_clips=False):
    raw = p
    p = dict(p)
    p["options"] = db.jload(p["options"], {})
    p.pop("file_path", None)
    p["thumb"] = f"/api/projects/{p['id']}/thumb" if p.get("thumb_path") else None
    p["proxy"] = f"/api/projects/{p['id']}/proxy" if p.get("proxy_path") else None
    p.pop("thumb_path", None)
    p.pop("proxy_path", None)
    p["stages"] = worker.STAGES
    stats = db.q1("SELECT COUNT(*) n, MAX(score) top FROM clips WHERE project_id=?", (p["id"],))
    p["clip_count"], p["top_score"] = stats["n"], stats["top"]
    if p["created_at"] and plans.current_plan()["watermark"]:
        p["expires_at"] = p["created_at"] + 3 * 86400
    if with_clips:
        p["space"] = worker.space_info(raw)
        p["clips"] = [_clip_out(c) for c in
                      db.q("SELECT * FROM clips WHERE project_id=? ORDER BY score DESC, rank", (p["id"],))]
    return p


def _clip_out(c):
    c = dict(c)
    for k in ("hashtags", "breakdown", "keywords", "edits"):
        c[k] = db.jload(c[k], [] if k in ("hashtags", "keywords") else {})
    c["grades"] = {k: analyze.grade(v) for k, v in c["breakdown"].items()}
    c["has_render"] = bool(c["render_path"] and os.path.exists(c["render_path"]) and c["render_status"] == "done")
    c.pop("render_path", None)
    e = c["edits"]
    c["duration"] = round(float(e.get("end", c["end"])) - float(e.get("start", c["start"])), 2)
    return c


@app.get("/api/projects")
def list_projects():
    qs = request.args.get("q", "").strip().lower()
    folder = request.args.get("folder")
    rows = db.q("SELECT * FROM projects ORDER BY created_at DESC")
    out = []
    for p in rows:
        if folder and str(p["folder_id"] or "") != folder:
            continue
        if db.jload(p["options"], {}).get("edit_only"):  # uploaded in the Editor: listed there, not here
            continue
        if qs:
            hay = (p["title"] or "").lower() + " " + (p["source_url"] or "").lower()
            if qs not in hay and not db.q1("SELECT 1 FROM clips WHERE project_id=? AND lower(title) LIKE ?",
                                           (p["id"], f"%{qs}%")):
                continue
        out.append(_project_out(p))
    return J(out)


@app.post("/api/projects")
def create_project():
    f = request.files.get("file")
    url = (request.form.get("url") or "").strip()
    opts = json.loads(request.form.get("options") or "{}")
    lang = request.form.get("language", "auto")
    if not f and not url:
        return err("Paste a video link or upload a file.")
    if url and not ingest.detect_source(url):
        return err("That link isn't from a supported source.")
    pid = db.insert("projects", title=request.form.get("title") or (f.filename if f else None),
                    source_type="file" if f else "link", source_url=url or None, language=lang,
                    status="uploading" if f else "queued", stage="download", progress=0,
                    options=json.dumps(opts), folder_id=opts.get("folder_id"), created_at=time.time(),
                    updated_at=time.time())
    d = worker.project_dir(pid)
    if f:
        ext = os.path.splitext(secure_filename(f.filename))[1] or ".mp4"
        path = os.path.join(d, "source" + ext)
        f.save(path)
        db.update("projects", pid, file_path=path, status="queued",
                  title=os.path.splitext(f.filename)[0][:120])
    side = request.files.get("transcript")
    if side:
        sp = os.path.join(d, "transcript" + (os.path.splitext(side.filename)[1] or ".txt"))
        side.save(sp)
        opts["sidecar"] = sp
        db.update("projects", pid, options=json.dumps(opts))
    chat_f = request.files.get("chat")
    if chat_f:
        cp = os.path.join(d, "chat_upload" + (os.path.splitext(secure_filename(chat_f.filename))[1] or ".json"))
        chat_f.save(cp)
        opts["chat_file"] = cp
        db.update("projects", pid, options=json.dumps(opts))
    PIPE.wake.set()
    return J(_project_out(db.q1("SELECT * FROM projects WHERE id=?", (pid,))), 201)


@app.get("/api/projects/<int:pid>")
def get_project(pid):
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    if not p:
        abort(404)
    return J(_project_out(p, True))


@app.patch("/api/projects/<int:pid>")
def patch_project(pid):
    body = request.json or {}
    kw = {k: body[k] for k in ("title", "folder_id") if k in body}
    db.update("projects", pid, **kw)
    return J(_project_out(db.q1("SELECT * FROM projects WHERE id=?", (pid,))))


@app.post("/api/projects/<int:pid>/retry")
def retry_project(pid):
    db.conn().execute("DELETE FROM clips WHERE project_id=?", (pid,))
    db.update("projects", pid, status="queued", error=None, progress=0, stage="download")
    PIPE.wake.set()
    return J({"ok": True})


@app.post("/api/projects/<int:pid>/free-space")
def free_space(pid):
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    if not p:
        abort(404)
    opts = db.jload(p["options"], {})
    opts["compact_requested"] = True
    db.update("projects", pid, options=json.dumps(opts))
    PIPE.wake.set()
    return J(worker.space_info(db.q1("SELECT * FROM projects WHERE id=?", (pid,))))


@app.delete("/api/projects/<int:pid>")
def delete_project(pid):
    import shutil
    db.conn().execute("DELETE FROM posts WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.conn().execute("DELETE FROM clips WHERE project_id=?", (pid,))
    db.conn().execute("DELETE FROM transcripts WHERE project_id=?", (pid,))
    db.delete("projects", pid)
    shutil.rmtree(os.path.join(db.DATA_DIR, "projects", str(pid)), ignore_errors=True)
    return J({"ok": True})


@app.get("/api/projects/<int:pid>/proxy")
def proxy(pid):
    p = db.q1("SELECT proxy_path, options FROM projects WHERE id=?", (pid,))
    if not p:
        abort(404)
    pieces = db.jload(p["options"], {}).get("footage")
    if pieces:  # save-space projects: one small proxy per kept piece (?w=index)
        k = request.args.get("w", 0, type=int)
        if not 0 <= k < len(pieces):
            abort(404)
        return send_file(pieces[k]["proxy"], mimetype="video/mp4", conditional=True)
    if not p["proxy_path"] or not os.path.exists(p["proxy_path"]):
        abort(404)
    return send_file(p["proxy_path"], mimetype="video/mp4", conditional=True)


@app.get("/api/projects/<int:pid>/thumb")
def thumb(pid):
    p = db.q1("SELECT thumb_path FROM projects WHERE id=?", (pid,))
    if not p or not p["thumb_path"]:
        abort(404)
    return send_file(p["thumb_path"], mimetype="image/jpeg", max_age=3600)


@app.get("/api/projects/<int:pid>/transcript")
def project_transcript(pid):
    tr = db.q1("SELECT words, language FROM transcripts WHERE project_id=?", (pid,))
    if not tr:
        abort(404)
    return J({"words": db.jload(tr["words"], []), "language": tr["language"]})


# ------------------------------------------------------------------ folders
@app.get("/api/folders")
def folders():
    return J(db.q("SELECT f.*, (SELECT COUNT(*) FROM projects p WHERE p.folder_id=f.id) n FROM folders f ORDER BY name"))


@app.post("/api/folders")
def add_folder():
    name = (request.json or {}).get("name", "").strip()
    if not name:
        return err("Folder needs a name")
    return J({"id": db.insert("folders", name=name[:60], created_at=time.time())}, 201)


@app.delete("/api/folders/<int:fid>")
def del_folder(fid):
    db.conn().execute("UPDATE projects SET folder_id=NULL WHERE folder_id=?", (fid,))
    db.delete("folders", fid)
    return J({"ok": True})


# ------------------------------------------------------------------ clips
def _clip_ctx(cid):
    c = db.q1("SELECT * FROM clips WHERE id=?", (cid,))
    if not c:
        abort(404)
    p = db.q1("SELECT * FROM projects WHERE id=?", (c["project_id"],))
    tr = db.q1("SELECT * FROM transcripts WHERE project_id=?", (p["id"],))
    return c, p, db.jload(tr["words"], []), db.jload(tr["faces"], [])


def _editor_payload(cid):
    c, p, words, faces = _clip_ctx(cid)
    edits = db.jload(c["edits"], {})
    start, end = float(edits.get("start", c["start"])), float(edits.get("end", c["end"]))
    segs, out_words = render.timeline(words, start, end, edits)
    brand = worker.brand_for_clip(c)
    aspect = edits.get("aspect") or brand.get("aspect", "9:16")
    layout = edits.get("layout") or brand.get("layout", "auto")
    shots = edits.get("camera")
    manual = reframe.is_manual(shots)
    if manual:
        shots = reframe.clean_manual(shots, start, end)
    if not shots:
        shots = reframe.plan_camera(faces, start, end, aspect, layout, p["width"] / p["height"],
                                    db.jload(p["options"], {}).get("genre", ""))
    lo = next((i for i, w in enumerate(words) if w["s"] >= start - 60), 0)
    hi = next((i for i, w in enumerate(words) if w["s"] > end + 60), len(words))
    i0, i1 = render.clip_word_range(words, start, end)
    logo = brand.pop("_logo", None)
    purl, poff = worker.proxy_for(p, segs[0][0] if segs else start)
    return {
        "clip": _clip_out(c), "project": _project_out(p), "proxy": {"url": purl, "offset": poff},
        "loudness": worker.loudness_of(p["id"]),
        "words": [dict(w, i=i) for i, w in enumerate(words[lo:hi], lo)], "i0": i0, "i1": i1,
        "segments": segs, "out_words": out_words, "out_duration": render.seg_duration(segs),
        "shots": shots, "manual_framing": manual, "brand": brand, "logo": f"/api/brand-kits/{brand['_id']}/logo" if logo else None,
        "src": {"w": p["width"], "h": p["height"], "duration": p["duration"]},
        "range": worker.kept_range(p, c["start"]),
        "fillers": [i for i in range(i0, i1 + 1) if analyze.is_filler(words, i)],
        "plan": plans.summary(),
    }


@app.get("/api/clips/<int:cid>")
def get_clip(cid):
    return J(_editor_payload(cid))


@app.patch("/api/clips/<int:cid>")
def patch_clip(cid):
    c, p, words, faces = _clip_ctx(cid)
    body = request.json or {}
    kw = {}
    for k in ("title", "description"):
        if k in body:
            kw[k] = str(body[k])[:2000]
    if "hashtags" in body:
        kw["hashtags"] = json.dumps(body["hashtags"])
    if "feedback" in body:
        kw["feedback"] = int(body["feedback"])
    if "edits" in body:
        edits = db.jload(c["edits"], {})
        new = body["edits"]
        # an auto camera plan depends on layout/aspect/boundaries, so drop a stale one; manual framing
        # (editor > Framing) is stored as crop centres and zoom, so it survives aspect and trim changes
        if "camera" not in new:
            keep = reframe.is_manual(edits.get("camera")) and "layout" not in new
            if not keep and any(k in new for k in ("layout", "aspect", "start", "end")):
                edits.pop("camera", None)
        elif new["camera"]:
            st, en = float(new.get("start", edits.get("start", c["start"]))), float(new.get("end", edits.get("end", c["end"])))
            new["camera"] = reframe.clean_manual(new["camera"], st, en) or None
        edits.update(new)
        edits = {k: v for k, v in edits.items() if v is not None}
        if "start" in new or "end" in new:  # stay inside the footage that still exists (Save space)
            a, b = worker.kept_range(p, c["start"])
            st = max(a, float(edits.get("start", c["start"])))
            en = min(b, float(edits.get("end", c["end"])))
            if en - st < 1:
                return err("That part of the video was removed to save space: only about a minute either side "
                           "of each clip is kept, so the clip can't move there.")
            edits["start"], edits["end"] = st, en
        kw["edits"] = json.dumps(edits)
    if kw:
        kw["updated_at"] = time.time()
        if "edits" in kw or "title" in kw:
            kw["render_status"] = "stale" if c["render_status"] == "done" else c["render_status"]
        db.update("clips", cid, **kw)
    return J(_editor_payload(cid))


@app.post("/api/clips/<int:cid>/render")
def render_clip(cid):
    q = (request.json or {}).get("quality", "1080p")
    worker.queue_render(cid, q)
    return J({"ok": True})


@app.get("/api/clips/<int:cid>/status")
def clip_status(cid):
    c = db.q1("SELECT render_status, render_progress, render_error FROM clips WHERE id=?", (cid,))
    return J(c)


@app.get("/api/clips/<int:cid>/download")
def download_clip(cid):
    c = db.q1("SELECT * FROM clips WHERE id=?", (cid,))
    if not c or not c["render_path"] or not os.path.exists(c["render_path"]):
        abort(404)
    name = re.sub(r"[^\w\- ]", "", c["title"] or f"clip {cid}").strip()[:60] or f"clip {cid}"
    return send_file(c["render_path"], mimetype="video/mp4", as_attachment=request.args.get("dl") == "1",
                     download_name=f"{name}.mp4", conditional=True)


@app.get("/public/clips/<int:cid>.mp4")
def public_clip(cid):
    sig = request.args.get("sig", "")
    if not hmac.compare_digest(sig, _sig(cid)):
        abort(403)
    return download_clip(cid)


def _sig(cid):
    return hmac.new(SECRET.encode(), str(cid).encode(), "sha256").hexdigest()[:24]


def public_url_for(cid):
    return f"{PUBLIC_BASE_URL}/public/clips/{cid}.mp4?sig={_sig(cid)}" if PUBLIC_BASE_URL else None


@app.get("/api/clips/<int:cid>/srt")
def clip_srt(cid):
    d = _editor_payload(cid)
    return Response(render.srt(d["out_words"]), mimetype="text/plain",
                    headers={"Content-Disposition": f"attachment; filename=clip_{cid}.srt"})


@app.get("/api/clips/<int:cid>/xml")
def clip_xml(cid):
    c, p, words, _ = _clip_ctx(cid)
    edits = db.jload(c["edits"], {})
    segs, _ = render.timeline(words, float(edits.get("start", c["start"])), float(edits.get("end", c["end"])), edits)
    try:
        src, off = worker.source_for(p, segs[0][0], segs[-1][1]) if segs else (p["file_path"], 0.0)
    except RuntimeError as e:
        return err(str(e))
    dur = ingest.probe(src)["duration"] if off else p["duration"]
    xml = render.premiere_xml(c["title"] or f"Clip {cid}", os.path.abspath(src), dur, p["fps"],
                              p["width"], p["height"], [(s - off, e - off) for s, e in segs])
    return Response(xml, mimetype="application/xml",
                    headers={"Content-Disposition": f"attachment; filename=clip_{cid}.xml"})


@app.post("/api/clips/<int:cid>/rewrite")
def rewrite(cid):
    """Regenerate title, description and hashtags."""
    d = _editor_payload(cid)
    text = " ".join(w["w"] for w in d["out_words"])
    kind = (request.json or {}).get("kind", "title, description and hashtags")
    if llm.engine_name():
        try:
            r = llm.rewrite_copy(text, kind)
            return J({"title": r.get("title"), "description": r.get("description"), "hashtags": r.get("hashtags")})
        except Exception as e:
            print("rewrite failed", e)
    words = [{"w": w["w"], "s": w["s"], "e": w["e"]} for w in d["out_words"]]
    sents = analyze.sentences(words)
    idf = analyze._idf(sents)
    kws = analyze.keywords_for(words, 0, len(words) - 1, idf)
    import random
    i0 = random.randrange(0, max(1, len(words) // 2))
    title = analyze.make_title(words, i0, len(words) - 1, kws)
    return J({"title": title, "description": analyze.make_description(words, 0, len(words) - 1, title),
              "hashtags": analyze.make_hashtags(kws, [])})


@app.get("/api/broll/preview")
def broll_preview():
    kw = request.args.get("keyword", "").strip()[:40]
    orient = {"9:16": "portrait", "1:1": "square", "16:9": "landscape"}.get(request.args.get("aspect"), "portrait")
    if not kw:
        return err("keyword required")
    if not plans.current_plan()["broll"]:
        return err("AI B-roll is a Pro feature. Upgrade on the Plans page.", 402)
    path, source = broll.fetch(kw, os.path.join(db.DATA_DIR, "broll"), orient)
    return J({"url": "/media/broll/" + os.path.basename(path), "source": source})


@app.get("/media/broll/<name>")
def broll_media(name):
    return send_from_directory(os.path.join(db.DATA_DIR, "broll"), secure_filename(name), mimetype="video/mp4",
                               conditional=True)


# ------------------------------------------------------------------ brand kits
def _kit_out(k):
    k = dict(k)
    k["settings"] = dict(captions.DEFAULT_BRAND, **db.jload(k["settings"], {}))
    k["logo"] = f"/api/brand-kits/{k['id']}/logo?v={int(os.path.getmtime(k['logo_path']))}" \
        if k.get("logo_path") and os.path.exists(k["logo_path"]) else None
    k.pop("logo_path", None)
    return k


@app.get("/api/brand-kits")
def kits():
    return J([_kit_out(k) for k in db.q("SELECT * FROM brand_kits ORDER BY is_default DESC, id")])


@app.post("/api/brand-kits")
def add_kit():
    limit = plans.current_plan()["brand_kits"]
    n = db.q1("SELECT COUNT(*) n FROM brand_kits")["n"]
    if n >= limit:
        return err(f"Your plan includes {limit} brand template{'s' if limit > 1 else ''}. Upgrade for more.", 402)
    body = request.json or {}
    kid = db.insert("brand_kits", name=body.get("name", "New template")[:60],
                    settings=json.dumps(dict(captions.DEFAULT_BRAND, **body.get("settings", {}))),
                    created_at=time.time())
    return J(_kit_out(db.q1("SELECT * FROM brand_kits WHERE id=?", (kid,))), 201)


@app.patch("/api/brand-kits/<int:kid>")
def patch_kit(kid):
    k = db.q1("SELECT * FROM brand_kits WHERE id=?", (kid,))
    if not k:
        abort(404)
    body = request.json or {}
    kw = {}
    if "name" in body:
        kw["name"] = body["name"][:60]
    if "settings" in body:
        s = db.jload(k["settings"], {})
        s.update(body["settings"])
        kw["settings"] = json.dumps(s)
    if body.get("is_default"):
        db.conn().execute("UPDATE brand_kits SET is_default=0")
        kw["is_default"] = 1
    db.update("brand_kits", kid, **kw)
    db.conn().execute("UPDATE clips SET render_status='stale' WHERE render_status='done'")
    db.conn().commit()
    return J(_kit_out(db.q1("SELECT * FROM brand_kits WHERE id=?", (kid,))))


@app.delete("/api/brand-kits/<int:kid>")
def del_kit(kid):
    if db.q1("SELECT COUNT(*) n FROM brand_kits")["n"] <= 1:
        return err("Keep at least one brand template.")
    db.delete("brand_kits", kid)
    if not db.q1("SELECT 1 FROM brand_kits WHERE is_default=1"):
        db.conn().execute("UPDATE brand_kits SET is_default=1 WHERE id=(SELECT MIN(id) FROM brand_kits)")
        db.conn().commit()
    return J({"ok": True})


@app.post("/api/brand-kits/<int:kid>/logo")
def kit_logo(kid):
    f = request.files.get("logo")
    if not f:
        return err("No file")
    ext = os.path.splitext(secure_filename(f.filename))[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        return err("Logo must be PNG, JPG or WEBP")
    d = os.path.join(db.DATA_DIR, "brand")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"logo_{kid}.png")
    from PIL import Image
    Image.open(f.stream).convert("RGBA").save(path)
    db.update("brand_kits", kid, logo_path=path)
    return J(_kit_out(db.q1("SELECT * FROM brand_kits WHERE id=?", (kid,))))


@app.delete("/api/brand-kits/<int:kid>/logo")
def kit_logo_del(kid):
    db.update("brand_kits", kid, logo_path=None)
    return J({"ok": True})


@app.get("/api/brand-kits/<int:kid>/logo")
def kit_logo_get(kid):
    k = db.q1("SELECT logo_path FROM brand_kits WHERE id=?", (kid,))
    if not k or not k["logo_path"]:
        abort(404)
    return send_file(k["logo_path"], mimetype="image/png")


# ------------------------------------------------------------------ social
@app.get("/api/social/accounts")
def accounts():
    rows = db.q("SELECT id, platform, display_name, credentials, created_at FROM social_accounts ORDER BY platform")
    for r in rows:  # never send tokens to the page; just say when a sign-in runs out
        c = db.jload(r.pop("credentials"), {})
        r["expires_at"] = c.get("expires_at") if r["platform"] == "linkedin" else None
    return J(rows)


# Connect button: the engine opens the platform sign-in (through the sign-in helper, social.AUTH_URL) in the
# user's browser. The helper sends the tokens back to /oauth/done on this engine, tagged with a one-time nonce.
CONNECTS = {}  # nonce -> {platform, created, status: waiting|choose|done|error, accounts, error, saved}
CONNECT_TTL = 15 * 60
_ID_KEYS = ("channel_id", "open_id", "page_id", "ig_user_id", "author_urn")


def _save_account(platform, acct):
    """Add a connected account, or update it if the same account was connected before (a reconnect)."""
    creds = acct["credentials"]
    key = next((k for k in _ID_KEYS if creds.get(k)), None)
    for row in db.q("SELECT * FROM social_accounts WHERE platform=?", (platform,)):
        old = db.jload(row["credentials"], {})
        if (key and old.get(key) == creds[key]) or (not key and row["display_name"] == acct["display_name"]):
            db.update("social_accounts", row["id"], credentials=json.dumps(creds), display_name=acct["display_name"])
            return row["id"]
    return db.insert("social_accounts", platform=platform, display_name=acct["display_name"],
                     credentials=json.dumps(creds), created_at=time.time())


def _connect(nonce):
    for k in [k for k, v in CONNECTS.items() if v["created"] < time.time() - CONNECT_TTL]:
        CONNECTS.pop(k, None)
    return CONNECTS.get(nonce or "")


@app.get("/api/social/signin-status")
def signin_status():
    """Which platforms the sign-in helper has app keys for."""
    try:
        import requests
        return J(requests.get(f"{social.AUTH_URL}/status", timeout=8).json())
    except Exception:
        return J({"ready": {}, "error": "Couldn't reach the sign-in service. Check your internet connection."})


@app.post("/api/social/connect")
def connect_start():
    plat = (request.json or {}).get("platform")
    if plat not in social.CONNECTABLE:
        return err("This platform has no sign-in button.")
    port = request.host.rsplit(":", 1)[1] if ":" in request.host else "80"
    nonce = secrets.token_urlsafe(24)
    CONNECTS[nonce] = {"platform": plat, "created": time.time(), "status": "waiting"}
    url = f"{social.AUTH_URL}/start/{plat}?port={port}&nonce={nonce}"
    if not os.environ.get("VORBIX_NO_BROWSER"):  # set in tests
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    return J({"nonce": nonce, "url": url})


@app.get("/oauth/done")
def oauth_done():
    return Response(OAUTH_DONE_PAGE, mimetype="text/html")


@app.post("/api/social/oauth-result")
def oauth_result():
    body = request.json or {}
    c = _connect(body.get("nonce"))
    if not c or c["status"] != "waiting":
        return err("This sign-in has expired or was already used. Click Connect again in Vorbix Clipper.", 410)
    if body.get("error"):
        c.update(status="error", error=str(body["error"])[:500])
        return J({"status": "error", "error": c["error"]})
    try:
        data = json.loads(base64.urlsafe_b64decode(body["data"] + "=" * (-len(body["data"]) % 4)))
        accts = [{"display_name": str(a["display_name"])[:120], "credentials": dict(a["credentials"])}
                 for a in data["accounts"]]
        if data["platform"] != c["platform"] or not accts:
            raise ValueError("wrong platform or no accounts")
    except Exception:
        c.update(status="error", error="The sign-in reply couldn't be read. Try connecting again.")
        return J({"status": "error", "error": c["error"]})
    if len(accts) == 1:
        _save_account(c["platform"], accts[0])
        c.update(status="done", saved=[accts[0]["display_name"]])
    else:
        c.update(status="choose", accounts=accts)
    return J({"status": c["status"], "platform": social.PLATFORMS[c["platform"]]})


@app.get("/api/social/connect/<nonce>")
def connect_status(nonce):
    c = _connect(nonce)
    if not c:
        return J({"status": "expired"})
    return J({"status": c["status"], "error": c.get("error"), "saved": c.get("saved", []),
              "choices": [a["display_name"] for a in c.get("accounts", [])]})


@app.post("/api/social/connect/<nonce>/choose")
def connect_choose(nonce):
    c = _connect(nonce)
    if not c or c["status"] != "choose":
        return err("This sign-in has expired. Click Connect again.", 410)
    picks = [i for i in (request.json or {}).get("indexes", []) if isinstance(i, int) and 0 <= i < len(c["accounts"])]
    if not picks:
        return err("Pick at least one account.")
    for i in picks:
        _save_account(c["platform"], c["accounts"][i])
    c.update(status="done", saved=[c["accounts"][i]["display_name"] for i in picks], accounts=[])
    return J({"ok": True})


@app.delete("/api/social/connect/<nonce>")
def connect_cancel(nonce):
    CONNECTS.pop(nonce, None)
    return J({"ok": True})


OAUTH_DONE_PAGE = """<!doctype html><meta charset="utf-8"><title>Vorbix Clipper</title>
<style>body{font:16px/1.5 system-ui,sans-serif;background:#0b1020;color:#e6e9f5;display:grid;place-items:center;
min-height:90vh;margin:0}.c{max-width:520px;padding:32px;border-radius:16px;background:rgba(255,255,255,.05);
border:1px solid rgba(255,255,255,.1);text-align:center}h1{margin:0 0 8px;font-size:24px}</style>
<div class="c"><h1 id="h">Finishing sign-in...</h1><p id="p"></p></div>
<script>
const f = new URLSearchParams(location.hash.slice(1));
history.replaceState(null, "", location.pathname);  // keep tokens out of the address bar and history
const show = (h, p) => { document.getElementById("h").textContent = h; document.getElementById("p").textContent = p; };
fetch("/api/social/oauth-result", { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ nonce: f.get("nonce"), data: f.get("data"), error: f.get("error") }) })
  .then((r) => r.json()).then((r) => {
    if (r.status === "done") show("Connected", "You can close this tab and go back to Vorbix Clipper.");
    else if (r.status === "choose") show("Almost done", "Go back to Vorbix Clipper and pick which accounts to add.");
    else show("Sign-in didn't finish", r.error || "Go back to Vorbix Clipper and try again.");
  }).catch(() => show("Sign-in didn't finish", "Vorbix Clipper isn't running. Open it and click Connect again."));
</script>"""


@app.post("/api/social/accounts")
def add_account():
    body = request.json or {}
    plat = body.get("platform")
    if plat not in social.PLATFORMS:
        return err("Unknown platform")
    creds = body.get("credentials") or {}
    missing = [k for k in social.MANUAL[plat] if not creds.get(k)]
    if missing:
        return err("Missing: " + ", ".join(missing))
    aid = db.insert("social_accounts", platform=plat, display_name=body.get("display_name") or social.PLATFORMS[plat],
                    credentials=json.dumps(creds), created_at=time.time())
    return J({"id": aid}, 201)


@app.delete("/api/social/accounts/<int:aid>")
def del_account(aid):
    db.conn().execute("DELETE FROM posts WHERE account_id=? AND status='scheduled'", (aid,))
    db.delete("social_accounts", aid)
    return J({"ok": True})


@app.get("/api/posts")
def list_posts():
    rows = db.q("""SELECT po.*, c.title clip_title, c.project_id, a.display_name account_name
                   FROM posts po LEFT JOIN clips c ON c.id=po.clip_id
                   LEFT JOIN social_accounts a ON a.id=po.account_id ORDER BY po.scheduled_at DESC""")
    for r in rows:
        r["result"] = db.jload(r["result"], None)
    return J(rows)


@app.post("/api/posts")
def add_posts():
    if not plans.current_plan()["scheduler"]:
        return err("Posting and scheduling start on the Starter plan.", 402)
    body = request.json or {}
    cid = int(body["clip_id"])
    when = float(body.get("scheduled_at") or time.time())
    ids = []
    for aid in body.get("account_ids", []):
        a = db.q1("SELECT * FROM social_accounts WHERE id=?", (aid,))
        if not a:
            continue
        ids.append(db.insert("posts", clip_id=cid, account_id=aid, platform=a["platform"],
                             caption=body.get("caption", ""), title=(body.get("title") or "").strip()[:100] or None,
                             scheduled_at=when, status="scheduled",
                             created_at=time.time()))
    if not ids:
        return err("Pick at least one connected account.")
    worker.queue_render(cid)  # have the file ready before the slot
    return J({"ids": ids}, 201)


@app.delete("/api/posts/<int:post_id>")
def del_post(post_id):
    db.delete("posts", post_id)
    return J({"ok": True})


@app.post("/api/posts/<int:post_id>/retry")
def retry_post(post_id):
    db.update("posts", post_id, status="scheduled", scheduled_at=time.time(), result=None)
    return J({"ok": True})


# ------------------------------------------------------------------ video editor
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}


def _edit_sources(tl):
    """Footage info the editor page needs for every project a timeline (or the library) uses."""
    out = {}
    for pid in sorted({v["project_id"] for v in tl.get("video", [])}):
        info = _library_project(pid)
        if info:
            out[str(pid)] = info
    return out


def _library_project(pid):
    p = db.q1("SELECT * FROM projects WHERE id=?", (pid,))
    ranges = worker.edit_ranges(pid)
    if not p or not ranges:
        return None
    pieces = db.jload(p["options"], {}).get("footage")
    media = ([{"a": w["a"], "b": w["b"], "url": f"/api/projects/{pid}/proxy?w={k}"} for k, w in enumerate(pieces)]
             if pieces else [{"a": 0.0, "b": float(p["duration"]), "url": f"/api/projects/{pid}/proxy"}])
    return {"id": pid, "title": p["title"] or f"Video {pid}", "duration": p["duration"], "w": p["width"],
            "h": p["height"], "thumb": f"/api/projects/{pid}/thumb" if p["thumb_path"] else None,
            "media": media, "trimmed": bool(pieces), "edit_only": bool(db.jload(p["options"], {}).get("edit_only")),
            "loudness": worker.loudness_of(pid)}


def _asset_len(aid):
    a = db.q1("SELECT duration FROM assets WHERE id=?", (aid,))
    return a and a["duration"]


def _edit_out(e):
    e = dict(e)
    e["timeline"] = db.jload(e["timeline"], {})
    e["duration"] = editor.duration(e["timeline"])
    e["has_render"] = bool(e["render_path"] and os.path.exists(e["render_path"]) and e["render_status"] == "done")
    e.pop("render_path", None)
    return e


@app.get("/api/edits")
def list_edits():
    rows = [_edit_out(e) for e in db.q("SELECT * FROM edits ORDER BY updated_at DESC")]
    for e in rows:
        first = (e["timeline"].get("video") or [None])[0]
        e["thumb"] = f"/api/projects/{first['project_id']}/thumb" if first else None
        e.pop("timeline")
    return J(rows)


@app.post("/api/edits")
def create_edit():
    body = request.json or {}
    pid, title, aspect = body.get("project_id"), body.get("title"), "16:9"
    tl = {"aspect": aspect, "fit": "fit", "video": [], "text": [], "audio": []}
    if body.get("clip_id"):
        c = db.q1("SELECT * FROM clips WHERE id=?", (int(body["clip_id"]),))
        if not c:
            return err("That clip no longer exists.")
        e = db.jload(c["edits"], {})
        pid, title = c["project_id"], title or c["title"]
        aspect = e.get("aspect") or "9:16"
        tl = editor.initial(pid, float(e.get("start", c["start"])), float(e.get("end", c["end"])), aspect)
    elif pid:
        ranges = worker.edit_ranges(int(pid))
        if not ranges:
            return err("That video isn't ready to edit.")
        p = db.q1("SELECT title FROM projects WHERE id=?", (int(pid),))
        title = title or p["title"]
        tl["video"] = [{"id": editor._id(), "project_id": int(pid), "s": a, "e": b, "volume": 1.0} for a, b in ranges]
    tl = editor.clean(tl, worker.edit_ranges, _asset_len)
    eid = db.insert("edits", title=(title or "Untitled edit")[:120], timeline=editor.dumps(tl), created_at=time.time(),
                    updated_at=time.time())
    return J({"id": eid}, 201)


@app.get("/api/edits/<int:eid>")
def get_edit(eid):
    e = db.q1("SELECT * FROM edits WHERE id=?", (eid,))
    if not e:
        abort(404)
    out = _edit_out(e)
    out["sources"] = _edit_sources(out["timeline"])
    return J(out)


@app.patch("/api/edits/<int:eid>")
def patch_edit(eid):
    e = db.q1("SELECT * FROM edits WHERE id=?", (eid,))
    if not e:
        abort(404)
    body = request.json or {}
    kw = {"updated_at": time.time()}
    if "title" in body:
        kw["title"] = str(body["title"] or "Untitled edit")[:120]
    if "timeline" in body:
        tl = editor.clean(body["timeline"], worker.edit_ranges, _asset_len)
        kw["timeline"] = editor.dumps(tl)
        if e["render_status"] == "done":
            kw["render_status"] = "stale"
    db.update("edits", eid, **kw)
    out = _edit_out(db.q1("SELECT * FROM edits WHERE id=?", (eid,)))
    out["sources"] = _edit_sources(out["timeline"])
    return J(out)


@app.delete("/api/edits/<int:eid>")
def delete_edit(eid):
    e = db.q1("SELECT * FROM edits WHERE id=?", (eid,))
    if e:
        db.delete("edits", eid)
        import shutil
        shutil.rmtree(os.path.join(db.DATA_DIR, "edits", str(eid)), ignore_errors=True)
    return J({"ok": True})


@app.post("/api/edits/<int:eid>/render")
def render_edit(eid):
    if not db.q1("SELECT id FROM edits WHERE id=?", (eid,)):
        abort(404)
    worker.queue_edit_render(eid, (request.json or {}).get("quality", "1080p"))
    return J({"ok": True})


@app.get("/api/edits/<int:eid>/status")
def edit_status(eid):
    e = db.q1("SELECT * FROM edits WHERE id=?", (eid,))
    if not e:
        abort(404)
    out = _edit_out(e)
    return J({k: out[k] for k in ("render_status", "render_progress", "render_error", "has_render")})


@app.get("/api/edits/<int:eid>/download")
def download_edit(eid):
    e = db.q1("SELECT * FROM edits WHERE id=?", (eid,))
    if not e or not e["render_path"] or not os.path.exists(e["render_path"]):
        abort(404)
    name = re.sub(r"[^\w\- ]", "", e["title"] or f"edit {eid}").strip()[:60] or f"edit {eid}"
    return send_file(e["render_path"], mimetype="video/mp4", as_attachment=request.args.get("dl") == "1",
                     download_name=f"{name}.mp4", conditional=True)


@app.get("/api/projects/<int:pid>/frame")
def project_frame(pid):
    f = worker.frame_jpg(pid, request.args.get("w", 0, type=int), request.args.get("t", 0, type=float))
    if not f:
        abort(404)
    return send_file(f, mimetype="image/jpeg", max_age=86400)


@app.get("/api/projects/<int:pid>/peaks")
def project_peaks(pid):
    f = worker.peaks_file(pid, request.args.get("w", 0, type=int))
    if not f:
        return J({"pending": True}, 202)
    return send_file(f, mimetype="application/octet-stream", max_age=86400)


@app.get("/api/projects/<int:pid>/words")
def project_words(pid):
    s, e = request.args.get("s", 0, type=float), request.args.get("e", 1e9, type=float)
    return J([w for w in worker.transcript_words(pid) if w["e"] > s and w["s"] < e])


@app.post("/api/editor/captions")
def editor_captions():
    """Captions placed on a (possibly unsaved) timeline, so the preview shows exactly what the export burns in."""
    tl = editor.clean((request.json or {}).get("timeline"), worker.edit_ranges, _asset_len)
    return J(editor.caption_words(tl, worker.transcript_words))


@app.get("/api/editor/library")
def editor_library():
    vids = []
    for p in db.q("SELECT id FROM projects WHERE status='done' ORDER BY created_at DESC"):
        info = _library_project(p["id"])
        if not info:
            continue
        info["clips"] = [{"id": c["id"], "title": c["title"], "start": float(db.jload(c["edits"], {}).get("start", c["start"])),
                          "end": float(db.jload(c["edits"], {}).get("end", c["end"]))}
                         for c in db.q("SELECT * FROM clips WHERE project_id=? ORDER BY start", (p["id"],))]
        vids.append(info)
    music = db.q("SELECT id, name, duration FROM assets WHERE kind='audio' ORDER BY created_at DESC")
    for m in music:
        m["url"] = f"/api/assets/{m['id']}/file"
    return J({"videos": vids, "music": music})


@app.post("/api/assets")
def upload_asset():
    f = request.files.get("file")
    if not f:
        return err("Choose an audio file.")
    ext = os.path.splitext(secure_filename(f.filename))[1].lower()
    if ext not in AUDIO_EXT:
        return err("That isn't an audio file this editor can use (MP3, WAV, M4A, AAC, OGG, FLAC or Opus).")
    d = os.path.join(db.DATA_DIR, "assets")
    os.makedirs(d, exist_ok=True)
    aid = db.insert("assets", kind="audio", name=os.path.splitext(f.filename)[0][:120], path="", created_at=time.time())
    path = os.path.join(d, f"{aid}{ext}")
    f.save(path)
    try:
        import subprocess
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    path], capture_output=True, text=True, timeout=60).stdout.strip() or 0)
    except Exception:
        dur = 0
    if dur <= 0:
        db.delete("assets", aid)
        os.remove(path)
        return err("That audio file couldn't be read.")
    db.update("assets", aid, path=path, duration=dur)
    return J({"id": aid, "name": os.path.splitext(f.filename)[0][:120], "duration": dur,
              "url": f"/api/assets/{aid}/file"}, 201)


@app.get("/api/assets/<int:aid>/file")
def asset_file(aid):
    a = db.q1("SELECT path FROM assets WHERE id=?", (aid,))
    if not a or not os.path.exists(a["path"]):
        abort(404)
    return send_file(a["path"], conditional=True)


@app.delete("/api/assets/<int:aid>")
def delete_asset(aid):
    a = db.q1("SELECT path FROM assets WHERE id=?", (aid,))
    if a:
        db.delete("assets", aid)
        try:
            os.remove(a["path"])
        except OSError:
            pass
    return J({"ok": True})


# ------------------------------------------------------------------ boot
db.init()
PIPE = worker.PipelineWorker()


def start_background():
    localai.on_boot()
    updates.start(os.environ.get("VORBIX_VERSION"))  # desktop app only: ping notification links on new versions
    PIPE.start()
    social.Scheduler(worker.ensure_render, public_url_for).start()


def main():
    start_background()
    port = int(os.environ.get("PORT", 8080))
    print(f"Vorbix Clipper running on http://localhost:{port}", flush=True)
    app.run(host=os.environ.get("HOST", "0.0.0.0"), port=port, threaded=True)


if __name__ == "__main__":
    main()
