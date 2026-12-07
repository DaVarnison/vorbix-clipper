"""New-version notices through the user's own notification links (Settings > Notifications: Discord, ntfy, ...).

The desktop app itself offers the update when it starts (Tauri updater, desktop/src-tauri/src/main.rs); this
also pings people who leave the app closed or open for days. It checks the latest GitHub release twice a day,
only in the desktop app (VORBIX_VERSION is set by the shell), and sends one message per new version.
"""
import threading
import time

import requests

import db

REPO = "DaVarnison/vorbix-clipper"
CHECK_EVERY = 12 * 3600


def _ver(s):
    try:
        return tuple(int(x) for x in s.strip().lstrip("v").split("-")[0].split("."))
    except ValueError:
        return ()


def latest():
    r = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=20,
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "vorbix-clipper"})
    if r.status_code == 404:
        return None  # no release yet
    r.raise_for_status()
    j = r.json()
    return {"version": j["tag_name"].lstrip("v"), "url": j["html_url"]}


def check_once(current):
    from engine import notify
    rel = latest()
    if not rel or _ver(rel["version"]) <= _ver(current):
        return None
    if db.get_setting("update_notified") != rel["version"] and notify.urls():
        notify.send("update available", f"Vorbix Clipper {rel['version']} is out (you have {current}). "
                                        f"Open the app and it will offer to update, or get it at {rel['url']}")
        db.set_setting("update_notified", rel["version"])
    return rel


def start(current):
    if not current:
        return

    def loop():
        time.sleep(60)  # let the app settle first
        while True:
            try:
                check_once(current)
            except Exception:
                pass  # offline or rate-limited: try again later
            time.sleep(CHECK_EVERY)

    threading.Thread(target=loop, daemon=True).start()
