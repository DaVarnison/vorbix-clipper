"""Auto Reframe: face detection, active-speaker estimation and a camera plan for vertical/square crops.

Faces are found with OpenCV's bundled Haar cascades (frontal + profile). The active speaker is estimated from
mouth-region motion: for each tracked face we measure frame-to-frame change in the lower third of the face box
at 10 fps. The face with the most mouth motion in a window is treated as the speaker. The camera holds steady and
cuts between speakers (no wobbly panning), and switches to a split layout when two people are both on screen.
"""
import subprocess

import cv2
import numpy as np

W, H = 384, 216  # analysis resolution (16:9); other aspect ratios are letterboxed proportionally
FPS = 10
DETECT_EVERY = 5  # run the detector at 2 fps, measure motion at 10 fps



def _cascade(names):
    """Find a cascade file: VORBIX_FACE_CASCADE, OpenCV's bundled data, then scikit-image's copy."""
    import glob
    import os
    if not hasattr(cv2, "CascadeClassifier"):  # OpenCV 5 removed it; callers fall back to scikit-image
        return None
    dirs = [getattr(getattr(cv2, "data", None), "haarcascades", "") or "", "/usr/share/opencv4/haarcascades/",
            "/usr/share/opencv/haarcascades/"]
    try:
        import skimage
        dirs.append(os.path.join(os.path.dirname(skimage.__file__), "data") + "/")
    except Exception:
        pass
    env = os.environ.get("VORBIX_FACE_CASCADE")
    cands = ([env] if env else []) + [d + n for d in dirs for n in names]
    for c in cands:
        if c and glob.glob(c):
            cc = cv2.CascadeClassifier(c)
            if not cc.empty():
                return cc
    return None


_front = _cascade(["haarcascade_frontalface_default.xml", "lbpcascade_frontalface_opencv.xml",
                   "lbpcascade_frontalface.xml"])
_profile = _cascade(["haarcascade_profileface.xml", "lbpcascade_profileface.xml"])
_sk = None
if _front is None:  # OpenCV 5 wheels ship without cascade files; scikit-image bundles an LBP face cascade
    try:
        from skimage import data as _skdata
        from skimage.feature import Cascade as _SkCascade
        _sk = _SkCascade(_skdata.lbp_frontal_face_cascade_filename())
    except Exception:
        _sk = None


