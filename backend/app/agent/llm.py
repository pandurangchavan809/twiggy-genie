"""Streaming tool-calling client for any OpenAI-compatible endpoint, with a fallback model."""
import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date

from openai import AsyncOpenAI

from ..config import get_settings

log = logging.getLogger("twiggy.llm")

# USD per million tokens (input, output), from the provider's /models endpoint on 27 Dec 2026.
PRICES = {"openai/gpt-oss-120b": (0.15, 0.60), "deepseek-ai/DeepSeek-V4.1-Flash-1017-fast": (0.60, 2.40),
          "Qwen/Qwen3-30B-A3B-Instruct-2507": (0.10, 0.30), "nvidia/Nemotron-3_5-Lightning": (0.06, 0.24)}


class LLMUnavailable(Exception):
    pass


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0
    model: str = "rules"

    def add(self, model: str, input_tokens: int, output_tokens: int) -> None:
        price_in, price_out = PRICES.get(model, (0, 0))
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cost_usd += (input_tokens * price_in + output_tokens * price_out) / 1e6
        self.model = model


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # {id, name, arguments}


_client: AsyncOpenAI | None = None
_calls_today: tuple[date, int] = (date.min, 0)


def _get_client() -> AsyncOpenAI:
    global _client
    s = get_settings()
    if not s.nebius_api_key:
        raise LLMUnavailable("no API key")
    if _client is None:  # one client keeps connections warm between requests
        _client = AsyncOpenAI(api_key=s.nebius_api_key, base_url=s.nebius_base_url, timeout=s.llm_timeout_seconds, max_retries=0)
    return _client


def _count_call() -> None:
    global _calls_today
    day, count = _calls_today
    count = count + 1 if day == date.today() else 1
    if count > get_settings().llm_daily_call_limit:
        raise LLMUnavailable("daily call limit reached")
    _calls_today = (date.today(), count)


def collect(calls: list[dict], part) -> None:
    """Add one streamed fragment to the tool calls so far.

    The provider sometimes sends the last fragment of a call with the wrong index, which used to cut
    the end off its arguments. Only a fragment that carries a name starts a new call; anything else
    continues the latest one.
    """
    function = part.function
    if function and function.name:
        calls.append({"id": part.id or "", "name": function.name, "arguments": function.arguments or ""})
    elif calls and function:
        calls[-1]["arguments"] += function.arguments or ""


async def _chain(first, rest):
    yield first
    async for item in rest:
        yield item


async def stream(messages: list[dict], tools: list[dict], usage: Usage) -> AsyncIterator[str | Reply]:
    """Yields text pieces as they arrive, then one final Reply."""
    client = _get_client()
    s = get_settings()
    for model in dict.fromkeys([s.llm_model, s.llm_fallback_model]):
        reply, calls, tokens = Reply(), [], None
        try:
            _count_call()
            extra = {"reasoning_effort": "low"} if "gpt-oss" in model else {"extra_body": {"chat_template_kwargs": {"thinking": False, "enable_thinking": False}}}
            async def first_event():
                events = await client.chat.completions.create(
                    model=model, messages=messages, tools=tools, temperature=0.2, max_tokens=900, stream=True,
                    stream_options={"include_usage": True}, **extra)
                return events, await anext(events)

            # A healthy model answers in under a second. Do not make the user sit through a stall.
            events, event = await asyncio.wait_for(first_event(), s.llm_first_token_seconds)
            async for event in _chain(event, events):
                if event.usage:
                    tokens = event.usage  # a running total, repeated in every chunk: keep only the last
                if not event.choices:
                    continue
                delta = event.choices[0].delta
                if delta.content:
                    reply.text += delta.content
                    yield delta.content
                for part in delta.tool_calls or []:
                    collect(calls, part)
        except LLMUnavailable:
            raise
        except Exception as error:  # timeout, 5xx, rate limit
            log.warning("model %s failed: %s", model, type(error).__name__)
            if reply.text:
                raise LLMUnavailable("stream broke midway") from error
            continue
        if tokens:
            usage.add(model, tokens.prompt_tokens, tokens.completion_tokens)
        reply.tool_calls = [{**c, "id": c["id"] or f"call_{i}"} for i, c in enumerate(calls) if c["name"]]
        if reply.text or reply.tool_calls:
            yield reply
            return
    raise LLMUnavailable("every model failed")
