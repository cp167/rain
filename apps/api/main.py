"""Rain API — application entrypoint.

Day 1 scope: prove the server runs and the configuration loads.
Routes, WebSocket and OAuth are added in later steps.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import settings

app = FastAPI(title="Rain API", version="0.1.0")

# The browser refuses cross-origin requests unless the server opts in.
# The frontend runs on a different port (3000) from this API (8000), which
# counts as a different origin, so it must be allowed explicitly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,  # needed later so session cookies are sent
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness check. Also proves .env loaded without errors."""
    return {"status": "ok"}
