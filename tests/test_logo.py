"""Agent faces: the site's icon, fetched once and kept."""
from __future__ import annotations

import httpx

from masteragent import app as appmod
from test_advisor import signed_in

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 200


def test_logo_is_fetched_once_and_cached(monkeypatch):
    calls = []

    async def get(self, url, params=None):
        calls.append(url)
        return httpx.Response(200, content=PNG, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    c = signed_in()
    r = c.get("/api/agents/gemini/logo")         # a preset not added yet still has a face
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == PNG
    assert c.get("/api/agents/gemini/logo").content == PNG
    assert len(calls) == 1
    assert c.get("/api/agents/nobody/logo").status_code == 404


def test_no_icon_anywhere_is_a_404(monkeypatch):
    async def get(self, url, params=None):
        return httpx.Response(404, content=b"", request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert signed_in().get("/api/agents/claude/logo").status_code == 404


def test_icon_kinds():
    assert appmod._kind(PNG) == "image/png"
    assert appmod._kind(b"<svg xmlns='x'></svg>") == "image/svg+xml"
    assert appmod._kind(b"<html>blocked</html>") == ""
