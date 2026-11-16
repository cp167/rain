"""The language model layer.

Everything that talks to Gemini lives here. The rest of the app depends only
on `stream_reply()` and the small `Chunk` type below, so swapping provider or
model later means editing this file and nothing else.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from google import genai
from google.genai import errors, types

from config import settings

logger = logging.getLogger(__name__)

client = genai.Client(
    api_key=settings.google_api_key,
    # The SDK retries failed requests by itself, waiting longer each time.
    # For a voice assistant that is the wrong trade: several seconds of
    # silence before we even try the fallback. Fail fast instead, and let
    # stream_reply() move to the fallback model straight away.
    http_options=types.HttpOptions(
        retry_options=types.HttpRetryOptions(attempts=1),
    ),
)

# If the model hasn't produced its first chunk in this long, give up on it.
FIRST_CHUNK_TIMEOUT_S = 5

# HTTP statuses that mean "this model can't serve you right now" rather than
# "your request is wrong": rate limited, server error, overloaded.
RETRYABLE_STATUS = {429, 500, 503}


@dataclass
class Chunk:
    """One piece of a streamed model response.

    While the model is talking, chunks carry `text`. The last chunk of every
    response has `final=True` and carries everything needed to continue the
    conversation: the complete response `parts`, any tools the model asked
    for, and the token counts.
    """

    text: str = ""
    final: bool = False
    parts: list[types.Part] = field(default_factory=list)
    function_calls: list[types.FunctionCall] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None


def user_turn(text: str) -> types.Content:
    return types.Content(role="user", parts=[types.Part(text=text)])


def model_turn(text: str) -> types.Content:
    return types.Content(role="model", parts=[types.Part(text=text)])


def _models_to_try() -> list[str]:
    """Primary model first, then the fallback if one is configured."""
    models = [settings.gemini_model]
    fallback = settings.gemini_fallback_model
    if fallback and fallback != settings.gemini_model:
        models.append(fallback)
    return models


async def _stream_one(
    model: str,
    history: list[types.Content],
    system_instruction: str,
    tools: list[types.Tool] | None,
) -> AsyncIterator[Chunk]:
    """Stream one response from one specific model."""
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        temperature=0.7,
        max_output_tokens=2048,
        tools=tools or None,
        # We run tools ourselves (see agent.py) so every call can be shown
        # in the interface, timed and checked. The SDK must not run them.
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    # The timeout covers connecting and waiting for the first chunk only.
    # Once the response is flowing, a long answer may take its time.
    async with asyncio.timeout(FIRST_CHUNK_TIMEOUT_S):
        stream = await client.aio.models.generate_content_stream(
            model=model,
            contents=history,
            config=config,
        )
        iterator = stream.__aiter__()
        first = await anext(iterator, None)

    async def responses():
        if first is not None:
            yield first
        async for response in iterator:
            yield response

    final = Chunk(final=True)

    async for response in responses():
        candidates = response.candidates or []
        content = candidates[0].content if candidates else None

        for part in (content.parts if content and content.parts else []):
            # Keep every part exactly as the model sent it. Newer Gemini
            # models attach a hidden "thought signature" to tool-call parts
            # and reject the follow-up request if it is missing.
            final.parts.append(part)

            if part.function_call:
                final.function_calls.append(part.function_call)
            elif part.text and not part.thought:
                yield Chunk(text=part.text)

        # Usage numbers arrive on the later chunks; keep the newest values.
        if response.usage_metadata:
            final.input_tokens = response.usage_metadata.prompt_token_count
            final.output_tokens = response.usage_metadata.candidates_token_count

    yield final


async def stream_reply(
    history: list[types.Content],
    system_instruction: str,
    tools: list[types.Tool] | None = None,
) -> AsyncIterator[Chunk]:
    """Stream one model response to the conversation so far.

    Yields text chunks as they arrive, then exactly one chunk with
    `final=True`. If that final chunk lists function calls, the model is
    asking for tools and expects their results before it continues.

    If the primary model is overloaded, rate limited or too slow to start,
    the same request is retried on the fallback model. Falling back is only
    safe before any text has been sent: switching models mid-sentence would
    produce a garbled reply, so after that point errors are raised instead.
    """
    models = _models_to_try()

    for index, model in enumerate(models):
        is_last = index == len(models) - 1
        sent_text = False

        try:
            async for chunk in _stream_one(model, history, system_instruction, tools):
                if chunk.text:
                    sent_text = True
                yield chunk
            return

        except TimeoutError:
            if sent_text or is_last:
                raise
            logger.warning("%s timed out; falling back to %s", model, models[index + 1])

        except errors.APIError as exc:
            retryable = exc.code in RETRYABLE_STATUS
            if sent_text or is_last or not retryable:
                raise
            logger.warning(
                "%s unavailable (%s); falling back to %s",
                model, exc.code, models[index + 1],
            )
