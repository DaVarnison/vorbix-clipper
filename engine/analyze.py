"""Clip finding and Virality Score.

The Virality Score is 0-99 and built from four parts, each 0-99:
  hook  - how strongly the first ~3 seconds grab attention
  flow  - whether the clip is a complete, coherent thought that starts and ends cleanly
  value - density of insight, story, emotion, numbers and specifics
  trend - overlap with topics people are currently talking about
Final score = 0.35*hook + 0.25*flow + 0.25*value + 0.15*trend.

With an LLM configured (see llm.py) the model proposes clips and grades them; the heuristic below still
computes flow/boundaries and is used as a fallback and a sanity check.
"""
import math
import re
from collections import Counter

FILLERS = {"um", "uh", "uhm", "umm", "erm", "er", "ah", "hmm", "mm", "mhm", "uh-huh"}
FILLER_PHRASES = [("you", "know"), ("i", "mean"), ("kind", "of"), ("sort", "of")]

CLIP_LENGTHS = {
    "auto": (30, 90), "<30s": (12, 30), "30s-60s": (30, 60), "60s-90s": (60, 90), "90s-3m": (90, 180),
    "3m-5m": (180, 300), "5m-10m": (300, 600), "10m-15m": (600, 900),
}

STOP = set("""a an the and or but so if then than that this these those there here is are was were be been being
am i you he she it we they me him her us them my your his its our their to of in on at by for with from up down
out over under again further once do does did doing have has had having just very can will would should could
not no nor only own same too s t don now also into about as what which who whom when where why how all any both
each few more most other some such like get got go going really yeah okay ok right well know think thing things
gonna wanna lot actually literally basically one two because nobody many heres here's lets let's gets
everyone everything something anything nothing someone anyone people person thats that's what's whats
theres there's dont don't didnt didn't doesnt doesn't isnt isn't wasnt wasn't cant can't wont won't
youre you're theyre they're were we're ive i've youve you've weve we've ill i'll youll you'll its it's
much more most less least even still back way ways make makes made take takes took give gives gave
want wants wanted need needs needed said says tell told ask asked put puts come comes came see saw seen
look looks feel felt keep kept start started find found good great bad better worse best worst big
little long short high low new old first last next every another other others since while until
though although however maybe probably always never often sometimes usually really honestly simple
clear whole single same different thing yes okay three four five six seven eight nine ten hundred
thousand today tomorrow yesterday year years month months week weeks day days time times minute
minutes hour hours morning night far near""".split())

HOOK_WORDS = {
    "secret": 9, "never": 7, "stop": 8, "mistake": 9, "mistakes": 9, "truth": 8, "why": 6, "how": 5,
    "nobody": 8, "everyone": 5, "biggest": 8, "worst": 8, "best": 6, "crazy": 7, "insane": 7, "shocking": 8,
    "wrong": 7, "actually": 3, "real": 4, "money": 6, "million": 7, "billion": 7, "fired": 8, "quit": 7,
    "died": 8, "dead": 7, "rich": 6, "broke": 7, "hack": 7, "trick": 7, "rule": 5, "rules": 5, "lie": 8,
    "lied": 8, "lies": 8, "hate": 7, "love": 5, "afraid": 6, "scared": 6, "warning": 8, "nobody's": 8,
    "imagine": 6, "listen": 5, "look": 3, "here's": 6, "this": 2, "you": 3, "your": 3, "first": 4,
    "number": 4, "only": 4, "must": 5, "need": 4, "if": 3, "changed": 6, "life": 5, "free": 5,
}
VALUE_WORDS = {
    "because": 3, "learn": 4, "learned": 5, "lesson": 6, "key": 4, "important": 4, "strategy": 5, "step": 4,
    "steps": 4, "tip": 5, "tips": 5, "framework": 6, "system": 4, "result": 4, "results": 4, "data": 4,
    "research": 5, "study": 5, "percent": 5, "%": 5, "example": 4, "story": 5, "happened": 4, "realized": 6,
    "discovered": 6, "problem": 4, "solution": 5, "fix": 4, "advice": 5, "mindset": 5, "habit": 5,
    "habits": 5, "grow": 4, "growth": 4, "business": 4, "customers": 4, "price": 4, "cost": 4, "profit": 5,
    "funny": 5, "laugh": 5, "cried": 7, "emotional": 6, "proud": 5, "fear": 5, "failure": 6, "failed": 6,
    "success": 5, "win": 4, "won": 4, "lost": 5, "change": 4, "difference": 4, "reason": 4,
}
# reactions: the moments that carry streams, gaming and vlogs (single words, then phrases)
REACTION_WORDS = {
    "bro": 3, "dude": 3, "yo": 2, "wait": 3, "what": 1, "wow": 4, "whoa": 4, "omg": 5, "holy": 5, "crazy": 4,
    "insane": 5, "hilarious": 5, "nah": 3, "yooo": 5, "yoo": 4, "fuck": 3, "fucking": 2, "shit": 3, "damn": 3,
    "screaming": 5, "dying": 4, "dead": 3, "noo": 4, "nooo": 5, "clutch": 5, "unreal": 5, "wtf": 5, "lmao": 5,
}
REACTION_PHRASES = [("no", "way"), ("oh", "my", "god"), ("what", "the"), ("let's", "go"), ("are", "you", "kidding"),
                    ("i", "can't", "believe"), ("oh", "no"), ("you're", "kidding"), ("look", "at", "this"),
                    # milestones: a payoff the viewer can feel
                    ("i", "did", "it"), ("we", "did", "it"), ("finally",), ("first", "try"), ("i", "won"),
                    ("we", "won"), ("new", "record"), ("world", "record")]
