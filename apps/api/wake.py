"""Second-stage wake word check.

Waking Rain is a two-step decision, the same design Alexa and Siri use:

  1. In the browser, a small on-device model listens all the time and
     flags anything that might be "Hey Rain". It is fast, private and
     cheap, but makes mistakes: its job is to never miss the phrase.

  2. Here, the ~2.4 seconds of audio around that moment is transcribed by
     a full speech recognition model. Rain only wakes if the transcript
     actually contains "rain". This step is slower and costs a little, but
     it runs only when stage 1 fires, and its job is to throw out false
     alarms.

Each stage covers the other's weakness. Stage 1 alone wakes on TV chatter;
stage 2 alone would mean streaming all audio to a server all day.
"""

from __future__ import annotations

import logging
import re

import httpx
from fastapi import APIRouter, HTTPException, Request, status

from config import settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["voice"])

LISTEN_URL = "https://api.deepgram.com/v1/listen"

# 2.4 s of 16 kHz, 16-bit mono audio is about 77 KB. Anything much larger
# isn't a wake check, so refuse it.
MAX_AUDIO_BYTES = 200_000

# Ways speech recognition may write "rain" when someone says "Hey Rain".
# Deliberately a short, exact list. A looser match (anything that sounds
# similar, or contains "rain") would let "train", "brain" and "again" back
# in, which are exactly the false alarms this check exists to stop.
WAKE_WORDS = {"rain", "raine", "rayne", "rane", "rein", "reign"}


def contains_wake_word(transcript: str) -> bool:
    words = re.findall(r"[a-z']+", transcript.lower())
    return any(word in WAKE_WORDS for word in words)


@router.post("/wake/verify")
async def verify_wake(request: Request) -> dict[str, object]:
    if not settings.deepgram_api_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice is not configured")

    audio = await request.body()
    if not audio:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No audio")
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Audio too long")

    params = {
        "model": settings.stt_model,
        "language": settings.stt_language,
        # Keyterm prompting tells the model "Hey Rain" is likely to come up,
        # so a real "Hey Rain" isn't written down as "hey Ray".
        "keyterm": "Hey Rain",
    }

    try:
        async with httpx.AsyncClient(timeout=5) as http:
            response = await http.post(
                LISTEN_URL,
                params=params,
                headers={
                    "Authorization": f"Token {settings.deepgram_api_key}",
                    "Content-Type": "audio/wav",
                },
                content=audio,
            )
    except httpx.HTTPError:
        logger.exception("Wake check: speech service unreachable")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Speech service unreachable") from None

    if response.status_code != 200:
        logger.error("Wake check: Deepgram error %s: %s", response.status_code, response.text[:200])
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Speech service error")

    channels = response.json().get("results", {}).get("channels") or [{}]
    alternatives = channels[0].get("alternatives") or [{}]
    transcript = (alternatives[0].get("transcript") or "").strip()

    wake = contains_wake_word(transcript)
    logger.info("Wake check: %s (heard: %r)", "ACCEPT" if wake else "reject", transcript)
    return {"wake": wake, "heard": transcript}
