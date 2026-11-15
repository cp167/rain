"""Encryption for stored OAuth tokens.

Google's refresh token is effectively a long-lived key to the user's Gmail,
Calendar and Drive. Storing it as plain text means a database dump is a full
account compromise, so every token is encrypted before it is written and
decrypted only at the moment it is used.

Fernet is symmetric authenticated encryption: the same key locks and unlocks,
and tampering with the ciphertext is detected rather than silently accepted.
The key lives in TOKEN_ENCRYPTION_KEY, outside the database — which is the
whole point, since an attacker with only the database cannot read anything.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from config import settings

_fernet = Fernet(settings.token_encryption_key.encode())


def encrypt(plaintext: str) -> str:
    """Encrypt a string for storage."""
    return _fernet.encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    """Decrypt a stored string.

    Raises InvalidToken if the data was tampered with, or if TOKEN_ENCRYPTION_KEY
    has changed since it was written (in which case the user must sign in again).
    """
    return _fernet.decrypt(ciphertext.encode()).decode()


def try_decrypt(ciphertext: str | None) -> str | None:
    """Decrypt, returning None instead of raising when it cannot be read."""
    if not ciphertext:
        return None
    try:
        return decrypt(ciphertext)
    except InvalidToken:
        return None
