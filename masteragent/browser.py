"""Each agent's own Chrome: started with its own profile (where its sign-in lives) and driven over
the Chrome DevTools Protocol. The page shows it live (a shared screencast, served as MJPEG) and
passes clicks and keys back, which is how you sign in to each agent once.

On a machine with a display each agent gets a normal Chrome window. On a server without one, each
gets its own virtual screen (Xvfb) when it is installed, or runs headless if MASTERAGENT_HEADLESS=1
(some chat sites refuse headless browsers)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.async_api import Browser, Page, async_playwright

from . import config

log = logging.getLogger("masteragent.browser")
_pw = None
_pw_lock = asyncio.Lock()


async def playwright():
    global _pw
    async with _pw_lock:
        if _pw is None:
            _pw = await async_playwright().start()
    return _pw


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def free_display() -> int:
    """A virtual screen number nothing else uses."""
    return next(n for n in range(200, 600) if not os.path.exists(f"/tmp/.X11-unix/X{n}") and not os.path.exists(f"/tmp/.X{n}-lock"))


def _usable(page: Page) -> bool:
    u = page.url or ""
    return not (u.startswith(("chrome-extension://", "devtools://")) or (u.startswith("chrome://") and "new-tab" not in u))


class AgentBrowser:
    def __init__(self, key: str, port: int, home: str, url_match: str):
        self.key, self.port, self.home, self.url_match = key, port, home, url_match
        self.proc: subprocess.Popen | None = None
        self.xvfb: subprocess.Popen | None = None
        self.browser: Browser | None = None
        self.lock = asyncio.Lock()
        self.view_page: Page | None = None
        self._cdp: dict[int, object] = {}
        self.viewport = config.WINDOW
        self.last_error = ""
        self._subs = 0
        self._waiters: set[asyncio.Event] = set()
        self._cast: tuple | None = None
        self._frame: bytes | None = None
        self._seq = 0
        self._cast_at = 0.0

    # -- process
    def _alive(self) -> bool:
        """Chrome's DevTools answers on this agent's port (not some other program)."""
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=2) as r:
                return "webSocketDebuggerUrl" in json.loads(r.read() or b"{}")
        except (OSError, ValueError):
            return False

    def launch(self) -> None:
        """Start this agent's Chrome if it is not running."""
        if self._alive():
            return
        if not config.CHROME:
            raise RuntimeError("Google Chrome or Chromium was not found; set CHROME_PATH")
        profile = config.PROFILES / self.key
        profile.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        args = [config.CHROME, f"--user-data-dir={profile}", f"--remote-debugging-port={self.port}",
                "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate,MediaRouter", "--password-store=basic",
                f"--window-size={config.WINDOW[0]},{config.WINDOW[1]}"]
        if config.HEADLESS:
            args.append("--headless=new")
        elif sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("Xvfb"):
            display = f":{free_display()}"
            self.xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", f"{config.WINDOW[0]}x{config.WINDOW[1]}x24", "-nolisten", "tcp"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            env["DISPLAY"] = display
            (profile / ".xvfb.pid").write_text(str(self.xvfb.pid))
            time.sleep(0.5)
        if config.NO_SANDBOX or (sys.platform.startswith("linux") and os.geteuid() == 0):
            args.append("--no-sandbox")
        args.append(self.home)
        logs = config.DATA / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        out = open(logs / f"chrome-{self.key}.log", "ab")
        log.info("starting Chrome for %s on port %s", self.key, self.port)
        self.proc = subprocess.Popen(args, env=env, stdout=out, stderr=out, start_new_session=True)
        for _ in range(60):
            if self._alive():
                return
            if self.proc.poll() is not None:
                break
            time.sleep(0.25)
        tail = (logs / f"chrome-{self.key}.log").read_text(errors="replace")[-600:]
        hint = " Set MASTERAGENT_NO_SANDBOX=1." if "sandbox" in tail.lower() else ""
        raise RuntimeError(f"Chrome for {self.key} did not start.{hint} Its log: {logs / f'chrome-{self.key}.log'}")

    def close(self) -> None:
        for p in (self.proc, self.xvfb):
            if p and p.poll() is None:
                p.terminate()
        if not self.proc:
            self._stop_leftovers()
        self.proc = self.xvfb = None
        self.browser = None

    def _stop_leftovers(self) -> None:
        """A Chrome and virtual screen started before the app restarted: found by the profile they use."""
        profile = config.PROFILES / self.key
        pids = []
        try:
            pids.append((int(os.readlink(profile / "SingletonLock").rsplit("-", 1)[1]), f"--user-data-dir={profile}"))
        except (OSError, ValueError, IndexError):
            pass
        try:
            pids.append((int((profile / ".xvfb.pid").read_text()), "Xvfb"))
        except (OSError, ValueError):
            pass
        for pid, mark in pids:
            try:
                if mark in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").replace("\0", " "):
                    os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

    # -- DevTools
    async def connect(self) -> Browser:
        if self.browser and self.browser.is_connected():
            return self.browser
        async with self.lock:
            if self.browser and self.browser.is_connected():
                return self.browser
            if not self._alive():
                await asyncio.to_thread(self.launch)
            pw = await playwright()
            self.browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.port}", timeout=15000)
            self._cdp.clear()
            self.view_page = None
            self.browser.on("disconnected", lambda *_: setattr(self, "browser", None))
            for ctx in self.browser.contexts:
                ctx.on("page", self._on_new_page)
            return self.browser

    def _on_new_page(self, page: Page) -> None:
        if _usable(page):                     # a sign-in popup is what the person needs to see next
            self.view_page = page

    async def pages(self) -> list[Page]:
        b = await self.connect()
        return [p for c in b.contexts for p in c.pages if _usable(p) and not p.is_closed()]

    async def chat_page(self) -> Page:
        """The agent's chat tab, opened on its home page when there is none."""
        pages = await self.pages()
        p = next((p for p in reversed(pages) if self.url_match in (p.url or "")), None)
        if p is None:
            p = pages[-1] if pages else await (await self.connect()).contexts[0].new_page()
            await p.goto(self.home, wait_until="domcontentloaded", timeout=45000)
        return p

    async def current(self) -> Page | None:
        if self.view_page and not self.view_page.is_closed():
            return self.view_page
        pages = await self.pages()
        if not pages:
            return None
        self.view_page = next((p for p in reversed(pages) if self.url_match in p.url), pages[-1])
        return self.view_page

    async def cdp(self, page: Page):
        k = id(page)
        if k not in self._cdp:
            self._cdp[k] = await page.context.new_cdp_session(page)
        return self._cdp[k]

    async def frame(self, quality: int = 60) -> bytes:
        page = await self.current()
        if page is None:
            raise RuntimeError("no open tab")
        s = await self.cdp(page)
        shot = await asyncio.wait_for(s.send("Page.captureScreenshot", {"format": "jpeg", "quality": quality}), 8)
        return base64.b64decode(shot["data"])

    # -- live view: one screencast per browser, shared by every viewer
    def _kick(self) -> None:
        for ev in list(self._waiters):
            ev.set()

    async def _cast_stop(self) -> None:
        cast, self._cast = self._cast, None
        if cast:
            session, _page, handler = cast
            try:
                session.remove_listener("Page.screencastFrame", handler)
                await asyncio.wait_for(session.send("Page.stopScreencast"), 5)
            except Exception:  # noqa: BLE001 - the page may be gone
                pass

    async def _cast_start(self, page: Page) -> None:
        await self._cast_stop()
        session = await self.cdp(page)

        def handler(params: dict) -> None:
            asyncio.ensure_future(self._on_frame(session, params))
        session.on("Page.screencastFrame", handler)
        self._cast, self._cast_at = (session, page, handler), time.time()
        await asyncio.wait_for(session.send("Page.startScreencast", {"format": "jpeg", "quality": 60,
                                                                     "maxWidth": 1600, "maxHeight": 1000}), 8)

    async def _on_frame(self, session, params: dict) -> None:
        try:
            await session.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
        except Exception:  # noqa: BLE001
            pass
        if not self._cast or self._cast[0] is not session:
            return
        meta = params.get("metadata") or {}
        if meta.get("deviceWidth"):
            self.viewport = (int(meta["deviceWidth"]), int(meta["deviceHeight"]))
        self._frame, self._seq, self._cast_at = base64.b64decode(params["data"]), self._seq + 1, time.time()
        self._kick()

    async def stream(self, fps: float = 10):
        """JPEG frames for one viewer as the page changes."""
        self._subs += 1
        ev = asyncio.Event()
        self._waiters.add(ev)
        try:
            yield await self.frame()
            seen, last = self._seq, time.time()
            while True:
                try:
                    page = await self.current()
                    if page is not None and (not self._cast or self._cast[1] is not page or page.is_closed()
                                             or time.time() - self._cast_at > 20):
                        await self._cast_start(page)
                except Exception as e:  # noqa: BLE001 - screenshots carry on below
                    self.last_error = f"{type(e).__name__}: {e}"[:200]
                    self._cdp.clear()
                    self._cast = None
                ev.clear()
                try:
                    await asyncio.wait_for(ev.wait(), 3)
                except asyncio.TimeoutError:
                    pass
                if self._seq != seen and self._frame is not None:
                    await asyncio.sleep(max(0.0, 1 / fps - (time.time() - last)))
                    seen, data = self._seq, self._frame
                elif time.time() - last >= 3:
                    try:
                        data = await self.frame()
                    except Exception:  # noqa: BLE001
                        continue
                else:
                    continue
                last = time.time()
                yield data
        finally:
            self._waiters.discard(ev)
            self._subs -= 1
            if self._subs <= 0:
                self._subs = 0
                await self._cast_stop()

    async def input(self, ev: dict) -> None:
        """A click, scroll, typed text or key from the live view (coordinates are 0..1)."""
        page = await self.current()
        if page is None:
            return
        kind = ev.get("type")
        vw, vh = self.viewport
        x, y = float(ev.get("nx", 0)) * vw, float(ev.get("ny", 0)) * vh
        if kind in ("click", "dblclick"):
            await page.mouse.click(x, y, click_count=2 if kind == "dblclick" else 1, delay=50)
        elif kind == "scroll":
            await page.mouse.move(x, y)
            await page.mouse.wheel(0, float(ev.get("dy", 0)))
        elif kind == "text" and ev.get("text"):
            await page.keyboard.insert_text(str(ev["text"])[:5000])
        elif kind == "key" and ev.get("key"):
            mods = [m for m, on in (("Control", ev.get("ctrl")), ("Alt", ev.get("alt")),
                                    ("Shift", ev.get("shift")), ("Meta", ev.get("meta"))) if on]
            await page.keyboard.press("+".join(mods + [str(ev["key"])]))

    async def navigate(self, url: str = "", action: str = "") -> str:
        page = await self.current()
        if page is None:
            page = await (await self.connect()).contexts[0].new_page()
            self.view_page = page
        if action == "back":
            await page.go_back(timeout=20000)
        elif action == "reload":
            await page.reload(timeout=30000)
        elif url:
            await page.goto(url if "://" in url else "https://" + url, wait_until="domcontentloaded", timeout=45000)
        self._kick()
        return page.url