DEFAULT_TRENDS = ["ai", "chatgpt", "claude", "artificial intelligence", "money", "investing", "stocks", "crypto",
                  "bitcoin", "side hustle", "productivity", "habits", "fitness", "gym", "diet", "health",
                  "relationship", "dating", "marriage", "mental health", "anxiety", "startup", "founder",
                  "entrepreneur", "marketing", "sales", "creator", "youtube", "tiktok", "podcast", "career",
                  "job", "layoffs", "remote work", "economy", "inflation", "real estate", "housing", "college",
                  "parenting", "travel", "gaming", "sports", "election", "climate", "space", "science", "tech",
                  "apple", "google", "tesla", "nfl", "nba", "music", "movie", "streaming", "food"]
STARTER_PENALTY = {"and", "but", "so", "because", "or", "which", "that", "also", "then", "um", "uh"}
EMOJI_MAP = {
    "money": "💰", "cash": "💵", "rich": "🤑", "fire": "🔥", "hot": "🔥", "love": "❤️", "heart": "❤️",
    "idea": "💡", "think": "🤔", "brain": "🧠", "mind": "🧠", "time": "⏰", "fast": "⚡", "rocket": "🚀",
    "grow": "📈", "growth": "📈", "win": "🏆", "won": "🏆", "best": "🏆", "laugh": "😂", "funny": "😂",
    "sad": "😢", "cried": "😢", "crazy": "🤯", "insane": "🤯", "shocking": "😱", "scared": "😱", "secret": "🤫",
    "warning": "⚠️", "stop": "🛑", "no": "❌", "never": "🚫", "yes": "✅", "right": "✅", "work": "💼",
    "business": "💼", "phone": "📱", "world": "🌍", "music": "🎵", "game": "🎮", "food": "🍔", "eat": "🍽️",
    "gym": "💪", "strong": "💪", "health": "🩺", "book": "📚", "learn": "📚", "school": "🎓", "car": "🚗",
    "home": "🏠", "house": "🏠", "data": "📊", "ai": "🤖", "robot": "🤖", "star": "⭐", "goal": "🎯",
    "target": "🎯", "free": "🎁", "party": "🎉", "happy": "😄", "angry": "😡", "hate": "😤", "eyes": "👀",
    "look": "👀", "speak": "🗣️", "talk": "🗣️", "camera": "🎥", "video": "🎥", "lock": "🔒", "key": "🔑",
}


def norm(w):
    return re.sub(r"[^\w%'-]", "", w.lower())


def is_filler(words, i):
    n = norm(words[i]["w"])
    if n in FILLERS:
        return True
    return False


def sentences(words):
    """Split word list into sentences on terminal punctuation, or on pauses > 0.7s when unpunctuated.
    Long pauses (> 1.5s) always end a sentence: ASR punctuation on casual speech often runs thoughts together."""
    out, cur = [], []
    punctuated = sum(1 for w in words if re.search(r"[.!?]$", w["w"])) > max(2, len(words) / 60)
    for i, w in enumerate(words):
        cur.append(i)
        end_here = bool(re.search(r"[.!?][\"')\]]*$", w["w"]))
        gap = words[i + 1]["s"] - w["e"] if i + 1 < len(words) else 0
        if gap > (1.5 if punctuated else 0.7):
            end_here = True
        if len(cur) > 60:  # run-on safety
            end_here = True
        if end_here:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    res = []
    for idxs in out:
        res.append({"i0": idxs[0], "i1": idxs[-1], "start": words[idxs[0]]["s"], "end": words[idxs[-1]]["e"],
                    "text": " ".join(words[i]["w"] for i in idxs)})
    return res


def _clamp(x):
    return int(max(0, min(99, round(x))))


EXCITED_DB = 6.0  # dB above the speaker's recent typical level that counts as raised voice


def _db(x):
    import numpy as np
    return 20 * np.log10(np.sqrt(x) + 1e-6)


