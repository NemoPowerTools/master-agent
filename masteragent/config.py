"""Settings, all from the environment (or a .env file in the data folder)."""
from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

DATA = Path(os.environ.get("MASTERAGENT_HOME") or Path.home() / ".masteragent").expanduser()


def _load_env_file() -> None:
    f = DATA / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()

HOST = os.environ.get("MASTERAGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MASTERAGENT_PORT", "8080"))
DB_PATH = DATA / "masteragent.db"
PROFILES = DATA / "profiles"          # one Chrome profile per agent: its sign-in lives here
TITLE = os.environ.get("MASTERAGENT_TITLE", "Master Agent")
OWNER = os.environ.get("MASTERAGENT_OWNER", "the user")

# Chrome. Headed by default (many sites treat headless browsers as bots). On a server without a
# display, each agent gets its own virtual screen (Xvfb) when it is installed.
CHROME = os.environ.get("CHROME_PATH") or next(
    (p for p in (shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium"),
                 shutil.which("chromium-browser"),
                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 r"C:\Program Files\Google\Chrome\Application\chrome.exe") if p and Path(p).exists()), "")
HEADLESS = os.environ.get("MASTERAGENT_HEADLESS", "") == "1"
# Chrome's own sandbox needs unprivileged user namespaces, which Docker and recent Ubuntu often block.
NO_SANDBOX = os.environ.get("MASTERAGENT_NO_SANDBOX", "") == "1"
CDP_BASE_PORT = int(os.environ.get("MASTERAGENT_CDP_PORT", "9300"))
WINDOW = (1280, 860)

# The relay
POLL_S = float(os.environ.get("MASTERAGENT_POLL_S", "1.0"))
TASK_MINUTES = float(os.environ.get("MASTERAGENT_TASK_MINUTES", "20"))

# The summarizer: the first provider with a key wins unless MASTERAGENT_LLM names one.
LLM = os.environ.get("MASTERAGENT_LLM", "")          # anthropic | gemini | openai | none


def secret(name: str, nbytes: int = 32) -> str:
    """A value kept in the data folder (0600), made on first use."""
    DATA.mkdir(parents=True, exist_ok=True)
    f = DATA / name
    if not f.exists():
        f.write_text(secrets.token_urlsafe(nbytes))
        f.chmod(0o600)
    return f.read_text().strip()


# "password": the page asks for MASTERAGENT_PASSWORD. "proxy": a reverse proxy in front already makes
# people sign in, so the page does not ask again; allowed only while the app listens on localhost.
AUTH = os.environ.get("MASTERAGENT_AUTH", "password")
if AUTH == "proxy" and HOST not in ("127.0.0.1", "localhost", "::1"):
    raise SystemExit("MASTERAGENT_AUTH=proxy needs MASTERAGENT_HOST=127.0.0.1 behind your signing-in proxy")


def password() -> str:
    """The page's sign-in password: MASTERAGENT_PASSWORD, or one made on first start."""
    return os.environ.get("MASTERAGENT_PASSWORD") or secret("password", 12)
