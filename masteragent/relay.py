"""The orchestrator: a fast relay between you and your agents.

Your message goes out as you wrote it, at once and in parallel, to every ready agent (or only the
ones you name with @name). Each agent gets the task in its own conversation and its own reader, started the
moment its message lands, so a slow page never holds up the rest. What each agent writes streams
to the page as it writes; a fast model keeps a short answer-so-far current from all of them, and
writes the final answer when every agent has answered (or the rest have gone quiet).

Research, memory and the advisor are each agent's own business: the relay only carries messages.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime

from . import agents, config, llm, store
from .adapter import NotReady

log = logging.getLogger("masteragent.relay")

SUMMARY_GAP_S = 3.0           # the answer-so-far is rewritten at most this often
SUMMARY_MIN_NEW = 240         # characters an agent must add while writing before a rewrite
QUIET_S = 240                 # once one agent answered, one showing nothing new this long is not waited for
CLIP = 7000
MENTION = re.compile(r"(?<![\w@])@([a-z][a-z0-9_.-]{1,30})\b", re.I)

RUNS: dict[str, "Run"] = {}

SUMMARY_SYSTEM = """You pass {owner}'s request to several AI agents and show their answers as they \
come in. Write the answer to the request from what the agents have said so far.

- Lead with the answer itself: the facts, numbers, names and links asked for. Short.
- Where agents agree, say it once. Where they differ on a fact, give each version and who said it.
- If no agent has said anything useful yet, say in one line what they are doing.
- Plain markdown. No preamble, no sign-off, nothing about yourself.
- Never invent anything the agents did not say."""

FINAL_SYSTEM = """You pass {owner}'s request to several AI agents and report their answers. Every \
agent has finished (or run out of time). Write the final answer to the request from what they said.

