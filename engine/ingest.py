"""Video intake: links (YouTube, Twitch, Vimeo, Google Drive, Dropbox, Zoom, Rumble, Facebook, LinkedIn, X,
Loom, Riverside, Frame.io, StreamYard, Kick, direct mp4) and local uploads. Produces a browser-friendly proxy,
a thumbnail and 16 kHz mono audio for transcription."""
import json
import os
import re
import shutil
import subprocess
import urllib.parse

import requests

SUPPORTED_SOURCES = [
    ("YouTube", r"(youtube\.com|youtu\.be)"), ("Google Drive", r"drive\.google\.com"),
    ("Vimeo", r"vimeo\.com"), ("Zoom", r"zoom\.us"), ("Rumble", r"rumble\.com"), ("Twitch", r"twitch\.tv"),
    ("Facebook", r"(facebook\.com|fb\.watch)"), ("LinkedIn", r"linkedin\.com"), ("X", r"(twitter\.com|x\.com)"),
    ("Dropbox", r"dropbox\.com"), ("Riverside", r"riverside\.fm"), ("Loom", r"loom\.com"),
    ("Frame.io", r"(frame\.io|f\.io)"), ("StreamYard", r"streamyard\.com"), ("Kick", r"kick\.com"),
]
DIRECT_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")


class IngestError(Exception):
    pass


def detect_source(url):
    for name, pat in SUPPORTED_SOURCES:
        if re.search(pat, url, re.I):
            return name
    path = urllib.parse.urlparse(url).path.lower()
    if path.endswith(DIRECT_EXT):
        return "Video URL"
    return None


def _run(cmd, **kw):
    p = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if p.returncode != 0:
        raise IngestError((p.stderr or p.stdout)[-1500:])
    return p.stdout


def _direct_url(url, source):
    """Rewrite share links into direct-download links where the service allows it."""
    if source == "Google Drive":
        m = re.search(r"/d/([\w-]+)", url) or re.search(r"[?&]id=([\w-]+)", url)
        if m:
            return f"https://drive.usercontent.google.com/download?id={m.group(1)}&export=download&confirm=t"
    if source == "Dropbox":
        u = urllib.parse.urlparse(url)
        qs = dict(urllib.parse.parse_qsl(u.query))
        qs["dl"] = "1"
        return urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(qs)))
    return None


def _ytdlp_cmd():
    import sys
    if getattr(sys, "frozen", False):  # desktop app: the bundled exe runs yt-dlp itself (see desktop_entry.py)
        return [sys.executable, "--yt-dlp"]
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except Exception:
        return None


def _http_download(url, dest, progress_cb=None):
    with requests.get(url, stream=True, timeout=60, allow_redirects=True) as r:
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "text/html" in ctype:
            raise IngestError("That link returned a web page, not a video file. Make sure it is public.")
        total = int(r.headers.get("content-length") or 0)
        got = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                got += len(chunk)
                if progress_cb and total:
                    progress_cb(got / total)
    return dest


def _progress_fraction(vals):
    """0..1 from yt-dlp's progress fields: bytes when the total is known, else fragments (HLS streams such as
    Twitch VODs report fragment index/count)."""
    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    got, total, est, fi, fc = (num(v) for v in (vals + [None] * 5)[:5])
    if fi and fc:
        return min(1.0, fi / fc)
    if got and (total or est):
        return min(1.0, got / (total or est))
    return None


