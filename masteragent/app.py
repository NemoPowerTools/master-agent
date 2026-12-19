"""The web app: the page, its API, the agents' live windows and the advisor's endpoints."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse

import httpx

from . import advisor, agents, config, llm, relay, store
from .catalog import CATALOG

log = logging.getLogger("masteragent")
STATIC = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app):
    live = store.init()
    agents.load()
    status = asyncio.create_task(agents.status_loop())
    for tid in live:
        relay.resume(tid)
    yield
    status.cancel()       # the agents' browsers keep running: a restart reconnects to them mid-answer


app = FastAPI(title=config.TITLE, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
COOKIE = "ma_session"
SESSION_DAYS = 30
OPEN = ("/login", "/healthz", "/mcp", "/advisor/", "/static/login.css")


# -- sign-in: one password for the page; agents use advisor tokens instead
def _sign(exp: int) -> str:
    key = config.secret("session.key").encode()
    return f"{exp}.{hmac.new(key, str(exp).encode(), hashlib.sha256).hexdigest()}"


def _valid(cookie: str | None) -> bool:
    try:
        exp, _ = (cookie or "").split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(_sign(int(exp)), cookie)
    except ValueError:
        return False


@app.middleware("http")
async def gate(request: Request, call_next):
    path = request.url.path
    if path.startswith(OPEN) or config.AUTH == "proxy" or _valid(request.cookies.get(COOKIE)):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"error": "sign in"}, status_code=401)
    return RedirectResponse("login", status_code=303)


LOGIN = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Sign in</title><link rel=stylesheet href="static/login.css">
<form method=post action="login"><h1>{title}</h1>{err}<input type=password name=password placeholder=Password autofocus
autocomplete=current-password aria-label=Password><button>Sign in</button></form>"""


@app.get("/login")
async def login_page():
    return HTMLResponse(LOGIN.format(title=config.TITLE, err=""))


@app.post("/login")
async def login(request: Request):
    form = (await request.body()).decode()
    pw = dict(p.split("=", 1) for p in form.split("&") if "=" in p).get("password", "")
    from urllib.parse import unquote_plus
    if not hmac.compare_digest(unquote_plus(pw), config.password()):
        await asyncio.sleep(1)
        return HTMLResponse(LOGIN.format(title=config.TITLE, err="<p class=err>Wrong password</p>"), status_code=401)
    r = RedirectResponse("./", status_code=303)
    r.set_cookie(COOKIE, _sign(int(time.time()) + SESSION_DAYS * 86400), max_age=SESSION_DAYS * 86400,
                 httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return r


@app.post("/logout")
async def logout():
    r = RedirectResponse("login", status_code=303)
    r.delete_cookie(COOKIE)
    return r


@app.get("/healthz")
async def healthz():
    return {"ok": True}


def _version(name: str) -> str:
    return hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:10]


@app.get("/")
async def index():
    """The page, with its script and styles named by version so an update always loads."""
    html = (STATIC / "index.html").read_text()
    for name in ("app.js", "app.css", "team.css"):
        html = html.replace(f"static/{name}", f"static/{name}?v={_version(name)}")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/static/{name}")
async def static(name: str):
    p = (STATIC / name).resolve()
    if p.parent != STATIC or not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


# -- agents
def _agent(key: str):
    a = agents.get(key)
    if not a:
        raise HTTPException(404, "unknown agent")
    return a


@app.get("/api/agents")
async def list_agents():
    st = agents.STATUS["data"]
    busy = {k: tid for tid, r in relay.RUNS.items() if not r.finished for k, s in r.agents.items() if s["state"] in ("sending", "working")}
    return {"agents": [{**agents.describe(a), **st.get(a["key"], {"ready": False, "state": "starting", "detail": ""}),
                        "task": busy.get(a["key"], "")} for a in store.agents()],
            "catalog": agents.catalog(),
            "model": {"provider": llm.provider(), "model": llm.model()}, "auth": config.AUTH}


_KINDS = ((b"\x89PNG", "image/png"), (b"\xff\xd8", "image/jpeg"), (b"GIF8", "image/gif"), (b"RIFF", "image/webp"),
          (b"\x00\x00\x01\x00", "image/x-icon"), (b"<svg", "image/svg+xml"), (b"<?xml", "image/svg+xml"))


def _kind(data: bytes) -> str:
    return next((t for magic, t in _KINDS if data.lstrip()[:len(magic)] == magic), "")