def loudness(wav_path, step=0.1, offset=0.0):
    """Excitement profile of a 16 kHz mono 16-bit WAV.

    Loudness is measured in the voice band (220-3400 Hz), so game audio and music below and above it count for
    less, and is compared with a rolling 60 s median rather than the whole video: a streamer is loud for minutes
    at a time, and what matters is loud *for that stretch*. Also finds laughter as trains of short voiced
    bursts. Returns {t0, step, exc: [dB above rolling median], laughs: [[t0, t1, strength]]}."""
    import wave

    import numpy as np
    from scipy.ndimage import median_filter, uniform_filter1d
    from scipy.signal import butter, sosfilt
    with wave.open(wav_path) as w:
        sr = w.getframerate()
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            return None
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
    if len(a) < sr * 5:
        return None
    v = sosfilt(butter(4, [220, 3400], btype="band", fs=sr, output="sos"), a).astype(np.float32)
    # 10 ms power envelope, then 100 ms frames
    n10 = sr // 100
    k10 = len(v) // n10
    p10 = (v[:k10 * n10].reshape(k10, n10) ** 2).mean(axis=1)
    per = max(1, int(round(step * 100)))
    k = k10 // per
    db = _db(p10[:k * per].reshape(k, per).mean(axis=1))
    # rolling baseline: the usual *talking* level over the surrounding 60 s. Only voiced 1 s blocks count: on
    # streams the mic is silent much of the time, and a median that includes silence sits at the noise floor,
    # which would make every spoken word look like a shout.
    fpb = max(1, int(round(1 / step)))
    blocks = db[:len(db) // fpb * fpb].reshape(-1, fpb).mean(axis=1)
    if not len(blocks):
        return None
    gate = np.percentile(blocks, 10) + 10
    voiced = blocks > gate
    fallback = float(np.median(blocks[voiced])) if voiced.any() else float(np.median(blocks))
    base = np.empty_like(blocks)
    for i in range(len(blocks)):
        win = blocks[max(0, i - 30):i + 31][voiced[max(0, i - 30):i + 31]]
        base[i] = np.median(win) if len(win) >= 5 else fallback
    base = np.repeat(base, fpb)
    base = np.concatenate([base, np.full(len(db) - len(base), base[-1] if len(base) else -60.0)])
    exc = uniform_filter1d(db - base, size=fpb)  # 1 s smoothing
    laughs = _laughs(_db(p10), np.repeat(base, per)[:k10] - 4, offset)  # bursts are voiced if near talking level
    return {"t0": float(offset), "step": step, "exc": [round(float(x), 1) for x in exc], "laughs": laughs}


def _laughs(db10, base10, offset):
    """Laughter: at least 4 short voiced bursts (80-250 ms) separated by short gaps (< 300 ms), the first four
    within 2 s. Speech syllables can look similar, so callers check that the span holds few transcribed words."""
    import numpy as np
    n = min(len(db10), len(base10))
    voiced = db10[:n] > base10[:n] + 4
    edges = np.flatnonzero(np.diff(voiced.astype(np.int8)))
    runs, i = [], 0
    if voiced[0]:
        edges = np.concatenate([[-1], edges])
    while i + 1 < len(edges):
        runs.append((edges[i] + 1, edges[i + 1] + 1))  # [start, end) in 10 ms frames
        i += 2
    out, j = [], 0
    while j < len(runs):
        train = [runs[j]]
        m = j + 1
        while m < len(runs) and runs[m][0] - train[-1][1] < 30 and 8 <= runs[m][1] - runs[m][0] <= 25:
            train.append(runs[m])
            m += 1
        ok = [r for r in train if 8 <= r[1] - r[0] <= 25]
        if len(ok) >= 4 and ok[3][1] - ok[0][0] <= 200:
            out.append([round(offset + ok[0][0] / 100, 2), round(offset + ok[-1][1] / 100, 2),
                        round(min(1.0, (len(ok) - 3) / 5), 2)])
        j = max(m, j + 1)
    return out


def _energy(energy, t0, t1):
    """(robust peak excitement in dB, share of the window spent excited)."""
    if not energy:
        return 0.0, 0.0
    a = max(0, int((t0 - energy["t0"]) / energy["step"]))
    b = min(len(energy["exc"]), int((t1 - energy["t0"]) / energy["step"]) + 1)
    seg = energy["exc"][a:b]
    if not seg:
        return 0.0, 0.0
    srt = sorted(seg)
    peak = srt[int(len(srt) * 0.95)] if len(srt) > 2 else srt[-1]  # ignore a single spike
    return peak, sum(1 for x in seg if x > EXCITED_DB) / len(seg)


def real_laughs(energy, words):
    """Laugh candidates that aren't covered by transcribed speech (ASR doesn't write laughter as words, while
    fast syllables would be transcribed)."""
    import bisect
    if not energy or not energy.get("laughs"):
        return []
    starts = [w["s"] for w in words]
    out = []
    for a, b, s in energy["laughs"]:
        i = bisect.bisect_left(starts, a - 1.0)
        spoken = 0
        while i < len(words) and words[i]["s"] < b:
            if words[i]["e"] > a:
                spoken += 1
            i += 1
        if spoken <= 2:
            out.append((a, b, s))
    return out


def _laughs_in(laughs, t0, t1):
    return sum(s for a, b, s in laughs if a >= t0 - 0.5 and b <= t1 + 0.5)


def reaction_points(n):
    """Reaction vocabulary score for a list of normalised tokens."""
    pts = sum(REACTION_WORDS.get(x, 0) for x in n)
    for ph in REACTION_PHRASES:
        L = len(ph)
        pts += 5 * sum(1 for j in range(len(n) - L + 1) if tuple(n[j:j + L]) == ph)
    return pts


def hook_score(words, i0, t0, energy=None, laughs=None):
    """Look at the first ~3 seconds (min 6 words)."""
    toks, i = [], i0
    while i < len(words) and (words[i]["s"] - t0 < 3.2 or len(toks) < 6):
        toks.append(words[i]["w"])
        i += 1
        if len(toks) > 14:
            break
    text = " ".join(toks)
    n = [norm(t) for t in toks]
    s = 38.0
    s += sum(HOOK_WORDS.get(x, 0) for x in n) * 1.6
    s += min(14, reaction_points(n) * 1.4)
    if energy and i > i0:
        peak, _ = _energy(energy, t0, words[i - 1]["e"])
        s += min(12, max(0.0, peak - 4) * 1.5)  # opens loud: shouting, laughing, a big moment
    if laughs and i > i0:
        s += min(8, _laughs_in(laughs, t0, words[i - 1]["e"]) * 8)
    if "?" in text:
        s += 10
    if any(re.search(r"\d", t) for t in toks):
        s += 8
    if n and n[0] in STARTER_PENALTY:
        s -= 18
    if n and n[0] in ("you", "your", "if", "why", "how", "what", "imagine", "stop", "never", "here's", "this"):
        s += 8
    if "!" in text:
        s += 4
    fill = sum(1 for x in n if x in FILLERS)
    s -= fill * 8
    return _clamp(s)


def speech_rate(words):
    """Typical words per minute while someone is talking: median over 60 s windows that contain speech."""
    if len(words) < 20:
        return None
    t, end, rates = words[0]["s"], words[-1]["e"], []
    j = 0
    while t < end:
        n = 0
        while j < len(words) and words[j]["s"] < t:
            j += 1
        k = j
        while k < len(words) and words[k]["s"] < t + 60:
            n += 1
            k += 1
        if n >= 5:
            rates.append(n)
        t += 60
    rates.sort()
    return float(rates[len(rates) // 2]) if rates else None


def flow_score(words, i0, i1, all_sents_ends, all_sents_starts, base_wpm=None):
    seg = words[i0:i1 + 1]
    dur = seg[-1]["e"] - seg[0]["s"]
    s = 55.0
    if i0 in all_sents_starts:
        s += 10
    if i1 in all_sents_ends:
        s += 14
    if re.search(r"[.!?]$", seg[-1]["w"]):
        s += 6
    first = norm(seg[0]["w"])
    if first in STARTER_PENALTY:
        s -= 15
    # ASR capitalises sentence starts; a lowercase first word means the clip opens mid-sentence (after a pause)
    w0 = seg[0]["w"].lstrip("\"'(¿¡")
    if w0[:1].islower() and any(c.isupper() for w in seg[:40] for c in w["w"][:1]):
        s -= 12
    fills = sum(1 for w in seg if norm(w["w"]) in FILLERS)
    s -= min(20, fills / max(1, len(seg)) * 400)
    gaps = [b["s"] - a["e"] for a, b in zip(seg, seg[1:])]
    s -= min(12, sum(1 for g in gaps if g > 1.2) * 3)
    s -= min(12, sum(1 for g in gaps if g > 3.0) * 4)  # dead air plays as empty in a short
    wpm = len(seg) / max(1, dur) * 60
    if 120 <= wpm <= 200:
        s += 10
    if base_wpm:
        # judge pace against this video's own: streams and gameplay talk far less than podcasts
        ratio = wpm / base_wpm
        if ratio < 0.8:
            s -= min(20, (0.8 - ratio) * 50)
        elif ratio > 1.2:
            s += min(6, (ratio - 1.2) * 15)
    elif wpm < 90:
        s -= 10
    if wpm < 35:  # mostly silence whatever the video
        s -= 12
    # pronoun with no antecedent at the very start ("he said", "they") suggests missing context
    if first in ("he", "she", "they", "it", "that", "this", "those") and len(seg) > 3:
        s -= 6
    return _clamp(s)


def value_score(words, i0, i1, idf, doc_terms, energy=None, laughs=0.0):
    """`laughs`: summed laugh strength in the clip."""
    seg = words[i0:i1 + 1]
    n = [norm(w["w"]) for w in seg]
    content = [x for x in n if x and x not in STOP and x not in FILLERS]
    s = 30.0
    s += sum(VALUE_WORDS.get(x, 0) for x in n) * 1.3
    # emotional payoff: reactions per minute, and how much of the clip is loud relative to the rest of the video
    dur = max(1.0, seg[-1]["e"] - seg[0]["s"])
    s += min(16, reaction_points(n) * 60 / dur * 0.5)
    if energy:
        peak, loud = _energy(energy, seg[0]["s"], seg[-1]["e"])
        s += min(10, loud * 40) + min(6, max(0.0, peak - EXCITED_DB))
    s += min(10, laughs * 6)
    s += min(14, sum(1 for w in seg if re.search(r"\d", w["w"])) * 3.5)
    s += min(10, sum(1 for w in seg if w["w"].endswith("!")) * 2.5)
    if content:
        uniq = len(set(content)) / len(content)
        s += uniq * 12
        # distinctiveness vs the rest of the video (TF-IDF)
        tf = Counter(content)
        dist = sum(tf[t] * idf.get(t, 0) for t in tf) / len(content)
        s += min(18, dist * 6)
    return _clamp(s)


def trend_score(text, trends):
    t = " " + re.sub(r"[^\w\s]", " ", text.lower()) + " "
    hits = sum(1 for k in trends if f" {k} " in t)
    return _clamp(30 + hits * 14)


def keywords_for(words, i0, i1, idf, k=6):
    n = [norm(w["w"]) for w in words[i0:i1 + 1]]
    content = [x for x in n if len(x) > 3 and x not in STOP and x not in FILLERS and not x.isdigit()]
    tf = Counter(content)
    ranked = sorted(tf, key=lambda t: -(tf[t] * idf.get(t, 1.0)))
    return ranked[:k]


def make_title(words, i0, i1, kws):
    """Pick the punchiest sentence in the clip and turn it into a title."""
    sents = sentences(words[i0:i1 + 1])
    best, best_s = None, -1
    for s in sents[:6]:
        toks = s["text"].split()
        if not 4 <= len(toks) <= 16:
            continue
        sc = sum(HOOK_WORDS.get(norm(t), 0) + VALUE_WORDS.get(norm(t), 0) for t in toks) + ("?" in s["text"]) * 6
        sc -= abs(len(toks) - 9) * 0.5
        if sc > best_s:
            best, best_s = s["text"], sc
    if not best:
        best = " ".join(w["w"] for w in words[i0:min(i1 + 1, i0 + 10)])
    best = re.sub(r"^(and|but|so|because|um|uh|well|like)\b[\s,]*", "", best.strip(), flags=re.I)
    # a pause can cut a sentence mid-phrase: drop a dangling connector at the end ("...paint a wall at")
    for _ in range(3):
        best = re.sub(r"\s+(at|to|the|a|an|and|but|or|of|for|with|in|on|how|if|that|my|your|is|was|i)$", "",
                      best.strip(" ,"), flags=re.I)
    best = best.strip(" ,")
    if len(best) > 70:
        best = best[:67].rsplit(" ", 1)[0] + "..."
    return best[:1].upper() + best[1:] if best else "Untitled clip"


def make_hashtags(kws, trends_hit):
    tags = ["#" + re.sub(r"\W", "", k) for k in (trends_hit + kws)[:4] if re.sub(r"\W", "", k)]
    return list(dict.fromkeys(tags + ["#shorts", "#viral"]))[:6]


def make_description(words, i0, i1, title):
    first = sentences(words[i0:i1 + 1])
    body = first[0]["text"] if first else title
    if len(body) > 140:
        body = body[:137].rsplit(" ", 1)[0] + "..."
    return f"{body} Watch till the end."


def grade(score):
    return "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D"


def _idf(sents):
    docs = [set(norm(t) for t in s["text"].split()) for s in sents]
    N = len(docs) or 1
    df = Counter(t for d in docs for t in d)
    return {t: math.log((N + 1) / (c + 0.5)) for t, c in df.items()}


def _virality(b):
    return _clamp(0.35 * b["hook"] + 0.25 * b["flow"] + 0.25 * b["value"] + 0.15 * b["trend"])


MAX_DEAD_AIR = 8.5  # seconds without speech a clip may contain (gameplay can carry a few quiet seconds)


def _max_gap(words, i0, i1):
    return max((words[j + 1]["s"] - words[j]["e"] for j in range(i0, i1)), default=0.0)


def _payoff_cut(energy, t0, t1):
    """True when the loudest moment of the clip falls in its last 1.5 s: the reaction gets cut off."""
    if not energy:
        return False
    a = max(0, int((t0 - energy["t0"]) / energy["step"]))
    b = min(len(energy["exc"]), int((t1 - energy["t0"]) / energy["step"]) + 1)
    seg = energy["exc"][a:b]
    if len(seg) < 20:
        return False
    k = max(range(len(seg)), key=seg.__getitem__)
    return seg[k] > EXCITED_DB + 4 and (len(seg) - k) * energy["step"] < 1.5


def find_clips(words, duration, length_key="auto", max_clips=None, timeframe=None, trends=None, prompt="",
               energy=None, chat=None):
    """Heuristic engine: enumerate sentence-aligned windows, score, pick best non-overlapping set.
    `energy` is an optional excitement profile from loudness(); `chat` an optional chat.profile()."""
    from engine import chat as chatmod
    trends = [t.lower() for t in (trends or DEFAULT_TRENDS)]
    lo, hi = CLIP_LENGTHS.get(length_key, CLIP_LENGTHS["auto"])
    if timeframe:
        a, b = timeframe
        words = [w for w in words if w["s"] >= a and w["e"] <= b]
    if not words:
        return []
    sents = sentences(words)
    span = words[-1]["e"] - words[0]["s"]
    if span < lo:  # short video: one clip of the whole thing at most, still sentence aligned
        lo = min(lo, max(5, span * 0.5))
        hi = max(hi, span)
    idf = _idf(sents)
    starts = {s["i0"] for s in sents}
    ends = {s["i1"] for s in sents}
    base_wpm = speech_rate(words)
    laughs = real_laughs(energy, words)
    prompt_terms = [norm(x) for x in prompt.split() if norm(x) not in STOP] if prompt else []
    cands = []
    for a in range(len(sents)):
        for b in range(a, len(sents)):
            d = sents[b]["end"] - sents[a]["start"]
            if d > hi:
                break
            if d < lo:
                continue
            i0, i1 = sents[a]["i0"], sents[b]["i1"]
            if b > a and _max_gap(words, i0, i1) > MAX_DEAD_AIR:
                continue
            text = " ".join(s["text"] for s in sents[a:b + 1])
            t0c, t1c = sents[a]["start"], sents[b]["end"]
            ch, _ = chatmod.window_score(chat, t0c, t1c)
            lg = _laughs_in(laughs, t0c, t1c)
            br = {"hook": hook_score(words, i0, t0c, energy, laughs),
                  "flow": flow_score(words, i0, i1, ends, starts, base_wpm),
                  "value": value_score(words, i0, i1, idf, None, energy, lg),
                  # trend: what people are talking about, trending topics or this stream's own chat going off
                  "trend": max(trend_score(text, trends), _clamp(30 + 65 * ch))}
            if _payoff_cut(energy, t0c, t1c):
                br["flow"] = _clamp(br["flow"] - 8)
            sc = _virality(br)
            if prompt_terms:
                tl = text.lower()
                sc += 12 * sum(1 for t in prompt_terms if t and t in tl) / len(prompt_terms)
            # mild preference for the middle of the requested range
            mid = (lo + hi) / 2
            sc -= abs(d - mid) / max(1, hi - lo) * 4
            cands.append((sc, a, b, i0, i1, br, text))
    if not cands:
        return []
    auto_count = max_clips is None
    if auto_count:
        # ~1 per minute for short videos, tapering for long ones: a 30-minute stretch shouldn't become 30 shorts
        max_clips = max(3, min(30, round(3.5 * math.sqrt(span / 60))))  # 5 min: 8, 10: 11, 30: 19, 60: 27
    cands.sort(key=lambda c: -c[0])
    # with an automatic count, drop the long tail: clips far below the best of this video aren't worth posting
    floor = max(45.0, cands[0][0] - 22) if auto_count else -1e9
    chosen, used = [], []
    for c in cands:
        if c[0] < floor:
            break
        s0, s1 = sents[c[1]]["start"], sents[c[2]]["end"]
        if any(not (s1 <= u0 + 0.01 or s0 >= u1 - 0.01) for u0, u1 in used):
            continue
        used.append((s0, s1))
        chosen.append(c)
        if len(chosen) >= max_clips:
            break
    out = []
    for sc, a, b, i0, i1, br, text in chosen:
        kws = keywords_for(words, i0, i1, idf)
        trends_hit = [t.replace(" ", "") for t in trends if f" {t} " in " " + text.lower() + " "][:2]
        title = make_title(words, i0, i1, kws)
        t0c, t1c = words[i0]["s"], words[i1]["e"]
        ch, ratio = chatmod.window_score(chat, t0c, t1c)
        lead = []
        if ch >= 0.3:
            lead.append(f"Chat spiked to {ratio:.1f}x its usual pace here")
        if _laughs_in(laughs, t0c, t1c) >= 0.4:
            lead.append("there's real laughter in it")
        reason = _reason(br)
        if lead:
            reason = "; ".join(lead).capitalize() + ". " + reason
        out.append({"start": t0c, "end": t1c, "score": _virality(br), "breakdown": br,
                    "title": title, "description": make_description(words, i0, i1, title),
                    "hashtags": make_hashtags(kws, trends_hit), "keywords": kws,
                    "reason": reason})
    out.sort(key=lambda c: -c["score"])
    return out


def streamer_adjust(clips, samples):
    """Re-rank stream clips using what the picture shows, after Auto Reframe has sampled each clip.

    Gameplay streams carry two kinds of speech: the streamer's and the game's characters'. The transcript can't
    tell them apart, so two visual signals do:
      - the facecam's mouth motion (a face that stays put in a corner over the whole video) against its usual
        level: high while the streamer talks, low while a character does;
      - cinematic letterbox bars, which games show during cutscenes (ignored when the whole video has them).
    Clips where the streamer is clearly talking move up a little; cutscenes and character-only talk move down.
    Returns the clips re-sorted; scores and reasons are updated in place."""
    from engine import reframe
    import numpy as np
    plain = [s for s in samples if "live" not in s]
    summaries = [s for s in samples if "live" in s]
    cams = reframe.anchored_faces(plain, min_presence=0.25) if plain else []
    cam = None
    for f in cams:  # the facecam: a small face that stays put near an edge
        if f["w"] < 0.2 and (min(f["x"], 1 - f["x"]) < 0.3 or min(f["y"], 1 - f["y"]) < 0.3):
            cam = f
            break

    def cam_talk(t0, t1):
        return [g["talk"] for s in plain if t0 <= s["t"] <= t1 for g in s["faces"]
                if abs(g["x"] - cam["x"]) < 0.04 and abs(g["y"] - cam["y"]) < 0.04]

    base = None
    if cam:
        everything = cam_talk(-1, 1e12)
        if len(everything) >= 30:
            base = float(np.median(everything)) or None
    lb = {}
    for c in clips:
        hit = [s.get("letterbox", 0.0) for s in summaries if c["start"] - 1.0 <= s["t"] <= c["end"]]
        lb[id(c)] = max(hit) if hit else 0.0
    letterbox_common = clips and sum(v >= 0.6 for v in lb.values()) > 0.6 * len(clips)

    for c in clips:
        delta, notes = 0.0, []
        ratio = None
        if base:
            t = cam_talk(c["start"], c["end"])
            if len(t) >= 8:
                ratio = float(np.median(t)) / base
        cutscene = lb[id(c)] >= 0.6 and not letterbox_common
        if ratio is not None and ratio >= 1.4 and not cutscene:
            delta += min(5.0, (ratio - 1.4) * 5 + 2)
            notes.append("the streamer is talking on cam")
        elif ratio is not None and ratio < 0.8:
            d = min(10.0, (0.8 - ratio) / 0.8 * 14)
            delta -= d
            if d >= 2:
                notes.append("the streamer's mouth barely moves on cam, so this may be game dialogue")
        if cutscene:
            # the streamer talking over a cutscene softens it; the transcript is still mostly the game's lines
            delta -= 4.0 if ratio is not None and ratio >= 1.4 else 8.0
            notes.append("it's mostly a game cutscene")
        if delta:
            c["score"] = int(max(1, min(99, round(c["score"] + delta))))
        if notes:
            msg = "; ".join(notes)
            c["reason"] = (msg[0].upper() + msg[1:] + ". " + c.get("reason", "")).strip()
    clips.sort(key=lambda c: -c["score"])
    return clips


def _reason(br):
    best = max(br, key=br.get)
    worst = min(br, key=br.get)
    msg = {"hook": "Opens with a strong hook", "flow": "Plays as a complete thought",
           "value": "Packs real value into a short time", "trend": "Touches a topic people are talking about"}
    tip = {"hook": "Try trimming the first sentence so it opens on the strongest line.",
           "flow": "Check the start and end: a cleaner cut will help it stand alone.",
           "value": "Cut slower stretches to raise the density of the payoff.",
           "trend": "Add context in the title or hashtags that ties it to a current topic."}
    return f"{msg[best]}. {tip[worst]}"


def llm_clips(words, duration, length_key="auto", max_clips=None, timeframe=None, prompt="", genre="", trends=None):
    """Ask the LLM for clips, then snap them to word boundaries and recompute flow."""
    from engine import llm
    lo, hi = CLIP_LENGTHS.get(length_key, CLIP_LENGTHS["auto"])
    ws = words
    if timeframe:
        ws = [w for w in words if w["s"] >= timeframe[0] and w["e"] <= timeframe[1]]
    sents = sentences(ws)
    if max_clips is None:
        max_clips = max(3, min(30, int((ws[-1]["e"] - ws[0]["s"]) / 60 * 1.5) + 2))
    res = llm.pick_clips(sents, lo, hi, max_clips, prompt, genre)
    starts = {s["i0"] for s in sents}
    ends = {s["i1"] for s in sents}
    idf = _idf(sents)
    out = []
    for c in res:
        try:
            a, b = int(c["start_idx"]), int(c["end_idx"])
            a, b = max(0, a), min(len(sents) - 1, b)
            if b < a:
                continue
        except Exception:
            continue
        i0, i1 = sents[a]["i0"], sents[b]["i1"]
        br = {k: _clamp(c.get(k, 50)) for k in ("hook", "flow", "value", "trend")}
        # blend the model's flow grade with the measured one
        br["flow"] = _clamp((br["flow"] + flow_score(ws, i0, i1, ends, starts)) / 2)
        out.append({"start": ws[i0]["s"], "end": ws[i1]["e"], "score": _virality(br), "breakdown": br,
                    "title": (c.get("title") or make_title(ws, i0, i1, []))[:90],
                    "description": c.get("description") or make_description(ws, i0, i1, ""),
                    "hashtags": c.get("hashtags") or make_hashtags(keywords_for(ws, i0, i1, idf), []),
                    "keywords": c.get("keywords") or keywords_for(ws, i0, i1, idf),
                    "reason": c.get("reason") or _reason(br)})
    out.sort(key=lambda c: -c["score"])
    return out


def llm_grade(clips, words, genre="", prompt="", progress_cb=None):
    """Local-model pass over the heuristic's picks (see llm.py): the model grades each clip's hook, value and
    trend from its transcript and writes the title, caption and hashtags.
    Small models grade with a strong bias (one rated nearly every hook ~40 and every value ~90), so only how far
    the model rates a clip above or below its own average for this video counts: half that difference, capped at
    LLM_NUDGE points per criterion, nudges the heuristic's grade. The heuristic, which also hears the audio and
    sees chat, stays the base; flow stays measured. Clips the model fails on keep their heuristic values.
    Raises if the model can't be reached at all."""
    import requests
    from engine import llm
    graded = 0
    grades = {}
    for k, c in enumerate(clips):
        ws = [w["w"] for w in words if w["s"] >= c["start"] - 0.01 and w["e"] <= c["end"] + 0.01]
        if len(ws) > 420:  # keep the prompt inside a small context window: the opening matters most
            ws = ws[:340] + ["..."] + ws[-60:]
        try:
            g = llm.grade_clip(" ".join(ws), genre, prompt)
        except (requests.RequestException, RuntimeError):
            if not graded:
                raise  # Ollama isn't running or lacks the model: let the caller fall back
            continue
        except Exception:
            continue  # one unreadable reply: keep this clip's heuristic values
        graded += 1
        nums = {}
        for key in ("hook", "value", "trend"):
            try:
                nums[key] = max(0.0, min(99.0, float(g[key])))
            except (KeyError, TypeError, ValueError):
                pass
        grades[id(c)] = nums
        title = str(g.get("title") or "").strip().strip('"')
        if title:
            c["title"] = title[:90]
        if str(g.get("description") or "").strip():
            c["description"] = str(g["description"]).strip()
        tags = [str(t).strip() for t in (g.get("hashtags") or []) if str(t).strip()]
        if tags:
            c["hashtags"] = [t if t.startswith("#") else "#" + t.replace(" ", "") for t in tags][:6]
        why = str(g.get("reason") or "").strip()
        if why:
            # keep the heuristic's evidence (chat spikes, laughter) and add the model's read
            lead = c["reason"].split(". ")[0] + ". " if c["reason"].startswith(("Chat spiked", "There's real")) else ""
            c["reason"] = lead + why[0].upper() + why[1:]
        if progress_cb:
            progress_cb((k + 1) / len(clips))
    for key in ("hook", "value", "trend"):
        vals = [g[key] for g in grades.values() if key in g]
        if len(vals) < 2:
            continue  # nothing to compare against
        mean = sum(vals) / len(vals)
        for c in clips:
            g = grades.get(id(c), {})
            if key in g:
                nudge = max(-LLM_NUDGE, min(LLM_NUDGE, (g[key] - mean) / 2))
                c["breakdown"] = dict(c["breakdown"], **{key: _clamp(c["breakdown"][key] + nudge)})
    for c in clips:
        if id(c) in grades:
            c["score"] = _virality(c["breakdown"])
    clips.sort(key=lambda c: -c["score"])
    return graded


LLM_NUDGE = 10


def keyword_flags(words, i0, i1, kws):
    """Indices of words to highlight in captions: clip keywords, numbers, and strong hook words."""
    k = set(kws)
    flags = []
    for i in range(i0, i1 + 1):
        n = norm(words[i]["w"])
        if n in k or re.search(r"\d", n) or HOOK_WORDS.get(n, 0) >= 7 or VALUE_WORDS.get(n, 0) >= 6:
            flags.append(i)
    return flags


def emoji_for(word):
    return EMOJI_MAP.get(norm(word))


# ---------------------------------------------------------------- "find where I say ..." prompts
_SAY_RE = re.compile(r"\b(?:say|says|saying|said|mention|mentions|mentioning|shout|shouts|yell|yells)\s+(.{2,40}?)\s*(?:$|[.!?,;])",
                     re.I)


def wanted_phrases(prompt):
    """Exact phrases the creator wants clipped: anything in quotes ("Clip that"), else what follows
    'say/saying/mention ...'. Returned as lists of normalised tokens."""
    if not prompt:
        return []
    found = re.findall(r'["\u201c\u201d\u201e]([^"\u201c\u201d\u201e]{2,60})["\u201c\u201d\u201e]', prompt)
    found += re.findall(r"(?:^|\s)'([^']{2,60})'(?:\s|$|[.!?,])", prompt)
    if not found:
        m = _SAY_RE.search(prompt)
        if m:
            found = [m.group(1)]
    out = []
    for f in found:
        toks = [t for t in (norm(x).strip("'-") for x in f.split()) if t]
        if toks and toks not in out:
            out.append(toks[:8])
    return out


def _close(a, b):
    """Same word, allowing ASR slips: 'clip'/'clipped'/'clips', one wrong letter in words of 5+ letters."""
    if a == b or (len(b) >= 3 and (a.startswith(b) or b.startswith(a)) and abs(len(a) - len(b)) <= 3):
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1:  # "flip" is not "clip"
        return False
    prev = list(range(len(b) + 1))  # edit distance <= 1
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1] <= 1


def find_phrase(words, toks):
    """Word-index ranges (i0, i1) where the phrase is said."""
    ws = [norm(w["w"]).strip("'-") for w in words]
    hits, n = [], len(toks)
    for i in range(len(ws) - n + 1):
        if all(_close(ws[i + j], toks[j]) for j in range(n)):
            if not hits or words[i]["s"] - words[hits[-1][1]]["e"] > 8:  # "clip that, clip that!" is one moment
                hits.append((i, i + n - 1))
            else:
                hits[-1] = (hits[-1][0], i + n - 1)
    return hits


def phrase_clips(words, phrases, length_key="auto", timeframe=None):
    """One clip per time the creator says a requested phrase. Phrases like "clip that" come right after the
    moment, so each clip ends just after the phrase and starts the clip length before it.
    Returns (clips, phrases_not_heard)."""
    if timeframe:
        words = [w for w in words if w["s"] >= timeframe[0] and w["e"] <= timeframe[1]]
    if not words or not phrases:
        return [], [" ".join(p) for p in phrases]
    lo, hi = CLIP_LENGTHS.get(length_key, CLIP_LENGTHS["auto"])
    target = min(hi, max(lo, 30.0))
    sents = sentences(words)
    idf = _idf(sents)
    starts = {s["i0"] for s in sents}
    ends = {s["i1"] for s in sents}
    out, missing = [], []
    for toks in phrases:
        said = " ".join(toks)
        hits = find_phrase(words, toks)
        if not hits:
            missing.append(said)
        for h0, h1 in hits:
            # end: after the phrase, at the end of its sentence if that's soon
            i1 = h1
            while i1 + 1 < len(words) and words[i1 + 1]["e"] - words[h1]["e"] <= 3 and i1 not in ends:
                i1 += 1
            t1 = words[i1]["e"]
            # start: a sentence start about `target` seconds earlier, inside the allowed length
            cands = [s["i0"] for s in sents if lo <= t1 - words[s["i0"]]["s"] <= hi]
            if cands:
                i0 = min(cands, key=lambda i: abs((t1 - words[i]["s"]) - target))
            else:
                i0 = h0
                while i0 > 0 and t1 - words[i0 - 1]["s"] <= target:
                    i0 -= 1
            t0 = words[i0]["s"]
            if any(not (t1 <= c["start"] or t0 >= c["end"]) for c in out):
                continue
            br = {"hook": hook_score(words, i0, t0), "flow": flow_score(words, i0, i1, ends, starts),
                  "value": value_score(words, i0, i1, idf, None), "trend": 50}
            kws = keywords_for(words, i0, i1, idf)
            title = make_title(words, i0, i1, kws)
            m, s = divmod(int(words[h0]["s"]), 60)
            when = f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"
            out.append({"start": t0, "end": t1, "score": _virality(br), "breakdown": br, "title": title,
                        "description": make_description(words, i0, i1, title),
                        "hashtags": make_hashtags(kws, []), "keywords": kws, "pinned": True,
                        "asked": f'You asked for "{said}": said at {when}.', "reason": _reason(br)})
    out.sort(key=lambda c: c["start"])
    return out, missing


def merge_pinned(pinned, clips):
    """Requested-phrase clips first (in video order), then the rest, minus any that mostly overlap them."""
    def overlap(a, b):
        return max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"])) / max(0.1, min(
            a["end"] - a["start"], b["end"] - b["start"]))
    rest = [c for c in clips if all(overlap(c, p) < 0.5 for p in pinned)]
    return pinned + rest