def download(url, workdir, progress_cb=None, section=None):
    """Download a link to workdir. Returns (path, title, offset).

    `section` is an optional (start, end) in seconds. For yt-dlp sources only that part is downloaded, so a
    17-hour stream with a 30-minute timeframe doesn't pull the whole VOD. `offset` is the source time that the
    downloaded file's t=0 corresponds to (0 when the whole video was fetched)."""
    source = detect_source(url)
    if not source:
        raise IngestError("Unsupported link. Paste a YouTube, Twitch, Vimeo, Google Drive, Dropbox, Zoom, Rumble, "
                          "Facebook, LinkedIn, X, Loom, Riverside, Frame.io, StreamYard, Kick or public .mp4 link.")
    os.makedirs(workdir, exist_ok=True)
    whole = not (section and section[1] > section[0])
    for f in os.listdir(workdir):
        # stale output from an earlier attempt goes; a whole-video partial download (.part/.ytdl) stays, so yt-dlp
        # resumes it after a restart instead of starting a multi-GB download again. Section downloads go through
        # ffmpeg, which can't resume, so their partials go too.
        if f.startswith("source.") and not (whole and f.endswith((".part", ".ytdl"))):
            try:
                os.remove(os.path.join(workdir, f))
            except OSError:
                pass
    direct = _direct_url(url, source)
    if source == "Video URL" or direct:
        dest = os.path.join(workdir, "source.mp4")
        try:
            _http_download(direct or url, dest, progress_cb)
            return dest, os.path.basename(urllib.parse.urlparse(url).path) or source, 0.0
        except IngestError:
            if not _ytdlp_cmd():
                raise
    ytdlp = _ytdlp_cmd()
    if not ytdlp:
        raise IngestError(f"{source} links need yt-dlp on the server (pip install yt-dlp). "
                          "Or download the video and upload the file.")
    out_tmpl = os.path.join(workdir, "source.%(ext)s")
    cmd = ytdlp + ["--no-playlist", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "--merge-output-format", "mp4",
                   "-o", out_tmpl, "--print-json", "--no-simulate", "--continue",
                   # one machine-readable progress line per update, so the UI can move past "2%"
                   "--progress", "--newline", "--progress-template",
                   "download:VXPROG %(progress.downloaded_bytes)s %(progress.total_bytes)s "
                   "%(progress.total_bytes_estimate)s %(progress.fragment_index)s %(progress.fragment_count)s"]
    offset = 0.0
    if not whole:
        offset = float(section[0])
        cmd += ["--download-sections", f"*{section[0]:.3f}-{section[1]:.3f}"]
    p = subprocess.Popen(cmd + [url], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace")
    title, tail, last = source, [], -1.0
    for line in p.stdout:
        line = line.strip()
        if line.startswith("VXPROG "):
            frac = _progress_fraction(line.split()[1:])
            if frac is not None and progress_cb and frac - last >= 0.005:
                last = frac
                progress_cb(frac)
            continue
        if line.startswith("{"):
            try:
                title = json.loads(line).get("title") or title
            except Exception:
                pass
            continue
        if line:
            tail = (tail + [line])[-12:]
    if p.wait() != 0:
        raise IngestError("Couldn't fetch the video. Check it's public or unlisted. " + "\n".join(tail)[-600:])
    for f in os.listdir(workdir):
        if f.startswith("source.") and not f.endswith((".part", ".ytdl")):
            return os.path.join(workdir, f), title, offset
    raise IngestError("Download finished but no file was produced.")


def probe(path, require_audio=True):
    out = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
    info = json.loads(out)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if not v:
        raise IngestError("No video stream found in that file.")
    if not a and require_audio:
        raise IngestError("This video has no audio track, so there is nothing to transcribe.")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = abs(int(sd["rotation"]))
    w, h = int(v["width"]), int(v["height"])
    if rot in (90, 270):
        w, h = h, w
    return {"duration": float(info["format"].get("duration") or v.get("duration") or 0), "width": w, "height": h,
            "fps": fps or 30.0}


def run_ffmpeg(cmd, duration=None, progress_cb=None):
    """Run ffmpeg, reporting the fraction done (from -progress output) when a duration is known."""
    if not (duration and progress_cb):
        return _run(cmd)
    cmd = cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    import threading
    err = []
    t = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
    t.start()
    for line in proc.stdout:
        if line.startswith("out_time_us="):
            try:
                progress_cb(min(1.0, max(0.0, int(line.split("=")[1]) / 1e6 / duration)))
            except ValueError:
                pass
    proc.wait()
    t.join(5)
    if proc.returncode != 0:
        raise IngestError(("".join(err))[-1500:])


def loudness(path, duration, windows=10, length=20.0):
    """Approximate integrated loudness (LUFS) of a video's audio from evenly spaced samples. None if silent/unknown."""
    import math
    if not duration or duration <= 0:
        return None
    n = 1 if duration <= length * 2 else windows
    starts = [0.0] if n == 1 else [duration * (k + 0.5) / n - length / 2 for k in range(n)]
    energies = []
    for s in starts:
        try:
            r = subprocess.run(["ffmpeg", "-nostats", "-ss", f"{max(0.0, s):.2f}", "-t", f"{length}", "-i", path,
                                "-map", "0:a:0", "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                               capture_output=True, text=True, timeout=120)
        except Exception:
            continue
        m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
        if m and float(m[-1]) > -70:
            energies.append(10 ** (float(m[-1]) / 10))
    if not energies:
        return None
    return round(10 * math.log10(sum(energies) / len(energies)), 1)


def make_proxy(src, dest, height=720, duration=None, progress_cb=None):
    """720p H.264 with a keyframe every second: fast, reliable seeking in the browser editor.
    On an NVIDIA GPU the whole chain (decode, scale, encode) runs on the GPU; otherwise on the CPU."""
    from engine import gpu
    # capped at 30 fps: 60 fps streams otherwise double the encode time and halve the keyframe interval
    # quality 26: a preview only (exports read the source), and GPU encoders spend more bits than x264 at a given level
    tail = gpu.h264(26) + ["-g", "30", "-keyint_min", "30", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                           dest]
    attempts = gpu.decode_attempts("fps='min(30,source_fps)'", height)
    for k, (pre, vf) in enumerate(attempts):
        try:
            run_ffmpeg(["ffmpeg", "-y", "-v", "error"] + pre + ["-i", src, "-vf", vf] + tail, duration, progress_cb)
            return dest
        except IngestError:
            if k == len(attempts) - 1:
                raise
            print("hardware decode failed for the proxy; retrying with CPU decode")
    return dest


def make_thumb(src, dest, t):
    _run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", src, "-frames:v", "1", "-vf", "scale=480:-2", dest])
    return dest


def extract_audio(src, dest, start=None, end=None):
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if start is not None:
        cmd += ["-ss", str(start)]
    if end is not None:
        cmd += ["-to", str(end)]
    cmd += ["-i", src, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", dest]
    _run(cmd)
    return dest