@app.get("/api/agents/{key}/logo")
async def logo(key: str):
    """The agent's site icon, fetched once a week and kept in the data folder."""
    row = agents.info().get(key)
    spec = CATALOG.get(key)
    if row:
        host = agents.describe(row)["logo"]
    elif spec:
        host = spec["logo"]
    else:
        raise HTTPException(404)
    logos = config.DATA / "logos"
    path = logos / key
    if not path.exists() or time.time() - path.stat().st_mtime > 7 * 86400:
        sources = (("https://www.google.com/s2/favicons", {"domain": host, "sz": 128}),
                   (f"https://{host}/apple-touch-icon.png", None), (f"https://{host}/favicon.ico", None))
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as h:
            for url, params in sources:
                try:
                    r = await h.get(url, params=params)
                except httpx.HTTPError:
                    continue
                if r.status_code == 200 and len(r.content) > 100 and _kind(r.content):
                    logos.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(r.content)
                    break
            else:
                if path.exists():
                    path.touch()
    if not path.exists():
        raise HTTPException(404)
    data = path.read_bytes()
    return Response(data, media_type=_kind(data) or "application/octet-stream", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/agents")
async def add_agent(request: Request):
    b = await request.json()
    try:
        a = agents.add(b.get("preset", ""), (b.get("name") or "").strip(), (b.get("home") or "").strip())
    except (ValueError, StopIteration) as e:
        raise HTTPException(400, str(e))
    asyncio.create_task(_start_browser(a["key"]))
    return a


@app.post("/api/agents/{key}/settings")
async def agent_settings(key: str, request: Request):
    try:
        a = agents.configure(key, await request.json())
    except ValueError as e:
        raise HTTPException(400, str(e))
    asyncio.create_task(_start_browser(key))
    return a


async def _start_browser(key: str) -> None:
    try:
        await asyncio.to_thread(agents.get(key).b.launch)
        await agents.refresh()
    except Exception as e:  # noqa: BLE001
        log.warning("could not start %s: %s", key, e)


@app.post("/api/agents/{key}/remove")
async def remove_agent(key: str):
    _agent(key)
    agents.remove(key)
    return {"ok": True}


@app.post("/api/agents/refresh")
async def refresh_agents():
    return await agents.refresh()


@app.get("/api/agents/{key}/frame.jpg")
async def frame(key: str):
    try:
        return Response(await _agent(key).b.frame(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, str(e)[:200])


@app.get("/api/agents/{key}/live.mjpg")
async def live(key: str, request: Request, fps: float = 10):
    b = _agent(key).b

    async def gen():
        async for jpg in b.stream(fps=min(max(fps, 1), 15)):
            if await request.is_disconnected():
                break
            yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/agents/{key}/input")
async def agent_input(key: str, request: Request):
    await _agent(key).b.input(await request.json())
    return {"ok": True}


@app.post("/api/agents/{key}/navigate")
async def agent_nav(key: str, request: Request):
    b = await request.json()
    return {"url": await _agent(key).b.navigate(b.get("url", ""), b.get("action", ""))}


# -- tasks
def _task_view(t: dict) -> dict:
    run = relay.RUNS.get(t["id"])
    t["live"] = bool(run and run.task and not run.task.done())
    return t


@app.get("/api/tasks")
async def list_tasks():
    return {"tasks": [_task_view(t) for t in store.tasks()]}


@app.post("/api/tasks")
async def new_task(request: Request):
    text = ((await request.json()).get("text") or "").strip()
    if not text:
        raise HTTPException(400, "empty task")
    tid = store.new_task(text)
    relay.start(tid, text)
    return {"id": tid}


@app.get("/api/tasks/{tid}")
async def get_task(tid: str, after: int = 0):
    t = store.task(tid)
    if not t:
        raise HTTPException(404)
    run = relay.RUNS.get(tid)
    return {"task": _task_view(t), "events": store.events(tid, after), "view": run.view() if run else None}


@app.get("/api/tasks/{tid}/live")
async def task_live(tid: str, request: Request):
    """The running task as it changes (server-sent events): the answer so far and each agent's text."""
    async def gen():
        last, quiet = -1, time.time()
        while not await request.is_disconnected():
            run = relay.RUNS.get(tid)
            if run is None:
                yield "event: end\ndata: {}\n\n"
                return
            if run.version != last:
                last, quiet = run.version, time.time()
                yield f"data: {json.dumps(run.view())}\n\n"
                if run.finished:
                    yield "event: end\ndata: {}\n\n"
                    return
            elif time.time() - quiet > 15:
                quiet = time.time()
                yield ": ping\n\n"
            await asyncio.sleep(0.15)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/tasks/{tid}/reply")
async def reply(tid: str, request: Request):
    text = ((await request.json()).get("text") or "").strip()
    if not store.task(tid) or not text:
        raise HTTPException(400)
    if relay.add_note(tid, text):
        return {"ok": True, "live": True}
    store.event(tid, "note", text)
    relay.start(tid, text)
    return {"ok": True, "live": False}


@app.post("/api/tasks/{tid}/stop")
async def stop(tid: str):
    relay.stop(tid)
    return {"ok": True}


# -- the advisor, for the page
@app.get("/api/advisor")
async def advisor_list(q: str = "", kind: str = ""):
    return {"entries": advisor.search(q, kind, 100), "tokens": advisor.tokens()}


@app.get("/api/advisor/{eid}")
async def advisor_get(eid: int):
    e = advisor.get(eid, with_secret=True)
    if not e:
        raise HTTPException(404)
    return e


@app.post("/api/advisor")
async def advisor_save(request: Request):
    b = await request.json()
    if not (b.get("title") or "").strip():
        raise HTTPException(400, "a title is needed")
    return advisor.save(b.get("kind", "note"), b["title"].strip(), b.get("body", ""), b.get("tags", ""),
                        b.get("secret") or None, b.get("id"), author="you")


@app.post("/api/advisor/{eid}/delete")
async def advisor_delete(eid: int):
    advisor.delete(eid)
    return {"ok": True}


@app.post("/api/advisor-tokens")
async def advisor_new_token(request: Request):
    b = await request.json()
    tok = advisor.new_token((b.get("label") or "agent").strip()[:60], bool(b.get("can_write", True)), bool(b.get("can_secrets")))
    base = str(request.base_url).rstrip("/")
    return {"token": tok, "mcp": f"{base}/mcp/{tok}", "web": f"{base}/advisor/{tok}/search?q="}


@app.post("/api/advisor-tokens/{tail}/revoke")
async def advisor_revoke(tail: str):
    advisor.revoke(tail)
    return {"ok": True}


# -- the advisor, for agents: MCP and plain pages, by token
def _token(request: Request, token: str = "") -> dict:
    auth = request.headers.get("authorization", "")
    tok = advisor.check(token or (auth[7:] if auth.lower().startswith("bearer ") else ""))
    if not tok:
        raise HTTPException(401, "unknown advisor token")
    return tok


@app.post("/mcp")
@app.post("/mcp/{token}")
async def mcp(request: Request, token: str = ""):
    tok = _token(request, token)
    body = await request.json()
    if isinstance(body, list):
        out = [r for r in (advisor.mcp(tok, m) for m in body) if r is not None]
        return JSONResponse(out) if out else Response(status_code=202)
    r = advisor.mcp(tok, body)
    return JSONResponse(r) if r is not None else Response(status_code=202)


@app.get("/mcp")
@app.get("/mcp/{token}")
async def mcp_get(token: str = ""):
    return Response(status_code=405, headers={"Allow": "POST"})


@app.get("/advisor/{token}/search", response_class=PlainTextResponse)
async def advisor_web_search(token: str, request: Request, q: str = "", kind: str = ""):
    _token(request, token)
    rows = advisor.search(q, kind, 30)
    if not rows:
        return f"Nothing found for: {q}"
    return "\n\n".join(f"#{e['id']} [{e['kind']}] {e['title']}\n{e['body'][:600]}" + ("\n(has a secret: open the entry)" if e["has_secret"] else "")
                       for e in rows) + f"\n\nOpen one: {request.base_url}advisor/{token}/entry/<id>"


@app.get("/advisor/{token}/entry/{eid}", response_class=PlainTextResponse)
async def advisor_web_entry(token: str, eid: int, request: Request):
    tok = _token(request, token)
    e = advisor.get(eid, with_secret=bool(tok["can_secrets"]))
    if not e:
        raise HTTPException(404)
    lines = [f"#{e['id']} [{e['kind']}] {e['title']}", e["body"]]
    if e.get("tags"):
        lines.append(f"Tags: {e['tags']}")
    if e.get("secret"):
        lines.append(f"Secret: {e['secret']}")
    return "\n".join(lines)
