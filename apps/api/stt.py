"""Speech to text: turns the user's voice into words, live.

The browser opens a WebSocket to /stt and streams microphone audio into it.
This file passes that audio on to Deepgram's streaming speech recognition and
passes Deepgram's transcripts back. It is a relay: two connections, with a
loop copying in each direction.

    browser  --audio-->  /stt  --audio-->  Deepgram
    browser  <--text---  /stt  <--text---  Deepgram

The relay exists so the Deepgram key stays on the server.
"""

from __future__ import annotations

import asyncio
import json
import logging
from urllib.parse import urlencode

import websockets
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from config import settings

logger = logging.getLogger(__name__)
router = APIRouter()

LISTEN_URL = "wss://api.deepgram.com/v1/listen"


def _deepgram_url() -> str:
    params = {
        "model": settings.stt_model,
        "language": settings.stt_language,
        # Send partial transcripts while the user is still talking, so the
        # words appear live and an interruption is noticed straight away.
        "interim_results": "true",
        # Add punctuation and capital letters.
        "smart_format": "true",
        # Treat 400 ms of silence as the end of what the user is saying.
        "endpointing": "400",
        # Backup end-of-speech signal, for noisy rooms where the silence
        # detector above never fires.
        "utterance_end_ms": "1200",
    }
    return f"{LISTEN_URL}?{urlencode(params)}"


async def _browser_to_deepgram(ws: WebSocket, deepgram) -> None:
    """Copy microphone audio from the browser to Deepgram."""
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if audio := message.get("bytes"):
                await deepgram.send(audio)
    except WebSocketDisconnect:
        pass
    finally:
        # Tell Deepgram no more audio is coming, so it finishes cleanly.
        try:
            await deepgram.send(json.dumps({"type": "CloseStream"}))
        except Exception:
            pass


async def _deepgram_to_browser(ws: WebSocket, deepgram) -> None:
    """Copy transcripts from Deepgram to the browser, in a simpler shape."""
    async for raw in deepgram:
        if isinstance(raw, bytes):
            continue
        data = json.loads(raw)
        kind = data.get("type")

        if kind == "Results":
            alternatives = data.get("channel", {}).get("alternatives") or [{}]
            text = (alternatives[0].get("transcript") or "").strip()
            speech_final = bool(data.get("speech_final"))
            if text or speech_final:
                await ws.send_json(
                    {
                        "type": "transcript",
                        "text": text,
                        # final: Deepgram won't revise these words any more.
                        "final": bool(data.get("is_final")),
                        # speech_final: the user has stopped talking.
                        "speech_final": speech_final,
                    }
                )
        elif kind == "UtteranceEnd":
            await ws.send_json({"type": "utterance_end"})


@router.websocket("/stt")
async def speech_to_text(ws: WebSocket) -> None:
    await ws.accept()

    if not settings.deepgram_api_key:
        await ws.send_json(
            {"type": "error", "message": "Voice isn't set up: DEEPGRAM_API_KEY is missing from .env."}
        )
        await ws.close()
        return

    try:
        deepgram = await websockets.connect(
            _deepgram_url(),
            additional_headers={"Authorization": f"Token {settings.deepgram_api_key}"},
        )
    except Exception:
        logger.exception("Could not connect to Deepgram speech recognition")
        await ws.send_json(
            {"type": "error", "message": "Couldn't reach the speech service. Check the Deepgram key and try again."}
        )
        await ws.close()
        return

    await ws.send_json({"type": "ready"})

    # Run both copying loops at once. When either side hangs up, stop the other.
    upstream = asyncio.create_task(_browser_to_deepgram(ws, deepgram))
    downstream = asyncio.create_task(_deepgram_to_browser(ws, deepgram))
    try:
        await asyncio.wait({upstream, downstream}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        upstream.cancel()
        downstream.cancel()
        await asyncio.gather(upstream, downstream, return_exceptions=True)
        await deepgram.close()
        try:
            await ws.close()
        except Exception:
            pass  # the browser already closed it
