"""Calling Google's APIs as the signed-in user.

Every Google tool goes through `google_request()` here. It takes care of the
three things each call needs:

  1. Permission: has the user granted the scope this call needs?
  2. A fresh access token: access tokens last about an hour, so an expired
     one is swapped for a new one using the long-lived refresh token.
  3. Clear errors: failures become ToolErrors written for the model to
     relay, not raw HTTP codes.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

import crypto
from config import settings
from db import SessionLocal
from models import GoogleCredential
from scopes import SCOPE_LABELS
from tools.base import ToolContext, ToolError

logger = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"

# Refresh a little early, so a token can't expire in the middle of a request.
EXPIRY_MARGIN = timedelta(seconds=60)

RECONNECT_MESSAGE = (
    "Rain's access to the user's Google account has expired or been removed. "
    "Ask them to sign out and sign in with Google again."
)


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10)


def _is_expired(expires_at: datetime | None) -> bool:
    if expires_at is None:
        return True
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at <= datetime.now(UTC) + EXPIRY_MARGIN


async def _refresh(credential: GoogleCredential) -> str:
    """Trade the refresh token for a new access token and store it."""
    refresh_token = crypto.try_decrypt(credential.refresh_token_enc)
    if not refresh_token:
        raise ToolError(RECONNECT_MESSAGE)

    async with _http() as http:
        response = await http.post(
            TOKEN_URL,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )

    if response.status_code in (400, 401):
        # "invalid_grant": the refresh token was revoked or has expired.
        # While the Google Cloud app is in Testing mode this happens every
        # seven days.
        raise ToolError(RECONNECT_MESSAGE)
    response.raise_for_status()

    body = response.json()
    access_token = body["access_token"]

    credential.access_token_enc = crypto.encrypt(access_token)
    credential.expires_at = datetime.now(UTC) + timedelta(seconds=body.get("expires_in", 3600))
    return access_token


async def get_access_token(user_id: str | None, scope: str, force_refresh: bool = False) -> str:
    """Return an access token that is valid right now and covers `scope`."""
    label = SCOPE_LABELS.get(scope, "that Google service")

    if user_id is None:
        raise ToolError("The user is not signed in. Ask them to sign in with Google first.")

    async with SessionLocal() as session:
        result = await session.execute(
            select(GoogleCredential).where(GoogleCredential.user_id == user_id)
        )
        credential = result.scalar_one_or_none()

        if credential is None:
            raise ToolError(RECONNECT_MESSAGE)

        if not credential.has_scope(scope):
            raise ToolError(
                f"The user hasn't given Rain access to {label} yet. Ask them to click "
                "'Connect Google apps' at the top of the page."
            )

        if not force_refresh and not _is_expired(credential.expires_at):
            token = crypto.try_decrypt(credential.access_token_enc)
            if token:
                return token

        token = await _refresh(credential)
        await session.commit()
        return token


async def _send(
    ctx: ToolContext,
    method: str,
    url: str,
    scope: str,
    params: dict[str, Any] | None,
    json: dict[str, Any] | None,
) -> httpx.Response:
    """Make one authenticated call to a Google API and check the outcome."""
    label = SCOPE_LABELS.get(scope, "Google")
    token = await get_access_token(ctx.user_id, scope)

    async with _http() as http:
        response = await http.request(
            method, url, params=params, json=json,
            headers={"Authorization": f"Bearer {token}"},
        )

        if response.status_code == 401:
            # Google says the token is no good even though our clock said it
            # was (revoked early, for example). Get a new one and retry once.
            token = await get_access_token(ctx.user_id, scope, force_refresh=True)
            response = await http.request(
                method, url, params=params, json=json,
                headers={"Authorization": f"Bearer {token}"},
            )

    if response.status_code == 403:
        logger.warning("Google 403 for %s: %s", url, response.text[:300])
        raise ToolError(
            f"Google refused access to {label}. The user may need to reconnect it, "
            f"or the {label} API may not be enabled for this app."
        )
    if response.status_code == 404:
        raise ToolError(f"{label} couldn't find that item.")
    if response.status_code == 429:
        raise ToolError(f"{label} is rate limiting requests right now. Try again in a minute.")

    response.raise_for_status()
    return response


async def google_request(
    ctx: ToolContext,
    method: str,
    url: str,
    *,
    scope: str,
    params: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call a Google API and return its JSON answer."""
    response = await _send(ctx, method, url, scope, params, json)
    return response.json()


async def google_download(
    ctx: ToolContext,
    url: str,
    *,
    scope: str,
    params: dict[str, Any] | None = None,
) -> str:
    """Fetch a file's contents from Google as text (not JSON)."""
    response = await _send(ctx, "GET", url, scope, params, None)
    return response.text
