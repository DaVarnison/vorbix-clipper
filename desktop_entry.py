"""Entry point of the packaged engine (PyInstaller) that the Vorbix Clipper desktop app starts.

The Rust/Tauri shell runs this exe with PORT, VORBIX_DATA and PATH (bundled ffmpeg) set, waits for /api/meta to
answer, then shows the UI. `vorbix-engine --yt-dlp ARGS` runs the bundled yt-dlp, since a frozen app has no
`python -m yt_dlp`.
"""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--yt-dlp":
        import yt_dlp
        sys.exit(yt_dlp.main(sys.argv[2:]))
    os.environ.setdefault("HOST", "127.0.0.1")  # the desktop app is only for this computer
    os.environ.setdefault("VORBIX_UNLIMITED", "1")
    if sys.stdout is None or sys.stderr is None:  # no console: keep prints from crashing
        log = open(os.devnull, "w")
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    import app
    app.main()