- Lead with the answer: the facts, numbers, names, links and results asked for.
- Merge what the agents agree on. Where they differ on a fact, give each version and who said it.
- If an agent asks a question or needs an approval, end with that, naming the agent.
- If nobody could do it, say so in one line and why, from what they said.
- Plain markdown, as short as the answer allows. No preamble, nothing about yourself.
- Never invent anything the agents did not say."""


class Stopped(Exception):
    pass


class Run:
    def __init__(self, tid: str):
        self.tid = tid
        self.stop = asyncio.Event()
        self.wake = asyncio.Event()
        self.changed = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.summarizer: asyncio.Task | None = None
        self.readers: dict[str, asyncio.Task] = {}
        self.sends: list[asyncio.Task] = []
        self.agents: dict[str, dict] = {}
        self.messages: list[str] = []
        self.summary = ""
        self.summary_state = "waiting"       # waiting | writing | ready | final
        self.activity = "Starting"
        self.version = 0
        self.deadline = time.time() + config.TASK_MINUTES * 60
        self.finished = False

    def bump(self, summarize: bool = False) -> None:
        self.version += 1
        if summarize:
            self.changed.set()

    def view(self) -> dict:
        return {"version": self.version, "activity": self.activity, "summary": self.summary,
                "summary_state": self.summary_state, "finished": self.finished,
                "agents": {k: {"name": _name(k), "state": s["state"], "text": _text(s)[-6000:], "busy": s["busy"],
                               "error": s["error"], "extras": s.get("extras", "")}
                           for k, s in self.agents.items()}}


def _slot(state: str = "sending", error: str = "") -> dict:
    return {"state": state, "answer": [], "live": [], "busy": False, "sig": "", "since": time.time(),
            "error": error, "summarized": 0}


def _text(s: dict) -> str:
    return "\n\n".join([*s["answer"], *(m.get("text", "") for m in s["live"])]).strip()


def _name(k: str) -> str:
    a = agents.get(k)
    return a.name if a else k


def _clip(s: str, n: int = CLIP) -> str:
    return s if len(s) <= n else s[:n] + "\n[...cut]"


def _busy_elsewhere(agent: str, tid: str) -> str | None:
    """Each agent works on one task at a time, so its chat never mixes two."""
    for other, r in RUNS.items():
        if other != tid and not r.finished and agent in r.agents and r.agents[agent]["state"] not in ("skipped", "failed"):
            return (store.task(other) or {}).get("title") or "another task"
    return None


def mentioned(text: str) -> list[str]:
    names: dict[str, str] = {}
    for k, a in agents.all_agents().items():
        names[k] = k
        names[re.sub(r"[^a-z0-9]", "", a.name.lower())] = k
    out = []
    for m in MENTION.findall(text or ""):
        k = names.get(m.lower()) or names.get(re.sub(r"[^a-z0-9]", "", m.lower()))
        if k and k not in out:
            out.append(k)
    return out


# -- sending
async def _deliver(run: Run, agent: str, text: str, first: bool) -> None:
    s = run.agents[agent]
    s.update(state="sending", error="", busy=False, since=time.time())
    run.bump()
    ad = agents.get(agent)
    try:
        async with ad.lock:
            if first:
                await ad.new_chat()
                # An agent with one running conversation: the task starts after what is already there.
                seen = 0 if getattr(ad, "per_task_thread", True) else len(await ad.replies())
            else:
                th = store.thread(run.tid, agent)
                await ad.resume_chat(th["ref"])
                seen = len(await ad.replies())
            store.save_thread(run.tid, agent, ad.ref, seen)    # before sending: a timed-out send may still land
            store.event(run.tid, "to_agent", text, agent)
            try:
                await asyncio.wait_for(ad.send(text), 90)
            except (TimeoutError, asyncio.TimeoutError):
                log.info("%s: %s did not confirm the message; reading its chat anyway", run.tid, agent)
            store.save_thread(run.tid, agent, await ad.thread_ref(), seen)
    except Exception as e:  # noqa: BLE001 - shown on the page; the other agents carry on
        s.update(state="failed", error=f"{type(e).__name__}: {e}"[:300])
        store.event(run.tid, "error", f"{_name(agent)} did not get the message: {s['error']}", agent)
        run.bump(summarize=True)
        return
    if run.stop.is_set() or run.finished:
        return
    s.update(state="working", live=[], sig="", since=time.time())
    run.deadline = max(run.deadline, time.time() + config.TASK_MINUTES * 60)
    run.bump()


def _fan_out(run: Run, to: list[str], text: str, first: bool) -> None:
    tasks = [asyncio.create_task(_deliver(run, a, text, first)) for a in to]
    run.sends = [t for t in run.sends if not t.done()] + tasks
    for t in tasks:
        t.add_done_callback(lambda _t: _save(run))


# -- reading
async def _poll(run: Run, agent: str) -> None:
    s, ad, now = run.agents[agent], agents.get(agent), time.time()
    th = store.thread(run.tid, agent)
    try:
        async with ad.lock:
            msgs = (await asyncio.wait_for(ad.replies(), 30))[th["seen"]:]
            working = ad.working_now()
            extras = await ad.extras()
            ref = await ad.thread_ref()
    except Exception as e:  # noqa: BLE001 - a page mid-navigation: the next read tries again
        log.debug("reading %s: %s", agent, e)
        return
    if ref and ref != th["ref"]:
        store.save_thread(run.tid, agent, ref, th["seen"])
    busy = working or any(m.get("busy") for m in msgs)
    sig = json.dumps([m.get("text") for m in msgs])
    changed = sig != s["sig"] or busy != s["busy"]
    if sig != s["sig"]:
        s["sig"], s["since"] = sig, now
    if msgs and s["state"] == "answered":
        s["state"], changed = "working", True
    s["live"], s["busy"] = msgs, busy
    if extras != s.get("extras", ""):
        s["extras"], changed = extras, True
        if extras:
            store.event(run.tid, "status", extras, agent)
    grew = len(_text(s)) - s["summarized"]
    if changed or (grew > 0 and not busy):
        run.bump(summarize=grew >= SUMMARY_MIN_NEW or (grew > 0 and not busy))
    # A page waiting on a button (a consent dialog, an approval) is not an answer yet: it needs you.
    if msgs and not busy and not extras and now - s["since"] >= ad.settle_seconds:
        texts = [m["text"] for m in msgs if m.get("text")]
        for t in texts:
            store.event(run.tid, "from_agent", t, agent)
        store.save_thread(run.tid, agent, ref or th["ref"], th["seen"] + len(msgs))
        s["answer"] += texts
        s.update(state="answered", live=[], busy=False, sig="")
        run.bump(summarize=True)
        _save(run)


async def _reader(run: Run, agent: str) -> None:
    ad = agents.get(agent)
    while not run.stop.is_set():
        s = run.agents.get(agent)
        if s is None or s["state"] == "skipped":
            return
        if s["state"] in ("working", "answered"):
            await _poll(run, agent)
            await asyncio.sleep(max(config.POLL_S, getattr(ad, "poll_seconds", 1.0)))
        else:
            await asyncio.sleep(0.1)


def _all_in(run: Run) -> bool:
    states = [s["state"] for s in run.agents.values()]
    if not states:
        return False
    if all(x in ("answered", "failed", "skipped") for x in states):
        return True
    now = time.time()
    return "answered" in states and all(now - s["since"] >= QUIET_S for s in run.agents.values()
                                        if s["state"] in ("working", "sending"))


# -- the answer
def _prompt(run: Run, final: bool) -> str:
    lines = [f"Now: {datetime.now().astimezone().strftime('%a %b %d %Y, %H:%M %Z')}.", "", "The request:", run.messages[0]]
    for n in run.messages[1:]:
        lines += ["", "Added later:", n]
    for k, s in run.agents.items():
        if s["state"] == "skipped":
            continue
        state = {"answered": "finished", "failed": "could not be reached", "sending": "receiving the message",
                 "working": "still writing" if s["busy"] or s["live"] else "working, nothing written yet"}[s["state"]]
        if s.get("extras"):
            state = f"waiting for the user to choose ({s['extras']})"
        elif final and s["state"] in ("working", "sending"):
            state = "did not finish in time"
        lines += ["", f"--- {_name(k)} ({state}):", _clip(_text(s)) or "(nothing yet)"]
    return "\n".join(lines)


async def _write(run: Run, final: bool) -> str:
    system = (FINAL_SYSTEM if final else SUMMARY_SYSTEM).format(owner=config.OWNER)
    out = ""
    run.summary_state = "writing"
    run.bump()
    async for piece in llm.stream(system, _prompt(run, final), 2500 if final else 900):
        out += piece
        run.summary = out
        run.bump()
    return out.strip()


def _side_by_side(run: Run) -> str:
    return "\n\n".join(f"**{_name(k)}:** {_text(s)}" for k, s in run.agents.items() if _text(s))


async def _summarize_loop(run: Run) -> None:
    last = 0.0
    while not run.stop.is_set():
        await run.changed.wait()
        await asyncio.sleep(max(0.3, SUMMARY_GAP_S - (time.time() - last)))
        run.changed.clear()
        if not any(_text(s) for s in run.agents.values()):
            continue
        for s in run.agents.values():
            s["summarized"] = len(_text(s))
        last = time.time()
        if llm.provider() == "none":
            run.summary, run.summary_state = _side_by_side(run), "ready"
            run.bump()
            continue
        try:
            await _write(run, final=False)
            run.summary_state = "ready"
            run.bump()
        except Exception as e:  # noqa: BLE001 - the agents' own words still show
            log.warning("summary failed: %s", e)
            run.summary_state = "ready" if run.summary else "waiting"
            await asyncio.sleep(3)


async def _finish(run: Run) -> None:
    if run.summarizer:
        run.summarizer.cancel()
    run.activity = "Writing the answer"
    answered = [k for k, s in run.agents.items() if _text(s)]
    text = ""
    if answered and llm.provider() != "none":
        try:
            text = await _write(run, final=True)
        except Exception as e:  # noqa: BLE001
            log.warning("final answer failed: %s", e)
    if not text:
        text = _side_by_side(run) or "No agent answered. " + "; ".join(
            f"{_name(k)}: {s['error'] or s['state']}" for k, s in run.agents.items())
    run.summary, run.summary_state = text, "final"
    store.update_task(run.tid, status="done" if answered else "failed", result=text)
    store.event(run.tid, "result", text)
    run.bump()


# -- the run
async def drive(run: Run, text: str | None) -> None:
    tid = run.tid
    store.update_task(tid, status="running")
    run.summarizer = asyncio.create_task(_summarize_loop(run))
    try:
        if text is not None:
            await _open(run, text)
        for k in run.agents:
            if k not in run.readers:
                run.readers[k] = asyncio.create_task(_reader(run, k))
        while True:
            if run.stop.is_set():
                raise Stopped()
            live = [s for s in run.agents.values() if s["state"] != "skipped"]
            n = sum(1 for s in live if s["state"] == "answered")
            act = f"{n} of {len(live)} agents answered" if n else "Agents at work"
            if act != run.activity:
                run.activity = act
                run.bump()
            if _all_in(run) or time.time() > run.deadline:
                break
            try:
                await asyncio.wait_for(run.wake.wait(), 0.25)
            except asyncio.TimeoutError:
                pass
            run.wake.clear()
        for t in run.readers.values():
            t.cancel()
        await _finish(run)
    except (Stopped, asyncio.CancelledError):
        if run.stop.is_set():
            run.finished = True
            for t in run.sends:
                t.cancel()
            store.update_task(tid, status="stopped")
            store.event(tid, "note", "Stopped.")
        else:
            raise
    except Exception as e:  # noqa: BLE001
        log.exception("task %s failed", tid)
        store.event(tid, "error", f"{type(e).__name__}: {e}"[:600])
        store.update_task(tid, status="failed", result=str(e)[:600])
    finally:
        run.finished = True
        for t in [*run.readers.values(), *run.sends]:
            t.cancel()
        if run.summarizer:
            run.summarizer.cancel()
        run.bump()


async def _open(run: Run, text: str) -> None:
    tid = run.tid
    run.activity = "Sending to the agents"
    st = await agents.statuses()
    go = []
    for k in mentioned(text) or list(agents.all_agents()):
        s = st.get(k, {})
        if not s.get("ready"):
            run.agents[k] = _slot("skipped", s.get("state") or "not ready")
        elif (other := _busy_elsewhere(k, tid)):
            run.agents[k] = _slot("skipped", f"busy with {other}")
        else:
            run.agents[k] = _slot()
            go.append(k)
    left = {k: s["error"] for k, s in run.agents.items() if s["state"] == "skipped"}
    if left:
        store.event(tid, "note", "Not sent to " + "; ".join(f"{_name(k)} ({w})" for k, w in left.items()) + ".")
    if not go:
        raise RuntimeError("no agent is ready: open the agents' windows and sign in")
    _save(run)
    _fan_out(run, go, text, first=True)


def _save(run: Run) -> None:
    store.update_task(run.tid, state={"messages": run.messages, "agents": {
        k: {"state": s["state"], "answer": s["answer"], "error": s["error"]} for k, s in run.agents.items()}})


def _launch(run: Run, text: str | None) -> Run:
    RUNS[run.tid] = run
    run.task = asyncio.create_task(drive(run, text))
    return run


def start(tid: str, text: str) -> Run:
    """A new task, or a finished one again with a follow-up."""
    old = RUNS.get(tid)
    if old and old.task and not old.task.done():
        add_note(tid, text)
        return old
    t = store.task(tid) or {}
    run = Run(tid)
    run.messages = [*t.get("state", {}).get("messages", []), text]
    store.update_task(tid, status="queued", result=None)
    return _launch(run, text)


def resume(tid: str) -> Run | None:
    """After a restart: read the same agents' chats again, send nothing twice."""
    t = store.task(tid)
    if not t:
        return None
    state = t.get("state") or {}
    run = Run(tid)
    run.messages = state.get("messages") or [t["prompt"]]
    for k, a in (state.get("agents") or {}).items():
        if agents.get(k):
            st = "working" if a["state"] in ("sending", "working") else a["state"]
            run.agents[k] = {**_slot(st, a.get("error", "")), "answer": a.get("answer", [])}
    if not run.agents:
        store.update_task(tid, status="interrupted")
        return None
    store.event(tid, "note", "Picked up again after a restart.")
    return _launch(run, None)


def add_note(tid: str, text: str) -> bool:
    """A note on a running task goes to its agents (or the ones named) at once."""
    run = RUNS.get(tid)
    if not run or not run.task or run.task.done():
        return False
    store.event(tid, "note", text)
    run.messages.append(text)
    to = [k for k in (mentioned(text) or run.agents) if k in run.agents and run.agents[k]["state"] not in ("skipped",)]
    for k in to:
        run.agents[k].update(state="sending", since=time.time())
    _fan_out(run, to, text, first=False)
    run.wake.set()
    run.bump(summarize=True)
    return True


def stop(tid: str) -> None:
    run = RUNS.get(tid)
    if run:
        run.stop.set()
        run.wake.set()
        if run.task and not run.task.done():
            run.task.cancel()


__all__ = ["RUNS", "Run", "start", "resume", "add_note", "stop", "mentioned", "NotReady"]
