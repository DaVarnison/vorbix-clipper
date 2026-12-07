"""Speech-to-text with word-level timestamps.

Backends, tried in this order unless VORBIX_ASR forces one:
  faster-whisper  - local, `pip install faster-whisper` (model from VORBIX_WHISPER_MODEL, default "small")
  whisper         - local, `pip install openai-whisper`
  openai          - OPENAI_API_KEY, whisper-1 with word timestamps
  deepgram        - DEEPGRAM_API_KEY, nova-2 with word timestamps
  sidecar         - an .srt / .vtt / .txt transcript uploaded with the video; words are aligned inside each
                    caption cue by syllable weight (used when no recogniser is available)
Every backend returns a list of {"w": word, "s": start_sec, "e": end_sec} plus the detected language.
"""
import importlib
import os
import re

import requests

LANGUAGES = [
    ("auto", "Auto-detect"), ("en", "English"), ("es", "Spanish"), ("fr", "French"), ("de", "German"),
    ("pt", "Portuguese"), ("it", "Italian"), ("nl", "Dutch"), ("pl", "Polish"), ("ru", "Russian"),
    ("uk", "Ukrainian"), ("tr", "Turkish"), ("ja", "Japanese"), ("ko", "Korean"), ("zh", "Chinese"),
    ("hi", "Hindi"), ("id", "Indonesian"), ("vi", "Vietnamese"), ("th", "Thai"), ("ms", "Malay"),
    ("sv", "Swedish"), ("da", "Danish"), ("no", "Norwegian"), ("fi", "Finnish"), ("cs", "Czech"),
    ("ro", "Romanian"), ("hu", "Hungarian"), ("el", "Greek"), ("tl", "Filipino"),
]


class TranscribeError(Exception):
    pass


def _has(mod):
    try:
        importlib.import_module(mod)
        return True
    except Exception:
        return False


def available_backends():
    out = []
    if _has("faster_whisper"):
        out.append("faster-whisper")
    if _has("whisper"):
        out.append("whisper")
    if os.environ.get("OPENAI_API_KEY"):
        out.append("openai")
    if os.environ.get("DEEPGRAM_API_KEY"):
        out.append("deepgram")
    out.append("sidecar")
    return out


def transcribe(audio_path, language="auto", sidecar_path=None, progress_cb=None):
    forced = os.environ.get("VORBIX_ASR")
    order = [forced] if forced else available_backends()
    if sidecar_path and os.path.exists(sidecar_path):
        order = ["sidecar"]  # a transcript the user supplied always wins
    errors = []
    for b in order:
        try:
            if b == "faster-whisper":
                return _faster_whisper(audio_path, language, progress_cb), b
            if b == "whisper":
                return _whisper(audio_path, language), b
            if b == "openai":
                return _openai(audio_path, language), b
            if b == "deepgram":
                return _deepgram(audio_path, language), b
            if b == "sidecar":
                if not sidecar_path:
                    raise TranscribeError("no speech recogniser installed and no transcript file uploaded")
                return _sidecar(sidecar_path, audio_path, language), b
        except Exception as e:  # try the next backend
            errors.append(f"{b}: {e}")
    raise TranscribeError("Transcription failed. " + " | ".join(errors) +
                          ". Install faster-whisper, set OPENAI_API_KEY or DEEPGRAM_API_KEY, or upload a transcript.")


def _lang(language):
    return None if not language or language == "auto" else language


def _add_cuda_dll_dirs():
    """On Windows, CUDA libraries installed as pip wheels (nvidia-cublas-cu12, nvidia-cudnn-cu12) live in
    site-packages/nvidia/*/bin, which isn't on the DLL search path."""
    if os.name != "nt":
        return
    bases = []
    # the desktop app's optional "GPU pack" (downloaded into the data folder from Settings)
    data = os.environ.get("VORBIX_DATA")
    if data and os.path.isdir(os.path.join(data, "gpu")):
        bases.append(os.path.join(data, "gpu"))
    try:
        import nvidia
        bases += list(getattr(nvidia, "__path__", []))
    except ImportError:
        pass
    for base in bases:
        for sub in os.listdir(base):
            b = os.path.join(base, sub, "bin")
            if os.path.isdir(b):
                os.add_dll_directory(b)
                os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")


