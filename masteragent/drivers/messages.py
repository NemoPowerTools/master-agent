"""Agents you reach by message (Instinct, Poke, Cue): their chat in WhatsApp Web or Telegram Web,
in the agent's own browser, linked once from your phone by scanning the code in its window.

The chat is one running conversation. Every message read from the agent is kept, in order, in
the data folder, so the count of messages a task has already seen stays right across reloads,
scrolling and restarts. A message counts as new only when it shows below the last one known."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.parse

from .. import config
from .base import Agent, NotReady

log = logging.getLogger("masteragent.messages")

CHANNELS = {
    "whatsapp": {"label": "WhatsApp", "home": "https://web.whatsapp.com/", "match": "web.whatsapp.com", "contact": "number"},
    "telegram": {"label": "Telegram", "home": "https://web.telegram.org/k/", "match": "web.telegram.org", "contact": "username"},
}

# -- WhatsApp Web
WA_COMPOSER = "footer div[contenteditable=true]"
WA_STATE = """(()=>{
  if (document.querySelector('#side, #pane-side, [data-testid=chat-list], %s')) return 'ready';
  const t = (document.body && document.body.innerText) || '';
  if (/messages are downloading|Loading your chats|Syncing/i.test(t) || document.querySelector('progress')) return 'syncing';
  if (/(Log in|Link) with phone number|Scan to log in|Use WhatsApp on your computer|Steps to log in/i.test(t) || document.querySelector('canvas[aria-label]')) return 'login';
  return 'loading'})()""" % WA_COMPOSER
WA_ON_CHAT = """((name, digits) => {
  const c = document.querySelector('%s');
  if (!c) return false;
  const h = ((document.querySelector('#main header') || {}).innerText || '') + ' ' + (c.getAttribute('aria-label') || '');
  return (!!name && h.toLowerCase().includes(name.toLowerCase())) || (!!digits && h.replace(/\\D/g, '').includes(digits));
})""" % WA_COMPOSER
# A row carries data-id; its text sits in the copyable-text block, outside any quoted reply;
# your own carry delivery ticks.
WA_ROWS = """[...document.querySelectorAll('#main [data-id]')].map(r => {
  const cp = r.querySelector('[data-pre-plain-text]');
  if (!cp) return null;
  const body = [...r.querySelectorAll('span.selectable-text')].find(s => !s.classList.contains('quoted-mention')
    && !(s.parentElement && s.parentElement.closest('span.selectable-text')));
  const out = !!r.querySelector('[data-icon=tail-out], [data-icon=msg-check], [data-icon=msg-dblcheck], [data-icon=msg-time], [aria-label="You:"]');
  return {id: r.getAttribute('data-id'), out, text: ((body && body.innerText) || cp.innerText || '').trim()};
}).filter(Boolean)"""
WA_TYPING = "/typing|recording/i.test(((document.querySelector('#main header') || {}).innerText || ''))"

# -- Telegram Web (the K version)
TG_COMPOSER = ".chat-input .input-message-input[contenteditable=true]:not(.input-field-input-fake)"
TG_STATE = """(()=>{
  if (document.querySelector('.chatlist-chat, #column-left .chatlist')) return 'ready';
  const t = (document.body && document.body.innerText) || '';
  if (/Log in by QR Code|Sign in to Telegram|Log in by phone number/i.test(t) || document.querySelector('.auth-pages')) return 'login';
  return 'loading'})()"""
TG_ON_CHAT = """((name, handle, digits) => {
  const c = [...document.querySelectorAll('%s')].find(e => e.offsetParent !== null);
  if (!c) return false;
  const title = ((document.querySelector('.chat-info .peer-title') || {}).innerText || '').trim();
  const hash = decodeURIComponent(location.hash || '').toLowerCase();
  return (!!handle && hash.includes('@' + handle.toLowerCase())) || (!!name && title.toLowerCase().includes(name.toLowerCase()))
    || (!!digits && title.replace(/\\D/g, '').includes(digits));
})""" % TG_COMPOSER
TG_ROWS = """[...document.querySelectorAll('.bubbles-inner .bubble[data-mid]')].filter(b => !b.classList.contains('service')).map(b => {
  const m = b.querySelector('.message');
  if (!m) return null;
  const t = m.querySelector('.translatable-message');
  let text;
  if (t) text = t.innerText;
  else { const c = m.cloneNode(true); c.querySelectorAll('.time, .reactions, .bubble-name-first-line, .reply').forEach(e => e.remove()); text = c.innerText; }
  return {id: b.dataset.mid, out: b.classList.contains('is-out'), text: (text || '').trim()};
}).filter(Boolean)"""
TG_TYPING = "/typing|recording|choosing/i.test(((document.querySelector('.chat-info .info') || {}).innerText || ''))"


def contact_parts(channel: str, contact: str) -> tuple[str, str]:
    """(username, digits) from what was entered: +1 650 555 0100, @pokebot or t.me/pokebot."""
    c = (contact or "").strip()
    m = re.search(r"(?:t\.me/|telegram\.me/)([A-Za-z0-9_]{3,})", c)
    if m:
        return m.group(1), ""
    if channel == "telegram" and re.search(r"[A-Za-z_]", c):
        return c.lstrip("@"), ""
    m = re.search(r"wa\.me/(\d+)", c)
    return "", m.group(1) if m else re.sub(r"\D", "", c)


class Messages(Agent):
    per_task_thread = False
    settle_seconds = 30.0       # texting agents often answer in a few short messages
    poll_seconds = 2.0

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.channel = self.settings.get("channel") if self.settings.get("channel") in CHANNELS else "whatsapp"
        self.ch = CHANNELS[self.channel]
        self.contact = (self.settings.get("contact") or "").strip()
        self.handle, self.digits = contact_parts(self.channel, self.contact)
        self._typing = False
        self._file = config.DATA / "run" / f"{self.key}-messages.json"
        self.inbox: list[dict] = []     # the agent's messages: [{id, text}], oldest first
        self.ids: set[str] = set()      # every message id known, both ways
        self._load()

    # -- the kept messages
    def _load(self) -> None:
        try:
            d = json.loads(self._file.read_text())
        except (OSError, ValueError):
            return
        if d.get("channel") == self.channel and d.get("contact") == self.contact:
            self.inbox = d.get("inbox", [])
            self.ids = set(d.get("ids", [])) | {m["id"] for m in self.inbox}

    def _save(self) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps({"channel": self.channel, "contact": self.contact,
                                          "inbox": self.inbox, "ids": sorted(self.ids)}))

    # -- the page
    async def page(self):
        """One tab of the messaging app: a second one makes both say it is open in another window."""
        p = await self.b.chat_page()
        for extra in [x for x in await self.b.pages() if self.ch["match"] in (x.url or "") and x is not p]:
            try:
                await extra.close()
            except Exception:  # noqa: BLE001
                pass
        return p

    async def _state(self, p) -> str:
        try:
            return await asyncio.wait_for(p.evaluate(WA_STATE if self.channel == "whatsapp" else TG_STATE), 10)
        except Exception:  # noqa: BLE001 - a page busy loading its chats answers slowly
            return "loading"

    async def status(self) -> dict:
        label = self.ch["label"]
        if not (self.handle or self.digits):
            return {"ready": False, "state": "set up", "detail": f"Add {self.name}'s {label} {self.ch['contact']} in its settings"}
        try:
            st = await self._state(await self.page())
        except Exception as e:  # noqa: BLE001
            return {"ready": False, "state": "offline", "detail": str(e)[:160]}
        if st == "ready":
            return {"ready": True, "state": "ready", "detail": f"{label} linked, messaging {self.contact}"}
        if st == "login":
            return {"ready": False, "state": "link", "detail": f"Open its window and scan the code with {label} on your phone"}
        if st == "syncing":
            return {"ready": False, "state": "loading", "detail": f"{label} is loading your chats"}
        return {"ready": False, "state": "loading", "detail": ""}

    async def _on_chat(self, p) -> bool:
        if self.channel == "whatsapp":
            return await p.evaluate(f"({WA_ON_CHAT})({json.dumps(self.name)}, {json.dumps(self.digits)})")
        return await p.evaluate(f"({TG_ON_CHAT})({json.dumps(self.name)}, {json.dumps(self.handle)}, {json.dumps(self.digits)})")

    async def open_chat(self):
        """The chat with the agent, open in its window."""
        p = await self.page()
        st = await self._state(p)
        if st != "ready":
            raise NotReady(f"{self.ch['label']} is still loading your chats" if st in ("syncing", "loading")
                           else f"{self.ch['label']} is not linked yet")
        if await self._on_chat(p):
            return p
        if self.channel == "whatsapp":
            # A click in the chat list first: loading the page again restarts a fresh link's download.
            try:
                await p.locator(f'#pane-side span[title="{self.name}"]').first.click(timeout=3000)
                for _ in range(10):
                    await asyncio.sleep(0.5)
                    if await self._on_chat(p):
                        return p
            except Exception:  # noqa: BLE001 - not in the list under that name
                pass
            url = "https://web.whatsapp.com/send?phone=" + self.digits
        elif self.handle:
            url = "https://web.telegram.org/k/#@" + self.handle
        else:
            url = "https://web.telegram.org/k/#?tgaddr=" + urllib.parse.quote(f"tg://resolve?phone={self.digits}", safe="")
        await p.goto(url, wait_until="domcontentloaded", timeout=45000)
        for _ in range(40):
            if await self._on_chat(p):
                return p
            await asyncio.sleep(1)
        raise NotReady(f"{self.ch['label']} did not open the chat with {self.contact}")

    async def _rows(self, p) -> list[dict]:
        return await p.evaluate(WA_ROWS if self.channel == "whatsapp" else TG_ROWS) or []

    # -- conversation
    async def open_thread(self, ref: str) -> str:
        await self.open_chat()
        return f"{self.channel}:{self.contact}"

    async def replies(self) -> list[dict]:
        p = await self.open_chat()
        rows = [r for r in await self._rows(p) if r.get("id")]
        known = [i for i, r in enumerate(rows) if r["id"] in self.ids]
        start = known[-1] + 1 if known else 0
        index = {m["id"]: m for m in self.inbox}
        changed = False
        for r in rows[:start]:          # an answer edited after it arrived: keep its newest text
            m = index.get(r["id"])
            if m and r["text"] and m["text"] != r["text"]:
                m["text"], changed = r["text"], True
        for r in rows[start:]:
            self.ids.add(r["id"])
            changed = True
            if not r["out"] and r["text"]:
                self.inbox.append({"id": r["id"], "text": r["text"]})
        if changed:
            self._save()
        self._typing = bool(await p.evaluate(WA_TYPING if self.channel == "whatsapp" else TG_TYPING))
        out = [{"text": m["text"], "busy": False} for m in self.inbox]
        if out and self._typing:
            out[-1]["busy"] = True
        return out

    def working_now(self) -> bool:
        return self._typing

    async def send(self, text: str) -> None:
        p = await self.open_chat()
        await self.replies()            # what is already there is known, so it is not read as new
        mine = {r["id"] for r in await self._rows(p) if r["out"]}
        composer = WA_COMPOSER if self.channel == "whatsapp" else TG_COMPOSER
        focused = await p.evaluate("""(sel => {const e=[...document.querySelectorAll(sel)].find(e=>e.offsetParent!==null);
            if(!e) return false; e.focus(); return true})(%s)""" % json.dumps(composer))
        if not focused:
            raise NotReady("the message box is not on the page")
        await p.keyboard.press("Control+A")
        await p.keyboard.press("Delete")
        await p.keyboard.insert_text(text)
        await asyncio.sleep(0.5)
        await p.keyboard.press("Enter")
        for _ in range(20):
            await asyncio.sleep(1.5)
            new = [r for r in await self._rows(p) if r["out"] and r["id"] not in mine]
            if new:
                self.ids.update(r["id"] for r in new)
                self._save()
                return
        raise NotReady(f"the {self.ch['label']} message did not show as sent")
