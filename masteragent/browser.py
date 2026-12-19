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

    def launch(self, env: dict | None = None) -> None:
        """Start this agent's Chrome if it is not running (on the screen `env` names, if any)."""
        if self._alive():
            return
        if not config.CHROME:
            raise RuntimeError("Google Chrome or Chromium was not found; set CHROME_PATH")
        profile = config.PROFILES / self.key
        profile.mkdir(parents=True, exist_ok=True)
        env = self._screen(profile, env)
        args = [config.CHROME, f"--user-data-dir={profile}", f"--remote-debugging-port={self.port}",
                "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate,MediaRouter", "--password-store=basic",
                f"--window-size={config.WINDOW[0]},{config.WINDOW[1]}"]
        if config.HEADLESS:
            args.append("--headless=new")
        if config.NO_SANDBOX or (sys.platform.startswith("linux") and os.geteuid() == 0):
            args.append("--no-sandbox")
        args.append(self.home or "about:blank")
        self._spawn(args, env, "Chrome", profile)

    def _screen(self, profile: Path, env: dict | None) -> dict:
        """The environment to start a window in: a virtual screen of its own on a server without one."""
        if env is not None:
            return env
        env = dict(os.environ)
        if not config.HEADLESS and sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("Xvfb"):
            display = f":{free_display()}"
            self.xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", f"{config.WINDOW[0]}x{config.WINDOW[1]}x24", "-nolisten", "tcp"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            env["DISPLAY"] = display
            (profile / ".xvfb.pid").write_text(str(self.xvfb.pid))
            time.sleep(0.5)
        return env

    def _spawn(self, args: list[str], env: dict, what: str, profile: Path) -> None:
        logs = config.DATA / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        path = logs / f"{self.key}.log"
        out = open(path, "ab")
        log.info("starting %s for %s on port %s", what, self.key, self.port)
        self.proc = subprocess.Popen(args, env=env, stdout=out, stderr=out, start_new_session=True)
        (profile / ".proc.pid").write_text(str(self.proc.pid))
        for _ in range(360):       # a desktop app unpacking itself takes a while
            if self._alive():
                return
            if self.proc.poll() is not None:
                break
            time.sleep(0.25)
        tail = path.read_text(errors="replace")[-600:]
        hint = " Set MASTERAGENT_NO_SANDBOX=1." if "sandbox" in tail.lower() else ""
        raise RuntimeError(f"{what} for {self.key} did not start.{hint} Its log: {path}")

    def close(self) -> None:
        for p in (self.proc, self.xvfb):
            if p and p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)     # the program and anything it started
                except OSError:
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
        for name, mark in ((".proc.pid", str(profile)), (".xvfb.pid", "Xvfb")):
            try:
                pids.append((int((profile / name).read_text()), mark))
            except (OSError, ValueError):
                pass
        for pid, mark in pids:
            try:
                if mark in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").replace("\0", " "):
                    if mark == str(profile) and os.getpgid(pid) == pid:
                        os.killpg(pid, signal.SIGTERM)
                    else:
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
        try:        # the page's own size: a desktop app's window is not the browser's default size
            vw, vh = await page.evaluate("[innerWidth, innerHeight]")
        except Exception:  # noqa: BLE001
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


HELPER_OFFSET = 500      # the sign-in browser of a desktop agent listens this many ports above it


class AppBrowser(AgentBrowser):
    """A desktop agent app built on Electron (Grok Bot), started with the same DevTools port as a
    Chrome. Web pages it opens, such as its sign-in, open in a companion Chrome on the same screen,
    and the live view shows that page while it is open."""

    def __init__(self, key: str, port: int, app: str, url_match: str):
        super().__init__(key, port, "", url_match)
        self.app = app
        self.helper = AgentBrowser(f"{key}-signin", port + HELPER_OFFSET, "about:blank", "")

    def launch(self, env: dict | None = None) -> None:
        if self._alive():
            return
        app = os.path.expanduser(self.app or "")
        if not app or not os.path.isfile(app):
            raise RuntimeError(f"The app was not found at {app}" if app else "Set the path to the app in its settings")
        profile = config.PROFILES / self.key
        profile.mkdir(parents=True, exist_ok=True)
        env = self._screen(profile, env)
        for d in ("config", "cache", "share/applications"):
            (profile / d).mkdir(parents=True, exist_ok=True)
        env.update(XDG_CONFIG_HOME=str(profile / "config"), XDG_CACHE_HOME=str(profile / "cache"),
                   XDG_DATA_HOME=str(profile / "share"))
        if config.CHROME:
            self.helper.launch(env)
            self._route_links(profile, env)
        if app.lower().endswith(".appimage"):
            env["APPIMAGE_EXTRACT_AND_RUN"] = "1"       # no FUSE needed
        args = [app, "--no-sandbox", f"--remote-debugging-port={self.port}", "--remote-allow-origins=*",
                f"--user-data-dir={profile / 'app'}", "--use-gl=angle", "--use-angle=swiftshader",
                "--enable-unsafe-swiftshader", "--window-position=0,0",
                f"--window-size={config.WINDOW[0]},{config.WINDOW[1]}"]
        if shutil.which("dbus-run-session"):
            args = ["dbus-run-session", "--", *args]
        self._spawn(args, env, "the app", profile)

    def _route_links(self, profile: Path, env: dict) -> None:
        """Web links the app opens (its sign-in) go to the sign-in Chrome, as a new tab there."""
        opener = profile / "open-url"
        opener.write_text(f'#!/bin/sh\nexec "{config.CHROME}" --user-data-dir="{config.PROFILES / self.helper.key}" "$@" >/dev/null 2>&1\n')
        opener.chmod(0o700)
        env["BROWSER"] = str(opener)
        (profile / "share" / "applications" / "masteragent-open-url.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Open link\nNoDisplay=true\n"
            f'Exec={opener} %u\nMimeType=x-scheme-handler/http;x-scheme-handler/https;text/html;\n')
        (profile / "config" / "mimeapps.list").write_text(
            "[Default Applications]\n" + "".join(f"{m}=masteragent-open-url.desktop\n" for m in
                                                   ("x-scheme-handler/http", "x-scheme-handler/https", "text/html")))

    def close(self) -> None:
        self.helper.close()
        super().close()

    async def _signin_pages(self) -> list[Page]:
        if not self.helper._alive():
            return []
        try:
            pages = await self.helper.pages()
        except Exception:  # noqa: BLE001
            return []
        return [p for p in pages if p.url and p.url != "about:blank" and not p.url.startswith("chrome://")]

    async def current(self) -> Page | None:
        signin = await self._signin_pages()
        if signin:
            if self.view_page is not signin[-1]:
                self.view_page = signin[-1]
            return self.view_page
        if self.view_page and not self.view_page.is_closed() and self.url_match in (self.view_page.url or ""):
            return self.view_page
        self.view_page = None
        return await super().current()

    async def done_signing_in(self) -> None:
        """Close the sign-in pages once the app is signed in, so the live view shows the app again."""
        for p in await self._signin_pages():
            try:
                await p.goto("about:blank")
            except Exception:  # noqa: BLE001
                pass
