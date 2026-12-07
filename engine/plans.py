"""Plan and credit framing. 1 credit = 1 minute of source video processed. No real payments.

Set VORBIX_UNLIMITED=1 to run without plans or credits (a self-hosted, free install): every feature is on,
nothing is charged, and the UI hides credits and upgrade prompts."""
import math
import os
import time

import db

UNLIMITED = os.environ.get("VORBIX_UNLIMITED", "").strip().lower() in ("1", "true", "yes", "on")

PLANS = {
    "free": {
        "name": "Free", "price_month": 0, "price_year_month": 0, "credits_month": 60,
        "tagline": "Try AI clipping on your own videos",
        "features": ["60 credits / month", "AI clipping", "Animated captions", "Auto Reframe",
                     "Up to 1080p exports", "Watermark on exports", "Clips kept for 3 days", "1 brand template"],
        "watermark": True, "virality_score": False, "broll": False, "scheduler": False,
        "brand_kits": 1, "editor": True, "max_clip_lengths": ["<30s", "30s-60s", "60s-90s"],
    },
    "starter": {
        "name": "Starter", "price_month": 15, "price_year_month": None, "credits_month": 150,
        "tagline": "For individual creators",
        "features": ["150 credits / month", "Everything in Free", "No watermark", "Virality Score",
                     "Filler-word and silence removal", "Auto-post to YouTube, TikTok, Instagram",
                     "Faster processing queue"],
        "watermark": False, "virality_score": True, "broll": False, "scheduler": True,
        "brand_kits": 1, "editor": True, "max_clip_lengths": None,
    },
    "pro": {
        "name": "Pro", "price_month": 29, "price_year_month": 14.5, "credits_month": 300,
        "tagline": "For professional creators, marketers and teams",
        "features": ["300 credits / month (3,600 / year on annual)", "Everything in Starter", "AI B-roll",
                     "Social scheduler for every connected platform", "2 brand templates",
                     "Team workspace (2 seats)", "Clip lengths up to 15 minutes", "Export to XML (Premiere / Resolve)"],
        "watermark": False, "virality_score": True, "broll": True, "scheduler": True,
        "brand_kits": 2, "editor": True, "max_clip_lengths": None,
    },
    "business": {
        "name": "Business", "price_month": None, "price_year_month": None, "credits_month": 10000,
        "tagline": "Custom credits, seats and API access",
        "features": ["Everything in Pro", "Custom credit packs", "Priority processing",
                     "Custom seats", "API access", "Dedicated support channel"],
        "watermark": False, "virality_score": True, "broll": True, "scheduler": True,
        "brand_kits": 100, "editor": True, "max_clip_lengths": None,
    },
}
PLANS["pro_trial"] = dict(PLANS["pro"], name="Pro trial", credits_month=90,
                          tagline="New accounts get a Pro trial with 90 credits")
UNLIMITED_PLAN = dict(PLANS["business"], name="Unlimited", credits_month=None, tagline="Self-hosted: no limits",
                      features=["Every feature", "No credit limit", "No watermark"])


def current_plan_key():
    return "unlimited" if UNLIMITED else db.get_setting("plan", "pro_trial")


def current_plan():
    return UNLIMITED_PLAN if UNLIMITED else PLANS[current_plan_key()]


def _cycle_start():
    start = float(db.get_setting("cycle_start", time.time()))
    # monthly reset
    if time.time() - start > 30 * 86400:
        start = time.time()
        db.set_setting("cycle_start", start)
    return start


def credits_used():
    start = _cycle_start()
    r = db.q1("SELECT COALESCE(SUM(amount),0) s FROM credit_ledger WHERE created_at>=?", (start,))
    return int(r["s"])


def credits_left():
    if UNLIMITED:
        return math.inf
    return max(0, current_plan()["credits_month"] - credits_used())


def credits_for(duration_s):
    return max(1, math.ceil(duration_s / 60.0))


def charge(project_id, duration_s, note="Video processing"):
    if UNLIMITED:
        return 0
    amt = credits_for(duration_s)
    db.insert("credit_ledger", project_id=project_id, amount=amt, note=note, created_at=time.time())
    return amt


def summary():
    key = current_plan_key()
    p = current_plan()
    if UNLIMITED:  # JSON has no infinity; the UI checks `unlimited`
        return {"key": key, "plan": p, "unlimited": True, "credits_total": None, "credits_used": 0,
                "credits_left": None, "cycle_start": None, "plans": {}}
    return {"key": key, "plan": p, "unlimited": False, "credits_total": p["credits_month"],
            "credits_used": credits_used(),
            "credits_left": credits_left(), "cycle_start": _cycle_start(),
            "plans": {k: v for k, v in PLANS.items() if k != "pro_trial"}}
