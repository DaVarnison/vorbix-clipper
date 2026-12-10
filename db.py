"""SQLite storage for projects, transcripts, clips, brand kits, social accounts and scheduled posts."""
import json
import os
import sqlite3
import threading
import time

DATA_DIR = os.environ.get("VORBIX_DATA", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
DB_PATH = os.path.join(DATA_DIR, "vorbix.db")
_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created_at REAL);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT, source_type TEXT, source_url TEXT, file_path TEXT, proxy_path TEXT, thumb_path TEXT,
  duration REAL DEFAULT 0, width INTEGER, height INTEGER, fps REAL,
  language TEXT DEFAULT 'auto', status TEXT DEFAULT 'queued', stage TEXT, progress REAL DEFAULT 0,
  error TEXT, options TEXT DEFAULT '{}', credits_used INTEGER DEFAULT 0, folder_id INTEGER,
  asr_engine TEXT, ai_engine TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS transcripts (
  project_id INTEGER PRIMARY KEY, words TEXT, language TEXT, faces TEXT);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER, rank INTEGER,
  start REAL, end REAL, title TEXT, description TEXT, hashtags TEXT,
  score INTEGER, breakdown TEXT, reason TEXT, keywords TEXT,
  edits TEXT DEFAULT '{}', render_path TEXT, render_status TEXT, render_progress REAL DEFAULT 0,
  render_error TEXT, feedback INTEGER DEFAULT 0, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS brand_kits (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, settings TEXT, logo_path TEXT,
  is_default INTEGER DEFAULT 0, created_at REAL);
CREATE TABLE IF NOT EXISTS social_accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, display_name TEXT, credentials TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, clip_id INTEGER, account_id INTEGER, platform TEXT,
  caption TEXT, scheduled_at REAL, status TEXT DEFAULT 'scheduled', result TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS credit_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER, amount INTEGER, note TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS edits (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, timeline TEXT, render_status TEXT, render_progress REAL,
  render_path TEXT, render_error TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, path TEXT, duration REAL, created_at REAL);
"""


def conn():
    c = getattr(_local, "conn", None)
    if c is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn = c
    return c


def init():
    c = conn()
    c.executescript(SCHEMA)
    if "title" not in [r[1] for r in c.execute("PRAGMA table_info(posts)")]:
        c.execute("ALTER TABLE posts ADD COLUMN title TEXT")  # added in 0.2.4: post title separate from caption
    c.commit()
    if not get_setting("plan"):
        # New accounts start on a Pro trial, the way the product onboards new users.
        set_setting("plan", "pro_trial")
        set_setting("cycle_start", str(time.time()))
    if not c.execute("SELECT 1 FROM brand_kits LIMIT 1").fetchone():
        from engine.captions import DEFAULT_BRAND
        insert("brand_kits", name="Default template", settings=json.dumps(DEFAULT_BRAND),
               is_default=1, created_at=time.time())


def q(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def insert(table, **kw):
    keys = ",".join(kw)
    ph = ",".join("?" * len(kw))
    cur = conn().execute(f"INSERT INTO {table} ({keys}) VALUES ({ph})", tuple(kw.values()))
    conn().commit()
    return cur.lastrowid


def update(table, row_id, **kw):
    if not kw:
        return
    sets = ",".join(f"{k}=?" for k in kw)
    conn().execute(f"UPDATE {table} SET {sets} WHERE id=?", tuple(kw.values()) + (row_id,))
    conn().commit()


def delete(table, row_id):
    conn().execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
    conn().commit()


def get_setting(key, default=None):
    r = conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_setting(key, value):
    conn().execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, str(value)))
    conn().commit()


def jload(s, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except Exception:
        return default
