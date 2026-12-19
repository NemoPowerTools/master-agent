"""OpenAI's dot in ChatGPT (chatgpt.com/dots/home): one continuous conversation.

Rows are article.message-row[data-message-id]; your own carry the class `self`.
The composer is the visible ProseMirror editor labelled "Message".
"""
from __future__ import annotations

import asyncio
import json

from .base import Agent, NotReady

FOCUS = """(()=>{const e=[...document.querySelectorAll('[contenteditable=true]')]
    .find(e=>e.offsetParent!==null && /message/i.test(e.getAttribute('aria-label')||''));
    if(!e) return false; e.focus(); return true})()"""


HOME = "https://chatgpt.com/dots/home"


class Dots(Agent):
    per_task_thread = False  # one continuous conversation
    settle_seconds = 45      # the dot acknowledges first and answers a minute later

    async def page(self):
        # Use the dot's own tab; never repurpose a settings or plugins tab someone has open.
        pages = await self.b.pages()
        # The dot's own tab; signed out, the ChatGPT sign-in page it was sent to.
        p = next((x for x in reversed(pages) if "chatgpt.com/dots/" in (x.url or "")), None) \
            or next((x for x in reversed(pages) if "chatgpt.com/auth" in (x.url or "") or "auth.openai.com" in (x.url or "")), None)
        if p is None:
            blank = next((x for x in pages if x.url.startswith("chrome://new-tab") or x.url == "about:blank"), None)
            p = blank or await (await self.b.connect()).contexts[0].new_page()
            await p.goto(HOME, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(2)
        return p

    async def status(self) -> dict:
        try:
            p = await self.page()
            info = await p.evaluate("""(()=>({
                login: !!document.querySelector('[data-testid=login-button]') || /\\/auth\\//.test(location.pathname),
                composer: [...document.querySelectorAll('[contenteditable=true]')].some(e=>e.offsetParent!==null)}))()""")
        except Exception as e:  # noqa: BLE001
            return {"ready": False, "state": "offline", "detail": str(e)[:160]}
        if info["login"]:
            return {"ready": False, "state": "sign in", "detail": "Open its window and sign in to ChatGPT"}
        if not info["composer"]:
            return {"ready": False, "state": "loading", "detail": ""}
        return {"ready": True, "state": "ready", "detail": "Signed in"}

    async def open_thread(self, ref: str) -> str:
        p = await self.page()
        # A modal (feature announcements) sits over the composer on some visits.
        await p.keyboard.press("Escape")
        for _ in range(20):
            if await p.evaluate(FOCUS):
                return HOME
            await asyncio.sleep(1)
        raise NotReady("the dot's message box did not appear")

    async def rows(self) -> list[dict]:
        raw = await self.js("""JSON.stringify([...document.querySelectorAll('article.message-row')].map(a=>({
            self: a.classList.contains('self'), id: a.getAttribute('data-message-id'),
            busy: !!a.querySelector('[aria-busy=true],.typing-indicator,[class*=streaming]'),
            text: (a.innerText||'').trim()})))""")
        return json.loads(raw or "[]")

    async def replies(self) -> list[dict]:
        return [r for r in await self.rows() if not r["self"]]

    async def send(self, text: str) -> None:
        mine = sum(1 for r in await self.rows() if r["self"])
        await self.insert_and_enter(FOCUS, text)
        for _ in range(20):
            await asyncio.sleep(1.5)
            if sum(1 for r in await self.rows() if r["self"]) > mine:
                return
        raise NotReady("the message did not appear in the dot's chat")
