"""The chat driver against a real browser and a local chat page that streams its answers.
Skipped when no Chrome or Chromium is installed."""
from __future__ import annotations

import asyncio
import http.server
import socket
import threading

import pytest

from masteragent import config
from masteragent.adapter import ChatAgent
from masteragent.browser import AgentBrowser

PAGE = b"""<!doctype html><html><body>
<header>Test Chat</header><main id=log></main>
<footer><textarea id=box placeholder="Message"></textarea><button id=send aria-label=Send>Send</button>
<p>Answers may be wrong.</p></footer>
<script>
const log = document.getElementById('log'), box = document.getElementById('box');
function add(cls, t) { const d = document.createElement('div'); d.className = cls; d.innerText = t; log.appendChild(d); return d; }
document.getElementById('send').onclick = () => {
  const q = box.value.trim(); if (!q) return; box.value = ''; add('me', q);
  const reply = 'You asked: ' + q + '. The answer is 42.';
  const stop = document.createElement('button'); stop.innerText = 'Stop'; document.querySelector('footer').appendChild(stop);
  const d = add('bot', ''); let i = 0;
  const t = setInterval(() => { i += 2; d.innerText = reply.slice(0, i); if (i >= reply.length) { clearInterval(t); stop.remove(); } }, 120);
};
</script></body></html>"""


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.mark.skipif(not config.CHROME, reason="no Chrome or Chromium installed")
async def test_send_and_read_a_streamed_answer(monkeypatch):
    monkeypatch.setattr(config, "HEADLESS", True)
    monkeypatch.setattr(config, "NO_SANDBOX", True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", free_port()), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    b = AgentBrowser("test", free_port(), url, "127.0.0.1")
    a = ChatAgent("test", "Test", b)
    try:
        for _ in range(20):                       # a fresh browser may still be opening the page
            st = await a.status()
            if st["ready"]:
                break
            await asyncio.sleep(0.5)
        assert st["ready"], st
        await a.new_chat()
        await a.send("what is six times seven")
        seen_busy, text = False, ""
        for _ in range(80):
            got = await a.replies()
            seen_busy = seen_busy or a.working_now()
            if got and not got[-1]["busy"] and not a.working_now() and got[-1]["text"].endswith("42."):
                text = got[-1]["text"]
                break
            await asyncio.sleep(0.1)
        assert seen_busy
        assert text == "You asked: what is six times seven. The answer is 42."
        frame = await b.frame()
        assert frame[:2] == b"\xff\xd8"           # the live view gets a JPEG
    finally:
        if b.browser:
            await b.browser.close()
        b.close()
        srv.shutdown()
