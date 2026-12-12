"""Text to speech: turns Rain's sentences into natural-sounding audio.

The browser sends one sentence at a time to POST /tts and gets MP3 audio
back. The speech itself comes from Deepgram. The request goes through this
backend, not straight from the browser, so the Deepgram key never leaves the
server.

Deepgram has two families of voices on two different endpoints:
  flux-{voice}-{language}    Flux TTS, the current generation   /v2/speak
  aura-2-{voice}-{language}  Aura-2, the previous generation    /v1/speak
The voice name in TTS_VOICE decides which endpoint is used.
"""

from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field

from config import settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["voice"])

FLUX_SPEAK_URL = "https://api.deepgram.com/v2/speak"
AURA_SPEAK_URL = "https://api.deepgram.com/v1/speak"


def _speak_url(voice: str) -> str:
    return FLUX_SPEAK_URL if voice.startswith("flux-") else AURA_SPEAK_URL


class SpeakRequest(BaseModel):
    # One sentence at a time, so a short cap is enough and limits misuse.
    text: str = Field(min_length=1, max_length=1000)


@router.post("/tts")
async def text_to_speech(request: SpeakRequest) -> Response:
    if not settings.deepgram_api_key:
        # The frontend treats 503 as "no server voice" and falls back to the
        # browser's built-in voice.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice is not configured")

    try:
        async with httpx.AsyncClient(timeout=10) as http:
            upstream = await http.post(
                _speak_url(settings.tts_voice),
                params={"model": settings.tts_voice, "encoding": "mp3"},
                headers={"Authorization": f"Token {settings.deepgram_api_key}"},
                json={"text": request.text},
            )
    except httpx.HTTPError:
        logger.exception("Could not reach the speech service")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Speech service unreachable") from None

    if upstream.status_code in (401, 403):
        logger.error("Deepgram rejected the API key")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice key was rejected")
    if upstream.status_code != 200:
        logger.error("Deepgram error %s: %s", upstream.status_code, upstream.text[:200])
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Speech service error")

    return Response(content=upstream.content, media_type="audio/mpeg")
