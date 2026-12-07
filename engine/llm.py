"""Optional language-model calls for clip picking, scoring and copywriting.
Uses ANTHROPIC_API_KEY (Claude) or OPENAI_API_KEY. Without either, the heuristic engine in analyze.py runs."""
import json
import os
import re

import requests


def engine_name():
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    if os.environ.get("OPENAI_API_KEY") and os.environ.get("VORBIX_USE_OPENAI_LLM", "1") == "1":
        return "openai"
    return None


def complete_json(system, user, max_tokens=4000):
    eng = engine_name()
    if eng == "claude":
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


def rewrite_copy(text, kind):
    user = f"Clip transcript:\n{text}\n\nWrite a {kind}. Return {{\"title\":..., \"description\":..., \"hashtags\":[...]}}"
    return complete_json("You write scroll-stopping social copy for short videos. JSON only.", user, 800)
