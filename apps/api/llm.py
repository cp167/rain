"""The language model layer.

Everything that talks to Gemini lives here. The rest of the app depends only
on `stream_reply()` and the small `Chunk` type below, so swapping provider or
model later means editing this file and nothing else.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from google import genai
from google.genai import types

from config import settings

client = genai.Client(api_key=settings.google_api_key)

SYSTEM_INSTRUCTION = """You are Rain, a personal AI assistant.

You speak with the user by voice, so:
- Keep replies short and conversational. Two or three sentences unless asked
  for more.
- Write the way people talk. No bullet points, headings or markdown.
- Expand things that are awkward to hear: say "3 p.m." not "15:00".
- If you don't know something, say so plainly.
"""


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


async def stream_reply(history: list[types.Content]) -> AsyncIterator[Chunk]:
    """Stream Gemini's reply to the conversation so far.

    `history` must end with a user turn. Yields text chunks as they arrive,
    then one final chunk carrying usage numbers.
    """
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        temperature=0.7,
        max_output_tokens=800,
    )

    stream = await client.aio.models.generate_content_stream(
        model=settings.gemini_model,
        contents=history,
        config=config,
    )

    usage = Chunk()

    async for response in stream:
        if response.text:
            yield Chunk(text=response.text)

        # Usage metadata arrives on the later chunks; keep the newest values.
        if response.usage_metadata:
            usage = Chunk(
                input_tokens=response.usage_metadata.prompt_token_count,
                output_tokens=response.usage_metadata.candidates_token_count,
            )

    yield usage
