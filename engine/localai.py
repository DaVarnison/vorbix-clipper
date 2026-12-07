"""Built-in local AI: the app's own copy of Ollama (https://ollama.com, MIT), so friends don't install anything.

When someone says yes to local AI (in the Windows installer, on the desktop app's first launch, or with the
Settings button), setup():
  1. downloads Ollama's official standalone build from its GitHub release (checked against the release's
     sha256sum.txt) into <data>/ollama/bin, unless an Ollama is already running on this computer;
  2. starts it on its own port (127.0.0.1:11435, models in <data>/ollama/models), quietly in the background;
  3. downloads the default model and turns local AI on.
The managed Ollama is started again whenever the engine starts, and stops with it: the desktop app ends the
engine's whole process tree (Windows) or process group (Mac) when its window closes.
A separately installed Ollama (the tray app on 11434) is used instead when it's running.
"""
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile

import requests

import db

VERSION = "v0.40.21"
RELEASE = f"https://github.com/ollama/ollama/releases/download/{VERSION}"
EXTERNAL_URL = "http://127.0.0.1:11434"
MANAGED_PORT = 11435
MANAGED_URL = f"http://127.0.0.1:{MANAGED_PORT}"
DEFAULT_MODEL = "qwen2.5:3b"
SIZES = {"ollama-windows-amd64.zip": 1.7, "ollama-darwin.tgz": 0.2}  # GB, for the prompt
MODEL_GB = 1.9

_proc = None
_lock = threading.Lock()
_setup = {"state": "idle", "phase": "", "progress": 0.0, "error": None}


def asset():
    """The release file for this computer, or None where setup isn't offered (use ollama.com instead)."""
    m = platform.machine().lower()
    if sys.platform == "win32" and m in ("amd64", "x86_64"):
        return "ollama-windows-amd64.zip"
    if sys.platform == "darwin":
        return "ollama-darwin.tgz"  # universal: Apple Silicon and Intel
    return None


def download_gb():
    """Rough total download for the prompt: Ollama (unless one is already here) plus the default model."""
    a = asset()
    return round((0 if (installed() or external_running()) else SIZES.get(a, 0)) + MODEL_GB, 1)


def root():
    return os.path.join(db.DATA_DIR, "ollama")


def exe():
    name = "ollama.exe" if sys.platform == "win32" else "ollama"
    return os.path.join(root(), "bin", name)


def installed():
    return os.path.isfile(exe())


def _up(url, timeout=1.5):
    try:
        return requests.get(f"{url}/api/version", timeout=timeout).ok
    except requests.RequestException:
        return False


def external_running():
    return _up(EXTERNAL_URL)


def managed_running():
    return _up(MANAGED_URL)


def url():
    """Where to reach Ollama: an explicit setting, else the app's own copy once installed, else the default."""
    override = os.environ.get("VORBIX_OLLAMA_URL") or db.get_setting("ollama_url")
    if override:
        return override.rstrip("/")
    return MANAGED_URL if installed() else EXTERNAL_URL


