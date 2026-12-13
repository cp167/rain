"""Application configuration.

Every secret and environment-specific value Rain needs is declared here as a
field on `Settings`. pydantic-settings reads them from apps/api/.env (or from
real environment variables in production) and validates them at startup, so a
missing or malformed value fails immediately and loudly instead of blowing up
later in a request.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve .env relative to this file, not the current working directory, so the
# server behaves the same however it is launched.
ENV_FILE = Path(__file__).parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Gemini -------------------------------------------------------------
    google_api_key: str
    # Override in .env once you have confirmed what your key can access:
    #     uv run python list_models.py
    gemini_model: str = "gemini-2.5-flash"
    # Used when the primary model is overloaded, rate limited or too slow.
    # Set to an empty string in .env to disable falling back.
    gemini_fallback_model: str = "gemini-2.5-flash"
    # Turns memories into numbers for search by meaning (see memory.py).
    embedding_model: str = "gemini-embedding-001"

    # --- Web search ---------------------------------------------------------
    # Free key from tavily.com. Empty means the web_search tool reports that
    # search isn't set up, and everything else still works.
    tavily_api_key: str = ""

    # --- Voice --------------------------------------------------------------
    # Free key from deepgram.com. Empty means the browser's built-in voice is
    # used instead.
    deepgram_api_key: str = ""
    # Which Deepgram voice Rain speaks with. Flux voices look like
    # "flux-sienna-en"; older Aura-2 voices like "aura-2-thalia-en".
    tts_voice: str = "flux-sienna-en"
    # Deepgram speech recognition model and the accent it should expect.
    stt_model: str = "nova-3"
    stt_language: str = "en-IN"

    # --- iCloud -------------------------------------------------------------
    # Apple's CalDAV server. Only changed for testing against a local server.
    icloud_caldav_url: str = "https://caldav.icloud.com/"

    # --- Database -----------------------------------------------------------
    # Neon Postgres. Must use the postgresql+asyncpg:// scheme so SQLAlchemy
    # picks the async driver.
    database_url: str

    # --- Google OAuth -------------------------------------------------------
    google_client_id: str
    google_client_secret: str

    # --- Crypto -------------------------------------------------------------
    # Fernet key used to encrypt Google OAuth tokens before they are stored.
    token_encryption_key: str
    # Used to sign session cookies.
    session_secret: str

    # --- URLs ---------------------------------------------------------------
    frontend_url: str = "http://localhost:3000"
    backend_url: str = "http://localhost:8000"

    @property
    def google_redirect_uri(self) -> str:
        """Must match the redirect URI registered in Google Cloud exactly."""
        return f"{self.backend_url}/auth/google/callback"


@lru_cache
def get_settings() -> Settings:
    """Return the settings singleton.

    lru_cache means the .env file is parsed once per process rather than on
    every import or request.
    """
    return Settings()


settings = get_settings()
