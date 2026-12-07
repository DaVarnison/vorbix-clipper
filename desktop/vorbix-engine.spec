# PyInstaller spec for the Vorbix Clipper engine that the desktop app (desktop/src-tauri) starts.
# Build:  python -m PyInstaller desktop/vorbix-engine.spec --distpath <out> --workpath <tmp>
# Output: <out>/vorbix-engine/vorbix-engine.exe (+ _internal). The CUDA libraries are left out on purpose:
# they are ~1.5 GB, so the app downloads them as an optional "GPU pack" instead.
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [(os.path.join(ROOT, "static"), "static"), (os.path.join(ROOT, "fonts"), "fonts")]
datas += collect_data_files("faster_whisper")          # Silero VAD model
datas += collect_data_files("cv2", includes=["data/*.xml"])  # Haar face cascades
datas += collect_data_files("skimage", includes=["data/*.xml"])
# apprise finds its plugins by listing its own folder, so the .py files must exist on disk too
datas += collect_data_files("apprise", include_py_files=True)
hidden = (collect_submodules("engine") + collect_submodules("yt_dlp.extractor") + collect_submodules("apprise")
          + ["sklearn.utils._typedefs"])

a = Analysis(
    [os.path.join(ROOT, "desktop_entry.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["nvidia", "torch", "tkinter", "matplotlib", "IPython", "pytest"],
    noarchive=False,
)
# belt and braces: drop any CUDA/cuDNN DLL a hook pulled in anyway
a.binaries = [b for b in a.binaries if not os.path.basename(b[0]).lower().startswith(("cublas", "cudnn", "cufft", "nvrtc"))]
pyz = PYZ(a.pure)
ICON = os.path.join(SPECPATH, "src-tauri", "icons", "icon.ico")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="vorbix-engine", console=True,
          icon=ICON if os.path.exists(ICON) else None)
coll = COLLECT(exe, a.binaries, a.datas, name="vorbix-engine")
