"""What every agent driver offers the relay: start or resume a conversation, send, read replies."""
from __future__ import annotations

import asyncio

from ..adapter import NotReady
from ..browser import AgentBrowser

__all__ = ["Agent", "NotReady"]


class Agent:
    """One agent, driven through its own browser (or desktop app) over DevTools."""

    # True: each task gets a conversation of its own. False: the agent has one running
    # conversation, so a task starts after the messages already in it.
    per_task_thread = True
    settle_seconds = 10.0       # a reply is final once nothing has changed for this long
    poll_seconds = 1.5

    def __init__(self, key: str, name: str, browser: AgentBrowser, settings: dict | None = None):
        self.key, self.name, self.b = key, name, browser
        self.settings = settings or {}
        self.lock = asyncio.Lock()
        self.ref = ""

    # -- to implement
    async def status(self) -> dict:
        """{'ready': bool, 'state': short word, 'detail': str}"""
        raise NotImplementedError

    async def open_thread(self, ref: str) -> str:
        """Put the agent on this task's conversation ('' for a new one); return its reference."""
        return ref

    async def send(self, text: str) -> None:
        raise NotImplementedError

    async def replies(self) -> list[dict]:
        """The agent's own messages in the current conversation, oldest first: [{text, busy}]."""
        raise NotImplementedError

    # -- shared
    async def new_chat(self) -> None:
        self.ref = await self.open_thread("")

    async def resume_chat(self, ref: str) -> None:
        self.ref = await self.open_thread(ref)

    async def thread_ref(self) -> str:
        return self.ref

    async def extras(self) -> str:
        """Approvals or choices waiting outside the messages: '' if none."""
        return ""

    def working_now(self) -> bool:
        return False

    async def click(self, label: str) -> str | None:
        return None

    async def page(self):
        return await self.b.chat_page()

    async def js(self, expr: str):
        for attempt in range(3):
            try:
                return await (await self.page()).evaluate(expr)
            except Exception as e:  # noqa: BLE001
                if attempt == 2 or "context was destroyed" not in str(e) and "navigat" not in str(e):
                    raise
                await asyncio.sleep(1)

    async def insert_and_enter(self, focus_js: str, text: str) -> None:
        p = await self.page()
        if not await p.evaluate(focus_js):
            raise NotReady("the message box is not on the page")
        await p.keyboard.press("Control+A")      # whatever a failed attempt left in the box
        await p.keyboard.press("Delete")
        await p.keyboard.insert_text(text)
        await asyncio.sleep(0.6)
        sent = await p.evaluate("""(()=>{const b=[...document.querySelectorAll('button')].filter(b=>b.offsetParent!==null && !b.disabled)
            .find(b=>/^(send|submit)( message| prompt)?$/i.test((b.getAttribute('aria-label')||b.innerText||'').trim())||b.getAttribute('data-testid')==='send-button');
            if(!b) return false; b.click(); return true})()""")
        if not sent:
            await p.keyboard.press("Enter")
