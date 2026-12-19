"""The built-in agents: how each is added, set up and read."""
from __future__ import annotations

import asyncio
import json

import pytest

from masteragent import agents, app as appmod
from masteragent.adapter import ChatAgent
from masteragent.browser import AppBrowser
from masteragent.catalog import CATALOG
from masteragent.drivers.dots import Dots
from masteragent.drivers.geminispark import GeminiSpark
from masteragent.drivers.grokbot import GrokBot
from masteragent.drivers.messages import Messages, contact_parts
from masteragent.drivers.muse import Muse
from test_advisor import signed_in


def test_every_agent_has_its_driver_and_steps():
    kinds = {"muse": Muse, "dots": Dots, "geminispark": GeminiSpark, "grokbot": GrokBot,
             "instinct": Messages, "poke": Messages, "cue": Messages}
    assert set(kinds) == set(CATALOG)
    for key, cls in kinds.items():
        agents.add(key)
        ad = agents.get(key)
        assert type(ad) is cls
        d = agents.describe(agents.info()[key])
        assert len(d["steps"]) >= 4 and d["logo"] == CATALOG[key]["logo"]
    assert isinstance(agents.get("grokbot").b, AppBrowser)
    assert agents.catalog() == []


def test_any_web_app_by_address():
    a = agents.add(home="agent.example.com/app", name="Helper")
    assert type(agents.get(a["key"])) is ChatAgent and a["url_match"] == "agent.example.com"


def test_message_agents_switch_apps(monkeypatch):
    async def nothing(key):
        return None
    monkeypatch.setattr(appmod, "_start_browser", nothing)
    agents.add("poke")
    assert agents.get("poke").channel == "telegram" and "telegram" in agents.get("poke").b.home
    c = signed_in()
    d = c.post("/api/agents/poke/settings", json={"channel": "whatsapp", "contact": "+1 (650) 555-0100", "other": "x"}).json()
    assert d["settings"] == {"channel": "whatsapp", "contact": "+1 (650) 555-0100"}
    ad = agents.get("poke")
    assert ad.channel == "whatsapp" and ad.digits == "16505550100" and ad.b.home == "https://web.whatsapp.com/"
    assert c.post("/api/agents/poke/settings", json={"channel": "fax"}).status_code == 400
    listed = {a["key"]: a for a in c.get("/api/agents").json()["agents"]}
    assert listed["poke"]["fields"][1]["key"] == "contact" and listed["poke"]["kind"] == "messages"


def test_contacts():
    assert contact_parts("telegram", "@PokeBot") == ("PokeBot", "")
    assert contact_parts("telegram", "https://t.me/poke_bot") == ("poke_bot", "")
    assert contact_parts("whatsapp", "https://wa.me/16505550100") == ("", "16505550100")
    assert contact_parts("telegram", "+44 20 7946 0000") == ("", "442079460000")


def test_set_up_first():
    agents.add("grokbot")
    agents.add("cue")
    st = asyncio.run(agents.get("grokbot").status())
    assert st["state"] == "set up"
    st = asyncio.run(agents.get("cue").status())
    assert st["state"] == "set up" and "WhatsApp number" in st["detail"]


class FakePage:
    def __init__(self):
        self.rows, self.typing = [], False

    async def evaluate(self, expr):
        return self.typing if "typing" in expr else json.loads(json.dumps(self.rows))


def _messenger(tmp_path):
    agents.add("instinct")
    agents.configure("instinct", {"contact": "+1 650 555 0100"})
    ad = agents.get("instinct")
    page = FakePage()

    async def open_chat():
        return page
    ad.open_chat = open_chat
    return ad, page


def test_messages_are_read_in_order_and_kept(tmp_path):
    ad, page = _messenger(tmp_path)
    page.rows = [{"id": "a", "out": False, "text": "old news"}, {"id": "b", "out": True, "text": "hi"}]
    assert [m["text"] for m in asyncio.run(ad.replies())] == ["old news"]
    # A reply below the last known message is new; older history scrolled into view is not.
    page.rows = [{"id": "z", "out": False, "text": "much older"}] + page.rows + [{"id": "c", "out": False, "text": "booked it"}]
    page.typing = True
    got = asyncio.run(ad.replies())
    assert [m["text"] for m in got] == ["old news", "booked it"] and got[-1]["busy"] and ad.working_now()
    # An edited answer keeps its place with the new text.
    page.rows[-1]["text"] = "booked it for 7pm"
    page.typing = False
    assert asyncio.run(ad.replies())[-1] == {"text": "booked it for 7pm", "busy": False}
    # Kept across a restart.
    again = Messages("instinct", "Instinct", ad.b, ad.settings)
    assert [m["text"] for m in again.inbox] == ["old news", "booked it for 7pm"]


@pytest.mark.parametrize("key", ["dots", "grokbot", "instinct"])
def test_one_running_conversation(key):
    agents.add(key)
    assert agents.get(key).per_task_thread is False
