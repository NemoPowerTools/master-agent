"""Every test gets its own data folder, so nothing touches a real install."""
from __future__ import annotations

import pytest

from masteragent import advisor, agents, config, relay, store


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "PROFILES", tmp_path / "profiles")
    monkeypatch.setenv("MASTERAGENT_PASSWORD", "correct horse")
    monkeypatch.setattr(advisor, "_fernet", None)
    monkeypatch.setattr(agents, "_registry", {})
    monkeypatch.setattr(agents, "STATUS", {"ts": 0.0, "data": {}})
    monkeypatch.setattr(relay, "RUNS", {})
    store.init()
    return tmp_path
