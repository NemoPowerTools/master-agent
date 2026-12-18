"""The advisor: entries, secrets at rest, tokens, MCP and the plain pages; and the page sign-in."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from masteragent import advisor, app as appmod, store


def client():
    return TestClient(appmod.app)


def signed_in():
    c = client()
    r = c.post("/login", content="password=correct+horse", headers={"Content-Type": "application/x-www-form-urlencoded"},
               follow_redirects=False)
    assert r.status_code == 303
    return c


def test_secrets_are_encrypted_at_rest():
    e = advisor.save("login", "Bank", "user: me", secret="s3cret pass")
    raw = store.q("SELECT secret FROM advisor WHERE id=?", (e["id"],))[0]["secret"]
    assert raw and "s3cret" not in raw
    assert "secret" not in advisor.get(e["id"])
    assert advisor.get(e["id"], with_secret=True)["secret"] == "s3cret pass"


def test_search_finds_by_words_and_prefix():
    advisor.save("contact", "Dana Levi", "Accountant, dana@example.com", "tax")
    advisor.save("note", "Parking", "Garage on 5th street")
    assert [e["title"] for e in advisor.search("accountant")] == ["Dana Levi"]
    assert [e["title"] for e in advisor.search("garag")] == ["Parking"]
    assert [e["title"] for e in advisor.search("", "contact")] == ["Dana Levi"]


def rpc(c, url, method, params=None, mid=1):
    return c.post(url, json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def test_mcp_with_a_token():
    advisor.save("login", "Shop", "account: me", secret="pw1")
    tok = advisor.new_token("ChatGPT", can_write=True, can_secrets=False)
    c, url = client(), f"/mcp/{tok}"
    init = rpc(c, url, "initialize", {"protocolVersion": "2025-06-18"}).json()
    assert init["result"]["capabilities"]["tools"] is not None
    assert c.post(url, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    names = [t["name"] for t in rpc(c, url, "tools/list").json()["result"]["tools"]]
    assert names == ["search", "get", "save"]
    found = json.loads(rpc(c, url, "tools/call", {"name": "search", "arguments": {"query": "shop"}}).json()["result"]["content"][0]["text"])
    eid = found["entries"][0]["id"]
    got = json.loads(rpc(c, url, "tools/call", {"name": "get", "arguments": {"id": eid}}).json()["result"]["content"][0]["text"])
    assert "secret" not in got                       # this token may not see secrets
    saved = rpc(c, url, "tools/call", {"name": "save", "arguments": {"kind": "memory", "title": "Prefers aisle seats"}}).json()
    assert not saved["result"]["isError"]
    assert advisor.search("aisle")[0]["author"] == "ChatGPT"
    refused = rpc(c, url, "tools/call", {"name": "save", "arguments": {"kind": "login", "title": "x", "secret": "y"}}).json()
    assert refused["result"]["isError"]


def test_read_only_token_cannot_save_and_secret_token_sees_secrets():
    e = advisor.save("login", "Mail", "", secret="pw2")
    ro = advisor.new_token("Gemini", can_write=False, can_secrets=True)
    c = client()
    names = [t["name"] for t in rpc(c, f"/mcp/{ro}", "tools/list").json()["result"]["tools"]]
    assert "save" not in names
    got = json.loads(rpc(c, f"/mcp/{ro}", "tools/call", {"name": "get", "arguments": {"id": e["id"]}}).json()["result"]["content"][0]["text"])
    assert got["secret"] == "pw2"
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": f"Bearer {ro}"}).status_code == 200


def test_bad_token_is_refused():
    c = client()
    assert rpc(c, "/mcp/adv_nope", "tools/list").status_code == 401
    assert c.get("/advisor/adv_nope/search?q=x").status_code == 401


def test_plain_pages_for_browsing_agents():
    e = advisor.save("note", "Wifi", "Network: home", secret="hunter22")
    tok = advisor.new_token("Duck", can_write=False, can_secrets=False)
    c = client()
    page = c.get(f"/advisor/{tok}/search?q=wifi").text
    assert "Wifi" in page and "hunter22" not in page
    assert "hunter22" not in c.get(f"/advisor/{tok}/entry/{e['id']}").text


def test_the_page_needs_the_password():
    c = client()
    assert c.get("/api/tasks").status_code == 401
    assert c.get("/", follow_redirects=False).status_code == 303
    bad = c.post("/login", content="password=wrong", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert bad.status_code == 401
    s = signed_in()
    assert s.get("/api/tasks").status_code == 200
    assert s.get("/").status_code == 200


def test_tokens_made_from_the_page_work():
    s = signed_in()
    d = s.post("/api/advisor-tokens", json={"label": "Claude", "can_write": True}).json()
    assert d["mcp"].endswith(d["token"])
    assert rpc(client(), f"/mcp/{d['token']}", "ping").json()["result"] == {}
    tail = s.get("/api/advisor").json()["tokens"][0]["id"]
    s.post(f"/api/advisor-tokens/{tail}/revoke", json={})
    assert rpc(client(), f"/mcp/{d['token']}", "ping").status_code == 401


def test_behind_a_signing_in_proxy_the_page_does_not_ask_again(monkeypatch):
    from masteragent import config
    monkeypatch.setattr(config, "AUTH", "proxy")
    assert client().get("/api/tasks").status_code == 200
    assert client().get("/mcp/adv_nope").status_code in (401, 405)   # agents still need their token
