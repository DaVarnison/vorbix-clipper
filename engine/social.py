"""Direct posting and scheduling to social platforms.

Each connector uses the platform's official API. Accounts are normally connected with the Connect button, which
signs in through the Vorbix sign-in helper (auth-worker/, AUTH_URL below): it holds the developer-app secrets and
sends the tokens back to this app. Tokens can also be pasted by hand (then you need your own developer app).
A generic Webhook connector hands the file + caption to Zapier / Make / n8n.

Credentials per platform:
  youtube   {"refresh_token"} (+ "client_id","client_secret" if pasted) YouTube Data API v3, videos.insert (Shorts)
  tiktok    {"access_token"} (+ "refresh_token","expires_at")         Content Posting API, direct post (FILE_UPLOAD)
  instagram {"access_token","ig_user_id"}                            Graph API, media_type=REELS (resumable upload)
  facebook  {"access_token","page_id"}                               Graph API, page video_reels
  linkedin  {"access_token","author_urn"}                            Videos API + Posts API
  x         {"access_token"} (+ "refresh_token","expires_at")         v2 media upload (chunked) + v2 tweets
  webhook   {"url"}                                                  POST multipart: file, caption, platform
"""
import json
import math
import os
import threading
import time
import traceback

import requests

PLATFORMS = {
    "youtube": "YouTube Shorts", "tiktok": "TikTok", "instagram": "Instagram Reels", "facebook": "Facebook Reels",
    "linkedin": "LinkedIn", "x": "X (Twitter)", "webhook": "Webhook (Zapier / Make / n8n)",
}
AUTH_URL = os.environ.get("VORBIX_AUTH_URL", "https://vorbix-auth.varnison.workers.dev").rstrip("/")
CONNECTABLE = ["youtube", "tiktok", "instagram", "facebook", "linkedin", "x"]  # have a Connect (sign-in) button
REQUIRED = {"youtube": ["refresh_token"], "tiktok": ["access_token"],
            "instagram": ["access_token", "ig_user_id"], "facebook": ["access_token", "page_id"],
            "linkedin": ["access_token", "author_urn"], "x": ["access_token"], "webhook": ["url"]}
MANUAL = {**REQUIRED, "youtube": ["client_id", "client_secret", "refresh_token"]}  # fields when pasting by hand


class PostError(Exception):
    pass


def post(platform, creds, video_path, title, caption, public_url=None):
    fn = {"youtube": _youtube, "tiktok": _tiktok, "instagram": _instagram, "facebook": _facebook,
          "linkedin": _linkedin, "x": _x, "webhook": _webhook}.get(platform)
    if not fn:
        raise PostError(f"Unknown platform {platform}")
    missing = [k for k in REQUIRED[platform] if not creds.get(k)]
    if missing:
        raise PostError(f"Missing credentials: {', '.join(missing)}")
    return fn(creds, video_path, title, caption, public_url)


def fresh(platform, creds):
    """Return creds with a usable access token, renewing it if needed. Callers should save the result if it
    differs from what they passed (TikTok and X hand out a new refresh token each time)."""
    c = dict(creds)
    if platform == "youtube":
        if c.get("client_id") and c.get("client_secret"):  # pasted by hand with the user's own Google app
            t = _check(requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
                "client_id": c["client_id"], "client_secret": c["client_secret"],
                "refresh_token": c["refresh_token"], "grant_type": "refresh_token"})).json()
            c["access_token"] = t["access_token"]
        elif c.get("refresh_token"):
            c.update(_broker_refresh(platform, c["refresh_token"]))
    elif platform in ("tiktok", "x") and c.get("refresh_token") and c.get("expires_at", 0) < time.time() + 600:
        new = _broker_refresh(platform, c["refresh_token"])
        c.update({k: v for k, v in new.items() if v})
    elif platform == "linkedin" and c.get("expires_at") and c["expires_at"] < time.time():
        raise PostError("The LinkedIn sign-in has expired (LinkedIn allows 60 days). Connect LinkedIn again in "
                        "Social scheduler, then retry.")
    return c


def _broker_refresh(platform, refresh_token):
    try:
        r = requests.post(f"{AUTH_URL}/refresh/{platform}", json={"refresh_token": refresh_token}, timeout=30)
        body = r.json()
    except Exception as e:
        raise PostError(f"Couldn't reach the sign-in service to renew the {PLATFORMS[platform]} sign-in: {e}")
    if r.status_code >= 400 or "error" in body:
        raise PostError(f"The {PLATFORMS[platform]} sign-in couldn't be renewed ({body.get('error', r.status_code)}). "
                        "Connect the account again in Social scheduler, then retry.")
    return body


