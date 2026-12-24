"""
tests/trips/test_admin.py — Admin registration checks for the trips app.

Verifies that Trip and TripParticipant are registered, and — the reason
this module exists — that EVERY field in ``_SNAPSHOT_FIELDS`` is
read-only in ``TripAdmin``.

``readonly_fields`` is an explicit list, so a field added to the snapshot
does not become read-only on its own. SNOW-995 added ``duration`` and the
admin list was not updated with it, which a review bot caught; the same
gap had already been there since SNOW-962 added ``slope_samples``. Both
are one-line omissions that let staff overwrite a route-derived figure
independently of its siblings, against the module's stated read-mostly
policy, and neither looks wrong in a diff.

Asserting against ``_SNAPSHOT_FIELDS`` rather than a hand-written list is
the point: the next field added to the snapshot fails here until it is
made read-only, so the invariant maintains itself.

It checks that ``has_happened`` (SNOW-1569) is listed, filterable and
read-only, that a plan's estimate (SNOW-1570) is read-only, and that both ``TripAdmin`` deletes erase the meeting-point
Location a trip minted (SNOW-1293).

SNOW-1572: ``TrackShareAdmin`` is registered, read-only, and its
changelist renders.
"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.locations.models import Location
from apps.trips.admin import TrackShareAdmin, TripAdmin, TripParticipantAdmin
from apps.trips.models import TrackShare, Trip, TripParticipant
from apps.trips.services.trips import _SNAPSHOT_FIELDS
from tests.factories import LocationFactory, TrackShareFactory, TripFactory


class TestTripAdminRegistration:
    """TripAdmin is registered and configured read-mostly."""

    def test_trip_is_registered(self) -> None:
        """Trip is registered with the default admin site."""
        assert Trip in admin.site._registry

    def test_admin_class_is_trip_admin(self) -> None:
        """The registered admin class is TripAdmin."""
        assert isinstance(admin.site._registry[Trip], TripAdmin)

    def test_participant_is_registered(self) -> None:
        """TripParticipant is registered with its own admin class."""
        assert isinstance(admin.site._registry[TripParticipant], TripParticipantAdmin)

    def test_list_display_names_the_row(self) -> None:
        """The day, the time and the organiser are what identify a trip."""
        registered = admin.site._registry[Trip]
        for column in ("created_by", "name", "route_name", "date", "start_time"):
            assert column in registered.list_display

    def test_list_display_excludes_the_json_blobs(self) -> None:
        """A JSON blob in a changelist column identifies nothing."""
        registered = admin.site._registry[Trip]
        assert "points" not in registered.list_display
        assert "bounds" not in registered.list_display


class TestEverySnapshotFieldIsReadOnly:
    """The snapshot is the trip, so staff must not be able to edit it.

    A snapshot field is copied from the source route at creation and never
    re-read. An editable one could be saved to a value the route never
    held, which would make the trip page show figures belonging to no
    track at all — and it would do so silently, because nothing else reads
    the route again to notice.
    """

    def test_no_snapshot_field_is_editable(self) -> None:
        """Checked against _SNAPSHOT_FIELDS so the list cannot drift.

        ``duration`` is a Route PROPERTY and a Trip FIELD, which is why it
        appears in the snapshot tuple at all; it is a real column here and
        belongs in readonly_fields like every one of its siblings.
        """
        registered = admin.site._registry[Trip]

        missing = [
            field
            for field in _SNAPSHOT_FIELDS
            if field not in registered.readonly_fields
        ]

        assert not missing, (
            f"snapshot fields editable in TripAdmin: {missing}. "
            "Add them to TripAdmin.readonly_fields."
        )

    def test_the_stored_render_is_not_editable(self) -> None:
        """SNOW-1309: built from the snapshot by the one writer, never typed."""
        assert "track_render" in admin.site._registry[Trip].readonly_fields

    def test_has_happened_is_shown_filtered_and_read_only(self) -> None:
        """SNOW-1569: derived by recompute_has_happened, so never typed."""
        trip_admin = admin.site._registry[Trip]
        assert "has_happened" in trip_admin.list_display
        assert "has_happened" in trip_admin.list_filter
        assert "has_happened" in trip_admin.readonly_fields
        assert "closed_at" not in trip_admin.list_display

    def test_the_planned_estimate_is_read_only(self) -> None:
        """SNOW-1570: copied from the source at creation, so never typed."""
        trip_admin = admin.site._registry[Trip]
        assert "planned_duration" in trip_admin.readonly_fields
        assert "planned_moving" in trip_admin.readonly_fields

    def test_the_example_flag_is_filtered_and_read_only(self) -> None:
        """SNOW-1604: set only by set_example_trip, so never typed."""
        trip_admin = admin.site._registry[Trip]
        assert "is_example" in trip_admin.list_filter
        assert "is_example" in trip_admin.readonly_fields

    def test_the_line_link_is_read_only(self) -> None:
        """SNOW-1733: minted by Share line and turned off by its owner."""
        trip_admin = admin.site._registry[Trip]
        assert "line_token" in trip_admin.readonly_fields
        assert "line_off_at" in trip_admin.readonly_fields


def _trip_admin() -> TripAdmin:
    """Return the registered TripAdmin instance."""
    registered = admin.site._registry[Trip]
    assert isinstance(registered, TripAdmin)
    return registered


@pytest.mark.django_db
class TestTripAdminDeletion:
    """Staff deletes sweep the meeting point a trip minted (SNOW-1293)."""

    def test_delete_model_erases_the_meeting_point(self) -> None:
        """The single-object delete goes through the service."""
        trip = TripFactory.create()
        trip_pk = trip.pk
        location_pk = trip.meeting_point_id

        _trip_admin().delete_model(RequestFactory().post("/"), trip)

        assert not Trip.objects.filter(pk=trip_pk).exists()
        assert not TripParticipant.objects.filter(trip_id=trip_pk).exists()
        assert not Location.objects.filter(pk=location_pk).exists()

    def test_delete_queryset_erases_every_anonymous_meeting_point(self) -> None:
        """The bulk delete sweeps each meeting point, leaving a named one."""
        anonymous = [LocationFactory.create(anonymous=True) for _ in range(2)]
        mont_fort = LocationFactory.create(name="Mont Fort")
        for location in [*anonymous, mont_fort]:
            TripFactory.create(meeting_point=location)

        _trip_admin().delete_queryset(RequestFactory().post("/"), Trip.objects.all())

        assert not Trip.objects.exists()
        assert not TripParticipant.objects.exists()
        assert not Location.objects.filter(
            pk__in=[location.pk for location in anonymous]
        ).exists()
        assert Location.objects.filter(pk=mont_fort.pk).exists()

    def test_the_delete_selected_action_erases_the_meeting_points(
        self, admin_client: Client
    ) -> None:
        """The changelist's "delete selected" action reaches delete_queryset."""
        trips = [TripFactory.create() for _ in range(2)]
        location_pks = [trip.meeting_point_id for trip in trips]

        response = admin_client.post(
            reverse("admin:trips_trip_changelist"),
            {
                "action": "delete_selected",
                ACTION_CHECKBOX_NAME: [str(t.pk) for t in trips],
                "post": "yes",
            },
        )

        assert response.status_code == 302
        assert not Trip.objects.exists()
        assert not Location.objects.filter(pk__in=location_pks).exists()


class TestTrackShareAdmin:
    """SNOW-1572: the track-share rows, read-only."""

    def test_is_registered_with_its_admin_class(self) -> None:
        """TrackShare is in the admin, through TrackShareAdmin."""
        assert isinstance(admin.site._registry[TrackShare], TrackShareAdmin)

    def test_every_field_is_read_only(self) -> None:
        """Staff revoke nothing by hand: the grant is the organiser's."""
        readonly = set(TrackShareAdmin.readonly_fields)
        assert {"trip", "token", "created_by", "revoked_at"} <= readonly

    @pytest.mark.django_db
    def test_the_changelist_renders(self, admin_client: Client) -> None:
        """A live and a revoked share both list."""
        TrackShareFactory.create()
        TrackShareFactory.create(revoked_at="2026-03-14T10:00:00+00:00")

        response = admin_client.get(reverse("admin:trips_trackshare_changelist"))

        assert response.status_code == 200
        assert b"Track of" in response.content
