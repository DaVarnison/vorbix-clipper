"""Animated caption styles and ASS subtitle generation (rendered by libass inside ffmpeg).

The same style table is sent to the browser so the editor preview matches the export."""
import re

FONT_FAMILIES = {
    "Montserrat": "Montserrat", "Anton": "Anton", "Poppins": "Poppins", "Inter": "Inter",
    "Archivo Black": "Archivo Black",
}

CAPTION_STYLES = {
    "karaoke": {"label": "Karaoke", "font": "Montserrat", "weight": 900, "size": 74, "upper": False, "words": 3,
                "color": "#FFFFFF", "highlight": "#22E36B", "outline": "#000000", "outline_w": 5, "shadow": 2,
                "anim": "highlight", "box": False},
    "bold_pop": {"label": "Bold Pop", "font": "Anton", "weight": 400, "size": 92, "upper": True, "words": 2,
                 "color": "#FFFFFF", "highlight": "#FFE11A", "outline": "#000000", "outline_w": 6, "shadow": 3,
                 "anim": "pop", "box": False},
    "highlight_box": {"label": "Highlight Box", "font": "Poppins", "weight": 700, "size": 70, "upper": False,
                      "words": 3, "color": "#FFFFFF", "highlight": "#7C3AED", "outline": "#000000", "outline_w": 4,
                      "shadow": 0, "anim": "box", "box": False},
    "neon": {"label": "Neon", "font": "Archivo Black", "weight": 400, "size": 72, "upper": True, "words": 2,
             "color": "#E0FFFF", "highlight": "#FF3CF2", "outline": "#00D5FF", "outline_w": 3, "shadow": 0,
             "anim": "glow", "box": False},
    "bounce": {"label": "Bounce", "font": "Poppins", "weight": 700, "size": 80, "upper": True, "words": 3,
               "color": "#FFFFFF", "highlight": "#FF7A1A", "outline": "#000000", "outline_w": 5, "shadow": 2,
               "anim": "reveal", "box": False},
    "minimal": {"label": "Minimal", "font": "Inter", "weight": 700, "size": 56, "upper": False, "words": 6,
                "color": "#FFFFFF", "highlight": "#FFFFFF", "outline": "#000000", "outline_w": 3, "shadow": 1,
                "anim": "none", "box": False},
    "classic": {"label": "Classic Subtitle", "font": "Inter", "weight": 700, "size": 52, "upper": False,
                "words": 7, "color": "#FFFFFF", "highlight": "#FFFFFF", "outline": "#000000", "outline_w": 0,
                "shadow": 0, "anim": "none", "box": True},
}

DEFAULT_BRAND = {
    "captions_enabled": True, "caption_style": "karaoke", "font": None, "color": None, "highlight": None,
    "caption_y": 72, "caption_scale": 1.0, "emoji": True, "keyword_highlight": True, "keyword_color": "#FFE11A",
    "layout": "auto", "aspect": "9:16", "logo_pos": "top-right", "logo_size": 14, "logo_opacity": 90,
    "headline": True, "headline_bg": "#FFFFFF", "headline_color": "#111111", "headline_secs": 3.0,
    "brand_color": "#6D28D9", "remove_fillers": False, "remove_silences": False, "broll": False,
}


def merged_style(brand, overrides=None):
    b = dict(DEFAULT_BRAND)
    b.update({k: v for k, v in (brand or {}).items() if v is not None})
    if overrides:
        b.update({k: v for k, v in overrides.items() if v is not None})
    st = dict(CAPTION_STYLES.get(b["caption_style"], CAPTION_STYLES["karaoke"]))
    if b.get("font"):
        st["font"] = b["font"]
    if b.get("color"):
        st["color"] = b["color"]
    if b.get("highlight"):
        st["highlight"] = b["highlight"]
    st["size"] = st["size"] * float(b.get("caption_scale") or 1)
    return b, st


def ass_color(hex_, alpha=0):
    h = hex_.lstrip("#")
    r, g, bl = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{bl}{g}{r}".upper()


