"""Saving conversations, so a refresh or a new tab picks up where things
left off. Only the words are saved: tool calls matter within a turn, and
long-term facts are memory.py's job."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from db import SessionLocal
from models import Conversation, Message

# Coming back within this long continues the same conversation; after that,
# a new one starts (memory still carries the important parts over).
RESUME_WITHIN = timedelta(hours=3)

# How many recent messages to reload into the model's context.
RELOAD_MESSAGES = 20


async def resume_or_start(user_id: str) -> tuple[str, list[tuple[str, str]]]:
    """The conversation to continue, and its recent (role, text) messages."""
    async with SessionLocal() as session:
        latest = (
            await session.execute(
                select(Conversation)
                .where(Conversation.user_id == user_id)
                .order_by(Conversation.last_message_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        last_at = latest.last_message_at if latest else None
        if last_at is not None and last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=UTC)

        if latest is None or last_at is None or datetime.now(UTC) - last_at > RESUME_WITHIN:
            conversation = Conversation(user_id=user_id)
            session.add(conversation)
            await session.commit()
            return conversation.id, []

        rows = (
            await session.execute(
                select(Message.role, Message.text)
                .where(Message.conversation_id == latest.id)
                .order_by(Message.created_at.desc())
                .limit(RELOAD_MESSAGES)
            )
        ).all()
        messages = [(role, text) for role, text in reversed(rows)]

        # The model's history must start with something the user said.
        while messages and messages[0][0] != "user":
            messages.pop(0)
        return latest.id, messages


async def save_exchange(conversation_id: str, user_text: str, assistant_text: str) -> None:
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        session.add(Message(conversation_id=conversation_id, role="user", text=user_text, created_at=now))
        if assistant_text.strip():
            session.add(
                Message(
                    conversation_id=conversation_id,
                    role="model",
                    text=assistant_text,
                    # A moment later, so the order is always user, then model.
                    created_at=now + timedelta(milliseconds=1),
                )
            )
        await session.execute(
            update(Conversation).where(Conversation.id == conversation_id).values(last_message_at=now)
        )
        await session.commit()
