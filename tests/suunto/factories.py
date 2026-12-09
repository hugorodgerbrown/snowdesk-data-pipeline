"""
tests/suunto/factories.py — FactoryBoy factory for the suunto app (SNOW-1535).

``SuuntoConnectionFactory`` makes a connected reader. The plain tokens are
parameters (``access``, ``refresh``), encrypted onto the row with
``apps.suunto.crypto`` exactly as the model's setters do, so a factory-built
row holds ciphertext as a real connection does. Needs
``SUUNTO_TOKEN_ENCRYPTION_KEY``, which the autouse ``_no_live_suunto``
fixture in ``tests/conftest.py`` sets.
"""

from __future__ import annotations

from datetime import timedelta

import factory
from django.utils import timezone

from apps.suunto import crypto
from apps.suunto.models import SuuntoConnection
from tests.factories import UserFactory


class SuuntoConnectionFactory(factory.django.DjangoModelFactory[SuuntoConnection]):
    """Factory for SuuntoConnection instances, tokens encrypted."""

    class Meta:
        """Factory metadata."""

        model = SuuntoConnection

    class Params:
        """The plain tokens, encrypted onto the row."""

        access = factory.Sequence(lambda n: f"access-token-{n}")
        refresh = factory.Sequence(lambda n: f"refresh-token-{n}")

    user = factory.SubFactory(UserFactory, is_staff=False)
    username = factory.Sequence(lambda n: f"suunto.reader{n}")
    expires_at = factory.LazyFunction(lambda: timezone.now() + timedelta(hours=1))
    access_token_encrypted = factory.LazyAttribute(lambda o: crypto.encrypt(o.access))
    refresh_token_encrypted = factory.LazyAttribute(lambda o: crypto.encrypt(o.refresh))
