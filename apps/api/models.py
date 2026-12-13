"""Database tables.

Users and their Google and iCloud credentials, notes, to-dos, saved
conversations, long-term memories and the learned profile.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base

# Length of each memory's embedding (see memory.py). Changing it means
# re-embedding every stored memory.
EMBEDDING_DIMENSIONS = 768


def _uuid() -> str:
    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)

    # Google's stable identifier for the account. Preferred over email as the
    # lookup key, because a user can change their email address.
    google_sub: Mapped[str] = mapped_column(String(255), unique=True, index=True)

    email: Mapped[str] = mapped_column(String(320), index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    picture: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    credential: Mapped["GoogleCredential | None"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class GoogleCredential(Base):
    """OAuth tokens for calling Google's APIs on the user's behalf.

    Both tokens are stored encrypted — see crypto.py. The refresh token is the
    sensitive one: it is long-lived and can mint new access tokens.
    """

    __tablename__ = "google_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )

    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Space-separated list of permissions the user actually granted. Checked
    # before calling an API, so a missing scope gives a clear error instead of
    # a confusing 403 from Google.
    scopes: Mapped[str] = mapped_column(Text, default="")

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User] = relationship(back_populates="credential")

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes.split()


class Note(Base):
    """A note Rain saved for the user (see tools/notes.py)."""

    __tablename__ = "notes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class ICloudAccount(Base):
    """The user's iCloud login for reading and writing their iCloud Calendar.

    Apple has no sign-in flow like Google's for calendars, so this is an
    Apple ID plus an app-specific password the user creates at
    account.apple.com. The password is stored encrypted (see crypto.py) and
    can be revoked by the user from their Apple account at any time.
    """

    __tablename__ = "icloud_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    apple_id: Mapped[str] = mapped_column(String(320))
    app_password_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Todo(Base):
    """One item on the user's to-do list (see tools/todos.py)."""

    __tablename__ = "todos"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    # The day the task is for. Empty means "no particular day".
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Conversation(Base):
    """One sitting with Rain. Messages are grouped by conversation so a
    refresh can pick up where things left off."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Message(Base):
    """What was said, in plain words. Tool calls and their results aren't
    stored: they matter within a turn, not across sessions."""

    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(10))  # "user" or "model"
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Memory(Base):
    """One durable thing Rain knows about the user ("has a sister called
    Riya", "prefers short answers"), with its embedding for search by
    meaning. See memory.py."""

    __tablename__ = "memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    # What kind of thing it is: about them, a person in their life, a
    # preference, a plan, or how Rain should behave.
    kind: Mapped[str] = mapped_column(String(20), default="fact")
    # Where it came from: a conversation, the onboarding questions, or the
    # user asking Rain to remember it.
    source: Mapped[str] = mapped_column(String(20), default="conversation")
    embedding = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # How often it has been recalled, for the memory page.
    use_count: Mapped[int] = mapped_column(Integer, default=0)


class UserProfile(Base):
    """What Rain has learned about how to talk to this user."""

    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # What they like to be called (from onboarding).
    preferred_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # A short description of how they talk, rewritten every few messages.
    style_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    style_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # User messages since the style was last updated.
    messages_since_style: Mapped[int] = mapped_column(Integer, default=0)
    onboarding_done: Mapped[bool] = mapped_column(Boolean, default=False)
