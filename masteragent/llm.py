"""The fast model that writes the answer from what the agents said, streamed.

Providers, the first with a key wins unless MASTERAGENT_LLM names one:
- anthropic: ANTHROPIC_API_KEY, model MASTERAGENT_MODEL (default claude-haiku-5-5, low effort)
- gemini:    GEMINI_API_KEY, model MASTERAGENT_MODEL (default gemini-3.5-flash-lite, minimal thinking)
- openai:    OPENAI_API_KEY and/or OPENAI_BASE_URL (any OpenAI-compatible server, Ollama included),
             model MASTERAGENT_MODEL (default gpt-5-mini)
- none:      no model; the agents' own answers are shown side by side.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator

import httpx

from . import config

DEFAULTS = {"anthropic": "claude-haiku-5-5", "gemini": "gemini-3.5-flash-lite", "openai": "gpt-5-mini"}


def provider() -> str:
    if config.LLM:
        return config.LLM
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI_BASE_URL"):
        return "openai"
    return "none"


def model() -> str:
    return os.environ.get("MASTERAGENT_MODEL") or DEFAULTS.get(provider(), "")


async def stream(system: str, prompt: str, max_tokens: int = 1500) -> AsyncIterator[str]:
    """Text as the model writes it."""
    p = provider()
    if p == "anthropic":
        async for t in _anthropic(system, prompt, max_tokens):
            yield t
    elif p == "gemini":
        async for t in _gemini(system, prompt, max_tokens):
            yield t
    elif p == "openai":
        async for t in _openai(system, prompt, max_tokens):
            yield t
    else:
        raise RuntimeError("no summary model configured")


async def _anthropic(system: str, prompt: str, max_tokens: int) -> AsyncIterator[str]:
    import anthropic
    client = anthropic.AsyncAnthropic()
    async with client.messages.stream(
            model=model(), max_tokens=max_tokens, system=system,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}]) as s:
        async for text in s.text_stream:
            yield text


async def _gemini(system: str, prompt: str, max_tokens: int) -> AsyncIterator[str]:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    cfg = types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens, temperature=0.2,
                                      thinking_config=types.ThinkingConfig(thinking_level="minimal"))
    async for ch in await client.aio.models.generate_content_stream(model=model(), contents=prompt, config=cfg):
        if ch.text:
            yield ch.text


async def _openai(system: str, prompt: str, max_tokens: int) -> AsyncIterator[str]:
    base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ.get('OPENAI_API_KEY', 'none')}"}
    body = {"model": model(), "stream": True, "max_completion_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    if "api.openai.com" in base:
        body["reasoning_effort"] = "minimal"
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as c:
        async with c.stream("POST", f"{base}/chat/completions", json=body, headers=headers) as r:
            if r.status_code >= 400:
                raise RuntimeError(f"model {r.status_code}: {(await r.aread())[:300]!r}")
            async for line in r.aiter_lines():
                if not line.startswith("data:") or line.strip() == "data: [DONE]":
                    continue
                try:
                    delta = json.loads(line[5:])["choices"][0]["delta"].get("content")
                except (ValueError, KeyError, IndexError):
                    continue
                if delta:
                    yield delta
