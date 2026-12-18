"""The agents: chat web apps you add from the page, each in its own signed-in Chrome."""
from __future__ import annotations

import asyncio
import re
import time

from . import config, store
from .adapter import ChatAgent
from .browser import AgentBrowser, port_free

PRESETS: dict[str, dict] = {
    "chatgpt": {"name": "ChatGPT", "maker": "OpenAI", "home": "https://chatgpt.com/", "url_match": "chatgpt.com", "color": "#10a37f"},
    "claude": {"name": "Claude", "maker": "Anthropic", "home": "https://claude.ai/new", "url_match": "claude.ai", "color": "#d97757"},
    "gemini": {"name": "Gemini", "maker": "Google", "home": "https://gemini.google.com/app", "url_match": "gemini.google.com", "color": "#4285f4"},
    "grok": {"name": "Grok", "maker": "xAI", "home": "https://grok.com/", "url_match": "grok.com", "color": "#18181b"},
    "perplexity": {"name": "Perplexity", "maker": "Perplexity", "home": "https://www.perplexity.ai/", "url_match": "perplexity.ai", "color": "#20808d"},
    "metaai": {"name": "Meta AI", "maker": "Meta", "home": "https://www.meta.ai/", "url_match": "meta.ai", "color": "#0866ff"},
    "copilot": {"name": "Copilot", "maker": "Microsoft", "home": "https://copilot.microsoft.com/", "url_match": "copilot.microsoft.com", "color": "#7f56d9"},
    "lechat": {"name": "Le Chat", "maker": "Mistral", "home": "https://chat.mistral.ai/chat", "url_match": "chat.mistral.ai", "color": "#fa520f"},
    "deepseek": {"name": "DeepSeek", "maker": "DeepSeek", "home": "https://chat.deepseek.com/", "url_match": "chat.deepseek.com", "color": "#4d6bfe"},
    "duckai": {"name": "Duck.ai", "maker": "DuckDuckGo", "home": "https://duck.ai/", "url_match": "duck.ai", "color": "#de5833"},
}

_registry: dict[str, ChatAgent] = {}
STATUS: dict = {"ts": 0.0, "data": {}}


def load() -> None:
    """Build a driver for every agent in the database."""
    keep = set()
    for a in store.agents():
        keep.add(a["key"])
        if a["key"] not in _registry:
            b = AgentBrowser(a["key"], a["port"], a["home"], a["url_match"])
            _registry[a["key"]] = ChatAgent(a["key"], a["name"], b)
    for k in list(_registry):
        if k not in keep:
            _registry.pop(k).b.close()


def all_agents() -> dict[str, ChatAgent]:
    return dict(_registry)


def get(key: str) -> ChatAgent | None:
    return _registry.get(key)


def info() -> dict[str, dict]:
    return {a["key"]: a for a in store.agents()}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())[:20] or "agent"


def add(preset: str = "", name: str = "", home: str = "") -> dict:
    """Add a preset (chatgpt, claude...) or any chat page by its address."""
    if preset:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset}")
        a = {"key": preset, **PRESETS[preset]}
    else:
        if not home.startswith(("https://", "http://")):
            home = "https://" + home
        host = re.sub(r"^https?://", "", home).split("/")[0].removeprefix("www.")
        a = {"key": _slug(name or host.split(".")[0]), "name": name or host, "maker": "", "home": home,
             "url_match": host, "color": "#64748b"}
    used = {x["port"] for x in store.agents() if x["key"] != a["key"]}
    a["port"] = next(p for p in range(config.CDP_BASE_PORT, config.CDP_BASE_PORT + 400) if p not in used and port_free(p))
    store.add_agent(a)
    load()
    return a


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
