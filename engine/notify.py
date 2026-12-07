"""Notifications when a video finishes (or fails), through Apprise (https://github.com/caronc/apprise, MIT).

One Apprise URL per line in Settings reaches almost any service, for example:
  https://discord.com/api/webhooks/<id>/<token>   a Discord channel (Server settings > Integrations > Webhooks)
  ntfy://<topic>                                  the ntfy phone app (https://ntfy.sh), subscribed to that topic;
                                                  topics are public, so pick a random, hard-to-guess name
  tgram://<bot_token>/<chat_id>                   Telegram
  pover://<user_key>@<app_token>                  Pushover
The URLs stay in this computer's database and are only sent to the services they name."""
import threading
import traceback

import db

EXAMPLES = [
    ("Discord", "https://discord.com/api/webhooks/123/abc"),
    ("ntfy (phone app)", "ntfy://vorbix-k3x9q2m7wd"),
    ("Telegram", "tgram://bot_token/chat_id"),
]


def urls():
    return [u.strip() for u in (db.get_setting("notify_urls") or "").splitlines()
            if u.strip() and not u.strip().startswith("#")]


def on_failure():
    return db.get_setting("notify_failures", "1") == "1"


def _apprise(targets):
    import apprise
    a = apprise.Apprise()
    bad = [u for u in targets if not a.add(u)]
    return a, bad


def check(targets):
    """URLs Apprise can't understand, so Settings can flag typos before saving."""
    try:
        return _apprise(targets)[1]
    except ImportError:
        return []


def send_now(title, body, targets=None):
    """Send and wait. Returns (ok, message) for the Settings 'Send test' button."""
    targets = urls() if targets is None else targets
    if not targets:
        return False, "Add at least one notification URL first."
    try:
        a, bad = _apprise(targets)
    except ImportError:
        return False, "Notifications need the apprise package (pip install apprise)."
    if bad:
        return False, "Not a notification URL Apprise understands: " + ", ".join(bad)
    ok = a.notify(title=f"Vorbix Clipper: {title}", body=body)
    return bool(ok), "Sent." if ok else "The service didn't accept it. Check the URL."


def send(title, body, failure=False):
    """Fire and forget (videos finishing or failing, new app versions): never blocks or breaks anything."""
    if not urls() or (failure and not on_failure()):
        return

    def run():
        try:
            send_now(title, body)
        except Exception:
            traceback.print_exc()

    threading.Thread(target=run, daemon=True).start()
