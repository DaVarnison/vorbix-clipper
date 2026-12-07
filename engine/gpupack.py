"""Optional "GPU pack" for the desktop app on Windows with an NVIDIA card.

Speech recognition (faster-whisper / CTranslate2) runs ~5-10x faster on an NVIDIA GPU, but needs NVIDIA's CUDA
libraries (cuBLAS, cuDNN), about 2 GB. They're too big for the installer, so Settings offers to download them
once: the official NVIDIA wheels from PyPI, checked against PyPI's SHA-256, with only their DLLs kept in
<data>/gpu/<package>/bin (transcribe.py adds those folders to the DLL search path).
"""
import hashlib
import os
import shutil
import threading
import zipfile

import requests

import db

# (PyPI package, version, folder inside the wheel's nvidia/ package). Versions known to work with CTranslate2 4.x.
PACKAGES = [
    ("nvidia-cublas-cu12", "12.9.2.10", "cublas"),
    ("nvidia-cudnn-cu12", "9.29.0.40", "cudnn"),
    ("nvidia-cuda-nvrtc-cu12", "12.9.86", "cuda_nvrtc"),
]
_state = {"state": "idle", "progress": 0.0, "error": None}
_lock = threading.Lock()


def gpu_dir():
    return os.path.join(db.DATA_DIR, "gpu")


def installed():
    for _, _, sub in PACKAGES:
        b = os.path.join(gpu_dir(), sub, "bin")
        if not (os.path.isdir(b) and any(f.lower().endswith(".dll") for f in os.listdir(b))):
            return False
    return True


def bundled():
    """CUDA libraries already importable (a developer setup with the pip wheels installed)."""
    try:
        import nvidia  # noqa: F401
        return True
    except ImportError:
        return False


def status():
    from engine import gpu
    s = dict(_state)
    s["available"] = os.name == "nt" and gpu.nvenc()  # an NVIDIA card on Windows
    s["installed"] = installed() or bundled()
    if s["installed"] and s["state"] == "idle":
        s["state"] = "done"
    return s


def _wheel(name, version):
    j = requests.get(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30)
    j.raise_for_status()
    for u in j.json()["urls"]:
        if u["filename"].endswith("win_amd64.whl"):
            return u["url"], u["size"], u["digests"]["sha256"]
    raise RuntimeError(f"No Windows download found for {name} {version}")


def _run():
    dl = os.path.join(gpu_dir(), "_download")
    try:
        os.makedirs(dl, exist_ok=True)
        wheels = [_wheel(n, v) for n, v, _ in PACKAGES]
        total, done = sum(w[1] for w in wheels), 0
        for (name, _, sub), (url, _, sha) in zip(PACKAGES, wheels):
            path = os.path.join(dl, f"{name}.whl")
            h = hashlib.sha256()
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        h.update(chunk)
                        done += len(chunk)
                        _state["progress"] = round(0.97 * done / total, 3)
            if h.hexdigest() != sha:
                raise RuntimeError(f"{name} download was corrupted; try again")
            out = os.path.join(gpu_dir(), sub, "bin")
            tmp = out + ".partial"
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            prefix = f"nvidia/{sub}/bin/"
            with zipfile.ZipFile(path) as z:
                for m in z.namelist():
                    if m.startswith(prefix) and m.lower().endswith(".dll"):
                        with z.open(m) as src, open(os.path.join(tmp, os.path.basename(m)), "wb") as dst:
                            shutil.copyfileobj(src, dst)
            shutil.rmtree(out, ignore_errors=True)
            os.replace(tmp, out)
            os.remove(path)
        from engine import transcribe
        transcribe._add_cuda_dll_dirs()
        transcribe._WHISPER_CACHE.clear()
        _state.update(state="done", progress=1.0, error=None)
    except Exception as e:
        _state.update(state="failed", error=str(e)[:500])
    finally:
        shutil.rmtree(dl, ignore_errors=True)


def start():
    with _lock:
        if _state["state"] == "downloading":
            return status()
        _state.update(state="downloading", progress=0.0, error=None)
        threading.Thread(target=_run, daemon=True).start()
    return status()
