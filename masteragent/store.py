"""SQLite: agents, tasks, each task's timeline, where each agent's chat for a task is, and the
advisor's entries and access tokens."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid

from . import config

_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
  key TEXT PRIMARY KEY, name TEXT, maker TEXT, home TEXT, url_match TEXT, color TEXT,
  port INTEGER, created REAL, enabled INTEGER DEFAULT 1, driver TEXT DEFAULT 'web', settings TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, created REAL, updated REAL, prompt TEXT, title TEXT, status TEXT,
  result TEXT, state TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, ts REAL, kind TEXT, agent TEXT, text TEXT
);
CREATE INDEX IF NOT EXISTS events_task ON events(task_id, id);
CREATE TABLE IF NOT EXISTS threads (
  task_id TEXT, agent TEXT, ref TEXT, seen INTEGER DEFAULT 0, PRIMARY KEY(task_id, agent)
);
CREATE TABLE IF NOT EXISTS advisor (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, title TEXT, body TEXT, tags TEXT DEFAULT '',
  secret TEXT DEFAULT '', created REAL, updated REAL, author TEXT DEFAULT ''
);
CREATE VIRTUAL TABLE IF NOT EXISTS advisor_fts USING fts5(title, body, tags, content='advisor', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS advisor_ai AFTER INSERT ON advisor BEGIN
  INSERT INTO advisor_fts(rowid, title, body, tags) VALUES (new.id, new.title, new.body, new.tags); END;
CREATE TRIGGER IF NOT EXISTS advisor_ad AFTER DELETE ON advisor BEGIN
  INSERT INTO advisor_fts(advisor_fts, rowid, title, body, tags) VALUES('delete', old.id, old.title, old.body, old.tags); END;
CREATE TRIGGER IF NOT EXISTS advisor_au AFTER UPDATE ON advisor BEGIN
  INSERT INTO advisor_fts(advisor_fts, rowid, title, body, tags) VALUES('delete', old.id, old.title, old.body, old.tags);
  INSERT INTO advisor_fts(rowid, title, body, tags) VALUES (new.id, new.title, new.body, new.tags); END;
CREATE TABLE IF NOT EXISTS advisor_tokens (
  token TEXT PRIMARY KEY, label TEXT, can_write INTEGER DEFAULT 1, can_secrets INTEGER DEFAULT 0,
  created REAL, last_used REAL DEFAULT 0
);
"""
LIVE = ("queued", "running")


def _conn() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init() -> list[str]:
    """Create the schema; return tasks a restart left running."""
    config.DATA.mkdir(parents=True, exist_ok=True)
    config.DATA.chmod(0o700)              # agent profiles, advisor tokens and keys: owner only
    with _LOCK, _conn() as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(agents)")}
        for col, decl in (("driver", "TEXT DEFAULT 'web'"), ("settings", "TEXT DEFAULT '{}'")):
            if col not in cols:
                c.execute(f"ALTER TABLE agents ADD COLUMN {col} {decl}")
        return [r["id"] for r in c.execute("SELECT id FROM tasks WHERE status IN ('queued','running') ORDER BY created")]


def q(sql: str, args: tuple = ()) -> list[dict]:
    with _LOCK, _conn() as c:
        return [dict(r) for r in c.execute(sql, args)]


def x(sql: str, args: tuple = ()) -> int:
    with _LOCK, _conn() as c:
        return c.execute(sql, args).lastrowid


# -- agents
def agents() -> list[dict]:
    return q("SELECT * FROM agents ORDER BY created")


def add_agent(a: dict) -> None:
    x("INSERT OR REPLACE INTO agents (key, name, maker, home, url_match, color, port, created, enabled, driver, settings) "
      "VALUES (?,?,?,?,?,?,?,?,1,?,?)", (a["key"], a["name"], a.get("maker", ""), a["home"], a["url_match"],
                                         a.get("color", "#64748b"), a["port"], time.time(), a.get("driver", "web"),
                                         json.dumps(a.get("settings") or {})))


def update_agent(key: str, **f) -> None:
    if "settings" in f:
        f["settings"] = json.dumps(f["settings"])
    x(f"UPDATE agents SET {', '.join(k + '=?' for k in f)} WHERE key=?", (*f.values(), key))


def remove_agent(key: str) -> None:
    x("DELETE FROM agents WHERE key=?", (key,))


# -- tasks
def new_task(prompt: str, title: str = "") -> str:
    tid = uuid.uuid4().hex[:10]
    now = time.time()
    x("INSERT INTO tasks (id, created, updated, prompt, title, status) VALUES (?,?,?,?,?,?)",
      (tid, now, now, prompt, title or prompt[:80], "queued"))
    return tid


def task(tid: str) -> dict | None:
    r = q("SELECT * FROM tasks WHERE id=?", (tid,))
    if not r:
        return None
    r[0]["state"] = json.loads(r[0]["state"] or "{}")
    return r[0]


def tasks(limit: int = 60) -> list[dict]:
    return q("SELECT id, created, updated, title, status FROM tasks ORDER BY created DESC LIMIT ?", (limit,))


def update_task(tid: str, **f) -> None:
    if "state" in f:
        f["state"] = json.dumps(f["state"])
    f["updated"] = time.time()
    x(f"UPDATE tasks SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), tid))


def event(tid: str, kind: str, text: str, agent: str = "") -> int:
    return x("INSERT INTO events (task_id, ts, kind, agent, text) VALUES (?,?,?,?,?)", (tid, time.time(), kind, agent, text))


def events(tid: str, after: int = 0) -> list[dict]:
    return q("SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id", (tid, after))


def thread(tid: str, agent: str) -> dict:
    r = q("SELECT ref, seen FROM threads WHERE task_id=? AND agent=?", (tid, agent))
    return r[0] if r else {"ref": "", "seen": 0}


def save_thread(tid: str, agent: str, ref: str, seen: int) -> None:
    x("INSERT OR REPLACE INTO threads (task_id, agent, ref, seen) VALUES (?,?,?,?)", (tid, agent, ref, seen))