_add_cuda_dll_dirs()
_WHISPER_CACHE = {}


def _whisper_model(device, compute_type):
    from faster_whisper import WhisperModel
    key = (os.environ.get("VORBIX_WHISPER_MODEL", "small"), device, compute_type)
    if key not in _WHISPER_CACHE:
        _WHISPER_CACHE.clear()  # keep one model in memory
        _WHISPER_CACHE[key] = WhisperModel(key[0], device=device, compute_type=compute_type)
    return _WHISPER_CACHE[key]


def _faster_whisper(path, language, progress_cb):
    # Hand faster-whisper the samples instead of a path: its own decoder goes through PyAV, whose newer releases
    # dropped an argument faster-whisper still passes. extract_audio already produced 16 kHz mono PCM.
    audio = _read_wav16k(path)
    device = os.environ.get("VORBIX_WHISPER_DEVICE", "auto")
    attempts = [(device, "auto")]
    if device != "cpu":
        attempts.append(("cpu", "int8"))  # a GPU without working CUDA libraries shouldn't fail the job
    last = None
    for dev, ct in attempts:
        try:
            model = _whisper_model(dev, ct)
            segments, info = model.transcribe(audio, language=_lang(language), word_timestamps=True,
                                              vad_filter=True)
            words = []
            for seg in segments:  # a generator: CUDA errors surface here, not at load time
                for w in seg.words or []:
                    words.append({"w": w.word.strip(), "s": round(w.start, 3), "e": round(w.end, 3)})
                if progress_cb and info.duration:
                    progress_cb(min(1.0, seg.end / info.duration))
            return {"words": [w for w in words if w["w"]], "language": info.language}
        except Exception as e:
            last = e
            _WHISPER_CACHE.clear()
            print(f"faster-whisper on {dev} failed: {e}")
    raise last


def _read_wav16k(path):
    import wave

    import numpy as np
    with wave.open(path) as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            return path  # not our extracted format; let the library decode it
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0


def _whisper(path, language):
    import whisper
    model = whisper.load_model(os.environ.get("VORBIX_WHISPER_MODEL", "small"))
    res = model.transcribe(path, language=_lang(language), word_timestamps=True)
    words = [{"w": w["word"].strip(), "s": round(w["start"], 3), "e": round(w["end"], 3)}
             for seg in res["segments"] for w in seg.get("words", []) if w["word"].strip()]
    return {"words": words, "language": res.get("language")}


def _openai(path, language):
    data = {"model": "whisper-1", "response_format": "verbose_json", "timestamp_granularities[]": "word"}
    if _lang(language):
        data["language"] = language
    # whisper-1 accepts up to 25 MB; 16 kHz mono PCM is ~1.9 MB/min, so long files are sent in 10-minute parts
    parts = _split_audio(path, 600)
    words, lang = [], None
    for offset, part in parts:
        with open(part, "rb") as f:
            r = requests.post("https://api.openai.com/v1/audio/transcriptions",
                              headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                              data=data, files={"file": (os.path.basename(part), f, "audio/wav")}, timeout=600)
        r.raise_for_status()
        j = r.json()
        lang = lang or j.get("language")
        # whisper-1 words carry no punctuation; restore it from the segment text
        words += _punctuate([{"w": w["word"], "s": w["start"] + offset, "e": w["end"] + offset}
                             for w in j.get("words", [])], j.get("text", ""))
    return {"words": words, "language": _lang_code(lang)}


def _deepgram(path, language):
    params = {"model": "nova-2", "smart_format": "true", "punctuate": "true"}
    if _lang(language):
        params["language"] = language
    else:
        params["detect_language"] = "true"
    with open(path, "rb") as f:
        r = requests.post("https://api.deepgram.com/v1/listen", params=params, data=f, timeout=900,
                          headers={"Authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}",
                                   "Content-Type": "audio/wav"})
    r.raise_for_status()
    ch = r.json()["results"]["channels"][0]
    alt = ch["alternatives"][0]
    words = [{"w": w.get("punctuated_word") or w["word"], "s": w["start"], "e": w["end"]} for w in alt["words"]]
    return {"words": words, "language": ch.get("detected_language") or language}


