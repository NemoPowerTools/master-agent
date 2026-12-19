"""The WhatsApp and Telegram driver against a real browser, on local pages built the way WhatsApp
Web and Telegram Web build theirs: a message goes out, the agent types, then answers.
Skipped when no Chrome or Chromium is installed."""
from __future__ import annotations

import asyncio
import http.server
import threading

import pytest

from masteragent import config
from masteragent.browser import AgentBrowser
from masteragent.drivers.messages import Messages
from test_browser import free_port

WHATSAPP = """<!doctype html><html><body><div id=side>Chats</div>
<div id=main><header><span id=title>Instinct</span> <span id=sub></span></header><div id=log>
<div data-id="false_1@c.us_OLD"><div class=copyable-text data-pre-plain-text="[06:50, 10/26/2026] Instinct: "><span class=selectable-text><span>Earlier news</span></span></div></div>
</div><footer><div contenteditable=true aria-label="Type a message" id=box></div></footer></div>
<script>
let n = 0;
const log = document.getElementById('log'), box = document.getElementById('box'), sub = document.getElementById('sub');
function row(out, text) {
  const r = document.createElement('div'); r.setAttribute('data-id', (out ? 'true' : 'false') + '_1@c.us_' + (++n));
  r.innerHTML = (out ? '<span data-icon=msg-dblcheck></span>' : '') + '<div class=copyable-text data-pre-plain-text="[07:00, 10/26/2026] x: "><span class=selectable-text><span></span></span></div>';
  r.querySelector('.selectable-text span').innerText = text; log.appendChild(r);
}
box.addEventListener('keydown', (e) => {
  if (e.key !== 'Enter') return; e.preventDefault();
  const q = box.innerText.trim(); box.innerText = ''; row(true, q);
  setTimeout(() => { sub.innerText = 'typing...'; }, 300);
  setTimeout(() => { sub.innerText = ''; row(false, 'On it: ' + q); }, 4000);
});
</script></body></html>"""

TELEGRAM = """<!doctype html><html><body><div id=column-left><div class=chatlist><div class=chatlist-chat>Poke</div></div></div>
<div class=chat-info><span class=peer-title>Poke</span><div class=info id=sub>bot</div></div>
<div class=bubbles-inner id=log>
<div class="bubble service" data-mid=1><div class=message>Today</div></div>
<div class="bubble is-in" data-mid=5><div class=message><span class=translatable-message>Earlier news</span><span class=time>09:00</span></div></div>
</div><div class=chat-input><div class="input-message-input" contenteditable=true id=box></div></div>
<script>
let n = 10;
const log = document.getElementById('log'), box = document.getElementById('box'), sub = document.getElementById('sub');
function row(out, text) {
  const b = document.createElement('div'); b.className = 'bubble ' + (out ? 'is-out' : 'is-in'); b.dataset.mid = ++n;
  b.innerHTML = '<div class=message><span class=translatable-message></span><span class=time>10:00</span></div>';
  b.querySelector('.translatable-message').innerText = text; log.appendChild(b);
}
box.addEventListener('keydown', (e) => {
  if (e.key !== 'Enter') return; e.preventDefault();
  const q = box.innerText.trim(); box.innerText = ''; row(true, q);
  setTimeout(() => { sub.innerText = 'typing...'; }, 300);
  setTimeout(() => { sub.innerText = 'bot'; row(false, 'On it: ' + q); }, 4000);
});
</script></body></html>"""


@pytest.mark.skipif(not config.CHROME, reason="no Chrome or Chromium installed")
@pytest.mark.parametrize("channel,page,name", [("whatsapp", WHATSAPP, "Instinct"), ("telegram", TELEGRAM, "Poke")])
async def test_message_round_trip(monkeypatch, channel, page, name):
    monkeypatch.setattr(config, "HEADLESS", True)
    monkeypatch.setattr(config, "NO_SANDBOX", True)
    body = page.encode()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", free_port()), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    b = AgentBrowser(f"msg-{channel}", free_port(), f"http://127.0.0.1:{srv.server_address[1]}/", "127.0.0.1")
    a = Messages(name.lower(), name, b, {"channel": channel, "contact": "+1 650 555 0100"})
    try:
        for _ in range(20):
            st = await a.status()
            if st["ready"]:
                break
            await asyncio.sleep(0.5)
        assert st["ready"], st
        await a.new_chat()
        seen = len(await a.replies())
        assert seen == 1                          # what was there before the task is not its answer
        await a.send("book a table for two")
        busy, text = False, ""
        for _ in range(60):
            got = (await a.replies())[seen:]
            busy = busy or a.working_now()
            if got and not got[-1]["busy"]:
                text = got[-1]["text"]
                break
            await asyncio.sleep(0.2)
        assert (busy, text) == (True, "On it: book a table for two")
    finally:
        if b.browser:
            await b.browser.close()
        b.close()
        srv.shutdown()
