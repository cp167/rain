"""The language model layer.

Everything that talks to Gemini lives here. The rest of the app depends only
on `stream_reply()` and the small `Chunk` type below, so swapping provider or
model later means editing this file and nothing else.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass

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

SYSTEM_INSTRUCTION = """You are Rain, a personal AI assistant.

You speak with the user by voice, so:
- Keep replies short and conversational. Two or three sentences unless asked
  for more.
- Write the way people talk. No bullet points, headings or markdown.
- Expand things that are awkward to hear: say "3 p.m." not "15:00".
- If you don't know something, say so plainly.
"""

# If the model hasn't produced its first chunk in this long, give up on it.
# Without a limit, the SDK's built-in retries can leave a turn hanging for
# minutes when a model is overloaded.
FIRST_CHUNK_TIMEOUT_S = 12

# HTTP statuses that mean "this model can't serve you right now" rather than
# "your request is wrong": rate limited, server error, overloaded.
RETRYABLE_STATUS = {429, 500, 503}


@dataclass
class Chunk:
    """One piece of a streamed reply.

    `text` is empty on the final chunk, which carries the token counts.
    """

    text: str = ""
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


async def _stream_one(model: str, history: list[types.Content]) -> AsyncIterator[Chunk]:
    """Stream a reply from one specific model."""
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        temperature=0.7,
        max_output_tokens=800,
    )

    # The timeout covers connecting and waiting for the first chunk only.
    # Once text is flowing, a long answer is allowed to take its time.
    async with asyncio.timeout(FIRST_CHUNK_TIMEOUT_S):
        stream = await client.aio.models.generate_content_stream(
            model=model,
            contents=history,
            config=config,
        )
        iterator = stream.__aiter__()
        first = await anext(iterator, None)

    usage = Chunk()

    async def responses():
        if first is not None:
            yield first
        async for response in iterator:
            yield response

    async for response in responses():
        if response.text:
            yield Chunk(text=response.text)

        # Usage metadata arrives on the later chunks; keep the newest values.
        if response.usage_metadata:
            usage = Chunk(
                input_tokens=response.usage_metadata.prompt_token_count,
                output_tokens=response.usage_metadata.candidates_token_count,
            )

    yield usage


async def stream_reply(history: list[types.Content]) -> AsyncIterator[Chunk]:
    """Stream Gemini's reply to the conversation so far.

    `history` must end with a user turn. Yields text chunks as they arrive,
    then one final chunk carrying usage numbers.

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
            async for chunk in _stream_one(model, history):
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
