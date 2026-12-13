"""Rain API — application entrypoint.

Day 1 scope: config, WebSocket event protocol, streaming Gemini replies,
and Google sign-in.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

import auth
import icloud
import memory_api
import stt
import tts
import wake
import ws
from config import settings
from db import init_db

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once on startup, and again on shutdown after the yield."""
    await init_db()
    yield


app = FastAPI(title="Rain API", version="0.1.0", lifespan=lifespan)

# Signed cookie sessions. Used by the OAuth flow to carry the CSRF state
# between the redirect to Google and the callback, and afterwards to remember
# who is signed in.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    same_site="lax",  # cookie survives the redirect back from Google
    https_only=False,  # localhost is http; set True in production
)

# The browser refuses cross-origin requests unless the server opts in.
# The frontend runs on a different port (3000) from this API (8000), which
# counts as a different origin, so it must be allowed explicitly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,  # so the session cookie is sent with requests
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(icloud.router)
app.include_router(memory_api.router)
app.include_router(tts.router)
app.include_router(stt.router)
app.include_router(wake.router)
app.include_router(ws.router)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness check. Also proves .env loaded without errors."""
    return {"status": "ok"}
