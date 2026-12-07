"""Chat replay as a clip signal: when a moment lands, chat spikes a few seconds later.

Sources, in order:
  - a chat log uploaded with the project (TwitchDownloader JSON, yt-dlp rechat / live_chat JSON, or plain text
    lines like "[1:02:03] name: message")
  - chat subtitles yt-dlp can fetch for the link (YouTube stream VODs expose live_chat; most sites expose none)

Everything is reduced to message times (seconds from the start of the source video) and text.
"""
import json
import os
import re
import subprocess

import numpy as np

# chat shorthand for "that was a moment"; matched as whole tokens, case-insensitive
HYPE_TOKENS = {
    "kekw", "lul", "lulw", "omegalul", "lmao", "lmfao", "lol", "pog", "poggers", "pogchamp", "pogu", "w", "ww",
    "www", "l", "gg", "clip", "clipit", "insane", "bruh", "omg", "wtf", "dead", "monkas", "pepelaugh", "icant",
    "kappa", "sheesh", "hahaha", "hahahaha", "xd", "nooo", "noway", "😂", "🤣", "💀", "😭", "🔥", "😱", "😳",
}
HYPE_PHRASES = ("clip it", "clip that", "no way", "let's go", "lets go", "oh my god")


def _hype(text):
    t = text.lower()
    toks = re.findall(r"[\w']+|[^\w\s]", t)
    return any(x in HYPE_TOKENS for x in toks) or any(p in t for p in HYPE_PHRASES)


def _ts(s):
    parts = [float(p) for p in s.split(":")]
    v = 0.0
    for p in parts:
        v = v * 60 + p
    return v


def parse(path):
    """Return [(t_seconds, text)] sorted by time, from any supported chat file."""
    raw = open(path, encoding="utf-8", errors="ignore").read()
    out = []
    data = None
    try:
        data = json.loads(raw)
    except ValueError:
        pass
    if data is not None:
        comments = data.get("comments") if isinstance(data, dict) else data
        if isinstance(comments, dict):  # GraphQL shape: {"edges": [{"node": {...}}]}
            comments = [e.get("node", e) for e in comments.get("edges", [])]
        for c in comments or []:
            if not isinstance(c, dict):
                continue
            c = c.get("node", c)
            t = c.get("content_offset_seconds", c.get("contentOffsetSeconds"))
            if t is None:
                continue
            msg = c.get("message") or {}
            body = msg.get("body") if isinstance(msg, dict) else str(msg)
            if not body and isinstance(msg, dict):
                body = "".join(f.get("text", "") for f in msg.get("fragments") or [])
            out.append((float(t), body or ""))
    else:
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("{"):  # yt-dlp YouTube live_chat: one JSON object per line
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                r = o.get("replayChatItemAction") or {}
                t = r.get("videoOffsetTimeMsec")
                for a in r.get("actions") or []:
                    item = (a.get("addChatItemAction") or {}).get("item") or {}
                    m = item.get("liveChatTextMessageRenderer")
                    if m and t is not None:
                        text = "".join(x.get("text") or " ".join((x.get("emoji") or {}).get("shortcuts") or [])
                                       for x in (m.get("message") or {}).get("runs") or [])
                        out.append((int(t) / 1000.0, text))
                continue
            m = re.match(r"^\[?(\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)\]?\s*,?\s*(.*)$", line)
            if m:
                body = m.group(2)
                body = body.split(":", 1)[1] if re.match(r"^[\w.\-]{2,30}:", body) else body
                out.append((_ts(m.group(1)), body.strip()))
    out.sort(key=lambda x: x[0])
    return out


def fetch(url, workdir, ytdlp_cmd):
    """Ask yt-dlp for chat subtitles. Returns a file path or None (most sources have none)."""
    if not ytdlp_cmd:
        return None
    tmpl = os.path.join(workdir, "chat.%(ext)s")
    try:
        subprocess.run(ytdlp_cmd + ["--skip-download", "--write-subs", "--sub-langs", "live_chat,rechat",
                                    "--no-playlist", "-o", tmpl, url],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    except Exception:
        return None
    for f in sorted(os.listdir(workdir)):
        if f.startswith("chat.") and (f.endswith(".json") or f.endswith(".json3")):
            return os.path.join(workdir, f)
    return None


def profile(messages, offset=0.0, duration=None):
    """Per-second chat activity on the project's local timeline (source time minus `offset`).
    rate: messages/s smoothed over 5 s. base: rolling 2-minute median of that (floor 0.2/s), so a spike is
    measured against how busy this chat usually is at that point in the stream."""
    from scipy.ndimage import median_filter, uniform_filter1d
    ts = [t - offset for t, _ in messages if t - offset >= 0 and (duration is None or t - offset <= duration)]
    if len(ts) < 30:
        return None
    n = int(max(ts)) + 2 if duration is None else int(duration) + 2
    counts = np.zeros(n, np.float32)
    hype = np.zeros(n, np.float32)
    for t, text in messages:
        k = int(t - offset)
        if 0 <= k < n:
            counts[k] += 1
            if _hype(text):
                hype[k] += 1
    rate = uniform_filter1d(counts, 5)
    base = np.maximum(median_filter(rate, size=121, mode="nearest"), 0.2)
    return {"step": 1.0, "rate": rate.round(3).tolist(), "base": base.round(3).tolist(),
            "hype": hype.tolist(), "messages": len(ts)}


def window_score(prof, start, end):
    """0..1 for how hard chat reacted to [start, end]. Chat lags the moment, so the window looked at runs from
    the clip start to 12 s past its end. Returns (score, peak_ratio)."""
    if not prof:
        return 0.0, 0.0
    a = max(0, int(start))
    b = min(len(prof["rate"]), int(end + 12) + 1)
    if b <= a:
        return 0.0, 0.0
    rate = np.array(prof["rate"][a:b])
    base = np.array(prof["base"][a:b])
    ratios = np.where(rate >= 0.5, rate / base, 0.0)  # a jump from 0.1 to 0.4 msg/s is not a reaction
    ratio = float(ratios.max())
    msgs = float(rate.sum())
    hype_share = float(np.sum(prof["hype"][a:b])) / msgs if msgs > 0 else 0.0
    # random chatter peaks around 2x its median over a minute; a real reaction is several times that
    score = max(0.0, min(1.0, (ratio - 2.5) / 4.0)) * (0.7 + 0.3 * min(1.0, hype_share * 2))
    return round(score, 3), round(ratio, 2)