def _split_audio(path, seconds):
    import subprocess
    import wave
    with wave.open(path) as w:
        dur = w.getnframes() / w.getframerate()
    if dur <= seconds:
        return [(0.0, path)]
    out, t = [], 0.0
    while t < dur:
        p = f"{path}.{int(t)}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-t", str(seconds), "-i", path, p], check=True)
        out.append((t, p))
        t += seconds
    return out


def _lang_code(name):
    if not name:
        return None
    name = name.lower()
    for code, label in LANGUAGES:
        if name in (code, label.lower()):
            return code
    return name[:2]


def _punctuate(words, text):
    """Map punctuation from the full text back onto bare word tokens."""
    tokens = text.split()
    ti = 0
    for w in words:
        bare = re.sub(r"\W", "", w["w"]).lower()
        for j in range(ti, min(ti + 4, len(tokens))):
            if re.sub(r"\W", "", tokens[j]).lower() == bare:
                w["w"] = tokens[j]
                ti = j + 1
                break
    return words


# ---------------- sidecar transcripts ----------------
_TS = r"(\d+):(\d{2}):(\d{2})[,.](\d{3})"


def _ts(m):
    h, mi, s, ms = map(int, m)
    return h * 3600 + mi * 60 + s + ms / 1000


def parse_cues(text):
    cues = []
    blocks = re.split(r"\n\s*\n", text.replace("\r", ""))
    for b in blocks:
        m = re.search(_TS + r"\s*-->\s*" + _TS, b)
        if not m:
            continue
        g = m.groups()
        body = b[m.end():].strip()
        body = re.sub(r"<[^>]+>", "", body)
        body = " ".join(body.split())
        if body:
            cues.append((_ts(g[:4]), _ts(g[4:]), body))
    return cues


def _syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and n > 1:
        n -= 1
    return max(1, n)


def align_words(text, start, end):
    """Spread a cue's words across its time span, weighted by syllables, with short pauses after punctuation."""
    toks = text.split()
    if not toks:
        return []
    weights = [_syllables(t) + (0.6 if re.search(r"[.!?,;:]$", t) else 0) for t in toks]
    total = sum(weights)
    span = max(0.05, end - start)
    out, t = [], start
    for tok, wt in zip(toks, weights):
        d = span * wt / total
        speak = d * (0.75 if re.search(r"[.!?,;:]$", tok) else 0.95)
        out.append({"w": tok, "s": round(t, 3), "e": round(t + speak, 3)})
        t += d
    return out


def _speech_spans(audio_path):
    """Use ffmpeg silencedetect to find where speech actually happens (for plain-text transcripts)."""
    import subprocess
    p = subprocess.run(["ffmpeg", "-v", "info", "-i", audio_path, "-af", "silencedetect=noise=-35dB:d=0.35",
                        "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", p.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", p.stderr)]
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0
    spans, cur = [], 0.0
    for s, e in zip(starts, ends + [dur] * (len(starts) - len(ends))):
        if s - cur > 0.15:
            spans.append((cur, s))
        cur = e
    if dur - cur > 0.15:
        spans.append((cur, dur))
    return spans


def _sidecar(sidecar_path, audio_path, language):
    text = open(sidecar_path, encoding="utf-8", errors="ignore").read()
    cues = parse_cues(text)
    words = []
    if cues:
        for s, e, body in cues:
            words += align_words(body, s, e)
    else:
        # plain text: split into sentences, map them onto detected speech spans in order
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())) if s.strip()]
        spans = _speech_spans(audio_path)
        if not spans:
            raise TranscribeError("could not find speech in the audio")
        if len(spans) != len(sentences):
            # distribute sentences over the total speech time proportionally to length
            total_speech = sum(e - s for s, e in spans)
            lens = [len(s) for s in sentences]
            tot = sum(lens)
            t_cursor, out = 0.0, []
            for L in lens:
                out.append((t_cursor, t_cursor + total_speech * L / tot))
                t_cursor += total_speech * L / tot
            # map speech-time to wall time
            def wall(x):
                acc = 0.0
                for s, e in spans:
                    if x <= acc + (e - s):
                        return s + (x - acc)
                    acc += e - s
                return spans[-1][1]
            spans = [(wall(a), wall(b)) for a, b in out]
        for (s, e), sent in zip(spans, sentences):
            words += align_words(sent, s, e)
    return {"words": words, "language": _lang(language) or "en"}
