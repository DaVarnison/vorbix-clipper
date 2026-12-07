"""Optional language-model calls for clip picking, scoring and copywriting.

Engines, in order of preference:
  ollama - a local model through Ollama (https://ollama.com), free, chosen in Settings. Local models have small
           context windows, so they don't read the whole transcript: the heuristic engine in analyze.py picks the
           clips and the model grades each one and writes its copy (see analyze.llm_grade).
  claude - ANTHROPIC_API_KEY; reads the whole transcript and proposes the clips.
  openai - OPENAI_API_KEY; same as claude.
Without any of them, the heuristic engine runs on its own."""
import json
import os
import re
import threading

import requests

import db

OLLAMA_DEFAULT_MODEL = "qwen2.5:3b"
# Suggested in Settings: small enough for 4-8 GB graphics cards. Any model Ollama has works.
OLLAMA_SUGGESTED = [
    ("qwen2.5:3b", "Qwen 2.5 3B", "1.9 GB, fast, fits 4 GB+ graphics cards"),
    ("llama3.2:3b", "Llama 3.2 3B", "2.0 GB, fast"),
    ("qwen2.5:7b", "Qwen 2.5 7B", "4.7 GB, better copy, needs 8 GB+ graphics memory to be quick"),
]


def ollama_url():
    from engine import localai
    return localai.url()


def _ollama_ready():
    """Start the app's own Ollama (engine/localai.py) if it's installed and not running yet."""
    from engine import localai
    if localai.installed():
        localai.ensure_running()


def ollama_model():
    """The model picked in Settings, or '' when local AI is off."""
    return (db.get_setting("ollama_model") or "").strip()


def engine_name():
    if ollama_model():
        return "ollama"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    if os.environ.get("OPENAI_API_KEY") and os.environ.get("VORBIX_USE_OPENAI_LLM", "1") == "1":
        return "openai"
    return None


def reads_full_transcript():
    """Claude and OpenAI pick clips from the whole transcript; a local model only grades the heuristic's picks."""
    return engine_name() in ("claude", "openai")


