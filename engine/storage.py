"""Settings > Storage: where the desktop app keeps its files (videos, clips, the local AI model, the database).

The desktop shell reads the folder from <config>/data_dir.txt at start (desktop/src-tauri/src/main.rs) and passes
VORBIX_CONFIG_DIR and VORBIX_DEFAULT_DATA, so this can change it. Changing it can copy everything to the new folder
first (the database through SQLite's backup, so it's consistent); the switch happens when the app restarts, and
the new folder remembers the old one so Settings can offer to delete it. Outside the desktop app (running from
source, Docker) the folder is set with VORBIX_DATA and this only reports it.
"""
import os
import shutil
import sqlite3
import threading

import db

_copy = {"state": "idle", "progress": 0.0, "error": None, "target": None}


def config_dir():
    return os.environ.get("VORBIX_CONFIG_DIR") or None


def default_dir():
    return os.environ.get("VORBIX_DEFAULT_DATA") or None


def _norm(p):
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/")


def _read_text(path):
    try:
        b = open(path, "rb").read()
    except OSError:
        return None
    s = b[2:].decode("utf-16-le", "replace") if b.startswith(b"\xff\xfe") else b.decode("utf-8-sig", "replace")
    return s.strip().strip("\0") or None


def configured():
    """The folder the app will use after its next start."""
    cfg = config_dir()
    if not cfg:
        return db.DATA_DIR
    return _read_text(os.path.join(cfg, "data_dir.txt")) or default_dir() or db.DATA_DIR


def _write_choice(path):
    cfg = config_dir()
    os.makedirs(cfg, exist_ok=True)
    f = os.path.join(cfg, "data_dir.txt")
    if default_dir() and _norm(path) == _norm(default_dir()):
        if os.path.exists(f):
            os.remove(f)
        return
    with open(f, "wb") as fh:  # UTF-16LE with a BOM, like the Windows installer writes it
        fh.write(b"\xff\xfe" + path.encode("utf-16-le"))


def size_of(path):
    total = 0
    for d, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(d, name))
            except OSError:
                pass
    return total


def info():
    used = size_of(db.DATA_DIR)
    try:
        free = shutil.disk_usage(db.DATA_DIR).free
    except OSError:
        free = None
    old = db.get_setting("old_data_dir")
    if old and (not os.path.isdir(old) or _norm(old) == _norm(db.DATA_DIR)):
        old = None
    pending = configured()
    return {"path": db.DATA_DIR, "used": used, "free": free, "can_change": bool(config_dir()),
            "default": default_dir(),
            "pending": pending if _norm(pending) != _norm(db.DATA_DIR) else None,
            "old": old, "old_size": size_of(old) if old else 0, "copy": dict(_copy)}


def _busy():
    if db.q1("SELECT id FROM projects WHERE status IN ('queued','uploading','processing') LIMIT 1"):
        return "A video is still processing. Wait until it's done, then change the folder."
    if db.q1("SELECT id FROM clips WHERE render_status IN ('queued','rendering') LIMIT 1"):
        return "A clip is still exporting. Wait until it's done, then change the folder."
    return None


def check_target(path, copy):
    """Returns (normalised path, error message or None)."""
    path = (path or "").strip().strip('"')
    if not path or not os.path.isabs(path):
        return path, "Enter a full folder path, like D:\\Vorbix Clipper"
    path = os.path.abspath(path)
    cur = _norm(db.DATA_DIR)
    if _norm(path) == cur:
        return path, "That's the folder it already uses."
    if _norm(path).startswith(cur + os.sep) or cur.startswith(_norm(path) + os.sep):
        return path, "Pick a folder that isn't inside (or around) the current one."
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".vorbix-write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        return path, f"Can't write to that folder: {e.strerror or e}"
    if copy and os.path.exists(os.path.join(path, "vorbix.db")):
        return path, "That folder already has Vorbix Clipper files. Use it without copying, or pick an empty folder."
    if copy:
        need = size_of(db.DATA_DIR)
        free = shutil.disk_usage(path).free
        if need > free - 1_000_000_000:
            return path, f"Not enough space there: copying needs {need / 1e9:.1f} GB and {free / 1e9:.1f} GB is free."
    return path, None


def _run_copy(target):
    src = db.DATA_DIR
    try:
        total = max(1, size_of(src))
        done = 0
        for d, dirs, files in os.walk(src):
            rel = os.path.relpath(d, src)
            out = os.path.join(target, rel) if rel != "." else target
            os.makedirs(out, exist_ok=True)
            for name in files:
                if rel == "." and name.startswith("vorbix.db"):
                    continue  # the database is copied below, consistently
                s, t = os.path.join(d, name), os.path.join(out, name)
                try:
                    shutil.copy2(s, t)
                except OSError:
                    if not name.endswith(".log"):
                        raise
                try:
                    done += os.path.getsize(s)
                except OSError:
                    pass
                _copy["progress"] = round(min(0.97, done / total), 3)
        dst = sqlite3.connect(os.path.join(target, "vorbix.db"))
        with dst:
            db.conn().backup(dst)
            dst.execute("INSERT INTO settings(key,value) VALUES('old_data_dir',?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (src,))
        dst.close()
        _write_choice(target)
        _copy.update(state="done", progress=1.0)
    except Exception as e:
        _copy.update(state="failed", error=str(e)[:300])


def change(path, copy):
    if not config_dir():
        raise ValueError("The storage folder is set with VORBIX_DATA here.")
    if _copy["state"] == "copying":
        raise ValueError("Already copying.")
    path, problem = check_target(path, copy)
    if problem:
        raise ValueError(problem)
    if copy:
        problem = _busy()
        if problem:
            raise ValueError(problem)
        _copy.update(state="copying", progress=0.0, error=None, target=path)
        threading.Thread(target=_run_copy, args=(path,), daemon=True).start()
    else:
        _write_choice(path)
        _copy.update(state="done", progress=1.0, error=None, target=path)
    return info()


def use_default():
    if not config_dir() or not default_dir():
        raise ValueError("No default folder here.")
    return change(default_dir(), copy=False)


def delete_old():
    old = db.get_setting("old_data_dir")
    if not old or not os.path.isdir(old) or _norm(old) == _norm(db.DATA_DIR):
        raise ValueError("There's no old folder to delete.")
    if not os.path.exists(os.path.join(old, "vorbix.db")):
        raise ValueError("That folder doesn't look like a Vorbix Clipper folder, so it wasn't touched.")
    # everything but the database first: it marks the folder as ours, so a retry after a partial delete still works
    for name in os.listdir(old):
        p = os.path.join(old, name)
        if name == "vorbix.db":
            continue
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                os.remove(p)
            except OSError:
                pass
    if os.listdir(old) == ["vorbix.db"]:
        shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(old):
        left = size_of(old)
        raise ValueError(f"Some files ({left / 1e6:.0f} MB) couldn't be deleted, probably because another program "
                         f"has them open. Close it and try again, or delete {old} yourself.")
    db.set_setting("old_data_dir", "")
    return info()
