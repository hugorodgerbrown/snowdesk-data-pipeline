"""
apps/suunto/crypto.py — Encrypting a reader's Suunto tokens at rest (SNOW-1535).

A Suunto access token lets its holder write to the reader's Suunto
account, and the refresh token renews it, so neither is stored in the
clear: a database dump or a staging copy should not carry a working
credential for somebody else's account. Fernet (``cryptography``, already
a dependency) gives authenticated symmetric encryption in one call.

The key is derived from ``SUUNTO_TOKEN_ENCRYPTION_KEY`` — any long random
string — as the URL-safe base64 of its SHA-256 digest, which is the 32
bytes Fernet wants whatever length the setting has. The key is read when
it is used, not at import, so a test or a dev environment without the
setting runs until something actually encrypts; then it raises
``ImproperlyConfigured`` rather than encrypting with an empty key.

See ``docs/decisions/suunto-tokens-are-stored-encrypted-in-their-own-app.md``.
"""

from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


class TokenDecryptionError(Exception):
    """A stored token could not be decrypted with the configured key."""


def _fernet() -> Fernet:
    """Return a Fernet keyed from ``SUUNTO_TOKEN_ENCRYPTION_KEY``.

    Returns:
        The cipher.

    Raises:
        ImproperlyConfigured: The setting is empty.

    """
    secret = settings.SUUNTO_TOKEN_ENCRYPTION_KEY
    if not secret:
        raise ImproperlyConfigured(
            "SUUNTO_TOKEN_ENCRYPTION_KEY is not set; Suunto tokens cannot be "
            "stored or read."
        )
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    """Encrypt ``value`` for storage.

    Args:
        value: The plain text, such as an access token.

    Returns:
        The Fernet token, as text.

    """
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(value: str) -> str:
    """Decrypt a value ``encrypt`` produced.

    Args:
        value: The stored Fernet token.

    Returns:
        The plain text.

    Raises:
        TokenDecryptionError: It was encrypted under another key, or is not
            a Fernet token at all.

    """
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise TokenDecryptionError("Stored Suunto token cannot be decrypted.") from exc
