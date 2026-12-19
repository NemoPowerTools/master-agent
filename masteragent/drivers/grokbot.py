"""xAI Grok Bot, the official Linux desktop app (Electron), driven over its DevTools port.

The app's chat is a single-page renderer (resources/app.asar/dist/renderer/index.html).
Without a Grok plan the app shows a "Start a Grok Bot trial" screen, which status() reports as
no plan.

Each transcript row is [data-row-key]. A message is div[role=article][data-role=user|assistant]
holding a name span and the text in [dir=auto]; question and approval cards are
[role=group][aria-label^="Message actions for"] with no data-role. While the bot works, a
[role=status] line reads "Grok Bot is working" (then "Grok Bot replied").

The transcript is virtualized: rows far above the bottom unmount, so counting what is on the
page shifts as the chat grows. Every row carries a sequence number in its entry id
(sand-conversation-entry-t2s1@20-author), and the driver keeps an append-only log keyed by it.
"""
from __future__ import annotations

import asyncio
import json

from .base import Agent, NotReady

COMPOSER_JS = """(()=>{const c=[...document.querySelectorAll('textarea,[contenteditable=true]')]
    .filter(e=>e.offsetParent!==null); return c[c.length-1]||null})()"""


class GrokBot(Agent):
    per_task_thread = False     # one running conversation
    settle_seconds = 20.0

    async def page(self):
        p = next((x for x in reversed(await self.b.pages()) if "app.asar" in (x.url or "")), None)
        if p is None:
            raise NotReady("the Grok Bot app window is not open")
        return p

    async def status(self) -> dict:
        if not self.settings.get("app"):
            return {"ready": False, "state": "set up", "detail": "Install Grok Bot and give the path to the app in its settings"}
        try:
            body = await self.js("document.body.innerText.slice(0,2000)")
        except Exception as e:  # noqa: BLE001
            return {"ready": False, "state": "offline", "detail": str(e)[:160]}
        if "Start a Grok Bot trial" in body or "Start Trial" in body:
            return {"ready": False, "state": "no plan", "detail": "Signed in; start a Grok Bot trial or plan in its window"}
        if "Sign in" in body and "Your team of always-on Bots" in body:
            return {"ready": False, "state": "sign in", "detail": "Open its window and choose Sign in"}
        has_box = await self.js(f"!!{COMPOSER_JS}")
        if not has_box:
            return {"ready": False, "state": "loading", "detail": ""}
        await self.b.done_signing_in()
        return {"ready": True, "state": "ready", "detail": "Signed in"}

    async def open_thread(self, ref: str) -> str:
        st = await self.status()
        if not st["ready"]:
            raise NotReady(f"Grok Bot is not ready: {st['state']}")
        # A settings or connect-apps dialog left open hides the composer.
        p = await self.page()
        if await p.locator("[role=dialog]").count():
            await p.keyboard.press("Escape")
            await asyncio.sleep(1)
        return ref or "grok-bot"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._log: dict[int, dict] = {}     # seq -> {role, text}, append-only
        self._working = False

    async def rows(self) -> list[dict]:
        raw = await self.js("""JSON.stringify((()=>{
            const working=[...document.querySelectorAll('[role=status]')].some(s=>/is (working|typing)/i.test(s.innerText||''));
            const rows=[];
            for (const r of document.querySelectorAll('[data-row-key]')) {
              const art=r.querySelector('[role=article][data-role]');
              const card=art ? null : r.querySelector('[role=group][aria-label^="Message actions for"]');
              if (!art && !card) continue;
              const id=decodeURIComponent((r.querySelector('[id^=sand-conversation-entry-]')||{}).id||'');
              const seq=(id.match(/@(\\d+)-author$/)||[])[1];
              const body=art ? (art.querySelector('[dir=auto]')||art) : card;
              let text=(body.innerText||'').trim();
              // Links render as their titles; the orchestrator needs the addresses too.
              const links=[...body.querySelectorAll('a[href^=http]')].map(a=>[(a.innerText||'').trim(), a.href])
                .filter(([t,h])=>t!==h && !text.includes(h));
              if (links.length) text+='\\n\\nLinks:\\n'+links.map(([t,h])=>(t?t+': ':'')+h).join('\\n');
              if (seq && text) rows.push({seq:+seq, role: art ? art.getAttribute('data-role') : 'assistant', text});
            }
            return {working, rows};})())""")
        page = json.loads(raw or "{}")
        self._working = bool(page.get("working"))
        seen = page.get("rows", [])
        top = max(self._log, default=0)
        # A new conversation starts its numbering again: nothing on screen is known and all of it is older.
        if seen and top and not any(r["seq"] in self._log for r in seen) and max(r["seq"] for r in seen) < top:
            self._log.clear()
            top = 0
        for r in seen:
            # Only update what is known or append what is newer, so positions never shift.
            if not self._log or r["seq"] in self._log or r["seq"] > top:
                self._log[r["seq"]] = {"role": r["role"], "text": r["text"]}
        out = [{**self._log[s], "busy": False} for s in sorted(self._log)]
        last = next((m for m in reversed(out) if m["role"] != "user"), None)
        if page.get("working") and last:
            last["busy"] = True
        return out

    async def replies(self) -> list[dict]:
        return [r for r in await self.rows() if r["role"] != "user"]

    def working_now(self) -> bool:
        return self._working

    async def send(self, text: str) -> None:
        before = len([r for r in await self.rows() if r["role"] == "user"])
        await self.insert_and_enter(f"(()=>{{const e={COMPOSER_JS}; if(!e) return false; e.focus(); return true}})()", text)
        for _ in range(20):
            await asyncio.sleep(1.5)
            if len([r for r in await self.rows() if r["role"] == "user"]) > before:
                return
        raise NotReady("the message did not appear in Grok Bot's chat")

    async def click(self, label: str) -> str | None:
        # Card options are plain rows ("A  Suggest a first task"), approvals are buttons.
        return await self.js("""(()=>{const want=%s.toLowerCase();
            const name=e=>(e.innerText||e.getAttribute('aria-label')||'').replace(/^[A-Z]\\s*\\n/,'').trim();
            const all=[...document.querySelectorAll('button,[role=button],[role=option],[role=group][aria-label^="Message actions for"] div')]
              .filter(e=>e.offsetParent!==null && e.children.length<4);
            const b=all.find(e=>name(e).toLowerCase()===want);
            if(!b) return null; b.click(); return name(b)})()""" % json.dumps(label))
