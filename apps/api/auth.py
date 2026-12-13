"""Google sign-in.

The OAuth 2.0 authorisation-code flow, step by step:

  1. Browser hits /auth/google/login.
  2. We redirect to Google with our client_id, the scopes we want, and a
     random `state` value saved in the session.
  3. User signs in and approves. Google redirects back to
     /auth/google/callback with a one-time `code` and the same `state`.
  4. We check the state matches (this is what blocks CSRF), then exchange the
     code — server to server, using our client_secret — for tokens.
  5. Tokens are encrypted and stored; the user's id goes in the session cookie.

The code travels through the browser, so it is treated as public and is
useless on its own. Only the exchange in step 4, which needs the secret,
produces tokens.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import crypto
from config import settings
from db import get_session
from models import GoogleCredential, ICloudAccount, User, UserProfile
from scopes import BASE_SCOPES, CONNECT_SCOPES

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

oauth = OAuth()
oauth.register(
    name="google",
    client_id=settings.google_client_id,
    client_secret=settings.google_client_secret,
    # Google publishes its endpoints here, so we never hardcode URLs that
    # might change.
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": BASE_SCOPES},
)


@router.get("/google/login")
async def google_login(request: Request, connect: bool = False):
    """Send the user to Google's consent screen.

    Plain sign-in asks only for identity. With `?connect=true` it also asks
    for Calendar and Gmail. Asking for everything on the first visit makes the
    consent screen alarming, so the bigger permissions wait until the user
    chooses to connect them ("incremental authorisation").
    """
    return await oauth.google.authorize_redirect(
        request,
        settings.google_redirect_uri,
        scope=CONNECT_SCOPES if connect else BASE_SCOPES,
        # Keep permissions granted on earlier visits instead of replacing them.
        include_granted_scopes="true",
        # Ask for a refresh token so Rain can act later without the user
        # being present. Google only issues one with both of these.
        access_type="offline",
        prompt="consent",
    )


@router.get("/google/callback")
async def google_callback(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Handle Google's redirect back: exchange the code and store the user."""
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError as exc:
        logger.warning("OAuth callback failed: %s", exc)
        return RedirectResponse(f"{settings.frontend_url}/?auth=failed")

    claims = token.get("userinfo")
    if not claims or not claims.get("sub"):
        logger.error("No identity claims in token response")
        return RedirectResponse(f"{settings.frontend_url}/?auth=failed")

    user = await _upsert_user(session, claims)
    await _store_credentials(session, user, token)
    await session.commit()

    # The session cookie is the only thing the browser holds. It is signed,
    # so the client cannot edit it to become another user.
    request.session["user_id"] = user.id

    return RedirectResponse(f"{settings.frontend_url}/?auth=ok")


@router.get("/me")
async def me(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    """Who is signed in, and what Rain is allowed to do for them."""
    user = await current_user(request, session)
    credential = user.credential
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "picture": user.picture,
        "scopes": credential.scopes.split() if credential else [],
        "icloud": await _has_icloud(session, user.id),
        "onboarding_done": await _onboarding_done(session, user.id),
    }


async def _onboarding_done(session: AsyncSession, user_id: str) -> bool:
    profile = await session.get(UserProfile, user_id)
    return bool(profile and profile.onboarding_done)


async def _has_icloud(session: AsyncSession, user_id: str) -> bool:
    result = await session.execute(
        select(ICloudAccount.id).where(ICloudAccount.user_id == user_id)
    )
    return result.first() is not None


@router.post("/logout")
async def logout(request: Request) -> dict[str, bool]:
    """Clear the session. Stored Google tokens are kept for next sign-in."""
    request.session.clear()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def current_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:
    """FastAPI dependency: the signed-in user, or 401.

    Add this to any route that needs authentication.
    """
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")

    # Load the credential in the same query. In async SQLAlchemy, touching an
    # unloaded relationship (user.credential) can't silently run a query the
    # way sync code does; it raises MissingGreenlet instead. Eager-loading
    # here means routes can read user.credential safely.
    user = await session.get(
        User, user_id, options=[selectinload(User.credential)]
    )
    if not user:
        # Session points at a user who no longer exists.
        request.session.clear()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")

    return user


async def _upsert_user(session: AsyncSession, claims: dict) -> User:
    """Find the user by Google's stable subject id, or create them."""
    result = await session.execute(
        select(User).where(User.google_sub == claims["sub"])
    )
    user = result.scalar_one_or_none()

    if user is None:
        user = User(google_sub=claims["sub"], email=claims.get("email", ""))
        session.add(user)

    # Refresh profile fields on every sign-in; these can change.
    user.email = claims.get("email", user.email)
    user.name = claims.get("name")
    user.picture = claims.get("picture")

    await session.flush()  # assigns user.id before the credential references it
    return user


async def _store_credentials(
    session: AsyncSession, user: User, token: dict
) -> None:
    """Save the OAuth tokens, encrypted."""
    result = await session.execute(
        select(GoogleCredential).where(GoogleCredential.user_id == user.id)
    )
    credential = result.scalar_one_or_none()

    if credential is None:
        credential = GoogleCredential(user_id=user.id)
        session.add(credential)

    credential.access_token_enc = crypto.encrypt(token["access_token"])

    # Google returns a refresh token only on the first consent. On later
    # sign-ins the field is absent, so keep the one already stored.
    if refresh_token := token.get("refresh_token"):
        credential.refresh_token_enc = crypto.encrypt(refresh_token)

    if expires_at := token.get("expires_at"):
        credential.expires_at = datetime.fromtimestamp(expires_at, tz=UTC)

    # What the user actually granted, which may be less than what we asked for.
    credential.scopes = token.get("scope", BASE_SCOPES)
