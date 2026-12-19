"""Meta's Muse (muse.ai). Each task gets its own side chat (/thread/new, then /thread/<id>).

The side chat's address is the task's only way back to it: a send into /thread/new returns only
once the new address is known (the first message can show a moment before the address changes),
and nothing reads a task's chat before it has one, or each read and follow-up would open another
new side chat.

The composer is textarea[aria-label=Message]; messages are
[data-message-item=true] with data-message-role and [aria-busy=true] while writing.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from .base import Agent, NotReady

log = logging.getLogger("masteragent.muse")

COMPOSER = "textarea[aria-label=Message]"
_NOISE = re.compile(r"^(You:|User message:|Assistant message:)\s*")
_ACT = r"^(allow|allow once|always allow|approve|deny|decline|reject|don't allow|review order|pay with link)$"


class Muse(Agent):
    per_task_thread = True
    settle_seconds = 12.0

    async def state(self) -> str:
        return await self.js("""(()=>{
            if (document.querySelector('%s')) return 'chat';
            const i=[...document.querySelectorAll('input')];
            if (i.some(e=>e.type==='password')) return 'password';
            if (i.some(e=>/code/i.test(e.getAttribute('placeholder')||e.getAttribute('aria-label')||''))) return 'code';
            if (i.some(e=>/mobile number or email/i.test(e.getAttribute('placeholder')||''))) return 'login';
            return 'loading'})()""" % COMPOSER)

    async def status(self) -> dict:
        try:
            st = await self.state()
        except Exception as e:  # noqa: BLE001
            return {"ready": False, "state": "offline", "detail": str(e)[:160]}
        if st == "chat":
            return {"ready": True, "state": "ready", "detail": "Signed in"}
        if st in ("login", "code", "password"):
            return {"ready": False, "state": "sign in", "detail": "Open its window and sign in with your Meta account"}
        return {"ready": False, "state": "loading", "detail": ""}

    async def open_thread(self, ref: str) -> str:
        p = await self.page()
        want = ref or "https://muse.ai/thread/new"
        if p.url.rstrip("/") != want.rstrip("/"):
            await p.goto(want, wait_until="domcontentloaded", timeout=45000)
        for _ in range(30):
            if await self.state() == "chat":
                break
            await asyncio.sleep(1)
        else:
            raise NotReady("Muse is not on its chat page (signed out?)")
        if not ref:
            # The composer paints before the page is live; text typed into it then is wiped.
            await asyncio.sleep(2.5)
        if ref:  # the composer paints before the history
            last = -1
            for _ in range(15):
                n = await self.js("document.querySelectorAll('[data-message-item=true]').length")
                if n and n == last:
                    break
                last = n
                await asyncio.sleep(1)
        return await self.thread_ref()

    async def thread_ref(self) -> str:
        p = await self.page()
        return p.url if "/thread/" in p.url and not p.url.rstrip("/").endswith("/new") else ""

    async def recover_thread(self, sent: str) -> str:
        """Bind a delayed side-chat address only after proving who sent its last turn."""
        ref = await self.thread_ref()
        if not ref or not sent.strip():
            return ""
        users = [m["text"] for m in await self.messages() if m.get("role") == "user"]
        normalize = lambda text: " ".join(text.split())
        return ref if users and normalize(users[-1]) == normalize(sent) else ""

    async def messages(self) -> list[dict]:
        raw = await self.js("""JSON.stringify([...document.querySelectorAll('[data-message-item=true]')].map(m=>({
            role:m.getAttribute('data-message-role'), busy:!!m.querySelector('[aria-busy=true]'),
            text:(m.innerText||'').trim()})))""")
        out = json.loads(raw or "[]")
        for m in out:
            m["text"] = _NOISE.sub("", m["text"]).strip()
        return out

    async def replies(self) -> list[dict]:
        # A reply being written has no role yet; count it as Muse's, still busy.
        out = []
        for m in await self.messages():
            if m["role"] == "user":
                continue
            if m["role"] != "assistant":
                m["busy"] = True
            out.append(m)
        return out

    async def send(self, text: str) -> None:
        p = await self.page()
        fresh = p.url.rstrip("/").endswith("/thread/new")
        users = sum(1 for m in await self.messages() if m["role"] == "user")
        focus = "(()=>{const e=document.querySelector('%s'); if(!e) return false; e.focus(); return true})()" % COMPOSER
        await self.insert_and_enter(focus, text)
        for i in range(30):
            await asyncio.sleep(1.5)
            try:
                if sum(1 for m in await self.messages() if m["role"] == "user") > users:
                    if fresh:
                        await self._await_address()
                    return
                # A new side chat gets its own address once the first message is in; the message
                # itself can paint later. Sending again would start a second chat with the same ask.
                if fresh and await self.thread_ref():
                    return
                if i in (4, 12):
                    # Still nothing: if the text is still in the box, press Send again; if the box
                    # was wiped and no chat started, the text never left, so type it again.
                    box = await self.js("(document.querySelector('%s')||{}).value||''" % COMPOSER)
                    if box.strip():
                        await self.js("""(()=>{const b=[...document.querySelectorAll('button')].find(b=>b.offsetParent!==null && !b.disabled && /^send$/i.test((b.getAttribute('aria-label')||'').trim())); if(b) b.click()})()""")
                    elif p.url.rstrip("/").endswith("/thread/new"):
                        await self.insert_and_enter(focus, text)
            except Exception:  # noqa: BLE001 - the page is moving to the new chat's address
                continue
        raise NotReady("the message did not appear in the Muse chat")

    async def _await_address(self) -> None:
        for _ in range(25):
            if await self.thread_ref():
                return
            await asyncio.sleep(1)
        log.warning("the new side chat has no address yet: its replies cannot be read")

    async def extras(self) -> str:
        cards = json.loads(await self.js("""JSON.stringify((()=>{
            const ACT=new RegExp(%s,'i'); const name=b=>(b.innerText||b.getAttribute('aria-label')||'').trim();
            const out=[];
            for (const b of document.querySelectorAll('button,[role=button]')) {
              if (b.offsetParent===null || !ACT.test(name(b)) || b.closest('[data-message-item=true],nav')) continue;
              let card=b;
              for (let i=0;i<8 && card.parentElement;i++) {
                const up=card.parentElement;
                if ((up.innerText||'').length>1500 || up.querySelector('[data-message-item=true],textarea')) break;
                card=up;
              }
              const text=(card.innerText||'').trim();
              if (!out.some(c=>c.text===text)) out.push({text, buttons:[...card.querySelectorAll('button,[role=button]')].map(name).filter(Boolean)});
            }
            return out;})())""" % json.dumps(_ACT)) or "[]")
        return "\n".join("[approval waiting: %s | buttons: %s]" % (re.sub(r"\s+", " ", c["text"])[:400],
                                                                    " | ".join(c["buttons"])) for c in cards)

    async def click(self, label: str) -> str | None:
        return await self.js("""(()=>{const want=%s.toLowerCase(); const all=[...document.querySelectorAll('button,[role=button]')]
            .filter(b=>b.offsetParent!==null); const name=b=>(b.innerText||b.getAttribute('aria-label')||'').trim();
            const b=all.find(b=>name(b).toLowerCase()===want);
            if(!b) return null; b.click(); return name(b)})()""" % json.dumps(label))
