"""The driver for any chat web app (ChatGPT, Claude, Gemini, Grok, Perplexity, Le Chat, a company
bot...), from what every chat page shares:
- the message box is the visible text box lowest on the page (search boxes left out);
- a reply is the text that appears after the message that was sent, up to the page's footer;
- the agent is still writing while a Stop button shows or the text keeps changing.

A few chats mark up each answer (MARKUP); there the answers are read from that markup, which
leaves out buttons, thinking summaries and footers. Each task gets a new chat: the first message
of a task opens the agent's home page, which on these sites starts a fresh conversation.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from .browser import AgentBrowser


class NotReady(RuntimeError):
    """The agent cannot take a message right now (signed out, no message box)."""


FIND = """(()=>{
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 60 && r.height > 14 && s.visibility !== 'hidden' && s.display !== 'none' && r.bottom > 0 && r.top < innerHeight; };
  const bad = e => /search|filter|find|email|password|url/i.test([e.getAttribute('placeholder'), e.getAttribute('aria-label'), e.type, e.name].join(' '));
  const all = [...document.querySelectorAll('textarea,[contenteditable="true"],[contenteditable=""],[role=textbox],input[type=text]')]
    .filter(e => vis(e) && !e.disabled && !e.readOnly && !bad(e) && !(e.parentElement && e.parentElement.closest('[contenteditable="true"]')));
  const score = e => e.getBoundingClientRect().bottom + (e.tagName === 'INPUT' ? -400 : 0);
  all.sort((a, b) => score(b) - score(a));
  document.querySelectorAll('[data-ac-composer]').forEach(e => e.removeAttribute('data-ac-composer'));
  if (all[0]) all[0].setAttribute('data-ac-composer', '1');
  return all[0] || null;
})()"""

# Focus the message box: true, false (no box), or "click" when the page only takes focus from a real click.
FOCUS = f"""(()=>{{const e={FIND}; if(!e) return false; e.focus();
  const a = document.activeElement; return a && (a === e || e.contains(a)) ? true : "click"}})()"""

STATE = f"""(()=>{{
  const box = {FIND};
  const vis = e => {{ const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; }};
  const label = e => ((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '') + ' ' + (e.innerText || '')).trim();
  const buttons = [...document.querySelectorAll('button,[role=button]')].filter(vis);
  const busy = buttons.some(b => /^(stop|stop (generating|response|streaming)|cancel( response)?)\\b/i.test(label(b)))
    || !!document.querySelector('[data-is-streaming=true],[aria-busy=true] [data-message-author-role],.result-streaming');
  const pw = [...document.querySelectorAll('input[type=password]')].some(vis);
  const signin = buttons.some(b => /^(log ?in|sign ?in|continue with (google|apple|microsoft|email))\\b/i.test(label(b)))
    || [...document.querySelectorAll('a')].some(a => vis(a) && /^(log ?in|sign ?in)$/i.test((a.innerText || '').trim()));
  const offers = buttons.filter(b => {{ const r = b.getBoundingClientRect(); return r.top > innerHeight * 0.25; }})
    .map(b => ((b.innerText || '').trim() || b.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').slice(0, 40))
    .filter(t => /^(approve|allow|confirm|accept|agree|authori[sz]e|proceed|run\\b|yes\\b|no\\b|deny|reject|decline|connect|grant|continue(?! with)|use |don['’]?t|do not|not now|skip|ok\\b|okay|got it|dismiss|maybe later|enable|turn on)/i.test(t)
      && !/voice|dictat|micro|attach|upload|camera|model|style|tools?$/i.test(t));
  const typed = box ? (box.value !== undefined ? box.value : box.innerText || '') : '';
  // A message box that is there but locked: the chat is waiting on a choice or still writing.
  const locked = !box && [...document.querySelectorAll('textarea,[contenteditable],[role=textbox]')].some(e => vis(e)
    && (e.disabled || e.readOnly || e.getAttribute('aria-disabled') === 'true' || e.getAttribute('contenteditable') === 'false'));
  return {{ url: location.href, composer: !!box, locked, typed: typed.trim(), busy, pw, signin, offers: [...new Set(offers)].slice(0, 8),
           text: (document.body.innerText || '').slice(-60000) }};
}})()"""

# A one-time prompt that locks the message box before anything is sent (location, cookies, terms):
# cleared the way a person would, the private choice first, a plain acknowledgement otherwise.
DECLINE = re.compile(r"^(don['’]?t|do not|not now|skip|no,? thanks|dismiss|maybe later|decline|reject|no)\b", re.I)
ACKNOWLEDGE = re.compile(r"^(continue|ok|okay|got it|i agree|agree|accept|start)\b", re.I)
# An agent still in preview: signed in, but its page offers a waitlist instead of a message box.
WAITLIST = re.compile(r"join the waitlist|you['’]re on the waitlist|not on this account yet|request (early )?access", re.I)
# host: (one answer, its text inside it, the attribute naming it; else the text element's id).
MARKUP = {
    "claude.ai": ("[data-testid=assistant-message]", ".standard-markdown", "data-turn-key"),
    "gemini.google.com": ("model-response", "message-content", ""),
    "chatgpt.com": ("[data-message-author-role=assistant]", ".markdown", "data-message-id"),
    "duck.ai": ('[id*="-assistant-message-"]:not([id^="heading-"])', "[data-citation-scope]", "id"),
}
READ = """((sel, body, attr) => [...document.querySelectorAll(sel)].map(m => {
  const parts = [...m.querySelectorAll(body)];
  const text = (parts.length ? parts.map(p => p.innerText).join('\\n\\n') : m.innerText || '').trim();
  return {id: (attr && m.getAttribute(attr)) || (parts[0] && parts[0].id) || '', text,
          busy: m.getAttribute('data-is-streaming') === 'true' || !!m.querySelector('[data-is-streaming=true]')};
}))"""
CHROME_LINE = re.compile(r"^(copy|copied|regenerate|retry|share|edit|like|dislike|good response|bad response|read aloud|"
                         r"more|thumbs up|thumbs down|stop|send|new chat|\d+ ?/ ?\d+)$", re.I)


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _key(s: str, n: int = 40, tail: bool = False) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s[-n:] if tail else s[:n]


def extract_reply(sent: str, before_tail: list[str], now: list[str]) -> str | None:
    """The agent's answer to `sent`: the lines after the sent message, minus the page's footer.
    None when the message is not on the page."""
    msg = _lines(sent)
    if not msg:
        return None
    head, last = _key(msg[0]), _key(msg[-1], tail=True)
    norm = [re.sub(r"\s+", " ", ln) for ln in now]
    first = re.sub(r"\s+", " ", msg[0]).strip()
    # The sent message itself: a line that is the message, or failing that the last line that
    # starts with it (a reply may quote the question, so a line merely containing it is the last resort).
    start = next((i for i in range(len(now) - 1, -1, -1) if norm[i].strip() == first), None)
    if start is None:
        start = next((i for i in range(len(now) - 1, -1, -1) if head and norm[i].startswith(head)), None)
    if start is None:
        start = next((i for i in range(len(now) - 1, -1, -1) if head and head in norm[i]), None)
    if start is None:
        return None
    end_msg = next((i for i in range(start, len(now)) if last in re.sub(r"\s+", " ", now[i])), start)
    body_from = end_msg + 1
    # The footer (message box, model picker, disclaimers): trailing lines the page already showed
    # before the message went out. A new chat can lay them out differently, so match by line.
    seen = set(before_tail)
    end = len(now)
    while end > body_from and (now[end - 1] in seen or CHROME_LINE.match(now[end - 1])):
        end -= 1
    reply = [ln for ln in now[body_from:end] if not CHROME_LINE.match(ln)]
    return "\n".join(reply).strip()




class ChatAgent:
    """One agent: a chat web app in its own browser."""

    stuck_seconds = 240         # "writing" with nothing new for this long: stuck, not working

    def __init__(self, key: str, name: str, browser: AgentBrowser):
        self.key, self.name, self.b = key, name, browser
        self.lock = asyncio.Lock()
        host = browser.url_match.split("/")[0]
        self.markup = next((v for k, v in MARKUP.items() if host == k or host.endswith("." + k)), None)
        # Marked-up pages say reliably when they are writing; plain pages need a longer quiet spell.
        self.settle_seconds = 4.0 if self.markup else 10.0
        self.poll_seconds = 1.0
        self.ref = ""               # the chat's address once it has one
        self.turns: list[dict] = []     # plain pages: [{sent, tail, reply}]
        self.answers: list[dict] = []   # marked-up pages: [{id, text}]
        self._busy = False
        self._last = ""
        self._changed = 0.0
        self._offers: list[str] = []

    async def page(self):
        return await self.b.chat_page()

    async def js(self, expr: str):
        for attempt in range(3):
            try:
                return await (await self.page()).evaluate(expr)
            except Exception as e:  # noqa: BLE001
                # The page moved on (a redirect right after loading): read the new one.
                if attempt == 2 or "context was destroyed" not in str(e) and "navigat" not in str(e):
                    raise
                await asyncio.sleep(1)

    async def _state(self) -> dict:
        return await self.js(STATE)

    async def status(self) -> dict:
        try:
            st = await asyncio.wait_for(self._state(), 15)
        except Exception as e:  # noqa: BLE001
            return {"ready": False, "state": "offline", "detail": str(e)[:160]}
        host = self.b.url_match
        if st["composer"] and not st["pw"]:
            how = "signed out: sign in to keep its history" if st["signin"] else "chat open"
            return {"ready": True, "state": "ready", "detail": f"{host}, {how}"}
        if st["busy"]:
            return {"ready": True, "state": "ready", "detail": "Writing a reply"}
        if st["locked"] and st.get("offers"):
            return {"ready": True, "state": "ready", "detail": "Waiting on a choice: " + " / ".join(st["offers"][:3])}
        if not st["composer"] and not st["pw"] and WAITLIST.search(st.get("text", "")[-8000:]):
            return {"ready": False, "state": "waitlisted", "detail": f"On the waitlist at {host}"}
        if st["pw"] or st["signin"] or re.search(r"/(log-?in|sign-?in|auth|sso|account/login)", st["url"], re.I):
            return {"ready": False, "state": "sign in", "detail": f"Open its window and sign in to {host}"}
        return {"ready": False, "state": "no chat box", "detail": f"Open its window and go to the chat page on {host}"}

    # -- conversations
    async def new_chat(self) -> None:
        """Start a fresh conversation for a new task."""
        p = await self.page()
        await self._wait_idle()
        await p.goto(self.b.home, wait_until="domcontentloaded", timeout=45000)
        self.ref, self.turns, self.answers = "", [], []
        await self._ready_box()

    async def resume_chat(self, ref: str) -> None:
        """Back to a task's conversation (for a note), if the tab moved elsewhere."""
        p = await self.page()
        if ref and p.url != ref:
            await p.goto(ref, wait_until="domcontentloaded", timeout=45000)
            self.ref, self.turns, self.answers = ref, [], []
        await self._ready_box()

    async def _ready_box(self) -> None:
        p = await self.page()
        for _ in range(15):
            st = await self.js(STATE)
            if st["composer"] or st["busy"] or st["locked"]:
                return
            await p.keyboard.press("Escape")     # an announcement or cookie dialog over the box
            await asyncio.sleep(1)
        raise NotReady(f"{self.name} has no message box (signed out, or not on its chat page)")

    async def thread_ref(self) -> str:
        p = await self.page()
        home = self.b.home.rstrip("/")
        if p.url.rstrip("/") != home:
            self.ref = p.url
        return self.ref

    # -- reading
    async def replies(self) -> list[dict]:
        """The agent's messages in the current conversation, oldest first: [{text, busy}]."""
        st = await self._state()
        self._busy, self._offers = bool(st["busy"]), st.get("offers") or []
        if self.markup:
            sel, body, attr = self.markup
            got = await self.js(f"({READ})({json.dumps(sel)}, {json.dumps(body)}, {json.dumps(attr)})")
            return self._merge(got)
        now = _lines(st["text"])
        if self.turns:
            t = self.turns[-1]
            got = extract_reply(t["sent"], t["tail"], now)
            if got is not None and got != t["reply"]:
                t["reply"] = got
        sig = self.turns[-1]["reply"] if self.turns else ""
        if sig != self._last:
            self._last, self._changed = sig, time.time()
        out = [{"text": t["reply"], "busy": False} for t in self.turns if t["reply"]]
        if out and self._busy:
            out[-1]["busy"] = True
        return out

    def _merge(self, got: list[dict]) -> list[dict]:
        """Answers on the page folded into the kept list (pages unload old answers as chats grow)."""
        known = {a["id"]: a for a in self.answers}
        busy_ids = set()
        for i, m in enumerate(got):
            mid = m["id"] or f"#{i}"
            a = known.get(mid)
            if a is None:
                a = known[mid] = {"id": mid, "text": ""}
                self.answers.append(a)
            if m["text"]:
                a["text"] = m["text"]
            if m["busy"]:
                busy_ids.add(mid)
        sig = f"{len(self.answers)}:{self.answers[-1]['text'][-200:] if self.answers else ''}"
        if sig != self._last:
            self._last, self._changed = sig, time.time()
        out = [{"text": a["text"], "busy": a["id"] in busy_ids} for a in self.answers if a["text"]]
        if out and self._busy:
            out[-1]["busy"] = True
        return out

    def stuck(self) -> bool:
        return self._busy and self._changed > 0 and time.time() - self._changed > self.stuck_seconds

    def working_now(self) -> bool:
        return self._busy and not self.stuck()

    async def extras(self) -> str:
        """Buttons the agent shows besides its messages (approve, allow...): '' if none."""
        return ("Buttons showing: " + ", ".join(self._offers)) if self._offers else ""

    # -- sending
    async def _wait_idle(self) -> None:
        """A chat still writing takes no new message: wait, and stop an answer stuck for minutes."""
        for _ in range(30):
            st = await self._state()
            self._busy = bool(st["busy"])
            if not self._busy:
                return
            if self.stuck():
                await self.js("""(()=>{const b=[...document.querySelectorAll('button,[role=button]')].filter(b=>b.offsetParent!==null)
                    .find(b=>/^stop/i.test(((b.getAttribute('aria-label')||'')+' '+(b.innerText||'')).trim()));
                    if(b) b.click(); return !!b})()""")
            await asyncio.sleep(2)
        raise NotReady(f"{self.name} is still writing its last answer")

    async def _clear_prompt(self) -> None:
        st = await self._state()
        if st["composer"] or not st["locked"] or not st.get("offers"):
            return
        pick = next((o for o in st["offers"] if DECLINE.match(o)), None) or next((o for o in st["offers"] if ACKNOWLEDGE.match(o)), None)
        if pick:
            await self.click(pick)
            await asyncio.sleep(2)

    async def send(self, text: str) -> None:
        await self._wait_idle()
        await self._clear_prompt()
        p = await self.page()
        before = _lines((await self._state())["text"])
        focused = await p.evaluate(FOCUS)
        if not focused:
            raise NotReady("the message box is not on the page")
        if focused == "click":
            await p.click("[data-ac-composer]", timeout=5000)
        await p.keyboard.press("Control+A")
        await p.keyboard.press("Delete")
        await p.keyboard.insert_text(text)
        await asyncio.sleep(0.5)
        await self._press_send()
        head = _key(_lines(text)[0]) if _lines(text) else ""
        presses, wrote = 1, False
        for i in range(24):
            await asyncio.sleep(1.0)
            st = await self._state()
            in_box = bool(head) and _key(text) in _key(st["typed"], 4000)
            if st["busy"]:
                wrote = True
                if not in_box:
                    break
                continue
            shown = head and any(head in re.sub(r"\s+", " ", ln) for ln in _lines(st["text"])[-400:])
            if not in_box and (shown or wrote):
                break
            if in_box and i in (4, 10) and presses < 3:
                presses += 1
                await self._press_send()
        else:
            raise NotReady(f"the message did not leave {self.name}'s message box")
        self.turns.append({"sent": text, "tail": before[-80:], "reply": ""})

    async def _press_send(self) -> None:
        sent = await self.js("""(()=>{const b=[...document.querySelectorAll('button')].filter(b=>b.offsetParent!==null && !b.disabled)
            .find(b=>/^(send|submit)( message| prompt)?$/i.test((b.getAttribute('aria-label')||b.innerText||'').trim())||b.getAttribute('data-testid')==='send-button');
            if(!b) return false; b.click(); return true})()""")
        if not sent and await self.js(FOCUS):
            await (await self.page()).keyboard.press("Enter")

    async def click(self, label: str) -> str | None:
        return await self.js("""(()=>{const want=%s.toLowerCase();
            const name=e=>((e.innerText||'').trim()||e.getAttribute('aria-label')||'').replace(/\\s+/g,' ').trim();
            const b=[...document.querySelectorAll('button,[role=button],a[href]')].filter(e=>e.offsetParent!==null)
              .find(e=>name(e).toLowerCase()===want);
            if(!b) return null; b.click(); return name(b)})()""" % json.dumps(label))
