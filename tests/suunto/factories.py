"""
tests/suunto/factories.py — FactoryBoy factory for the suunto app (SNOW-1535).

``SuuntoConnectionFactory`` makes a connected reader.
``SuuntoImportedWorkoutFactory`` (SNOW-1652) makes a ledger row, a
workout already brought in, its trip a tour of the same reader's. The plain tokens are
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
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from tests.factories import TripFactory, UserFactory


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


class SuuntoImportedWorkoutFactory(
    factory.django.DjangoModelFactory[SuuntoImportedWorkout]
):
    """Factory for SuuntoImportedWorkout: a workout brought in as a tour."""

    class Meta:
        """Factory metadata."""

        model = SuuntoImportedWorkout

    user = factory.SubFactory(UserFactory, is_staff=False)
    workout_key = factory.Sequence(lambda n: f"workout-key-{n}")
    trip = factory.SubFactory(
        TripFactory, created_by=factory.SelfAttribute("..user"), tour=True
    )
