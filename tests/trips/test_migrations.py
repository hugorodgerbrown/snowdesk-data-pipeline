"""
tests/trips/test_migrations.py — Tests for apps.trips data migrations.

trips.0019_mint_line_tokens.forwards (SNOW-1733):
  a trip with a live track share gets a line token, a revoked one none; a
  route with a live share gets one and the share loses its expiry; an
  expired share and the example are left alone; tokens differ; a re-run
  keeps the tokens.

The migration's own function is called directly with a stand-in ``apps``
registry rather than run through Django's migration executor: the
behaviour under test is the guard logic, and the executor would add a
schema rebuild per test for nothing. ``schema_editor`` is unused by the
function and passed as None.

The tests of the data migrations before the squash (SNOW-1739) went with
them: those migrations no longer exist.
"""

from __future__ import annotations

import datetime
from importlib import import_module
from typing import Any

import pytest
from django.utils import timezone

from apps.routes.models import Route, RouteShare
from apps.trips.models import TrackShare, Trip
from tests.factories import RouteShareFactory, TrackShareFactory

# ``import_module`` rather than a plain import: the module name starts with
# a digit, so it is not a legal Python identifier.
_LINE_MIGRATION = import_module("apps.trips.migrations.0019_mint_line_tokens")


class _LineApps:
    """Stand-in registry for 0019, which asks for four models."""

    def get_model(self, app_label: str, model_name: str) -> Any:
        """Return the concrete model for the requested label.

        Args:
            app_label: The app label being asked for.
            model_name: The model name being asked for.

        Returns:
            The concrete model.

        """
        return {
            ("trips", "Trip"): Trip,
            ("trips", "TrackShare"): TrackShare,
            ("routes", "Route"): Route,
            ("routes", "RouteShare"): RouteShare,
        }[(app_label, model_name)]


def _mint_line_tokens() -> None:
    """Invoke 0019's forwards against the test database."""
    _LINE_MIGRATION.forwards(_LineApps(), None)


@pytest.mark.django_db
class TestMintLineTokens:
    """0019 carries every live link onto its line (SNOW-1733)."""

    def test_a_live_track_share_mints_the_trips_line_token(self) -> None:
        """The old /t/ link has a line link to redirect to."""
        live = TrackShareFactory.create()
        revoked = TrackShareFactory.create(revoked_at=timezone.now())

        _mint_line_tokens()

        live.trip.refresh_from_db()
        revoked.trip.refresh_from_db()
        assert live.trip.line_token
        assert live.trip.line_off_at is None
        assert revoked.trip.line_token is None

    def test_a_live_route_share_mints_and_loses_its_expiry(self) -> None:
        """A live share never expires now, and its route has a line token."""
        live = RouteShareFactory.create()
        expired = RouteShareFactory.create(
            expires_at=timezone.now() - datetime.timedelta(days=1)
        )
        example = RouteShareFactory.create(is_example=True)
        example_expiry = example.expires_at

        _mint_line_tokens()

        live.refresh_from_db()
        expired.refresh_from_db()
        example.refresh_from_db()
        assert live.expires_at is None
        assert live.route is not None and live.route.line_token
        assert expired.expires_at is not None
        assert expired.route is not None and expired.route.line_token is None
        assert example.expires_at == example_expiry
        assert example.route is not None and example.route.line_token is None

    def test_tokens_differ_and_a_rerun_keeps_them(self) -> None:
        """One namespace, and a token is never replaced."""
        track = TrackShareFactory.create()
        share = RouteShareFactory.create()

        _mint_line_tokens()
        track.trip.refresh_from_db()
        assert share.route is not None
        share.route.refresh_from_db()
        first = (track.trip.line_token, share.route.line_token)
        _mint_line_tokens()
        track.trip.refresh_from_db()
        share.route.refresh_from_db()

        assert first[0] != first[1]
        assert (track.trip.line_token, share.route.line_token) == first