def ts(t):
    t = max(0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def chunk(words, per_line):
    """Group timed words into caption cards."""
    groups, cur = [], []
    for i, w in enumerate(words):
        if cur and (len(cur) >= per_line or w["s"] - words[cur[-1]]["e"] > 0.6 or
                    sum(len(words[j]["w"]) for j in cur) > per_line * 7):
            groups.append(cur)
            cur = []
        cur.append(i)
        if re.search(r"[.!?,;:]$", w["w"]) and len(cur) >= max(1, per_line - 1):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def _esc(t):
    return t.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def build_ass(words, brand, W, H, keyword_set=frozenset(), overrides=None):
    """words: [{w, s, e, kw(bool)}] already on the output timeline."""
    b, st = merged_style(brand, overrides)
    if not b["captions_enabled"] or not words:
        return None
    scale = W / 1080.0
    size = int(st["size"] * scale)
    y = int(H * b["caption_y"] / 100)
    border_style = 3 if st["box"] else 1
    back = ass_color("#000000", 0x60) if st["box"] else ass_color("#000000", 0x80)
    hdr = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{st['font']},{size},{ass_color(st['color'])},{ass_color(st['highlight'])},{ass_color(st['outline'])},{back},{-1 if st['weight'] >= 600 else 0},0,0,0,100,100,0,0,{border_style},{max(0, st['outline_w']) * scale if not st['box'] else 8 * scale:.1f},{st['shadow'] * scale:.1f},5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    hl = ass_color(st["highlight"])
    base = ass_color(st["color"])
    kwc = ass_color(b.get("keyword_color") or "#FFE11A")
    pos = f"\\an5\\pos({W // 2},{y})"
    for g in chunk(words, st["words"]):
        g_start, g_end = words[g[0]]["s"], words[g[-1]]["e"]
        # next group start caps the end, so cards never overlap
        texts = []
        for j in g:
            t = words[j]["w"]
            texts.append(_esc(t.upper() if st["upper"] else t))
        if st["anim"] == "none":
            lines.append(f"Dialogue: 0,{ts(g_start)},{ts(g_end + 0.05)},Cap,,0,0,0,,{{{pos}}}" +
                         " ".join(_kw(texts[k], words[j].get("kw") and b["keyword_highlight"], kwc, base)
                                  for k, j in enumerate(g)))
            continue
        for k, j in enumerate(g):
            s = words[j]["s"] if k else g_start
            e = words[g[k + 1]]["s"] if k + 1 < len(g) else g_end + 0.05
            if e <= s:
                continue
            parts = []
            for m, jj in enumerate(g):
                txt = texts[m]
                is_kw = words[jj].get("kw") and b["keyword_highlight"]
                if st["anim"] == "reveal" and m > k:
                    parts.append(f"{{\\alpha&HFF&}}{txt}{{\\alpha&H00&}}")
                    continue
                if m == k:
                    if st["anim"] == "highlight":
                        parts.append(f"{{\\c{hl}}}{txt}{{\\c{base}}}")
                    elif st["anim"] in ("pop", "reveal"):
                        parts.append(f"{{\\c{hl}\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}}{txt}"
                                     f"{{\\c{base}\\fscx100\\fscy100}}")
                    elif st["anim"] == "box":
                        bw = max(6, int(14 * scale))
                        parts.append(f"{{\\3c{hl}\\bord{bw}}}{txt}{{\\3c{ass_color(st['outline'])}"
                                     f"\\bord{st['outline_w'] * scale:.1f}}}")
                    elif st["anim"] == "glow":
                        parts.append(f"{{\\c{hl}\\3c{hl}\\blur4}}{txt}{{\\c{base}\\3c{ass_color(st['outline'])}"
                                     f"\\blur1}}")
                else:
                    parts.append(_kw(txt, is_kw, kwc, base))
            blur = "\\blur1" if st["anim"] == "glow" else ""
            lines.append(f"Dialogue: 0,{ts(s)},{ts(e)},Cap,,0,0,0,,{{{pos}{blur}}}" + " ".join(parts))
    return hdr + "\n".join(lines) + "\n"


def _kw(txt, is_kw, kwc, base):
    return f"{{\\c{kwc}}}{txt}{{\\c{base}}}" if is_kw else txt


def build_headline_ass(text, brand, W, H, secs):
    if not text:
        return ""
    b, _ = merged_style(brand)
    size = int(52 * W / 1080)
    y = int(H * 0.14)
    lines = _wrap(text, 24)
    body = "\\N".join(_esc(l) for l in lines[:3])
    return (f"Style: Head,Poppins,{size},{ass_color(b['headline_color'])},{ass_color(b['headline_color'])},"
            f"{ass_color(b['headline_bg'])},{ass_color(b['headline_bg'])},-1,0,0,0,100,100,0,0,3,{int(18 * W / 1080)},0,5,60,60,0,1",
            f"Dialogue: 1,{ts(0)},{ts(secs)},Head,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fad(150,250)}}{body}")


def _wrap(text, n):
    out, cur = [], ""
    for w in text.split():
        if len(cur) + len(w) + 1 > n and cur:
            out.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        out.append(cur)
    return out
