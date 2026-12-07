"""AI B-roll: pick spots in a clip's transcript, find matching footage, and cache it.

Sources, in order:
  Pexels stock video  - PEXELS_API_KEY (free key at pexels.com/api)
  Generated graphic   - offline fallback: an animated keyword card rendered with ffmpeg, so the feature still
                        works without a key. (Generative AI video/images are not available offline.)
"""
import hashlib
import os
import re
import subprocess

import requests
import threading

_locks = {}
_glock = threading.Lock()


def _lock(path):
    with _glock:
        return _locks.setdefault(path, threading.Lock())

from engine.analyze import STOP, FILLERS, norm

FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts")
PALETTES = [("0x1d4ed8", "0x9333ea"), ("0x0f766e", "0x22c55e"), ("0xb45309", "0xef4444"), ("0x0e7490", "0x6366f1"),
            ("0x7c2d12", "0xf59e0b"), ("0x111827", "0x2563eb")]


def plan_spots(words, i0, i1, keywords, max_spots=None):
    """Choose up to one B-roll moment per ~9 s, never in the first 3 s (the hook) or last 2 s.
    Each spot is anchored on a keyword occurrence and lasts 2-3 s."""
    if i1 <= i0:
        return []
    t0, t1 = words[i0]["s"], words[i1]["e"]
    dur = t1 - t0
    max_spots = max_spots or max(1, int(dur / 9))
    kws = [k for k in keywords if k]
    occ = []
    for i in range(i0, i1 + 1):
        n = norm(words[i]["w"])
        if n in kws and words[i]["s"] - t0 > 3 and t1 - words[i]["s"] > 2.5:
            occ.append((kws.index(n), i))
    if not occ:  # fall back to long content words
        for i in range(i0, i1 + 1):
            n = norm(words[i]["w"])
            if len(n) > 5 and n not in STOP and n not in FILLERS and words[i]["s"] - t0 > 3 and t1 - words[i]["s"] > 2.5:
                occ.append((10, i))
    occ.sort()
    spots = []
    for _, i in occ:
        s = words[i]["s"] - 0.2
        e = min(t1 - 1.0, s + 2.6)
        if any(abs(s - x["s"]) < 7 for x in spots):
            continue
        spots.append({"s": round(s, 2), "e": round(e, 2), "keyword": norm(words[i]["w"]), "enabled": True})
        if len(spots) >= max_spots:
            break
    spots.sort(key=lambda x: x["s"])
    return spots


def _cache_path(cache_dir, keyword, kind):
    h = hashlib.sha1(f"{kind}:{keyword}".encode()).hexdigest()[:12]
    return os.path.join(cache_dir, f"{kind}_{re.sub(r'\W', '', keyword)[:20]}_{h}.mp4")


def fetch(keyword, cache_dir, orientation="portrait"):
    """Return (path, source_label). Always returns something usable."""
    os.makedirs(cache_dir, exist_ok=True)
    key = os.environ.get("PEXELS_API_KEY")
    if key:
        p = _cache_path(cache_dir, keyword + orientation, "pexels")
        if os.path.exists(p):
            return p, "Pexels"
        try:
            r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key}, timeout=20,
                             params={"query": keyword, "orientation": orientation, "per_page": 5, "size": "medium"})
            r.raise_for_status()
            vids = r.json().get("videos", [])
            for v in vids:
                files = sorted([f for f in v["video_files"] if f.get("height") and f["height"] <= 1920 and
                                f.get("file_type") == "video/mp4"], key=lambda f: -f["height"])
                if files:
                    tmp = p + ".dl"
                    with requests.get(files[0]["link"], stream=True, timeout=60) as d:
                        d.raise_for_status()
                        with open(tmp, "wb") as f:
                            for c in d.iter_content(1 << 20):
                                f.write(c)
                    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp, "-t", "6", "-an", "-vf",
                                    "scale=-2:1080", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                                    "-movflags", "+faststart", p + ".tmp.mp4"], check=True)
                    os.replace(p + ".tmp.mp4", p)
                    os.remove(tmp)
                    return p, "Pexels"
        except Exception:
            pass
    return generate_card(keyword, cache_dir), "Generated"


def generate_card(keyword, cache_dir):
    """Animated gradient card with the keyword, slow zoom. 1080x1920, 6 s."""
    p = _cache_path(cache_dir, keyword, "card")
    with _lock(p):
        if os.path.exists(p):
            return p
        _make_card(keyword, p + ".tmp.mp4")
        os.replace(p + ".tmp.mp4", p)
    return p


def _make_card(keyword, p):
    a, b = PALETTES[int(hashlib.md5(keyword.encode()).hexdigest(), 16) % len(PALETTES)]
    font = os.path.join(FONT_DIR, "Anton-Regular.ttf")
    word = re.sub(r"[^\w\s'-]", "", keyword).upper()[:18] or "B-ROLL"
    fs = 220 if len(word) <= 7 else int(1500 / len(word))
    vf = (f"[0:v][1:v]blend=all_expr='A*(1-Y/H)+B*(Y/H)',"
          f"zoompan=z='min(zoom+0.0012,1.18)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30,"
          f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.15:t=fill,"
          f"drawtext=fontfile='{font}':text='{word}':fontsize={fs}:fontcolor=white:x=(w-text_w)/2:"
          f"y=(h-text_h)/2:shadowcolor=black@0.5:shadowx=6:shadowy=6:alpha='min(1,t*2)',format=yuv420p")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={a}:s=1080x1920:d=6:r=30",
                    "-f", "lavfi", "-i", f"color=c={b}:s=1080x1920:d=6:r=30", "-filter_complex", vf, "-t", "6",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-movflags", "+faststart", p],
                   check=True)
    return p
