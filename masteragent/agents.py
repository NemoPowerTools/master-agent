"""The agents: each in its own browser (or desktop app), connected once with your own account."""
from __future__ import annotations

import asyncio
import json
import re
import time

from . import config, store
from .adapter import ChatAgent
from .browser import AgentBrowser, AppBrowser, port_free
from .catalog import CATALOG, WEB_STEPS
from .drivers.dots import Dots
from .drivers.geminispark import GeminiSpark
from .drivers.grokbot import GrokBot
from .drivers.messages import CHANNELS, Messages
from .drivers.muse import Muse

DRIVERS = {"muse": Muse, "dots": Dots, "geminispark": GeminiSpark, "grokbot": GrokBot, "messages": Messages, "web": ChatAgent}

_registry: dict[str, object] = {}
_built: dict[str, str] = {}        # key -> what its driver was built from, to rebuild on a change
STATUS: dict = {"ts": 0.0, "data": {}}


def settings_of(a: dict) -> dict:
    try:
        return json.loads(a.get("settings") or "{}")
    except ValueError:
        return {}


def _build(a: dict):
    st, driver = settings_of(a), a.get("driver") or "web"
    if driver == "grokbot":
        b = AppBrowser(a["key"], a["port"], st.get("app", ""), a["url_match"])
    elif driver == "messages":
        ch = CHANNELS.get(st.get("channel")) or CHANNELS["whatsapp"]
        b = AgentBrowser(a["key"], a["port"], ch["home"], ch["match"])
    else:
        b = AgentBrowser(a["key"], a["port"], a["home"], a["url_match"])
    return DRIVERS.get(driver, ChatAgent)(a["key"], a["name"], b, st)


def load() -> None:
    """Build a driver for every agent in the database (again for one whose settings changed)."""
    keep = set()
    for a in store.agents():
        keep.add(a["key"])
        sig = json.dumps([a.get("driver"), a["home"], a["url_match"], a["port"], a.get("settings")])
        if _built.get(a["key"]) != sig:
            old = _registry.pop(a["key"], None)
            if old is not None:
                old.b.close()
            _registry[a["key"]] = _build(a)
            _built[a["key"]] = sig
    for k in list(_registry):
        if k not in keep:
            _registry.pop(k).b.close()
            _built.pop(k, None)


def all_agents() -> dict:
    return dict(_registry)


def get(key: str):
    return _registry.get(key)


def info() -> dict[str, dict]:
    return {a["key"]: a for a in store.agents()}


def describe(a: dict) -> dict:
    """An agent's row with what its window needs: how to connect it and its settings."""
    spec = CATALOG.get(a["key"]) if (a.get("driver") or "web") != "web" else None
    st = settings_of(a)
    out = {k: v for k, v in a.items() if k != "settings"}
    out.update(settings={k: v for k, v in st.items()}, kind=(spec or {}).get("kind", "web"),
               steps=(spec or {}).get("steps", WEB_STEPS), fields=(spec or {}).get("fields", []),
               logo=(spec or {}).get("logo") or a["url_match"].split("/")[0])
    return out


def catalog() -> list[dict]:
    """The agents not added yet."""
    have = info()
    return [{"key": k, "name": v["name"], "maker": v["maker"], "color": v["color"], "logo": v["logo"], "kind": v["kind"]}
            for k, v in CATALOG.items() if k not in have]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())[:20] or "agent"


def _port(key: str) -> int:
    used = {x["port"] for x in store.agents() if x["key"] != key}
    return next(p for p in range(config.CDP_BASE_PORT, config.CDP_BASE_PORT + 400)
                if p not in used and port_free(p) and port_free(p + 500))


def add(preset: str = "", name: str = "", home: str = "") -> dict:
    """Add one of the agents Master Agent knows (muse, dots...) or any agent's web app by its address."""
    if preset:
        spec = CATALOG.get(preset)
        if not spec:
            raise ValueError(f"unknown agent {preset}")
        settings = {"channel": spec["channels"][0]} if spec.get("channels") else {}
        ch = CHANNELS.get(settings.get("channel", ""), {})
        a = {"key": preset, "name": spec["name"], "maker": spec["maker"], "color": spec["color"], "driver": spec["driver"],
             "home": spec.get("home") or ch.get("home", ""), "url_match": spec.get("url_match") or ch.get("match", ""),
             "settings": settings}
    else:
        if not home.startswith(("https://", "http://")):
            home = "https://" + home
        host = re.sub(r"^https?://", "", home).split("/")[0].removeprefix("www.")
        a = {"key": _slug(name or host.split(".")[0]), "name": name or host, "maker": "", "home": home,
             "url_match": host, "color": "#64748b", "driver": "web"}
    a["port"] = _port(a["key"])
    store.add_agent(a)
    load()
    return a


def configure(key: str, values: dict) -> dict:
    """Save an agent's settings (the app's path, the number or username to message)."""
    a = info().get(key)
    if not a:
        raise ValueError("unknown agent")
    spec = CATALOG.get(key, {})
    allowed = {f["key"]: f for f in spec.get("fields", [])}
    st = settings_of(a)
    for k, v in values.items():
        if k not in allowed:
            continue
        v = str(v or "").strip()[:300]
        if allowed[k].get("options") and v not in allowed[k]["options"]:
            raise ValueError(f"{allowed[k]['label']}: choose one of {', '.join(allowed[k]['options'])}")
        st[k] = v
    f = {"settings": st}
    if a.get("driver") == "messages":
        ch = CHANNELS.get(st.get("channel", "")) or CHANNELS["whatsapp"]
        f.update(home=ch["home"], url_match=ch["match"])
    store.update_agent(key, **f)
    load()
    return describe(info()[key])


def remove(key: str) -> None:
    store.remove_agent(key)
    load()


async def refresh() -> dict:
    out = {}

    async def one(k: str, ad: ChatAgent):
        try:
            st = await asyncio.wait_for(ad.status(), 20)
        except Exception as e:  # noqa: BLE001
            st = {"ready": False, "state": "offline", "detail": str(e)[:160]}
        out[k] = st
    await asyncio.gather(*(one(k, ad) for k, ad in _registry.items()))
    STATUS["data"], STATUS["ts"] = out, time.time()
    return out


async def statuses(max_age: float = 60) -> dict:
    if time.time() - STATUS["ts"] > max_age or set(STATUS["data"]) != set(_registry):
        return await refresh()
    return STATUS["data"]


async def status_loop() -> None:
    while True:
        try:
            await refresh()
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(10)
