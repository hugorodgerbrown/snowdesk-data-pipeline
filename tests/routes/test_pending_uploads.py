"""
tests/routes/test_pending_uploads.py — Tests for
apps.routes.services.pending_uploads (SNOW-1542).

The session entry:
  stash/read round-trips through the JSON session serializer, aware
    started_at/finished_at included;
  an expired entry reads as none and is pruned from the session;
  a new stash replaces the old one;
  a malformed entry — the wrong shape, an unparseable or naive datetime, a
    stale field set — reads as none and is pruned.

The draft:
  draft_pending_route is an unsaved Route carrying the parsed fields.

The claim:
  writes one Route through save_parsed_route, enqueues terrain sampling and
    drops the entry;
  at settings.ROUTES_MAX_PER_USER it raises RouteLimitReached, writes
    nothing, and keeps the entry;
  with nothing pending it raises NoPendingUpload;
  two overlapping Saves over one stored session write one Route: the second
    finds the entry already taken from the stored row and raises
    NoPendingUpload;
  a Save refused at the cap leaves the entry in the stored row too.

claim_pending_upload with the tour writer (SNOW-1562):
  a track with times writes one tour and no Route, and drops the entry; an
    untimed one is still a Route; a Save refused at the trips cap's locked
    re-check leaves the entry in the stored row; two overlapping Saves
    write one tour.

A trip's shared track (SNOW-1572):
  Save to Snowdesk's untimed track, claimed with the tour writer, writes an
    ordinary route with the trip's name, no times, no skied_on_trip, and
    no trip.

A real database ``SessionStore`` is saved and reloaded, so every read here
goes through the serializer production uses rather than a dict that would
hold a datetime the real session cannot.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.utils import timezone

from apps.routes.models import Route
from apps.routes.services.gpx import ParsedRoute, parse_gpx
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_SESSION_KEY,
    NoPendingUpload,
    claim_pending_upload,
    claim_pending_upload_with,
    draft_pending_route,
    drop_pending_upload,
    pending_upload,
    stash_pending_upload,
)
from apps.routes.services.routes import RouteLimitReached
from apps.trips.models import Trip
from apps.trips.services.track_shares import untimed_track
from apps.trips.services.trips import TripLimitReached, create_tour
from tests.factories import RouteFactory, TripFactory, UserFactory
from tests.trips.recordings import verbier_trip

FIXTURES = Path(__file__).parent / "fixtures"

pytestmark = pytest.mark.django_db


def _parsed(name: str = "timed_track.gpx") -> ParsedRoute:
    """Parse one of the routes fixtures."""
    return parse_gpx((FIXTURES / name).read_bytes())


def _reloaded(session: SessionStore) -> SessionStore:
    """Save the session and load it back, through the JSON serializer."""
    session.save()
    return SessionStore(session_key=session.session_key)


class TestRoundTrip:
    """What is stashed reads back as it was written."""

    def test_the_parsed_track_survives_the_serializer(self) -> None:
        """Every field, the aware datetimes included, comes back equal."""
        parsed = _parsed()
        assert parsed.started_at is not None
        session = SessionStore()
        stash_pending_upload(session, parsed, "ride.gpx")

        upload = pending_upload(_reloaded(session))

        assert upload is not None
        assert upload.parsed == parsed
        assert upload.source_filename == "ride.gpx"
        assert upload.parsed.started_at is not None
        assert upload.parsed.started_at.tzinfo is not None
        assert upload.parsed.finished_at == parsed.finished_at

    def test_an_untimed_track_round_trips_its_nulls(self) -> None:
        """A file with no times keeps None, not a string."""
        parsed = _parsed("single_track.gpx")
        session = SessionStore()
        stash_pending_upload(session, parsed, "")

        upload = pending_upload(_reloaded(session))

        assert upload is not None
        assert upload.parsed.started_at is None
        assert upload.parsed == parsed

    def test_the_entry_expires_after_the_setting(self, settings: Any) -> None:
        """The expiry is now plus ROUTE_UPLOAD_PENDING_MAX_AGE_S."""
        settings.ROUTE_UPLOAD_PENDING_MAX_AGE_S = 600
        session = SessionStore()
        before = timezone.now()
        stash_pending_upload(session, _parsed(), "")

        upload = pending_upload(session)

        assert upload is not None
        assert before + timedelta(seconds=600) <= upload.expires_at
        assert upload.expires_at <= timezone.now() + timedelta(seconds=600)

    def test_a_new_stash_replaces_the_old(self) -> None:
        """One entry per session: the second route opened is the one held."""
        session = SessionStore()
        stash_pending_upload(session, _parsed("single_track.gpx"), "first.gpx")
        stash_pending_upload(session, _parsed("timed_track.gpx"), "second.gpx")

        upload = pending_upload(_reloaded(session))

        assert upload is not None
        assert upload.source_filename == "second.gpx"
        assert upload.parsed == _parsed("timed_track.gpx")

    def test_drop_removes_it(self) -> None:
        """Dropped, it reads as none; dropping again is silent."""
        session = SessionStore()
        stash_pending_upload(session, _parsed(), "")
        drop_pending_upload(session)
        drop_pending_upload(session)

        assert pending_upload(session) is None


class TestPruning:
    """An entry that cannot be offered reads as none and leaves the session."""

    def test_an_expired_entry_is_pruned(self, settings: Any) -> None:
        """Past its expiry, the entry is gone from the stored session."""
        session = SessionStore()
        stash_pending_upload(session, _parsed(), "")
        entry = session[PENDING_UPLOAD_SESSION_KEY]
        entry["expires_at"] = (timezone.now() - timedelta(seconds=1)).isoformat()
        session[PENDING_UPLOAD_SESSION_KEY] = entry

        reloaded = _reloaded(session)
        assert pending_upload(reloaded) is None
        assert PENDING_UPLOAD_SESSION_KEY not in _reloaded(reloaded)

    def test_nothing_stashed_reads_as_none(self) -> None:
        """A session that never held one."""
        assert pending_upload(SessionStore()) is None

    @pytest.mark.parametrize(
        "mutate",
        [
            pytest.param(lambda e: "not a dict", id="not-a-dict"),
            pytest.param(lambda e: {**e, "parsed": "x"}, id="parsed-not-a-dict"),
            pytest.param(
                lambda e: {**e, "parsed": {**e["parsed"], "started_at": "yesterday"}},
                id="unparseable-datetime",
            ),
            pytest.param(
                lambda e: {
                    **e,
                    "parsed": {**e["parsed"], "started_at": "2026-02-16T09:00:00"},
                },
                id="naive-datetime",
            ),
            pytest.param(
                lambda e: {**e, "parsed": {**e["parsed"], "started_at": 12}},
                id="datetime-not-a-string",
            ),
            pytest.param(lambda e: {**e, "expires_at": "soon"}, id="bad-expiry"),
            pytest.param(
                lambda e: {**e, "parsed": {**e["parsed"], "retired_field": 1}},
                id="unknown-field",
            ),
            pytest.param(
                lambda e: {
                    **e,
                    "parsed": {k: v for k, v in e["parsed"].items() if k != "name"},
                },
                id="missing-field",
            ),
            pytest.param(
                lambda e: {**e, "parsed": {**e["parsed"], "points": "x"}},
                id="points-not-a-list",
            ),
            pytest.param(
                lambda e: {**e, "parsed": {**e["parsed"], "bounds": [1, 2]}},
                id="bounds-not-a-bbox",
            ),
            pytest.param(lambda e: {**e, "source_filename": 3}, id="bad-filename"),
            pytest.param(
                lambda e: {k: v for k, v in e.items() if k != "expires_at"},
                id="no-expiry",
            ),
            pytest.param(
                lambda e: {k: v for k, v in e.items() if k != "id"},
                id="no-id",
            ),
        ],
    )
    def test_a_malformed_entry_reads_as_none(self, mutate: Any) -> None:
        """Whatever a stale deploy left behind, the map page still renders."""
        session = SessionStore()
        stash_pending_upload(session, _parsed(), "")
        session[PENDING_UPLOAD_SESSION_KEY] = mutate(
            session[PENDING_UPLOAD_SESSION_KEY]
        )

        reloaded = _reloaded(session)
        assert pending_upload(reloaded) is None
        assert PENDING_UPLOAD_SESSION_KEY not in reloaded


class TestDraft:
    """draft_pending_route is the upload as an unsaved Route."""

    def test_carries_the_parsed_fields_unsaved(self) -> None:
        """The fields save_parsed_route will write, and no pk."""
        parsed = _parsed()
        session = SessionStore()
        stash_pending_upload(session, parsed, "ride.gpx")
        upload = pending_upload(session)
        assert upload is not None

        draft = draft_pending_route(upload)

        assert draft._state.adding
        assert not Route.objects.exists()
        assert draft.name == parsed.name
        assert draft.source_filename == "ride.gpx"
        assert draft.points == parsed.points
        assert draft.bounds == parsed.bounds
        assert draft.started_at == parsed.started_at
        assert draft.gpx_element == "TRK"
        assert draft.slope_samples is None


class TestClaim:
    """claim_pending_upload saves the route and drops the entry."""

    def test_writes_one_route_and_drops_the_entry(self) -> None:
        """One row, owned by the claimer, sampled after the commit."""
        user = UserFactory.create()
        parsed = _parsed()
        session = SessionStore()
        stash_pending_upload(session, parsed, "ride.gpx")

        with patch(
            "apps.routes.services.routes.enqueue_route_slope_sampling"
        ) as enqueue:
            route = claim_pending_upload(user, session)

        assert Route.objects.for_user(user).get() == route
        assert route.points == parsed.points
        assert route.source_filename == "ride.gpx"
        assert route.started_at == parsed.started_at
        enqueue.assert_called_once_with(route)
        assert pending_upload(session) is None

    def test_at_the_cap_it_refuses_and_keeps_the_entry(self, settings: Any) -> None:
        """A refused Save leaves the route on the map, and no row."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)
        session = SessionStore()
        stash_pending_upload(session, _parsed(), "")

        with pytest.raises(RouteLimitReached):
            claim_pending_upload(user, session)

        assert Route.objects.for_user(user).count() == 1
        assert pending_upload(session) is not None

    def test_nothing_pending_raises(self) -> None:
        """No entry, no row."""
        user = UserFactory.create()
        with pytest.raises(NoPendingUpload):
            claim_pending_upload(user, SessionStore())
        assert not Route.objects.for_user(user).exists()

    def test_two_overlapping_saves_write_one_route(self) -> None:
        """Two tabs, each holding its own loaded copy of the one session."""
        user = UserFactory.create()
        stored = SessionStore()
        stash_pending_upload(stored, _parsed(), "ride.gpx")
        stored.save()
        first = SessionStore(session_key=stored.session_key)
        second = SessionStore(session_key=stored.session_key)
        assert pending_upload(first) is not None
        assert pending_upload(second) is not None

        with patch("apps.routes.services.routes.enqueue_route_slope_sampling"):
            claim_pending_upload(user, first)
            with pytest.raises(NoPendingUpload):
                claim_pending_upload(user, second)

        assert Route.objects.for_user(user).count() == 1
        assert pending_upload(second) is None
        assert pending_upload(SessionStore(session_key=stored.session_key)) is None

    def test_a_refused_save_keeps_the_stored_entry(self, settings: Any) -> None:
        """At the cap the take is rolled back with the rest of the Save."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)
        stored = SessionStore()
        stash_pending_upload(stored, _parsed(), "")
        stored.save()
        session = SessionStore(session_key=stored.session_key)

        with (
            patch("apps.routes.services.pending_uploads._assert_under_cap"),
            pytest.raises(RouteLimitReached),
        ):
            claim_pending_upload(user, session)

        assert Route.objects.for_user(user).count() == 1
        assert pending_upload(SessionStore(session_key=stored.session_key)) is not None


@pytest.mark.django_db
class TestClaimWith:
    """SNOW-1568: claim_pending_upload_with runs its caller's write, once."""

    def test_runs_the_write_and_drops_the_entry(self) -> None:
        """The write's answer comes back; the entry is gone."""
        session = _reloaded_with_entry()
        upload = pending_upload(session)
        assert upload is not None

        assert claim_pending_upload_with(session, upload, lambda: "written") == (
            "written"
        )
        assert pending_upload(session) is None

    def test_an_overlapping_claim_is_refused(self) -> None:
        """A second tab holding the same entry writes nothing."""
        session = _reloaded_with_entry()
        other = SessionStore(session_key=session.session_key)
        upload = pending_upload(session)
        stale = pending_upload(other)
        assert upload is not None and stale is not None
        claim_pending_upload_with(session, upload, lambda: None)
        session.save()
        writes: list[int] = []

        with pytest.raises(NoPendingUpload):
            claim_pending_upload_with(other, stale, lambda: writes.append(1))

        assert writes == []

    def test_a_failed_write_keeps_the_entry(self) -> None:
        """The take rolls back with the write."""
        session = _reloaded_with_entry()
        upload = pending_upload(session)
        assert upload is not None

        def fail() -> None:
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            claim_pending_upload_with(session, upload, fail)

        assert pending_upload(SessionStore(session_key=session.session_key))


