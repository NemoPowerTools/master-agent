"""Gemini Spark: Gemini's Task mode, where Gemini works through a job step by step.

A new conversation is put in Task mode with the Chat / Task switch above its empty composer; a
conversation that is already a task shows its plan pill and takes follow-ups as it is. After a
load the page takes a few seconds to draw either, so both are waited for. Where the account has
no Task mode, the message goes to the ordinary Gemini chat instead of failing."""
from __future__ import annotations

import asyncio
import logging
import time

from ..adapter import ChatAgent

log = logging.getLogger("masteragent.geminispark")

# 'task': in Task mode (its composer, or a task conversation's plan pill); 'switch': a new chat
# showing the Chat / Task switch; 'chat': a conversation that is not a task; 'new': a new chat
# without the switch; 'loading': no composer drawn yet.
PROBE = """(()=>{
  if (document.querySelector('[data-placeholder="Describe a task"],remy-plan-pill')) return 'task';
  if ([...document.querySelectorAll('button')].some(e=>e.innerText.trim()==='Task')) return 'switch';
  if (document.querySelector('user-query,model-response')) return 'chat';
  return document.querySelector('rich-textarea,[contenteditable="true"]') ? 'new' : 'loading';
})()"""
SELECT_TASK = """(()=>{const button=[...document.querySelectorAll('button')].find(e=>e.innerText.trim()==='Task');
if(button) button.click();return !!button})()"""


class GeminiSpark(ChatAgent):
    task_wait_s = 15
    chat_only_s = 600       # a new chat without the switch is taken as chat-only for this long
    _chat_until = 0.0

    async def status(self):
        state = await super().status()
        if state.get("ready") and await self.js(PROBE) == "new" and time.time() < self._chat_until:
            state = dict(state, detail="Task mode is not on this account yet; messages go to the Gemini chat")
        return state

    async def _task_mode(self) -> str:
        clicked, mode = False, "loading"
        for _ in range(self.task_wait_s):
            mode = await self.js(PROBE)
            if mode in ("task", "chat"):
                return mode
            if mode == "new" and time.time() < self._chat_until:
                return "chat"
            if mode == "switch" and not clicked:
                clicked = bool(await self.js(SELECT_TASK))
            await asyncio.sleep(1)
        if mode == "new":
            self._chat_until = time.time() + self.chat_only_s
        log.warning("Gemini Spark: Task mode not offered (%s); using the ordinary chat", mode)
        return "chat"

    async def new_chat(self) -> None:
        await super().new_chat()
        await self._task_mode()

    async def send(self, text: str) -> None:
        await self._task_mode()
        await super().send(text)
