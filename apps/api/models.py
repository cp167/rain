"""Database tables.

Users and their Google and iCloud credentials, notes and to-dos. Memory and
conversations arrive on Day 4.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base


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
