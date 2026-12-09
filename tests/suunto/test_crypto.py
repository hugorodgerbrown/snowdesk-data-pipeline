"""
tests/suunto/test_crypto.py — Encrypting Suunto tokens at rest (SNOW-1535).

The round trip, the derived key, and the refusals: no key, or a foreign value.
"""

from __future__ import annotations

import pytest
from django.core.exceptions import ImproperlyConfigured
from pytest_django.fixtures import Settings

from apps.suunto import crypto


class TestRoundTrip:
    """What goes in comes back out, and is not readable on the way."""

    def test_decrypt_returns_what_encrypt_was_given(self) -> None:
        assert crypto.decrypt(crypto.encrypt("a-token")) == "a-token"

    def test_the_ciphertext_does_not_carry_the_plain_text(self) -> None:
        assert "a-token" not in crypto.encrypt("a-token")

    def test_two_encryptions_differ(self) -> None:
        """Fernet salts each token, so equal tokens do not look equal."""
        assert crypto.encrypt("a-token") != crypto.encrypt("a-token")

    def test_any_length_of_key_works(self, settings: Settings) -> None:
        """The key is a digest of the setting, so its length does not matter."""
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "x"
        assert crypto.decrypt(crypto.encrypt("t")) == "t"
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "y" * 500
        assert crypto.decrypt(crypto.encrypt("t")) == "t"


class TestRefusals:
    """A missing key or a foreign value fails loudly."""

    def test_an_empty_key_is_improperly_configured(self, settings: Settings) -> None:
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = ""
        with pytest.raises(ImproperlyConfigured):
            crypto.encrypt("a-token")

    def test_a_value_from_another_key_will_not_decrypt(
        self, settings: Settings
    ) -> None:
        stored = crypto.encrypt("a-token")
        settings.SUUNTO_TOKEN_ENCRYPTION_KEY = "a-rotated-key"
        with pytest.raises(crypto.TokenDecryptionError):
            crypto.decrypt(stored)

    def test_garbage_will_not_decrypt(self) -> None:
        with pytest.raises(crypto.TokenDecryptionError):
            crypto.decrypt("not a fernet token")