def ensure_running(wait=30):
    """Start the app's own Ollama if it's installed and not already answering. Returns True when it's up."""
    global _proc
    if not installed() or os.environ.get("VORBIX_OLLAMA_URL") or db.get_setting("ollama_url"):
        return False
    with _lock:
        if managed_running():
            return True
        if _proc is None or _proc.poll() is not None:
            models = os.path.join(root(), "models")
            os.makedirs(models, exist_ok=True)
            logs = os.path.join(db.DATA_DIR, "logs")
            os.makedirs(logs, exist_ok=True)
            env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{MANAGED_PORT}", OLLAMA_MODELS=models,
                       OLLAMA_NOPRUNE="1")
            kw = {}
            if sys.platform == "win32":
                kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            log = open(os.path.join(logs, "ollama.log"), "ab")
            _proc = subprocess.Popen([exe(), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log,
                                     stderr=subprocess.STDOUT, cwd=os.path.dirname(exe()), **kw)
        t = time.time()
        while time.time() - t < wait:
            if managed_running():
                return True
            if _proc.poll() is not None:
                return False
            time.sleep(0.3)
    return managed_running()


def stop():
    global _proc
    with _lock:
        if _proc is not None and _proc.poll() is None:
            _proc.terminate()
            try:
                _proc.wait(10)
            except subprocess.TimeoutExpired:
                _proc.kill()
        _proc = None


def on_boot():
    """Engine start: apply the installer's answer, and bring the app's own Ollama up in the background."""
    import atexit
    atexit.register(stop)  # a normal engine exit; the desktop app also ends the whole process tree
    choice = (os.environ.get("VORBIX_LOCAL_AI") or "").strip().lower()
    if choice in ("yes", "no") and not db.get_setting("local_ai_offer"):
        db.set_setting("local_ai_offer", choice)
        if choice == "yes":
            setup()
            return
    if installed():
        threading.Thread(target=ensure_running, daemon=True).start()


def should_offer():
    """Ask on the desktop app's first launch (the Windows installer usually asked already)."""
    from engine import llm
    return (os.environ.get("VORBIX_DESKTOP") == "1" and asset() is not None
            and not db.get_setting("local_ai_offer") and not llm.ollama_model())


def status():
    return {"supported": asset() is not None, "installed": installed(), "offer": should_offer(),
            "download_gb": download_gb() if asset() else None, "setup": dict(_setup)}


# ------------------------------------------------------------------ setup
def _download(name, dest, lo, hi):
    sums = requests.get(f"{RELEASE}/sha256sum.txt", timeout=30)
    sums.raise_for_status()
    want = next((ln.split()[0] for ln in sums.text.splitlines() if ln.strip().endswith(name)), None)
    if not want:
        raise RuntimeError(f"No checksum published for {name}")
    h = hashlib.sha256()
    with requests.get(f"{RELEASE}/{name}", stream=True, timeout=(10, 120)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if total:
                    _setup["progress"] = round(lo + (hi - lo) * done / total, 3)
    if h.hexdigest() != want:
        raise RuntimeError("The Ollama download was corrupted. Try again.")


def _skip(member, nvidia):
    """Leave out GPU libraries this computer can't use (NVIDIA's are most of the Windows download)."""
    p = member.replace("\\", "/").lower()
    return not nvidia and "/cuda_v" in p


def _extract(archive, out, nvidia):
    tmp = out + ".partial"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                if m.is_dir() or _skip(m.filename, nvidia):
                    continue
                target = os.path.realpath(os.path.join(tmp, m.filename))
                if not target.startswith(os.path.realpath(tmp) + os.sep):
                    raise RuntimeError("Unsafe path in the Ollama download")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(m) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
    else:
        with tarfile.open(archive) as t:
            t.extractall(tmp, filter="data")
    # the executable may sit in a subfolder; move that folder's contents up to bin/
    name = os.path.basename(exe())
    for d, _, files in os.walk(tmp):
        if name in files:
            if d != tmp:
                for f in os.listdir(d):
                    shutil.move(os.path.join(d, f), os.path.join(tmp, f))
            break
    else:
        raise RuntimeError("The Ollama download didn't contain the ollama program")
    if sys.platform != "win32":
        os.chmod(os.path.join(tmp, name), 0o755)
    shutil.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)


def _run(model):
    from engine import gpu, llm
    dl = os.path.join(root(), "_download")
    try:
        if not installed() and not external_running():
            os.makedirs(dl, exist_ok=True)
            name = asset()
            archive = os.path.join(dl, name)
            _setup.update(phase="Downloading Ollama", progress=0.0)
            _download(name, archive, 0.0, 0.45)
            _setup.update(phase="Unpacking", progress=0.46)
            _extract(archive, os.path.join(root(), "bin"), nvidia=(gpu.encoder() == "nvenc"))
            os.remove(archive)
        _setup.update(phase="Starting local AI", progress=0.48)
        if installed() and not ensure_running(wait=60):
            raise RuntimeError("Ollama didn't start. Details are in logs/ollama.log in the data folder.")
        _setup.update(phase="Downloading the AI model", progress=0.5)
        llm.pull_blocking(model, lambda f: _setup.update(progress=round(0.5 + 0.5 * f, 3)))
        db.set_setting("ollama_model", model)
        db.set_setting("local_ai_offer", "yes")
        _setup.update(state="done", phase="Ready", progress=1.0, error=None)
    except Exception as e:
        _setup.update(state="failed", error=str(e)[:400])
    finally:
        shutil.rmtree(dl, ignore_errors=True)


def setup(model=DEFAULT_MODEL):
    with _lock:
        if _setup["state"] == "running":
            return dict(_setup)
        _setup.update(state="running", phase="Starting", progress=0.0, error=None)
    threading.Thread(target=_run, args=(model,), daemon=True).start()
    return dict(_setup)