def _check(r):
    if r.status_code >= 400:
        raise PostError(f"{r.status_code}: {r.text[:500]}")
    return r


def _youtube(c, path, title, caption, _):
    tok = c.get("access_token") or fresh("youtube", c)["access_token"]
    meta = {"snippet": {"title": (title or "Clip")[:95] + (" #Shorts" if "#shorts" not in (title or "").lower() else ""),
                        "description": caption, "categoryId": "22"},
            "status": {"privacyStatus": c.get("privacy", "public"), "selfDeclaredMadeForKids": False}}
    init = _check(requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json",
                 "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(os.path.getsize(path))},
        data=json.dumps(meta), timeout=30))
    with open(path, "rb") as f:
        r = _check(requests.put(init.headers["Location"], data=f, timeout=1800,
                                headers={"Authorization": f"Bearer {tok}", "Content-Type": "video/mp4"}))
    vid = r.json()["id"]
    return {"id": vid, "url": f"https://youtube.com/shorts/{vid}"}


def _tiktok(c, path, title, caption, _):
    size = os.path.getsize(path)
    chunk = min(size, 10_000_000)
    n = max(1, size // chunk)
    h = {"Authorization": f"Bearer {c['access_token']}", "Content-Type": "application/json; charset=UTF-8"}
    init = _check(requests.post("https://open.tiktokapis.com/v2/post/publish/video/init/", headers=h, timeout=30,
                                json={"post_info": {"title": caption[:2200], "privacy_level": c.get(
                                    "privacy_level", "SELF_ONLY"), "disable_comment": False},
                                      "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                                                      "chunk_size": chunk, "total_chunk_count": n}})).json()["data"]
    with open(path, "rb") as f:
        for i in range(n):
            start = i * chunk
            data = f.read(chunk if i < n - 1 else size - start)
            _check(requests.put(init["upload_url"], data=data, timeout=600, headers={
                "Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{start + len(data) - 1}/{size}"}))
    return {"publish_id": init["publish_id"]}


def _instagram(c, path, title, caption, public_url):
    g = f"https://graph.facebook.com/v21.0/{c['ig_user_id']}"
    if public_url:  # a server with a public address: Instagram fetches the file itself
        cont = _check(requests.post(f"{g}/media", timeout=60, data={
            "media_type": "REELS", "video_url": public_url, "caption": caption,
            "access_token": c["access_token"]})).json()["id"]
    else:  # desktop: upload the file straight from this computer
        cont = _check(requests.post(f"{g}/media", timeout=60, data={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption,
            "access_token": c["access_token"]})).json()["id"]
        with open(path, "rb") as f:
            _check(requests.post(f"https://rupload.facebook.com/ig-api-upload/v21.0/{cont}", data=f, timeout=1800,
                                 headers={"Authorization": f"OAuth {c['access_token']}", "offset": "0",
                                          "file_size": str(os.path.getsize(path))}))
    for _ in range(60):
        st = requests.get(f"https://graph.facebook.com/v21.0/{cont}", timeout=30,
                          params={"fields": "status_code", "access_token": c["access_token"]}).json()
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") == "ERROR":
            raise PostError(f"Instagram processing failed: {st}")
        time.sleep(5)
    r = _check(requests.post(f"{g}/media_publish", timeout=60,
                             data={"creation_id": cont, "access_token": c["access_token"]})).json()
    return {"id": r.get("id")}


def _facebook(c, path, title, caption, _):
    base = f"https://graph.facebook.com/v21.0/{c['page_id']}/video_reels"
    start = _check(requests.post(base, timeout=30, data={"upload_phase": "start",
                                                         "access_token": c["access_token"]})).json()
    vid = start["video_id"]
    with open(path, "rb") as f:
        _check(requests.post(start["upload_url"], data=f, timeout=1800, headers={
            "Authorization": f"OAuth {c['access_token']}", "offset": "0",
            "file_size": str(os.path.getsize(path))}))
    _check(requests.post(base, timeout=60, data={"upload_phase": "finish", "video_id": vid,
                                                 "video_state": "PUBLISHED", "description": caption,
                                                 "access_token": c["access_token"]}))
    return {"id": vid}


def _linkedin(c, path, title, caption, _):
    h = {"Authorization": f"Bearer {c['access_token']}", "LinkedIn-Version": "202409",
         "X-Restli-Protocol-Version": "2.0.0", "Content-Type": "application/json"}
    size = os.path.getsize(path)
    init = _check(requests.post("https://api.linkedin.com/rest/videos?action=initializeUpload", headers=h,
                                timeout=30, json={"initializeUploadRequest": {
                                    "owner": c["author_urn"], "fileSizeBytes": size,
                                    "uploadCaptions": False, "uploadThumbnail": False}})).json()["value"]
    etags = []
    with open(path, "rb") as f:
        for ins in init["uploadInstructions"]:
            f.seek(ins["firstByte"])
            data = f.read(ins["lastByte"] - ins["firstByte"] + 1)
            r = _check(requests.put(ins["uploadUrl"], data=data, timeout=600,
                                    headers={"Content-Type": "application/octet-stream"}))
            etags.append(r.headers.get("etag"))
    _check(requests.post("https://api.linkedin.com/rest/videos?action=finalizeUpload", headers=h, timeout=30,
                         json={"finalizeUploadRequest": {"video": init["video"], "uploadToken": "",
                                                         "uploadedPartIds": etags}}))
    r = _check(requests.post("https://api.linkedin.com/rest/posts", headers=h, timeout=30, json={
        "author": c["author_urn"], "commentary": caption, "visibility": "PUBLIC",
        "distribution": {"feedDistribution": "MAIN_FEED"},
        "content": {"media": {"title": title, "id": init["video"]}}, "lifecycleState": "PUBLISHED"}))
    return {"id": r.headers.get("x-restli-id")}


def _x(c, path, title, caption, _):
    h = {"Authorization": f"Bearer {c['access_token']}"}
    size = os.path.getsize(path)
    init = _check(requests.post("https://api.x.com/2/media/upload/initialize", headers=h, timeout=30, json={
        "media_type": "video/mp4", "total_bytes": size, "media_category": "tweet_video"})).json()["data"]
    mid = init["id"]
    chunk = 4 * 1024 * 1024
    with open(path, "rb") as f:
        for i in range(math.ceil(size / chunk)):
            _check(requests.post(f"https://api.x.com/2/media/upload/{mid}/append", headers=h, timeout=300,
                                 data={"segment_index": i}, files={"media": f.read(chunk)}))
    fin = _check(requests.post(f"https://api.x.com/2/media/upload/{mid}/finalize", headers=h, timeout=60)).json()
    info = fin.get("data", {}).get("processing_info")
    while info and info.get("state") in ("pending", "in_progress"):
        time.sleep(info.get("check_after_secs", 3))
        info = requests.get("https://api.x.com/2/media/upload", headers=h, timeout=30,
                            params={"command": "STATUS", "media_id": mid}).json().get("data", {}).get("processing_info")
    r = _check(requests.post("https://api.x.com/2/tweets", headers=h, timeout=30,
                             json={"text": caption[:280], "media": {"media_ids": [mid]}})).json()
    return {"id": r["data"]["id"], "url": f"https://x.com/i/web/status/{r['data']['id']}"}


def _webhook(c, path, title, caption, public_url):
    with open(path, "rb") as f:
        r = _check(requests.post(c["url"], timeout=600, files={"file": (os.path.basename(path), f, "video/mp4")},
                                 data={"title": title, "caption": caption, "public_url": public_url or ""}))
    return {"status": r.status_code}


# ---------------------------------------------------------------- scheduler
class Scheduler(threading.Thread):
    """Checks for due posts every 20 s, renders the clip if needed, then posts it."""

    def __init__(self, ensure_render, public_url_for):
        super().__init__(daemon=True)
        self.ensure_render = ensure_render
        self.public_url_for = public_url_for

    def run(self):
        import db
        while True:
            try:
                due = db.q("SELECT * FROM posts WHERE status='scheduled' AND scheduled_at<=?", (time.time(),))
                for p in due:
                    db.update("posts", p["id"], status="posting")
                    try:
                        acct = db.q1("SELECT * FROM social_accounts WHERE id=?", (p["account_id"],))
                        clip = db.q1("SELECT * FROM clips WHERE id=?", (p["clip_id"],))
                        if not acct or not clip:
                            raise PostError("Account or clip no longer exists")
                        path = self.ensure_render(clip["id"])
                        creds = db.jload(acct["credentials"], {})
                        new = fresh(acct["platform"], creds)
                        if new != creds:
                            db.update("social_accounts", acct["id"], credentials=json.dumps(new))
                        res = post(acct["platform"], new, path, p.get("title") or clip["title"], p["caption"],
                                   self.public_url_for(clip["id"]))
                        db.update("posts", p["id"], status="posted", result=json.dumps(res))
                    except Exception as e:
                        traceback.print_exc()
                        db.update("posts", p["id"], status="failed", result=json.dumps({"error": str(e)[:800]}))
            except Exception:
                traceback.print_exc()
            time.sleep(20)
