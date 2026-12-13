"""The learned profile: what to call the user and how they talk.

The speaking style is rewritten every few messages from what the user has
actually said to Rain, so it keeps up as Rain hears more. It goes into every
reply's instructions (see agent.Personal), which is how Rain picks up their
register, slang and level of chattiness without any model training.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy import update as sql_update

import llm
from db import SessionLocal
from models import Conversation, Message, UserProfile

logger = logging.getLogger(__name__)

# Rewrite the style after this many new user messages.
STYLE_EVERY = 8

# How many of the user's recent messages the style is learned from.
STYLE_SAMPLE = 60


async def get(user_id: str) -> UserProfile:
    """The user's profile, created empty the first time."""
    async with SessionLocal() as session:
        profile = await session.get(UserProfile, user_id)
        if profile is None:
            profile = UserProfile(user_id=user_id, messages_since_style=0, onboarding_done=False)
            session.add(profile)
            await session.commit()
            await session.refresh(profile)
        return profile


async def update(user_id: str, **fields: object) -> UserProfile:
    async with SessionLocal() as session:
        profile = await session.get(UserProfile, user_id) or UserProfile(user_id=user_id)
        for key, value in fields.items():
            setattr(profile, key, value)
        session.add(profile)
        await session.commit()
        await session.refresh(profile)
        return profile


STYLE_PROMPT = """Below are messages a user said to their voice assistant, oldest first.
Describe HOW they talk, in 60 words or fewer, so the assistant can match it:
- formal or casual; short or long sentences; direct or chatty
- language mix (for example how much Hindi or Hinglish), slang and phrases
  they use often
- how they address the assistant, and anything they've asked about its tone

Describe style only, not what they talked about. Write it as plain notes,
for example: "Casual and quick. Mixes Hindi into English ('haan', 'yaar').
Says 'lmao' and 'ykwim'. Prefers short, direct answers."

Messages:
{messages}
"""

STYLE_SCHEMA = {
    "type": "object",
    "properties": {"style": {"type": "string"}},
    "required": ["style"],
}


async def _recent_user_messages(user_id: str) -> list[str]:
    async with SessionLocal() as session:
        result = await session.execute(
            select(Message.text)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == user_id, Message.role == "user")
            .order_by(Message.created_at.desc())
            .limit(STYLE_SAMPLE)
        )
        return list(reversed(result.scalars().all()))


async def refresh_style(user_id: str) -> str | None:
    """Re-learn the speaking style from the user's recent messages."""
    messages = await _recent_user_messages(user_id)
    if len(messages) < 5:
        return None  # too little to go on
    result = await llm.generate_json(
        STYLE_PROMPT.format(messages="\n".join(f"- {m[:300]}" for m in messages)),
        STYLE_SCHEMA,
    )
    style = str((result or {}).get("style", "")).strip() if isinstance(result, dict) else ""
    if not style:
        return None
    await update(
        user_id,
        style_summary=style[:600],
        style_updated_at=datetime.now(UTC),
        messages_since_style=0,
    )
    logger.info("Updated speaking style")
    return style


async def note_message(user_id: str) -> None:
    """Count one more user message; re-learn the style when it's due.

    Runs in the background after a reply. The count is increased inside the
    database in one step (UPDATE ... SET n = n + 1), because several of these
    jobs can run at once when messages come quickly: reading the number,
    adding one in Python and writing it back would let them overwrite each
    other. Failures are logged only.
    """
    try:
        await get(user_id)  # make sure the row exists
        async with SessionLocal() as session:
            result = await session.execute(
                sql_update(UserProfile)
                .where(UserProfile.user_id == user_id)
                .values(messages_since_style=UserProfile.messages_since_style + 1)
                .returning(UserProfile.messages_since_style, UserProfile.style_summary)
            )
            count, style = result.one()
            await session.commit()

        if count >= STYLE_EVERY or (style is None and count >= 5):
            await refresh_style(user_id)
    except Exception:
        logger.exception("Style update failed")
