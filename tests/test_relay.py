"""The relay with fake agents and a fake model."""
from __future__ import annotations

import asyncio

import pytest

from masteragent import agents, config, llm, relay, store
from masteragent.adapter import NotReady


class FakeAgent:
    poll_seconds = 0.02
    settle_seconds = 0.2

    def __init__(self, key, reply=None, chunks=3):
        self.key, self.name, self.reply, self.chunks = key, key.title(), reply, chunks
        self.lock = asyncio.Lock()
        self.msgs, self.sent, self.chats = [], [], 0
        self.ready, self.fail, self.ref = True, False, ""

    async def status(self):
        return {"ready": self.ready, "state": "ready" if self.ready else "sign in", "detail": ""}

    async def new_chat(self):
        self.chats += 1
        self.msgs, self.ref = [], ""

    async def resume_chat(self, ref):
        pass

    async def thread_ref(self):
        self.ref = self.ref or f"https://{self.key}.test/c/{self.chats}"
        return self.ref

    async def send(self, text):
        if self.fail:
            raise NotReady("no message box")
        self.sent.append(text)
        if self.reply is None:
            return
        full = self.reply(text) if callable(self.reply) else self.reply
        msg = {"text": "", "busy": True}
        self.msgs.append(msg)

        async def stream():
            for i in range(1, self.chunks + 1):
                await asyncio.sleep(0.03)
                msg["text"] = full[: len(full) * i // self.chunks]
            msg["busy"] = False
        asyncio.get_running_loop().create_task(stream())

    async def replies(self):
        return [dict(m) for m in self.msgs]

    def working_now(self):
        return False

    async def extras(self):
        return ""


@pytest.fixture
def fakes(monkeypatch):
    f = {k: FakeAgent(k, reply=f"{k} says hi") for k in ("chatgpt", "claude", "gemini")}
    monkeypatch.setattr(agents, "_registry", f)
    monkeypatch.setattr(config, "POLL_S", 0.02)
    monkeypatch.setattr(relay, "SUMMARY_GAP_S", 0.05)
    calls = []

    async def stream(system, prompt, max_tokens=1500):
        calls.append(prompt)
        for piece in ("From ", ", ".join(ln[4:].split(" (")[0] for ln in prompt.splitlines() if ln.startswith("--- ")), "."):
            yield piece
    monkeypatch.setattr(llm, "stream", stream)
    monkeypatch.setattr(llm, "provider", lambda: "fake")

    async def statuses(max_age=0):
        return {k: await a.status() for k, a in f.items()}
    monkeypatch.setattr(agents, "statuses", statuses)
    monkeypatch.setattr(FakeAgent, "calls", calls, raising=False)
    return f


async def run(text, timeout=10):
    tid = store.new_task(text)
    r = relay.start(tid, text)
    await asyncio.wait_for(r.task, timeout)
    return tid, r


async def test_every_ready_agent_gets_it_in_a_new_chat(fakes):
    tid, r = await run("What is 2+2?")
    for k in ("chatgpt", "claude", "gemini"):
        assert fakes[k].sent == ["What is 2+2?"] and fakes[k].chats == 1
    t = store.task(tid)
    assert t["status"] == "done" and t["result"] == "From Chatgpt, Claude, Gemini."
    assert t["state"]["agents"]["claude"]["answer"] == ["claude says hi"]
    assert store.thread(tid, "claude")["ref"] == "https://claude.test/c/1"


async def test_mentions_pick_agents(fakes):
    await run("@claude and @Gemini only")
    assert not fakes["chatgpt"].sent and fakes["claude"].sent and fakes["gemini"].sent


async def test_unready_and_failing_agents_are_left_out(fakes):
    fakes["chatgpt"].ready = False
    fakes["gemini"].fail = True
    tid, r = await run("hi")
    assert r.agents["chatgpt"]["state"] == "skipped" and r.agents["gemini"]["state"] == "failed"
    assert store.task(tid)["status"] == "done"


async def test_an_agent_takes_one_task_at_a_time(fakes):
    fakes["claude"].reply = None
    t1 = store.new_task("first")
    r1 = relay.start(t1, "first")
    while not fakes["claude"].sent:
        await asyncio.sleep(0.01)
    tid, r2 = await run("second")
    assert r2.agents["claude"]["state"] == "skipped" and "first" in r2.agents["claude"]["error"]
    relay.stop(t1)
    await asyncio.gather(r1.task, return_exceptions=True)
    assert store.task(t1)["status"] == "stopped"


async def test_answer_so_far_streams_while_a_slow_agent_works(fakes, monkeypatch):
    fakes["gemini"].reply = None
    monkeypatch.setattr(relay, "QUIET_S", 0.8)
    tid = store.new_task("q")
    r = relay.start(tid, "q")
    seen = []
    while not r.task.done():
        await asyncio.sleep(0.01)
        if r.summary and r.summary_state != "final":
            seen.append(r.summary)
    assert seen
    assert "Gemini (did not finish in time)" in FakeAgent.calls[-1]
    assert store.task(tid)["status"] == "done"


async def test_partial_text_is_visible_while_writing(fakes):
    for k in ("chatgpt", "claude", "gemini"):
        fakes[k].chunks, fakes[k].settle_seconds = 8, 0.3
    tid = store.new_task("q")
    r = relay.start(tid, "q")
    partial = False
    while not r.task.done():
        await asyncio.sleep(0.005)
        partial = partial or any(0 < len(a["text"]) < len(f"{k} says hi") for k, a in r.view()["agents"].items())
    assert partial


async def test_a_slow_send_does_not_hold_up_the_others(fakes, monkeypatch):
    real = fakes["chatgpt"].send

    async def slow(text):
        await asyncio.sleep(1.2)
        await real(text)
    monkeypatch.setattr(fakes["chatgpt"], "send", slow)
    tid = store.new_task("q")
    r = relay.start(tid, "q")
    t0 = asyncio.get_running_loop().time()
    while r.agents.get("claude", {}).get("state") != "answered":
        await asyncio.sleep(0.01)
    assert asyncio.get_running_loop().time() - t0 < 1.0
    await asyncio.wait_for(r.task, 10)


async def test_a_timed_out_send_is_still_read(fakes):
    real = fakes["claude"].send

    async def unconfirmed(text):
        await real(text)
        raise TimeoutError("no confirmation")
    fakes["claude"].send = unconfirmed
    tid, r = await run("q")
    assert r.agents["claude"]["answer"] == ["claude says hi"]


async def test_note_goes_to_the_same_chats(fakes):
    for k in ("chatgpt", "claude", "gemini"):
        fakes[k].settle_seconds = 0.6
    tid = store.new_task("first")
    r = relay.start(tid, "first")
    while not all(fakes[k].sent for k in ("chatgpt", "claude", "gemini")):
        await asyncio.sleep(0.01)
    assert relay.add_note(tid, "and tomorrow?")
    await asyncio.wait_for(r.task, 10)
    for k in ("chatgpt", "claude", "gemini"):
        assert fakes[k].sent[-1] == "and tomorrow?" and fakes[k].chats == 1


async def test_follow_up_after_the_end_keeps_the_history(fakes):
    tid, _ = await run("first")
    r = relay.start(tid, "second")
    await asyncio.wait_for(r.task, 10)
    assert r.messages == ["first", "second"]
    assert "Added later:\nsecond" in FakeAgent.calls[-1]


async def test_without_a_model_the_answers_show_side_by_side(fakes, monkeypatch):
    monkeypatch.setattr(llm, "provider", lambda: "none")
    tid, _ = await run("q")
    assert "**Claude:** claude says hi" in store.task(tid)["result"]


async def test_restart_picks_up_without_sending_again(fakes):
    for k in ("chatgpt", "claude", "gemini"):
        fakes[k].reply = None
    tid = store.new_task("q")
    r = relay.start(tid, "q")
    while not all(fakes[k].sent for k in ("chatgpt", "claude", "gemini")):
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)
    r.task.cancel()
    await asyncio.gather(r.task, return_exceptions=True)
    relay.RUNS.clear()
    for k in ("chatgpt", "claude", "gemini"):
        fakes[k].msgs.append({"text": f"{k} late", "busy": False})
    again = relay.resume(tid)
    await asyncio.wait_for(again.task, 10)
    assert all(len(fakes[k].sent) == 1 for k in ("chatgpt", "claude", "gemini"))
    assert store.task(tid)["status"] == "done"


async def test_a_page_waiting_on_a_button_is_not_an_answer(fakes, monkeypatch):
    shown = {"extras": "Buttons showing: Continue"}

    async def extras():
        return shown["extras"]
    monkeypatch.setattr(fakes["claude"], "extras", extras)
    tid = store.new_task("q")
    r = relay.start(tid, "q")
    await asyncio.sleep(0.8)
    assert r.agents["claude"]["state"] == "working" and r.view()["agents"]["claude"]["extras"]
    shown["extras"] = ""                         # the user pressed Continue in its window
    await asyncio.wait_for(r.task, 10)
    assert r.agents["claude"]["answer"] == ["claude says hi"]