def _reloaded_with_entry() -> SessionStore:
    """Return a stored session holding one pending upload with times."""
    session = SessionStore()
    stash_pending_upload(session, _parsed(), "ride.gpx")
    return _reloaded(session)


class TestClaimAsATour:
    """Given the tour writer, a track with times is saved as a tour (SNOW-1562)."""

    @pytest.fixture(autouse=True)
    def _no_walk(self) -> Any:
        """Keep the tour's terrain walk from calling out."""
        with patch("apps.trips.services.slope._worker_sample_trip_slopes") as walk:
            yield walk

    def test_writes_one_tour_and_no_route(self) -> None:
        """A tour on the claimer's account, the entry dropped."""
        user = UserFactory.create()
        parsed = _parsed()
        session = SessionStore()
        stash_pending_upload(session, parsed, "ride.gpx")

        tour = claim_pending_upload(user, session, save_tour=create_tour)

        assert isinstance(tour, Trip)
        assert tour.has_happened
        assert tour.points == parsed.points
        assert not Route.objects.for_user(user).exists()
        assert pending_upload(session) is None

    def test_an_untimed_track_is_still_a_route(self) -> None:
        """No times: save_parsed_route, as before."""
        user = UserFactory.create()
        session = SessionStore()
        stash_pending_upload(session, _parsed("single_track.gpx"), "ride.gpx")

        with patch("apps.routes.services.routes.enqueue_route_slope_sampling"):
            saved = claim_pending_upload(user, session, save_tour=create_tour)

        assert isinstance(saved, Route)
        assert not Trip.objects.exists()

    def test_a_refused_save_keeps_the_stored_entry(self, settings: Any) -> None:
        """At the trips cap the take is rolled back with the tour."""
        settings.TRIPS_MAX_PER_USER = 1
        user = UserFactory.create()
        TripFactory.create(created_by=user, route=None)
        stored = SessionStore()
        stash_pending_upload(stored, _parsed(), "")
        stored.save()
        session = SessionStore(session_key=stored.session_key)

        # Past the unlocked check, so the locked re-check inside the
        # transaction (the same count, called second) is what refuses it.
        with (
            patch(
                "apps.trips.services.trips._assert_under_cap",
                side_effect=[None, TripLimitReached("at the cap")],
            ),
            pytest.raises(TripLimitReached),
        ):
            claim_pending_upload(user, session, save_tour=create_tour)

        assert Trip.objects.filter(created_by=user).count() == 1
        assert pending_upload(SessionStore(session_key=stored.session_key)) is not None

    def test_two_overlapping_saves_write_one_tour(self) -> None:
        """The second Save finds the entry gone, and writes nothing."""
        user = UserFactory.create()
        stored = SessionStore()
        stash_pending_upload(stored, _parsed(), "ride.gpx")
        stored.save()
        first = SessionStore(session_key=stored.session_key)
        second = SessionStore(session_key=stored.session_key)
        assert pending_upload(second) is not None

        claim_pending_upload(user, first, save_tour=create_tour)
        with pytest.raises(NoPendingUpload):
            claim_pending_upload(user, second, save_tour=create_tour)

        assert Trip.objects.filter(created_by=user).count() == 1
        assert pending_upload(second) is None


class TestClaimASharedTrack:
    """SNOW-1572: Save to Snowdesk on a shared track gives the viewer a route."""

    def test_writes_an_untimed_route_with_the_trips_name(self) -> None:
        """The map's own Save, even with the tour writer: no times, no trip."""
        trip = verbier_trip(name="Friday on Mont Fort")
        viewer = UserFactory.create()
        session = SessionStore()
        stash_pending_upload(session, untimed_track(trip), "friday.gpx")

        with patch("apps.routes.services.routes.enqueue_route_slope_sampling"):
            saved = claim_pending_upload(
                viewer, _reloaded(session), save_tour=create_tour
            )

        assert isinstance(saved, Route)
        assert saved.user == viewer
        assert saved.name == "Friday on Mont Fort"
        assert saved.source == Route.Source.GPX
        assert saved.started_at is None
        assert saved.finished_at is None
        assert saved.timing is None
        assert saved.skied_on_trip is None
        assert all(len(point) == 3 for point in saved.points)
        assert Trip.objects.filter(created_by=viewer).count() == 0
