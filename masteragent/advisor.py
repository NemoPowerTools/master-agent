"""The advisor: a small shared memory your agents can read and write themselves.

Entries are notes, memories, contacts, links and logins, searchable by full text. A login's
password (or any entry's secret) is encrypted at rest with a key kept in the data folder.

Agents reach it with a token you make on the Advisor tab:
- as an MCP server (streamable HTTP): https://<your host>/mcp/<token>, for chat apps that take
  custom connectors (ChatGPT developer mode, Claude connectors, ...);
- as plain web pages, for agents that can only browse:
  https://<your host>/advisor/<token>/search?q=... and /advisor/<token>/entry/<id>.
Each token can be read-only or read-write, and may or may not see secrets.
"""
from __future__ import annotations

import json
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken

from . import config, store

KINDS = ("note", "memory", "contact", "link", "login")
PROTOCOL = "2025-06-18"
_fernet: Fernet | None = None


def _f() -> Fernet:
    global _fernet
    if _fernet is None:
        f = config.DATA / "advisor.key"
        if not f.exists():
            config.DATA.mkdir(parents=True, exist_ok=True)
            f.write_bytes(Fernet.generate_key())
            f.chmod(0o600)
        _fernet = Fernet(f.read_bytes().strip())
    return _fernet


def _public(r: dict, with_secret: bool = False) -> dict:
    out = {k: r[k] for k in ("id", "kind", "title", "body", "tags", "author", "updated")}
    out["has_secret"] = bool(r.get("secret"))
    if with_secret and r.get("secret"):
        try:
            out["secret"] = _f().decrypt(r["secret"].encode()).decode()
        except InvalidToken:
            out["secret"] = ""
    return out


# -- entries
def save(kind: str, title: str, body: str = "", tags: str = "", secret: str | None = None,
         entry_id: int | None = None, author: str = "") -> dict:
    kind = kind if kind in KINDS else "note"
    enc = _f().encrypt(secret.encode()).decode() if secret else None
    now = time.time()
    if entry_id:
        old = store.q("SELECT * FROM advisor WHERE id=?", (entry_id,))
        if not old:
            raise KeyError(f"no entry {entry_id}")
        store.x("UPDATE advisor SET kind=?, title=?, body=?, tags=?, secret=?, updated=?, author=? WHERE id=?",
                (kind, title, body, tags, enc if secret is not None else old[0]["secret"], now, author or old[0]["author"], entry_id))
    else:
        entry_id = store.x("INSERT INTO advisor (kind, title, body, tags, secret, created, updated, author) VALUES (?,?,?,?,?,?,?,?)",
                           (kind, title, body, tags, enc or "", now, now, author))
    return get(entry_id)


def get(entry_id: int, with_secret: bool = False) -> dict | None:
    r = store.q("SELECT * FROM advisor WHERE id=?", (entry_id,))
    return _public(r[0], with_secret) if r else None


def delete(entry_id: int) -> None:
    store.x("DELETE FROM advisor WHERE id=?", (entry_id,))


def search(query: str = "", kind: str = "", limit: int = 20) -> list[dict]:
    limit = max(1, min(int(limit or 20), 100))
    if query.strip():
        terms = " OR ".join('"' + w.replace('"', "") + '"*' for w in query.split() if w.strip('"'))
        sql = ("SELECT a.* FROM advisor_fts f JOIN advisor a ON a.id=f.rowid WHERE advisor_fts MATCH ?"
               + (" AND a.kind=?" if kind else "") + " ORDER BY rank LIMIT ?")
        rows = store.q(sql, (terms, kind, limit) if kind else (terms, limit))
    else:
        rows = store.q("SELECT * FROM advisor" + (" WHERE kind=?" if kind else "") + " ORDER BY updated DESC LIMIT ?",
                       (kind, limit) if kind else (limit,))
    return [_public(r) for r in rows]


# -- tokens
def new_token(label: str, can_write: bool = True, can_secrets: bool = False) -> str:
    tok = "adv_" + secrets.token_urlsafe(24)
    store.x("INSERT INTO advisor_tokens (token, label, can_write, can_secrets, created) VALUES (?,?,?,?,?)",
            (tok, label, int(can_write), int(can_secrets), time.time()))
    return tok


def tokens() -> list[dict]:
    return [{**t, "token": t["token"][:8] + "..." + t["token"][-4:], "id": t["token"][-12:]}
            for t in store.q("SELECT * FROM advisor_tokens ORDER BY created")]


def revoke(tail: str) -> None:
    store.x("DELETE FROM advisor_tokens WHERE substr(token, -12)=?", (tail,))


def check(token: str) -> dict | None:
    r = store.q("SELECT * FROM advisor_tokens WHERE token=?", (token or "",))
    if not r:
        return None
    store.x("UPDATE advisor_tokens SET last_used=? WHERE token=?", (time.time(), token))
    return r[0]


# -- MCP
TOOLS = [
    {"name": "search", "description": "Search the shared memory (notes, memories, contacts, links, logins) by words. "
                                      "Search before starting work, for earlier results, people, accounts and preferences.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Words to look for; empty lists the latest entries"},
         "kind": {"type": "string", "enum": list(KINDS)},
         "limit": {"type": "integer", "minimum": 1, "maximum": 100}}}},
    {"name": "get", "description": "One entry in full, with its secret (a login's password) when this connection may see secrets.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
    {"name": "save", "description": "Save a new entry, or update one by id: what you learned, a result, a contact, a link, "
                                    "or a login (put the password in secret).",
     "inputSchema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": list(KINDS)}, "title": {"type": "string"}, "body": {"type": "string"},
         "tags": {"type": "string", "description": "Comma-separated"}, "secret": {"type": "string"},
         "id": {"type": "integer", "description": "To update an existing entry"}}, "required": ["kind", "title"]}},
]


def call_tool(tok: dict, name: str, args: dict) -> dict:
    if name == "search":
        return {"entries": search(args.get("query", ""), args.get("kind", ""), args.get("limit", 20))}
    if name == "get":
        e = get(int(args["id"]), with_secret=bool(tok["can_secrets"]))
        if not e:
            raise KeyError(f"no entry {args['id']}")
        return e
    if name == "save":
        if not tok["can_write"]:
            raise PermissionError("this connection is read-only")
        if args.get("secret") and not tok["can_secrets"]:
            raise PermissionError("this connection may not store secrets")
        return save(args.get("kind", "note"), args.get("title", ""), args.get("body", ""), args.get("tags", ""),
                    args.get("secret") or None, args.get("id"), author=tok["label"])
    raise KeyError(f"unknown tool {name}")


def mcp(tok: dict, msg: dict) -> dict | None:
    """One JSON-RPC message; None for a notification."""
    mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
    if mid is None:
        return None
    try:
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "advisor", "title": f"{config.TITLE} advisor", "version": "1.0"},
                      "instructions": "Shared memory for this user's agents. Search it before you start a task; "
                                      "save what you learn and the results you reach."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS if tok["can_write"] else [t for t in TOOLS if t["name"] != "save"]}
        elif method == "tools/call":
            try:
                out = call_tool(tok, params.get("name", ""), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "isError": False}
            except (KeyError, PermissionError, ValueError, TypeError) as e:
                result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:  # noqa: BLE001
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)[:300]}}