def _frames(path, t0, t1, w, h):
    cmd = ["ffmpeg", "-v", "error", "-ss", str(t0), "-to", str(t1), "-i", path,
           "-vf", f"fps={FPS},scale={w}:{h},format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size = w * h
    i = 0
    while True:
        buf = p.stdout.read(size)
        if len(buf) < size:
            break
        yield t0 + i / FPS, np.frombuffer(buf, np.uint8).reshape(h, w)
        i += 1
    p.wait()


def _detect(gray):
    if _front is None:
        if _sk is None:
            return []
        faces = [(d["c"], d["r"], d["width"], d["height"]) for d in
                 _sk.detect_multi_scale(img=gray, scale_factor=1.2, step_ratio=1, min_size=(20, 20),
                                        max_size=(gray.shape[0], gray.shape[0]), min_neighbor_number=3)]
    else:
        faces = list(_front.detectMultiScale(gray, 1.1, 4, minSize=(18, 18)))
    if len(faces) < 2 and _profile is not None:
        for (x, y, w, h) in _profile.detectMultiScale(gray, 1.1, 5, minSize=(18, 18)):
            faces.append((x, y, w, h))
        flipped = cv2.flip(gray, 1)
        for (x, y, w, h) in _profile.detectMultiScale(flipped, 1.1, 5, minSize=(18, 18)):
            faces.append((gray.shape[1] - x - w, y, w, h))
    # non-max suppression
    faces.sort(key=lambda f: -f[2] * f[3])
    keep = []
    for f in faces:
        cx = f[0] + f[2] / 2
        if all(abs(cx - (k[0] + k[2] / 2)) > max(f[2], k[2]) * 0.6 for k in keep):
            keep.append(f)
    return keep[:4]


def _live_regions(motion, frames):
    """Boxes of the parts of the frame that keep changing (gameplay, a facecam) as opposed to a static stream
    overlay. Returns [[x0, y0, x1, y1, area_fraction], ...] normalised, largest first."""
    if frames < 10:
        return []
    h, w = motion.shape
    live = ((motion / frames) > 1.6).astype(np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    live = cv2.morphologyEx(live, cv2.MORPH_CLOSE, k)
    live = cv2.morphologyEx(live, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(live, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if area >= 0.004 * w * h:
            out.append([round(float(x) / w, 4), round(float(y) / h, 4), round(float(x + bw) / w, 4),
                        round(float(y + bh) / h, 4), round(float(area) / (w * h), 4)])
    return sorted(out, key=lambda r: -r[4])[:6]


def letterboxed(g):
    """True if the frame shows cinematic letterbox bars: a run of uniform pure-black rows in both the top and the
    bottom third (games switch to this for cutscenes). Only the middle 60% of each row is read, and a row counts
    as black when 96% of it is near-black, so a facecam or overlay poking into it doesn't matter; night scenes
    have texture and noise, so they rarely produce long runs of such rows."""
    h, w = g.shape
    mid = g[:, int(w * 0.2):int(w * 0.8)]
    black = (mid < 14).mean(axis=1) >= 0.96
    need = max(2, int(h * 0.04))

    def longest(rows):
        best = run = 0
        for b in rows:
            run = run + 1 if b else 0
            best = max(best, run)
        return best

    return longest(black[: h // 3]) >= need and longest(black[2 * h // 3:]) >= need


def analyze_range(path, t0, t1, src_w, src_h):
    """Return samples at 2 fps: [{t, faces:[{x,y,w,h,talk}]}] with coordinates normalised to 0..1, plus one
    summary entry {t, faces: [], live: [...]} describing which screen regions move (see _live_regions)."""
    w = W
    h = max(64, int(round(W * src_h / src_w / 2)) * 2)
    samples = []
    prev = None
    boxes = []
    talk_acc = []
    motion = np.zeros((h, w), np.float32)
    mean = np.zeros((h, w), np.float32)
    nmot = 0
    lb = nlb = 0
    for k, (t, g) in enumerate(_frames(path, t0, t1, w, h)):
        if k % DETECT_EVERY == 0:
            nlb += 1
            lb += letterboxed(g)
            if boxes:
                samples.append({"t": round(t - DETECT_EVERY / FPS / 2, 2), "faces": [
                    {"x": round((b[0] + b[2] / 2) / w, 4), "y": round((b[1] + b[3] / 2) / h, 4),
                     "w": round(b[2] / w, 4), "h": round(b[3] / h, 4), "talk": round(float(a), 3)}
                    for b, a in zip(boxes, talk_acc)]})
            elif k:
                samples.append({"t": round(t - DETECT_EVERY / FPS / 2, 2), "faces": []})
            boxes = _detect(g)
            talk_acc = [0.0] * len(boxes)
        mean += g
        if prev is not None:
            motion += cv2.absdiff(g, prev).astype(np.float32)
            nmot += 1
            for j, (x, y, bw, bh) in enumerate(boxes):
                my0, my1 = int(y + bh * 0.62), int(min(h, y + bh * 1.05))
                mx0, mx1 = int(x + bw * 0.2), int(x + bw * 0.8)
                if my1 > my0 and mx1 > mx0:
                    d = cv2.absdiff(g[my0:my1, mx0:mx1], prev[my0:my1, mx0:mx1])
                    talk_acc[j] += float(d.mean())
        prev = g
    # a facecam sits next to (often touching) the gameplay window; mask it so the gameplay box stays separate
    cams = []
    anchored = anchored_faces(samples)
    if anchored and nmot:
        mean /= nmot + 1
        for f in anchored:
            cams.append(_cam_window(mean, f))
    for f in anchored:
        x0, x1 = int((f["x"] - f["w"] * 1.4) * w), int((f["x"] + f["w"] * 1.4) * w)
        y0, y1 = int((f["y"] - f["h"] * 1.2) * h), int((f["y"] + f["h"] * 1.0) * h)
        motion[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = 0
    regions = _live_regions(motion, nmot)
    if regions:
        samples.append({"t": round(t0, 2), "faces": [], "live": regions, "cams": cams,
                        "letterbox": round(lb / max(1, nlb), 3)})
    return samples


def _cam_window(mean, f):
    """Find the border of the window a webcam face sits in, from the strongest straight edges around the face on
    the time-averaged frame (overlay and window borders stay sharp there; moving content blurs out). Each side
    falls back to a face-proportional margin when no clear edge is found. Returns normalised [x0, y0, x1, y1]."""
    h, w = mean.shape
    fx, fy, fw, fh = f["x"] * w, f["y"] * h, f["w"] * w, f["h"] * h
    gy = np.abs(cv2.Sobel(mean, cv2.CV_32F, 0, 1, ksize=3))
    gx = np.abs(cv2.Sobel(mean, cv2.CV_32F, 1, 0, ksize=3))

    def strongest(profile, lo, hi, default):
        lo, hi = max(0, int(lo)), min(len(profile), int(hi))
        if hi - lo < 3:
            return default
        seg = profile[lo:hi]
        k = int(np.argmax(seg))
        # a window border is a long, sharp line: well above the typical edge strength in the search band
        return lo + k if seg[k] > 2.5 * (np.median(seg) + 1.0) else default

    xa, xb = int(max(0, fx - fw)), int(min(w, fx + fw))
    ya, yb = int(max(0, fy - fh * 0.8)), int(min(h, fy + fh * 0.8))
    rows = gy[:, xa:xb].mean(axis=1)
    cols = gx[ya:yb, :].mean(axis=0)
    top = strongest(rows, fy - fh * 2.2, fy - fh * 0.6, fy - fh * 1.6)
    bottom = strongest(rows, fy + fh * 0.45, fy + fh * 2.2, fy + fh * 1.6)
    left = strongest(cols, fx - fw * 3.5, fx - fw * 0.6, fx - fw * 2.2)
    right = strongest(cols, fx + fw * 0.6, fx + fw * 3.5, fx + fw * 2.2)
    # step just inside the border line
    return [round(min(1.0, max(0.0, (left + 2) / w)), 4), round(min(1.0, max(0.0, (top + 2) / h)), 4),
            round(min(1.0, max(0.0, (right - 1) / w)), 4), round(min(1.0, max(0.0, (bottom - 1) / h)), 4)]


def anchored_faces(samples, min_presence=0.6):
    """Faces that stay put for most of the window: a facecam or a fixed camera. Gameplay characters and
    people walking through frame move and come and go, so they don't qualify."""
    fs = [s for s in samples if "live" not in s]
    if len(fs) < 6:
        return []
    cells = {}
    for s in fs:
        for f in s["faces"]:
            cells.setdefault((round(f["x"] / 0.05), round(f["y"] / 0.05)), []).append(f)
    out = []
    for key, group in sorted(cells.items(), key=lambda kv: -len(kv[1])):
        # pull in detections from neighbouring cells (a face on a cell edge splits across two)
        near = [f for s in fs for f in s["faces"]
                if abs(f["x"] - np.median([g["x"] for g in group])) < 0.04
                and abs(f["y"] - np.median([g["y"] for g in group])) < 0.04]
        if len(near) < min_presence * len(fs):
            continue
        xs, ys = [f["x"] for f in near], [f["y"] for f in near]
        if np.std(xs) > 0.02 or np.std(ys) > 0.02:
            continue
        cand = {"x": float(np.median(xs)), "y": float(np.median(ys)),
                "w": float(np.median([f["w"] for f in near])), "h": float(np.median([f["h"] for f in near])),
                "presence": round(min(1.0, len(near) / len(fs)), 3)}
        if all(abs(cand["x"] - o["x"]) > 0.05 or abs(cand["y"] - o["y"]) > 0.05 for o in out):
            out.append(cand)
    return out


def _tracks(samples):
    """Group detections into left-to-right identities by horizontal position."""
    xs = sorted(f["x"] for s in samples if "live" not in s for f in s["faces"])
    if not xs:
        return []
    centers = [xs[0]]
    for x in xs[1:]:
        if x - centers[-1] > 0.18:
            centers.append(x)
        else:
            centers[-1] = (centers[-1] + x) / 2
    return centers


def is_gameplay(samples, t1, genre=""):
    """True for game footage: the genre says so, or (when the genre was left on auto-detect) most of the frame
    keeps moving in most of the video's clips, which talking-head video doesn't do. Judged on the whole video,
    since a menu or a quiet cutscene in one clip barely moves."""
    g = (genre or "").strip().lower()
    if g:
        return g == "gaming"
    big = [bool(s["live"]) and s["live"][0][4] >= 0.35 for s in samples if "live" in s]
    return len(big) > 0 and sum(big) >= 0.5 * len(big)


def _game_centre(samples, t1):
    """Horizontal centre of the gameplay: the middle of the moving region when it's big (a game window that
    doesn't fill the screen), else the middle of the frame. The player character is nearly always centred."""
    lives = [s for s in samples if "live" in s and s["t"] <= t1]
    if lives:
        regions = max(lives, key=lambda s: s["t"])["live"]
        if regions and regions[0][4] >= 0.3:
            return round((regions[0][0] + regions[0][2]) / 2, 4)
    return 0.5


def plan_camera(samples, t0, t1, aspect="9:16", layout="auto", src_aspect=16 / 9, genre=""):
    """Build shots for [t0,t1] in source time.
    Each shot: {t0,t1,layout:'fill'|'fit'|'split', x: crop centre (0..1), x2: second face for split}.
    Gameplay is framed like creators do it: the facecam stacked on top of the middle of the game, or just the
    middle of the game held steady when there's no facecam, never following in-game faces around."""
    st = stream_layout(samples, t0, t1, aspect, src_aspect)
    if st and layout in ("auto", "split", "stream"):
        return [dict(st, t0=t0, t1=t1)]
    if st and layout == "fill":  # hold on the gameplay instead of jumping between in-game faces
        return [{"t0": t0, "t1": t1, "layout": "fill", "x": st["x"], "x2": None}]
    if layout in ("auto", "fill") and is_gameplay(samples, t1, genre):
        return [{"t0": t0, "t1": t1, "layout": "fill", "x": _game_centre(samples, t1), "x2": None}]
    win = [s for s in samples if t0 - 0.5 <= s["t"] <= t1 + 0.5 and "live" not in s]
    centers = _tracks(win)
    if layout == "fit" or not centers:
        lay = "fit" if layout in ("fit", "auto") else "fill"
        return [{"t0": t0, "t1": t1, "layout": lay, "x": 0.5, "x2": None}]

    def track_of(x):
        return min(range(len(centers)), key=lambda i: abs(centers[i] - x))

    step = 1.5
    shots = []
    t = t0
    cur = None
    while t < t1 - 0.05:
        te = min(t1, t + step)
        ss = [s for s in win if t - 0.25 <= s["t"] < te + 0.25]
        talk = [0.0] * len(centers)
        seen = [0] * len(centers)
        ypos = [[] for _ in centers]
        xpos = [[] for _ in centers]
        hpos = [[] for _ in centers]
        for s in ss:
            for f in s["faces"]:
                k = track_of(f["x"])
                talk[k] += f["talk"]
                seen[k] += 1
                xpos[k].append(f["x"])
                ypos[k].append(f["y"])
                hpos[k].append(f["h"])
        present = [i for i in range(len(centers)) if seen[i] >= max(1, len(ss) * 0.4)]
        extra = {}
        if not present:
            lay, x, x2 = ("fill", cur["x"], None) if cur else ("fit", 0.5, None)
        elif layout in ("split", "auto") and len(present) >= 2 and aspect == "9:16" and \
                (layout == "split" or _both_talk(talk, present)):
            a, b = sorted(present, key=lambda i: -seen[i])[:2]
            a, b = sorted([a, b], key=lambda i: centers[i])
            lay, x, x2 = "split", float(np.median(xpos[a])), float(np.median(xpos[b]))
            extra = {"y": round(float(np.median(ypos[a])), 4), "y2": round(float(np.median(ypos[b])), 4),
                     "fh": round(float(np.median(hpos[a] + hpos[b])), 4)}
        else:
            spk = max(present, key=lambda i: talk[i] / max(1, seen[i]))
            # hysteresis: keep the current subject unless the new one is clearly louder
            if cur and cur["layout"] == "fill":
                ck = track_of(cur["x"])
                if ck in present and talk[spk] / max(1, seen[spk]) < 1.35 * talk[ck] / max(1, seen[ck]):
                    spk = ck
            lay, x, x2 = "fill", float(np.median(xpos[spk])), None
        if cur and cur["layout"] == lay and abs(cur["x"] - x) < 0.06 and \
                (x2 is None or (cur["x2"] and abs(cur["x2"] - x2) < 0.06)):
            cur["t1"] = te
        else:
            cur = dict({"t0": t, "t1": te, "layout": lay, "x": round(x, 4), "x2": round(x2, 4) if x2 else None},
                       **extra)
            shots.append(cur)
        t = te
    # merge very short shots into neighbours
    merged = []
    for s in shots:
        if merged and s["t1"] - s["t0"] < 1.4:
            merged[-1]["t1"] = s["t1"]
        else:
            merged.append(s)
    if layout == "fill":
        for s in merged:
            if s["layout"] == "split":
                s["layout"], s["x2"] = "fill", None
    return merged


STREAM_TOP = 0.4  # share of the vertical frame given to the facecam


def stream_layout(samples, t0, t1, aspect="9:16", src_aspect=16 / 9):
    """Detect a streamer layout: a small face anchored near an edge (the facecam) plus a large moving region
    that doesn't contain it (the gameplay). Returns a 'stream' shot with crop rects [x0, y0, x1, y1]
    (normalised source coordinates) sized for the output panels, or None."""
    if aspect not in ("9:16", "1:1"):
        return None
    win = [s for s in samples if t0 - 0.5 <= s["t"] <= t1 + 0.5 and "live" not in s]
    def corner_cams(fs):
        return [f for f in fs if f["h"] < 0.22 and (f["x"] < 0.33 or f["x"] > 0.67 or f["y"] < 0.3 or f["y"] > 0.7)]
    cams = corner_cams(anchored_faces(win))
    if not cams:
        # the streamer looks away or leans out of shot for part of the clip: a face that sits in the same corner
        # spot a quarter of the time is still the facecam (in-game faces don't hold still in a corner)
        cams = corner_cams(anchored_faces(win, min_presence=0.25))
    lives = [s for s in samples if "live" in s and s["t"] <= t1]
    if not cams or not lives:
        return None
    cam = max(cams, key=lambda f: f["presence"])
    regions = max(lives, key=lambda s: s["t"])["live"]
    # the facecam was masked out before the regions were found, so the largest one is the gameplay (its box may
    # still enclose the cam when the cam overlaps the gameplay window's corner, as on most overlays)
    game = next((r for r in regions if r[4] >= 0.15), None)
    if not game:
        return None
    # the gameplay box is measured per clip on purpose: a cutscene's letterbox bars don't move, so a clip's own
    # box crops them out, where a video-wide box would keep them
    out_ar = {"9:16": 9 / 16, "1:1": 1.0}[aspect]
    top_ar = out_ar / STREAM_TOP  # width/height of each output panel
    bot_ar = out_ar / (1 - STREAM_TOP)

    def rect(cx, cy, nh, ar, bounds=(0.0, 0.0, 1.0, 1.0)):
        nw = nh * ar / src_aspect
        bx0, by0, bx1, by1 = bounds
        nw, nh = min(nw, bx1 - bx0), min(nh, by1 - by0)
        if nw * src_aspect / nh > ar + 1e-6:  # bounds clipped the height: shrink the width to keep the aspect
            nw = nh * ar / src_aspect
        else:
            nh = nw * src_aspect / ar
        x0 = min(max(bx0, cx - nw / 2), bx1 - nw)
        y0 = min(max(by0, cy - nh / 2), by1 - nh)
        return [round(x0, 4), round(y0, 4), round(x0 + nw, 4), round(y0 + nh, 4)]

    summary = max(lives, key=lambda s: s["t"])
    box = next((b for b in summary.get("cams") or []
                if b[0] <= cam["x"] <= b[2] and b[1] <= cam["y"] <= b[3]), None)
    if box and (box[2] - box[0]) > cam["w"] * 1.2 and (box[3] - box[1]) > cam["h"] * 1.2:
        # crop inside the detected cam window: as large as fits, centred on the face
        cam_rect = rect(cam["x"], cam["y"] + cam["h"] * 0.15, box[3] - box[1], top_ar, tuple(box))
    else:
        cam_rect = rect(cam["x"], cam["y"] + cam["h"] * 0.15, cam["h"] * 1.95, top_ar)
    gx0, gy0, gx1, gy1 = game[:4]
    game_rect = rect((gx0 + gx1) / 2, (gy0 + gy1) / 2, gy1 - gy0, bot_ar, (gx0, gy0, gx1, gy1))
    return {"layout": "stream", "x": round((gx0 + gx1) / 2, 4), "x2": None, "cam": cam_rect, "game": game_rect,
            "top": STREAM_TOP}


def _both_talk(talk, present):
    vals = sorted((talk[i] for i in present), reverse=True)
    return len(vals) >= 2 and vals[1] > 0.55 * vals[0] and vals[0] > 0


def crop_x(center, src_w, src_h, out_aspect):
    """Left edge (pixels) of a crop of the given aspect centred on `center` (0..1), clamped to frame."""
    ch = src_h
    cw = int(round(ch * out_aspect / 2)) * 2
    cw = min(cw, src_w)
    x = int(center * src_w - cw / 2)
    return max(0, min(src_w - cw, x)), cw, ch


# ---------------------------------------------------------------- manual framing (editor > Framing)
# A manual shot is {"t0", "t1", "layout": "frame", "panels": [{"x", "y", "h"}, ...], "top": 0.5}: one panel fills the
# frame, two are stacked (top panel gets `top` of the height). x, y are the crop centre and h the crop height, all
# normalised to the source, so the framing survives aspect-ratio changes. Shared by the renderer and the API; the
# browser preview (static/player.js) mirrors frame_rect.
MAX_MANUAL_SHOTS = 24


def frame_rect(panel, panel_aspect, src_aspect):
    """[x0, y0, x1, y1] (normalised source) for a panel whose output is panel_aspect (w/h) wide."""
    h = max(0.05, min(1.0, float(panel.get("h", 1.0))))
    w = h * panel_aspect / src_aspect
    if w > 1.0:
        w = 1.0
        h = w * src_aspect / panel_aspect
    x0 = min(max(0.0, float(panel.get("x", 0.5)) - w / 2), 1.0 - w)
    y0 = min(max(0.0, float(panel.get("y", 0.5)) - h / 2), 1.0 - h)
    return [x0, y0, x0 + w, y0 + h]


def panel_aspects(shot, out_aspect):
    """Output aspect (w/h) of each panel of a manual shot, top to bottom, and the top panel's share of the height."""
    if len(shot.get("panels") or []) < 2:
        return [out_aspect], 1.0
    top = min(0.75, max(0.25, float(shot.get("top", 0.5))))
    return [out_aspect / top, out_aspect / (1 - top)], top


def is_manual(shots):
    return bool(shots) and all(s.get("layout") == "frame" for s in shots)


def clean_manual(shots, start, end):
    """Validate manual shots from the editor and make them cover [start, end] exactly, in order."""
    out = []
    for s in sorted(shots or [], key=lambda s: float(s.get("t0", 0)))[:MAX_MANUAL_SHOTS]:
        panels = [{"x": round(min(1.0, max(0.0, float(p.get("x", 0.5)))), 4),
                   "y": round(min(1.0, max(0.0, float(p.get("y", 0.5)))), 4),
                   "h": round(min(1.0, max(0.05, float(p.get("h", 1.0)))), 4)} for p in (s.get("panels") or [])[:2]]
        if not panels:
            continue
        out.append({"t0": float(s.get("t0", start)), "t1": float(s.get("t1", end)), "layout": "frame",
                    "panels": panels, "top": round(min(0.75, max(0.25, float(s.get("top", 0.5)))), 3)})
    out = [s for s in out if s["t1"] > start and s["t0"] < end] or out[:1]
    if not out:
        return []
    for a, b in zip(out, out[1:]):
        a["t1"] = b["t0"]
    out[0]["t0"], out[-1]["t1"] = start, end
    return [s for s in out if s["t1"] - s["t0"] > 0.05] or [dict(out[0], t0=start, t1=end)]