def complete_json(system, user, max_tokens=4000):
    eng = engine_name()
    if eng == "ollama":
        _ollama_ready()
        r = requests.post(f"{ollama_url()}/api/chat", timeout=300, json={
            "model": ollama_model(), "stream": False, "format": "json", "keep_alive": "10m",
            "options": {"temperature": 0.4, "num_ctx": 4096, "num_predict": max_tokens},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        if r.status_code == 404:
            raise RuntimeError(f"Ollama doesn't have the model {ollama_model()!r}. Download it in Settings.")
        r.raise_for_status()
        text = r.json()["message"]["content"]
    elif eng == "claude":
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=240, headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
            "content-type": "application/json"}, json={
            "model": os.environ.get("VORBIX_CLAUDE_MODEL", "claude-sonnet-5-5"), "max_tokens": max_tokens,
            "system": system, "messages": [{"role": "user", "content": user}]})
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json()["content"])
    elif eng == "openai":
        r = requests.post("https://api.openai.com/v1/chat/completions", timeout=240, headers={
            "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, json={
            "model": os.environ.get("VORBIX_OPENAI_MODEL", "gpt-4o-mini"),
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
    else:
        raise RuntimeError("no LLM configured")
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


CLIP_SYSTEM = """You are a short-form video producer. You pick the moments of a long video that will perform best
as standalone vertical clips on TikTok, YouTube Shorts and Instagram Reels.
A good clip: opens with a strong hook in the first 3 seconds, is a complete and coherent thought that makes sense
without the rest of the video, delivers clear value (insight, story, humour, emotion, surprise), and ends cleanly.
Score each clip 0-99 on four criteria: hook, flow, value, trend (relevance to topics people are talking about now).
Reply with JSON only."""


def pick_clips(sentences, target_min, target_max, max_clips, user_prompt="", genre=""):
    lines = [f"[{i}] ({s['start']:.1f}-{s['end']:.1f}s) {s['text']}" for i, s in enumerate(sentences)]
    user = f"""Transcript, one sentence per line with its index and time range:
{chr(10).join(lines)}

Find up to {max_clips} non-overlapping clips, each {target_min:.0f}-{target_max:.0f} seconds long, built from
contiguous sentences. {('Genre: ' + genre + '.') if genre else ''}
{('The creator asked for: ' + user_prompt) if user_prompt else ''}
Return {{"clips":[{{"start_idx":int,"end_idx":int,"hook":int,"flow":int,"value":int,"trend":int,
"title":"catchy title under 70 chars","description":"1-2 sentence post caption","hashtags":["#tag",...5],
"keywords":["3-6 visual nouns from the clip suitable for B-roll search"],"reason":"one line on why it works"}}]}}"""
    return complete_json(CLIP_SYSTEM, user, max_tokens=6000).get("clips", [])


GRADE_SYSTEM = """You are a short-form video editor. You grade one clip cut from a longer video or livestream and
write its post copy. You only see the transcript, which may mix the creator's voice with other voices (game
characters, guests).
Grade 0-99 and use the whole range: 20 is weak, 50 is average, 80+ is rare.
  hook: do the first sentence or two make someone stop scrolling?
  value: is it funny, surprising, emotional, useful or a good story on its own?
  trend: does it touch something people talk about online right now?
Copy rules: write like a creator titling their own clip. Base everything only on what is actually said; never
invent people, events or details. Don't use the words gamer, gaming, clip, hook, viral, moment or content.
Reply with JSON only."""


def grade_clip(transcript, genre="", user_prompt=""):
    user = f"""Clip transcript:
\"\"\"{transcript}\"\"\"
{('Genre: ' + genre + '.') if genre else ''}{(' The creator is looking for: ' + user_prompt) if user_prompt else ''}

Return {{"hook":int,"value":int,"trend":int,
"title":"short punchy title under 60 chars, may quote the best line, no hashtags",
"description":"one sentence caption that teases what happens",
"hashtags":["5 specific hashtags about the subject"],
"reason":"one short line: what makes it work, or what holds it back"}}"""
    return complete_json(GRADE_SYSTEM, user, max_tokens=400)


def warm_up():
    """Start loading the local model in the background (e.g. while a video transcribes): the first load from
    disk can take minutes, and grading waits for it otherwise."""
    if engine_name() != "ollama":
        return

    def run():
        try:
            _ollama_ready()
            requests.post(f"{ollama_url()}/api/generate", json={"model": ollama_model(), "keep_alive": "30m"},
                          timeout=900)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()


def rewrite_copy(text, kind):
    user = f"Clip transcript:\n{text}\n\nWrite a {kind}. Return {{\"title\":..., \"description\":..., \"hashtags\":[...]}}"
    return complete_json("You write scroll-stopping social copy for short videos. JSON only.", user, 800)


# ------------------------------------------------------------------ Ollama management (Settings page)
_pull = {"state": "idle", "model": None, "progress": 0.0, "error": None}


def ollama_status():
    """Is Ollama running here, which models it has, and the state of a download started from Settings."""
    from engine import localai
    if localai.installed() and not localai.managed_running():
        threading.Thread(target=localai.ensure_running, daemon=True).start()  # answers on the next poll
    out = {"url": ollama_url(), "model": ollama_model(), "running": False, "models": [],
           "suggested": [{"name": n, "label": l, "note": d} for n, l, d in OLLAMA_SUGGESTED], "pull": dict(_pull),
           "local": localai.status()}
    try:
        r = requests.get(f"{ollama_url()}/api/tags", timeout=2)
        r.raise_for_status()
        out["running"] = True
        out["models"] = sorted(m["name"] for m in r.json().get("models", []))
    except Exception:
        pass
    return out


def has_model(models, name):
    """Ollama lists 'llama3.2:latest' for a pull of 'llama3.2'."""
    return name in models or (":" not in name and f"{name}:latest" in models)


def pull_model(name):
    """Download a model through Ollama in the background, then select it; progress shows in
    ollama_status()['pull']."""
    if _pull["state"] == "downloading":
        return dict(_pull)
    _pull.update(state="downloading", model=name, progress=0.0, error=None)

    def run():
        try:
            pull_blocking(name, lambda f: _pull.update(progress=f))
            db.set_setting("ollama_model", name)  # downloaded from Settings to be used: switch to it
            _pull.update(state="done", progress=1.0)
        except Exception as e:
            _pull.update(state="failed", error=str(e)[:300])

    threading.Thread(target=run, daemon=True).start()
    return dict(_pull)


def pull_blocking(name, progress_cb=None):
    """Download a model through Ollama and wait; progress_cb gets 0..1."""
    _ollama_ready()
    with requests.post(f"{ollama_url()}/api/pull", json={"model": name, "stream": True},
                       stream=True, timeout=(5, 600)) as r:
        r.raise_for_status()
        done = {}
        for line in r.iter_lines(chunk_size=None):  # as it arrives, so the bar moves smoothly
            if not line:
                continue
            ev = json.loads(line)
            if ev.get("error"):
                raise RuntimeError(ev["error"])
            if ev.get("total"):
                done[ev.get("digest")] = (ev.get("completed", 0), ev["total"])
                got = sum(c for c, _ in done.values())
                tot = sum(t for _, t in done.values())
                if progress_cb and tot:
                    progress_cb(got / tot)
            if ev.get("status") == "success":
                return
    raise RuntimeError(f"The download of {name} stopped before it finished. Try again.")
