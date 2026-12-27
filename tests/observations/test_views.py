"""
tests/observations/test_views.py — Tests for apps.observations.views.

Covers:
  report_form   — non-HTMX → 400; anonymous → 403;
                  authenticated non-staff user → 200;
                  no coords → 200 MANUAL state (GPS gate removed SNOW-330);
                  returns form with region banner;
                  returns form with "couldn't match" when no region;
                  returns form with "choose on map" status when no coords.
  report_submit — non-HTMX → 400; anonymous → 403;
                  authenticated non-staff user → 200 + creates row;
                  missing GPS → 400; missing/invalid location_source → 400;
                  missing/invalid observation_type → 400;
                  valid GPS submit → creates row + returns confirmation;
                  GPS_REFINED submit stores differing gps vs report coords;
                  MANUAL submit with out-of-region pin → region=None (not 400);
                  rate-limit → 429; multiple reports same day allowed;
                  observed_at (SNOW-420) — valid client instant is stored;
                  absent → falls back to timezone.now default; malformed,
                  too-far-future, or too-old → 400 with no row created.
  trip (SNOW-1563) — report_form with a trip renders the hidden input and
                  without it (or with a malformed one) renders none;
                  report_submit with a trip the reporter is on links every
                  row, a participant's on a future plan too; an unknown or
                  malformed uuid is 400 and a trip the
                  reporter is not on is 403, writing nothing.
  observation_list (SNOW-658)
                — non-HTMX → 400; anonymous → 403; unverified → 403;
                  empty state; the user's own rows, newest first; another
                  user's rows are never listed.
  observation_delete (SNOW-658)
                — non-HTMX → 400; anonymous/unverified → 403 with the row
                  intact; GET → 405; owner → empty 200 and the row gone;
                  another user's uuid → 404 with the row intact;
                  SNOW-1569: an observation filed for a trip answers
                  HX-Trigger snowdesk:trip-observations-changed with the
                  trip's uuid and recomputes it (a plan again, unless its
                  notes hold it); one with no trip answers no HX-Trigger.
  report_submit with a trip makes it a trip (SNOW-1569).
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import dateformat, timezone
from waffle.testutils import override_flag

from apps.locations.models import Location
from apps.observations.models import FieldObservation
from apps.trips.models import TripParticipant
from tests.factories import (
    AccountFactory,
    FieldObservationFactory,
    LocationFactory,
    MicroRegionFactory,
    TripFactory,
    UserFactory,
)

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

FORM_URL = "/partials/report/form/"
SUBMIT_URL = "/partials/report/"
LIST_URL = "/partials/report/list/"
# SNOW-752: the map panel asks for map-focus rows by the same ``?variant=map``
# convention the routes and favourites lists use.  /account/observations/ reads
# the bare URL above, and must not get them — there is no map on that page.
# SNOW-803: one shape — the map sheet's — so the two names are one URL.
LIST_URL_MAP = LIST_URL


def _delete_url(observation: FieldObservation) -> str:
    """Return the delete endpoint for one observation.

    Args:
        observation: The report whose delete URL is wanted.

    Returns:
        The ``observations:delete`` path for that row.

    """
    return f"/partials/report/{observation.uuid}/delete/"


# Type annotation as dict[str, Any] matches the **extra kwargs expected by
# Django's test Client.get/post — same pattern as tests/accounts/test_views.py.
HTMX_HEADERS: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


def _verified_user(**kwargs: Any) -> User:
    """Create a User with a verified Account (SNOW-430 gate passes).

    Field reports require a verified email address, so most report tests need a
    user whose ``Account.is_verified`` is True. Extra kwargs forward to
    ``UserFactory`` (e.g. ``is_staff=False``).
    """
    user = UserFactory.create(**kwargs)
    AccountFactory.create(user=user, is_verified=True)
    return user


# ---------------------------------------------------------------------------
# report_form — GET /partials/report/form/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestReportFormAuthGate:
    """Anonymous → 403; authenticated non-staff user → 200."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """Anonymous users are rejected with 403."""
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_authenticated_non_staff_user_gets_200(self, client: Client) -> None:
        """A non-staff authenticated user gets 200 (SNOW-333)."""
        user = _verified_user(is_staff=False)
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200

    def test_the_form_is_headed_new_observation(self, client: Client) -> None:
        """SNOW-1522: the form's header and label name the action, not "Report"."""
        user = _verified_user(is_staff=False)
        client.force_login(user)
        content = client.get(FORM_URL, **HTMX_HEADERS).content.decode()
        assert re.search(r">\s*New observation\s*<", content)
        assert "aria-label='New observation'" in content
        assert "Field observation report" not in content


@pytest.mark.django_db
class TestReportFormHtmxGate:
    """Non-HTMX requests are rejected with 400."""

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain GET without HX-Request returns 400."""
        user = _verified_user()
        client.force_login(user)
        # No HTMX_HEADERS — plain request.
        response = client.get(FORM_URL)
        assert response.status_code == 400


@pytest.mark.django_db
class TestReportFormNoCoords:
    """Missing or unparseable lat/lon renders the MANUAL path (not a 400).

    SNOW-330 removed the GPS gate from report_form: no coords → form renders
    in "choose on map" state instead of returning 400.
    """

    def test_missing_lat_lon_returns_200(self, client: Client) -> None:
        """No lat/lon query params → 200 with the MANUAL form state."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        assert "report-form" in response.content.decode()

    def test_missing_lon_returns_200(self, client: Client) -> None:
        """Only lat provided — treated as no valid fix → 200 MANUAL state."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, {"lat": "46.1"}, **HTMX_HEADERS)
        assert response.status_code == 200

    def test_unparseable_lat_returns_200(self, client: Client) -> None:
        """Non-float lat — treated as no valid fix → 200 MANUAL state."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(
            FORM_URL, {"lat": "not-a-number", "lon": "7.1"}, **HTMX_HEADERS
        )
        assert response.status_code == 200

    def test_no_coords_form_shows_manual_status_text(self, client: Client) -> None:
        """Form without coords shows the 'choose on map' status message."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        content = response.content.decode()
        assert "move the map to set your location" in content


@pytest.mark.django_db
class TestReportFormPlacing:
    """SNOW-1295: the form places the pin first, in a row the tiles step aside for."""

    def test_gps_form_offers_move_pin_and_hides_the_placing_row(
        self, client: Client
    ) -> None:
        """A fix shows Move pin; the placing row waits, hidden, for report.js."""
        client.force_login(_verified_user())
        content = client.get(
            FORM_URL, {"lat": "46.1", "lon": "7.1"}, **HTMX_HEADERS
        ).content.decode()
        assert 'data-action="refine-location"' in content
        assert "Move pin" in content
        assert re.search(r"<div[^>]*data-report-placing[^>]*hidden", content)
        assert 'data-action="place-done"' in content
        assert "data-report-what" in content


@pytest.mark.django_db
class TestReportFormFooter:
    """SNOW-1485: Save and Cancel sit in a sticky footer, with the disclaimer."""

    def test_the_footer_holds_save_cancel_and_the_disclaimer(
        self, client: Client
    ) -> None:
        """Every form's footer is sticky and reads Save, not the old label."""
        client.force_login(_verified_user())
        content = client.get(
            FORM_URL, {"lat": "46.1", "lon": "7.1"}, **HTMX_HEADERS
        ).content.decode()
        footer = re.search(
            r'<div class="([^"]*)" data-report-footer>(.*?)</p>', content, re.S
        )
        assert footer is not None
        assert "sticky" in footer.group(1).split()
        assert "bottom-0" in footer.group(1).split()
        body = footer.group(2)
        assert re.search(r'type="submit"[^>]*>\s*Save\s*</button>', body)
        assert re.search(r'data-action="dismiss"\s*>\s*Cancel\s*</button>', body)
        assert "Observations are visible to other users." in content
        assert "Share with everyone here" not in content


@pytest.mark.django_db
class TestReportFormPlaced:
    """SNOW-1485: ``placed=1`` (a hold on the map) leaves out the Move pin row."""

    def test_placed_1_is_true_and_omits_the_move_pin_row(self, client: Client) -> None:
        """The hold path: the pin was just placed, so there is no where row."""
        client.force_login(_verified_user())
        response = client.get(
            FORM_URL,
            {"lat": "46.1", "lon": "7.1", "location_source": "MANUAL", "placed": "1"},
            **HTMX_HEADERS,
        )
        assert response.context["placed"] is True
        content = response.content.decode()
        assert "data-report-where" not in content
        assert 'data-action="refine-location"' not in content
        assert "data-report-what" in content

    @pytest.mark.parametrize("params", [{}, {"placed": "0"}, {"placed": "yes"}])
    def test_any_other_value_is_false_and_keeps_the_row(
        self, client: Client, params: dict[str, str]
    ) -> None:
        """Absent or any value but ``1``: the list's add-button path keeps Move pin."""
        client.force_login(_verified_user())
        response = client.get(
            FORM_URL, {"lat": "46.1", "lon": "7.1", **params}, **HTMX_HEADERS
        )
        assert response.context["placed"] is False
        content = response.content.decode()
        assert "data-report-where" in content
        assert 'data-action="refine-location"' in content


@pytest.mark.django_db
class TestReportFormManualInputsPresent:
    """MANUAL-state form always contains lat and lon hidden inputs.

    Regression test for BLOCKER 1 (SNOW-330 review): the inputs must be
    present unconditionally so that the JS ``writeFormCoords`` call can
    populate them after a MANUAL map-click, allowing the POST to carry lat/lon.
    """

    def test_manual_form_contains_lat_input(self, client: Client) -> None:
        """Form rendered without coords (MANUAL state) contains name="lat"."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        assert 'name="lat"' in response.content.decode()

    def test_manual_form_contains_lon_input(self, client: Client) -> None:
        """Form rendered without coords (MANUAL state) contains name="lon"."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        assert 'name="lon"' in response.content.decode()

    def test_manual_form_lat_input_is_empty(self, client: Client) -> None:
        """lat hidden input has an empty value when no coords are passed."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        content = response.content.decode()
        assert 'name="lat" value=""' in content

    def test_manual_form_lon_input_is_empty(self, client: Client) -> None:
        """lon hidden input has an empty value when no coords are passed."""
        user = _verified_user()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        content = response.content.decode()
        assert 'name="lon" value=""' in content


@pytest.mark.django_db
class TestReportFormSuccess:
    """Successful GET returns the report form partial."""

    def test_returns_200_with_form(self, client: Client) -> None:
        """Valid lat/lon with flag active + authenticated user returns 200."""
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.get(
                FORM_URL,
                {"lat": "46.1", "lon": "7.1", "location_source": "GPS"},
                **HTMX_HEADERS,
            )
        assert response.status_code == 200
        content = response.content.decode()
        assert "report-form" in content

    def test_returns_region_banner_when_matched(self, client: Client) -> None:
        """Region banner appears when region_for_point returns a region."""
        user = _verified_user()
        client.force_login(user)

        fake_region = MicroRegionFactory.create(name="Zermatt-Saas")
        with patch(
            "apps.observations.views.region_for_point", return_value=fake_region
        ):
            response = client.get(
                FORM_URL,
                {"lat": "46.0", "lon": "7.7", "location_source": "GPS"},
                **HTMX_HEADERS,
            )
        assert response.status_code == 200
        assert "Zermatt-Saas" in response.content.decode()

    def test_returns_fallback_banner_when_no_region(self, client: Client) -> None:
        """'couldn't match' text appears when region_for_point returns None."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.get(
                FORM_URL,
                {"lat": "0.0", "lon": "0.0", "location_source": "GPS"},
                **HTMX_HEADERS,
            )
        assert response.status_code == 200
        assert "couldn" in response.content.decode()

    def test_form_contains_problem_buttons(self, client: Client) -> None:
        """Each OBSERVATION_TYPE value appears as a tile, under its family."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.get(
                FORM_URL,
                {"lat": "46.1", "lon": "7.1", "location_source": "GPS"},
                **HTMX_HEADERS,
            )
        content = response.content.decode()
        for value in FieldObservation.OBSERVATION_TYPE.values:
            assert f'value="{value}"' in content
        # SNOW-1289: one group per family, in seriousness order.
        positions = [
            content.index(f'data-report-family="{family}"')
            for family in FieldObservation.OBSERVATION_FAMILY.values
        ]
        assert positions == sorted(positions)

    def test_gps_status_text_with_coords(self, client: Client) -> None:
        """Form with GPS coords shows 'Using current GPS location' status."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.get(
                FORM_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": "GPS",
                    "gps_lat": "46.1",
                    "gps_lon": "7.1",
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 200
        assert "Using current GPS location" in response.content.decode()


# ---------------------------------------------------------------------------
# report_submit — POST /partials/report/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestReportSubmitAuthGate:
    """Anonymous → 403."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """Anonymous POST gets 403."""
        response = client.post(
            SUBMIT_URL,
            {"lat": "46.1", "lon": "7.1"},
            **HTMX_HEADERS,
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestReportVerificationGate:
    """SNOW-430: an authenticated but unverified user is rejected with 403.

    Field reports require a verified email address — an authenticated user
    with no ``Account`` row, or an unverified one, cannot submit or open the
    form.
    """

    def test_form_no_account_gets_403(self, client: Client) -> None:
        """Authenticated user with no Account profile → 403 on the form."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_form_unverified_account_gets_403(self, client: Client) -> None:
        """Authenticated user with an unverified Account → 403 on the form."""
        account = AccountFactory.create(is_verified=False)
        client.force_login(account.user)
        response = client.get(FORM_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_submit_no_account_gets_403(self, client: Client) -> None:
        """Authenticated user with no Account profile → 403 on submit."""
        user = UserFactory.create()
        client.force_login(user)
        response = client.post(
            SUBMIT_URL,
            {"lat": "46.1", "lon": "7.1"},
            **HTMX_HEADERS,
        )
        assert response.status_code == 403

    def test_submit_unverified_account_gets_403(self, client: Client) -> None:
        """Authenticated user with an unverified Account → 403 on submit."""
        account = AccountFactory.create(is_verified=False)
        client.force_login(account.user)
        response = client.post(
            SUBMIT_URL,
            {
                "lat": "46.1",
                "lon": "7.1",
                "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
            },
            **HTMX_HEADERS,
        )
        assert response.status_code == 403

    def test_submit_unverified_creates_no_row(self, client: Client) -> None:
        """A rejected unverified submit must not create a FieldObservation."""
        account = AccountFactory.create(is_verified=False)
        client.force_login(account.user)
        client.post(
            SUBMIT_URL,
            {
                "lat": "46.1",
                "lon": "7.1",
                "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
            },
            **HTMX_HEADERS,
        )
        assert FieldObservation.objects.filter(user=account.user).count() == 0


@pytest.mark.django_db
class TestReportSubmitHtmxGate:
    """Non-HTMX POST returns 400."""

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """POST without HX-Request returns 400."""
        user = _verified_user()
        client.force_login(user)
        response = client.post(SUBMIT_URL, {"lat": "46.1", "lon": "7.1"})
        assert response.status_code == 400


@pytest.mark.django_db
class TestReportSubmitGpsGate:
    """Missing or bad lat/lon returns 400."""

    def test_missing_gps_returns_400(self, client: Client) -> None:
        """POST with no lat/lon → 400."""
        user = _verified_user()
        client.force_login(user)
        response = client.post(SUBMIT_URL, {}, **HTMX_HEADERS)
        assert response.status_code == 400

    def test_unparseable_lon_returns_400(self, client: Client) -> None:
        """Non-float lon → 400."""
        user = _verified_user()
        client.force_login(user)
        response = client.post(
            SUBMIT_URL,
            {"lat": "46.1", "lon": "bad"},
            **HTMX_HEADERS,
        )
        assert response.status_code == 400


@pytest.mark.django_db
class TestReportSubmitInvalidCoordinates:
    """SNOW-464: non-finite / out-of-range coordinates are rejected with 400."""

    def test_invalid_coordinates_return_400_and_create_no_row(
        self, client: Client
    ) -> None:
        """A non-finite lat is rejected before any write.

        One bad value is enough here; the full bad-input matrix is covered
        by ``parse_coordinates``'s own tests in tests/core (SNOW-452).
        """
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point") as mock_region:
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "nan",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 400
        assert FieldObservation.objects.count() == 0
        # The region lookup runs only after coordinates parse — never reached.
        mock_region.assert_not_called()

    def test_negative_accuracy_is_dropped_not_persisted(self, client: Client) -> None:
        """A present-but-invalid accuracy is dropped to None, never stored.

        Accuracy is optional, so — like an unparseable value — a negative or
        non-finite accuracy is discarded rather than 400'd; the row is created
        with ``accuracy_radius_km=None``, so no invalid value is persisted.
        """
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "accuracy_m": "-5",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert obs.accuracy_radius_km is None


@pytest.mark.django_db
class TestReportSubmitLocationSourceGate:
    """Missing or invalid location_source returns 400."""

    def test_missing_location_source_returns_400(self, client: Client) -> None:
        """POST with valid GPS but no location_source → 400."""
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 400

    def test_invalid_location_source_returns_400(self, client: Client) -> None:
        """POST with an unknown location_source value → 400."""
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": "SATELLITE",
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 400


@pytest.mark.django_db
class TestReportSubmitObservationTypeGate:
    """Missing or invalid observation_type returns 400."""

    def test_missing_observation_type_returns_400(self, client: Client) -> None:
        """POST with valid GPS but no observation_type → 400."""
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 400

    def test_invalid_observation_type_returns_400(self, client: Client) -> None:
        """POST with an unknown observation_type value → 400."""
        user = _verified_user()
        client.force_login(user)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": "UNKNOWN_TYPE",
                },
                **HTMX_HEADERS,
            )
        assert response.status_code == 400


@pytest.mark.django_db
class TestReportSubmitSeveralTypes:
    """SNOW-1289: one report, several types — one row each, tied together."""

    def _post(self, client: Client, types: list[str]) -> Any:
        """POST a GPS report carrying ``types`` as repeated observation_type keys."""
        with patch("apps.observations.views.region_for_point", return_value=None):
            return client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": types,
                },
                **HTMX_HEADERS,
            )

    def test_one_row_per_type_sharing_submission_location_and_time(
        self, client: Client
    ) -> None:
        """Three types make three rows with one submission, Location and instant."""
        user = _verified_user()
        client.force_login(user)
        types = ["WHUMPFING", "WIND_PACKED", "BUSY"]

        response = self._post(client, types)

        assert response.status_code == 200
        rows = list(FieldObservation.objects.filter(user=user))
        assert sorted(r.observation_type for r in rows) == sorted(types)
        assert len({r.submission for r in rows}) == 1
        assert len({r.location_id for r in rows}) == 1
        assert len({r.observed_at for r in rows}) == 1
        assert Location.objects.count() == 1

    def test_a_type_ticked_twice_counts_once(self, client: Client) -> None:
        """A repeated value (a replayed form) writes one row, not two."""
        user = _verified_user()
        client.force_login(user)

        self._post(client, ["POWDER", "POWDER"])

        assert FieldObservation.objects.filter(user=user).count() == 1

    def test_one_unknown_type_rejects_the_whole_report(self, client: Client) -> None:
        """A bad value among good ones is a 400 and writes nothing at all."""
        user = _verified_user()
        client.force_login(user)

        response = self._post(client, ["POWDER", "NOT_A_TYPE"])

        assert response.status_code == 400
        assert not FieldObservation.objects.exists()
        assert not Location.objects.exists()

    def test_two_reports_get_two_submissions(self, client: Client) -> None:
        """Each POST is its own report, however alike the two are."""
        user = _verified_user()
        client.force_login(user)

        self._post(client, ["ICY"])
        self._post(client, ["ICY"])

        submissions = set(
            FieldObservation.objects.filter(user=user).values_list(
                "submission", flat=True
            )
        )
        assert len(submissions) == 2


@pytest.mark.django_db
class TestReportSubmitSuccess:
    """Valid POST creates a FieldObservation and returns confirmation."""

    def test_creates_observation_row(self, client: Client) -> None:
        """A valid GPS POST creates exactly one FieldObservation row."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "gps_lat": "46.1",
                    "gps_lon": "7.1",
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        assert FieldObservation.objects.filter(user=user).count() == 1
        obs = FieldObservation.objects.get(user=user)
        assert obs.location.latitude == 46.1
        assert obs.location.longitude == 7.1
        assert obs.location_source == FieldObservation.LOCATION_SOURCE.GPS
        assert obs.gps_latitude == 46.1
        assert obs.gps_longitude == 7.1
        assert obs.observation_type == FieldObservation.OBSERVATION_TYPE.WHUMPFING

    def test_failed_observation_insert_leaves_no_orphan_location(
        self, client: Client
    ) -> None:
        """SNOW-1228: the Location and its observation commit together or not at all.

        A failing observation insert used to leave the Location minted for it
        behind, an orphan that ``Location.objects.active()`` would fetch
        weather for. The failure still surfaces as a 500.
        """
        user = _verified_user()
        client.force_login(user)
        client.raise_request_exception = False
        locations_before = Location.objects.count()

        with (
            patch("apps.observations.views.region_for_point", return_value=None),
            patch.object(
                FieldObservation.objects,
                "create",
                side_effect=IntegrityError("simulated insert failure"),
            ),
        ):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 500
        assert Location.objects.count() == locations_before
        assert not FieldObservation.objects.filter(user=user).exists()

    def test_authenticated_non_staff_user_creates_row(self, client: Client) -> None:
        """A non-staff authenticated user can submit (SNOW-333)."""
        user = _verified_user(is_staff=False)
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert obs.user == user

    def test_stores_the_submitted_type(self, client: Client) -> None:
        """The stored observation_type matches what was submitted."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.FRACTURES,
                },
                **HTMX_HEADERS,
            )

        obs = FieldObservation.objects.get(user=user)
        assert obs.observation_type == FieldObservation.OBSERVATION_TYPE.FRACTURES

    def test_returns_confirmation_partial(self, client: Client) -> None:
        """Valid POST returns the thank-you confirmation fragment."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        assert "Thank you" in response.content.decode()

    def test_confirmation_shows_region_name(self, client: Client) -> None:
        """Confirmation fragment includes region name when matched."""
        user = _verified_user()
        client.force_login(user)

        region = MicroRegionFactory.create(name="Verbier")
        with patch("apps.observations.views.region_for_point", return_value=region):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        assert "Verbier" in response.content.decode()

    def test_multiple_reports_same_day_allowed(self, client: Client) -> None:
        """Multiple reports from the same user on the same day are all created.

        To report two problems the user submits two reports — each with a
        different observation_type.
        """
        user = _verified_user()
        client.force_login(user)

        types = [
            FieldObservation.OBSERVATION_TYPE.WHUMPFING,
            FieldObservation.OBSERVATION_TYPE.PINWHEELS,
            FieldObservation.OBSERVATION_TYPE.FRACTURES,
        ]
        for obs_type in types:
            with patch("apps.observations.views.region_for_point", return_value=None):
                resp = client.post(
                    SUBMIT_URL,
                    {
                        "lat": "46.1",
                        "lon": "7.1",
                        "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                        "observation_type": obs_type,
                    },
                    **HTMX_HEADERS,
                )
            assert resp.status_code == 200

        assert FieldObservation.objects.filter(user=user).count() == 3

    def test_accuracy_converted_metres_to_km(self, client: Client) -> None:
        """accuracy_m in metres is stored as accuracy_radius_km (divided by 1000)."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                    "accuracy_m": "500",
                },
                **HTMX_HEADERS,
            )

        obs = FieldObservation.objects.get(user=user)
        assert obs.accuracy_radius_km == pytest.approx(0.5)

    def test_gps_refined_stores_differing_report_and_gps_coords(
        self, client: Client
    ) -> None:
        """GPS_REFINED submit stores the dragged pin as report coords and the
        original fix in gps_latitude/gps_longitude.
        """
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.15",
                    "lon": "7.15",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS_REFINED,
                    "gps_lat": "46.10",
                    "gps_lon": "7.10",
                    "observation_type": FieldObservation.OBSERVATION_TYPE.PINWHEELS,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert obs.location.latitude == pytest.approx(46.15)
        assert obs.location.longitude == pytest.approx(7.15)
        assert obs.location_source == FieldObservation.LOCATION_SOURCE.GPS_REFINED
        assert obs.gps_latitude == pytest.approx(46.10)
        assert obs.gps_longitude == pytest.approx(7.10)

    def test_manual_pin_outside_region_creates_row_with_null_region(
        self, client: Client
    ) -> None:
        """A MANUAL submit whose point matches no region creates a row with
        region=None and returns 200 — guards the dropped region-required rule.
        """
        user = _verified_user()
        client.force_login(user)

        # region_for_point returns None for a point outside all known boundaries.
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "0.0",
                    "lon": "0.0",
                    "location_source": FieldObservation.LOCATION_SOURCE.MANUAL,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert obs.region is None
        assert obs.location_source == FieldObservation.LOCATION_SOURCE.MANUAL
        assert obs.gps_latitude is None
        assert obs.gps_longitude is None

    def test_manual_submit_has_null_gps_coords(self, client: Client) -> None:
        """MANUAL path (no GPS fix) stores None for gps_latitude/gps_longitude."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.MANUAL,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.FRACTURES,
                    # No gps_lat / gps_lon — MANUAL path.
                },
                **HTMX_HEADERS,
            )

        obs = FieldObservation.objects.get(user=user)
        assert obs.gps_latitude is None
        assert obs.gps_longitude is None


@pytest.mark.django_db
class TestReportSubmitObservedAt:
    """SNOW-420: client-supplied observed_at is validated and stored.

    ``report.js`` stamps ``observed_at`` with the tap-time instant before
    handing the request to the offline mutation queue, so it may reach the
    server well after the fact on replay.
    """

    def test_valid_client_observed_at_is_stored(self, client: Client) -> None:
        """A valid ISO 8601 instant a few hours in the past is stored verbatim."""
        user = _verified_user()
        client.force_login(user)

        observed_at = timezone.now() - timedelta(hours=3)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                    "observed_at": observed_at.isoformat().replace("+00:00", "Z"),
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert obs.observed_at == observed_at

    def test_absent_observed_at_falls_back_to_now(self, client: Client) -> None:
        """No observed_at in the POST → the model default (timezone.now) fires."""
        user = _verified_user()
        client.force_login(user)

        before = timezone.now()
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                },
                **HTMX_HEADERS,
            )
        after = timezone.now()

        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert before <= obs.observed_at <= after

    def test_naive_observed_at_is_made_aware(self, client: Client) -> None:
        """A naive (no offset) observed_at value is accepted and made aware."""
        user = _verified_user()
        client.force_login(user)

        naive_recent = (timezone.now() - timedelta(hours=1)).replace(tzinfo=None)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                    "observed_at": naive_recent.isoformat(),
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 200
        obs = FieldObservation.objects.get(user=user)
        assert timezone.is_aware(obs.observed_at)

    def test_malformed_observed_at_returns_400_and_creates_no_row(
        self, client: Client
    ) -> None:
        """An unparseable observed_at value → 400, no FieldObservation created."""
        user = _verified_user()
        client.force_login(user)

        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                    "observed_at": "not-a-date",
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 400
        assert FieldObservation.objects.filter(user=user).count() == 0

    def test_future_observed_at_beyond_tolerance_returns_400(
        self, client: Client
    ) -> None:
        """observed_at more than the future-tolerance window ahead → 400, no row."""
        user = _verified_user()
        client.force_login(user)

        future = timezone.now() + timedelta(days=1)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                    "observed_at": future.isoformat().replace("+00:00", "Z"),
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 400
        assert FieldObservation.objects.filter(user=user).count() == 0

    def test_too_old_observed_at_returns_400(self, client: Client) -> None:
        """observed_at older than the accepted window (30 days) → 400, no row."""
        user = _verified_user()
        client.force_login(user)

        too_old = timezone.now() - timedelta(days=60)
        with patch("apps.observations.views.region_for_point", return_value=None):
            response = client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": FieldObservation.OBSERVATION_TYPE.WHUMPFING,
                    "observed_at": too_old.isoformat().replace("+00:00", "Z"),
                },
                **HTMX_HEADERS,
            )

        assert response.status_code == 400
        assert FieldObservation.objects.filter(user=user).count() == 0


@pytest.mark.django_db
class TestReportSubmitRateLimit:
    """Rate limit returns 429 when exceeded."""

    def test_rate_limited_branch_returns_429(self) -> None:
        """When request.limited is True (set by ratelimit decorator), view returns 429.

        We test the rate-limit branch directly by calling the view with a
        request that has ``limited=True`` pre-set, bypassing decorator
        machinery while still exercising the view's own branch.
        """
        user = _verified_user()

        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415
        from django.test import RequestFactory  # noqa: PLC0415
        from django_htmx.middleware import HtmxMiddleware  # noqa: PLC0415

        rf = RequestFactory()
        request = rf.post(
            SUBMIT_URL,
            {"lat": "46.1", "lon": "7.1"},
            HTTP_HX_REQUEST="true",
        )
        request.limited = True  # type: ignore[attr-defined]
        request.user = user
        request.session = SessionStore()

        # Apply HTMX middleware so request.htmx is populated.
        # The middleware mutates request.htmx in-place on __call__; the
        # get_response callable is never invoked in this code path so the
        # return type is irrelevant — cast satisfies mypy.
        from django.http import HttpResponse as _HR  # noqa: PLC0415

        htmx_mw = HtmxMiddleware(lambda _: _HR())
        htmx_mw(request)

        from apps.observations.views import report_submit  # noqa: PLC0415

        resp = report_submit(request)
        assert resp.status_code == 429


@pytest.mark.django_db
class TestObservationListThreeWordAddress:
    """A report's three word address on the owner's own list (SNOW-883).

    On its own line beneath "<region> · <age>", and ONLY here. The map's
    community overlay is public and anonymises what it publishes; the
    matching guard lives in
    ``tests/map/test_map_api.py::TestCommunityReportsGeojson``.
    """

    @override_flag("what3words", active=True)
    def test_the_address_is_rendered_beneath_the_meta_line(
        self, client: Client
    ) -> None:
        """Both the region and the age survive; the address joins them."""
        user = _verified_user()
        client.force_login(user)
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        location = LocationFactory.create(what3words="filled.count.soap")
        FieldObservationFactory.create(user=user, region=region, location=location)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert "///filled.count.soap" in content
        assert "Martigny-Verbier" in content

    def test_no_template_comment_leaks_into_the_row(self, client: Client) -> None:
        """A ``{#`` comment spans one line only; a longer one printed as text."""
        user = _verified_user()
        client.force_login(user)
        FieldObservationFactory.create(user=user)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="observation' in content
        assert "{#" not in content
        assert "Rendered only when" not in content

    @override_flag("what3words", active=True)
    def test_no_address_leaves_the_meta_line_exactly_as_it_was(
        self, client: Client
    ) -> None:
        """The row never showed a coordinate, so it gains nothing on failure."""
        user = _verified_user()
        client.force_login(user)
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        location = LocationFactory.create(what3words=None)
        FieldObservationFactory.create(user=user, region=region, location=location)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert "observation-w3w" not in content
        assert "Martigny-Verbier" in content

    def test_the_flag_off_hides_the_address(self, client: Client) -> None:
        """A stored address is not shown while the feature is gated off."""
        user = _verified_user()
        client.force_login(user)
        location = LocationFactory.create(what3words="filled.count.soap")
        FieldObservationFactory.create(user=user, location=location)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert "filled.count.soap" not in content

    @override_flag("what3words", active=True)
    def test_rendering_the_list_makes_no_outbound_call(self, client: Client) -> None:
        """A read path, never a conversion — the column is filled out of band."""
        user = _verified_user()
        client.force_login(user)
        location = LocationFactory.create(what3words=None)
        FieldObservationFactory.create(user=user, location=location)

        with patch("apps.ingest.sources.what3words.requests.get") as mock_get:
            client.get(LIST_URL, **HTMX_HEADERS)

        mock_get.assert_not_called()


# ---------------------------------------------------------------------------
# observation_list — GET /partials/report/list/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestObservationList:
    """The user's own reports, behind the same gate as the rest of the app."""

    def test_non_htmx_gets_400(self, client: Client) -> None:
        """A plain HTTP request is rejected by @require_htmx."""
        client.force_login(_verified_user())
        response = client.get(LIST_URL)
        assert response.status_code == 400

    def test_anonymous_gets_403(self, client: Client) -> None:
        """Anonymous users are rejected with 403."""
        response = client.get(LIST_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_unverified_user_gets_403(self, client: Client) -> None:
        """An authenticated but unverified user is rejected with 403."""
        user = UserFactory.create()
        AccountFactory.create(user=user, is_verified=False)
        client.force_login(user)
        response = client.get(LIST_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_empty_state_when_the_user_has_reported_nothing(
        self, client: Client
    ) -> None:
        """A user with no reports gets the empty clause, not a blank body."""
        client.force_login(_verified_user())
        response = client.get(LIST_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        assert b"observation-list-empty" in response.content
        assert b"Add the first with +." in response.content

    def test_lists_the_users_own_reports(self, client: Client) -> None:
        """Each of the user's own reports renders as its own row."""
        user = _verified_user()
        region = MicroRegionFactory.create(name="Martigny")
        observation = FieldObservationFactory.create(
            user=user,
            region=region,
            observation_type=FieldObservation.OBSERVATION_TYPE.WHUMPFING,
        )
        client.force_login(user)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        content = response.content.decode()
        assert f"observation-{observation.uuid}" in content
        assert "Whumpfing" in content
        assert "Martigny" in content

    def test_row_meta_leads_with_the_region_and_a_relative_age(
        self, client: Client
    ) -> None:
        """The meta line reads "<region> · <age>", not a stamp.

        Hugo's design: place first, age second, and the age stated rather
        than left as arithmetic on an absolute timestamp. The absolute form
        ("11 Aug 2026, 05:29") is gone from the row entirely.
        """
        user = _verified_user()
        region = MicroRegionFactory.create(name="Martigny")
        observed_at = timezone.now() - timedelta(hours=2)
        FieldObservationFactory.create(
            user=user, region=region, observed_at=observed_at
        )
        client.force_login(user)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        content = response.content.decode()
        # The two fields, in order, with nothing between them but the
        # separator — the same shape the map's pin popup renders.
        assert "Martigny · <time" in content
        assert "2\xa0hours ago" in content
        # The stamp the row used to lead with. The instant itself is still
        # on the row — in the <time datetime=…> attribute, which is machine
        # -readable and never displayed — so this asserts on the rendered
        # form rather than on the digits.
        stamp = dateformat.format(timezone.localtime(observed_at), "j M Y, H:i")
        assert stamp not in content

    def test_row_meta_age_is_a_time_element_carrying_the_instant(
        self, client: Client
    ) -> None:
        """The age sits in a ``<time datetime=…>`` the client can recompute.

        A relative age is only true at the moment it is rendered, and this
        list is network-only — offline, nothing re-renders it.
        ``static/js/relative_time.js`` recomputes the text from this
        attribute when the page wakes, which is the only thing keeping a row
        read four hours later honest.
        """
        user = _verified_user()
        observed_at = timezone.now() - timedelta(hours=2)
        FieldObservationFactory.create(user=user, observed_at=observed_at)
        client.force_login(user)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert (
            f'<time datetime="{observed_at.isoformat()}" data-relative-time>' in content
        )

    def test_row_meta_falls_back_to_the_age_alone_without_a_region(
        self, client: Client
    ) -> None:
        """A pin outside every known boundary still states when it was made.

        ``region`` is best-effort on this model, so the row drops the place
        rather than rendering "unknown".
        """
        user = _verified_user()
        FieldObservationFactory.create(
            user=user, region=None, observed_at=timezone.now() - timedelta(hours=2)
        )
        client.force_login(user)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert "2\xa0hours ago" in content
        # No orphaned separator where the region would have been.
        assert "· <time" not in content

    def test_the_row_label_frames_the_report_on_the_map(self, client: Client) -> None:
        """The label carries the report's coordinates and is a button.

        Hugo: "For routes, resorts, and observations, clicking on the name
        of an item should zoom in to it." This panel's rows are the only
        ones with nothing else to press — an observation cannot be renamed
        and has no page of its own — so this is the whole of the label's
        job, and it is the same control the other two panels grew.

        The coordinates come from the owner's own row because they exist
        nowhere else at full precision: the community-reports feed rounds
        every pin to 3 dp and strips the identity before the layer sees it.
        This endpoint is ``for_user``-scoped, so the exact pair only ever
        reaches the person who chose it.
        """
        user = _verified_user()
        FieldObservationFactory.create(
            user=user,
            latitude=46.1,
            longitude=7.5,
            observation_type=FieldObservation.OBSERVATION_TYPE.WHUMPFING,
        )
        client.force_login(user)

        content = client.get(LIST_URL_MAP, **HTMX_HEADERS).content.decode()

        assert 'data-row-focus="7.500000,46.100000"' in content
        assert 'aria-label="Zoom to Whumpfing"' in content

    def test_delete_is_the_one_item_in_a_menu(self, client: Client) -> None:
        """The row's "…" holds Delete alone (SNOW-1479).

        Until SNOW-1479 a lone Delete was a bare trash on the row, by the
        panel rule "exactly one action is a bare icon". The installed app's
        Saved tab gives every row the same "…" in the same place, and this
        row is the recorded exception to that rule (docs/design-system.md).
        Still a plain HTMX form: the delete endpoint returns an empty 200
        and the form targets this row's own id, so no JS is involved.

        The word is Delete because observations:delete destroys the
        FieldObservation row (SNOW-886), and the item's accessible name
        names the report it acts on.
        """
        user = _verified_user()
        observation = FieldObservationFactory.create(user=user)
        client.force_login(user)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        content = response.content.decode()
        menu = re.search(
            r'<ul\s+id="observation-actions-menu-%s"\s+role="menu".*?</ul>'
            % observation.uuid,
            content,
            re.S,
        )
        assert menu
        items = re.findall(r'role="menuitem"', menu.group(0))
        assert len(items) == 1
        assert "Delete" in re.sub(r"<[^>]+>", " ", menu.group(0))
        assert reverse("observations:delete", args=[observation.uuid]) in menu.group(0)
        assert f'hx-target="#observation-{observation.uuid}"' in content
        kind = observation.get_observation_type_display()
        assert f'aria-label="Delete {kind}"' in content
        assert f'aria-label="Actions for {kind}"' in content

    def test_delete_asks_first_through_hx_confirm_naming_the_report(
        self, client: Client
    ) -> None:
        """One tap used to be the whole interaction (SNOW-886).

        observations:delete is immediate and a field report records what
        somebody saw at a place and a time they cannot go back to, so the
        row now raises the native dialogue first. The attribute rather
        than a listener: htmx binds its submit handling to the FORM, so a
        delegated ``preventDefault()`` on an ancestor runs after the
        request is already away — see
        routes/partials/_route_row_menu_items.html for the day that
        shipped.

        It names the report by its type because a list of reports is on
        screen and "this report" names none of them.
        """
        user = _verified_user()
        observation = FieldObservationFactory.create(user=user)
        client.force_login(user)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        kind = observation.get_observation_type_display()
        assert "hx-confirm=" in content
        assert f"Delete this {kind} observation?" in content

    def test_never_lists_another_users_reports(self, client: Client) -> None:
        """The list is owner-scoped — someone else's report is not in it."""
        theirs = FieldObservationFactory.create()
        client.force_login(_verified_user())

        response = client.get(LIST_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        assert str(theirs.uuid) not in response.content.decode()

    def test_newest_report_leads_the_list(self, client: Client) -> None:
        """Ordering is the model's own -observed_at."""
        user = _verified_user()
        now = timezone.now()
        older = FieldObservationFactory.create(
            user=user, observed_at=now - timedelta(days=2)
        )
        newer = FieldObservationFactory.create(user=user, observed_at=now)
        client.force_login(user)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert content.index(str(newer.uuid)) < content.index(str(older.uuid))


# ---------------------------------------------------------------------------
# observation_delete — POST /partials/report/<uuid>/delete/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestObservationDelete:
    """Deleting one of your own reports, and only your own."""

    def test_non_htmx_gets_400(self, client: Client) -> None:
        """A plain HTTP request is rejected by @require_htmx."""
        user = _verified_user()
        observation = FieldObservationFactory.create(user=user)
        client.force_login(user)
        response = client.post(_delete_url(observation))
        assert response.status_code == 400

    def test_anonymous_gets_403(self, client: Client) -> None:
        """Anonymous users are rejected with 403."""
        observation = FieldObservationFactory.create()
        response = client.post(_delete_url(observation), **HTMX_HEADERS)
        assert response.status_code == 403
        assert FieldObservation.objects.filter(pk=observation.pk).exists()

    def test_unverified_user_gets_403(self, client: Client) -> None:
        """An authenticated but unverified user is rejected with 403."""
        user = UserFactory.create()
        AccountFactory.create(user=user, is_verified=False)
        observation = FieldObservationFactory.create(user=user)
        client.force_login(user)

        response = client.post(_delete_url(observation), **HTMX_HEADERS)

        assert response.status_code == 403
        assert FieldObservation.objects.filter(pk=observation.pk).exists()

    def test_get_is_rejected(self, client: Client) -> None:
        """The endpoint mutates, so it is POST-only."""
        user = _verified_user()
        observation = FieldObservationFactory.create(user=user)
        client.force_login(user)
        response = client.get(_delete_url(observation), **HTMX_HEADERS)
        assert response.status_code == 405

    def test_owner_deletes_and_gets_an_empty_body(self, client: Client) -> None:
        """Deleting returns an empty 200 so hx-swap="outerHTML" removes the row."""
        user = _verified_user()
        observation = FieldObservationFactory.create(user=user)
        client.force_login(user)

        response = client.post(_delete_url(observation), **HTMX_HEADERS)

        assert response.status_code == 200
        assert response.content == b""
        assert not FieldObservation.objects.filter(pk=observation.pk).exists()
        # SNOW-1569: no trip, so nothing for the page to re-read.
        assert "HX-Trigger" not in response

    def test_a_trips_observation_names_the_trip(self, client: Client) -> None:
        """SNOW-1569: the page re-reads the trip, now a plan again."""
        user = _verified_user()
        trip = TripFactory.create(created_by=user, has_happened=True)
        observation = FieldObservationFactory.create(user=user, trip=trip)
        client.force_login(user)

        response = client.post(_delete_url(observation), **HTMX_HEADERS)

        assert response.status_code == 200
        assert json.loads(response["HX-Trigger"]) == {
            "snowdesk:trip-observations-changed": {"trip": str(trip.uuid)}
        }
        trip.refresh_from_db()
        assert trip.has_happened is False

    def test_a_trip_with_notes_stays_a_trip(self, client: Client) -> None:
        """SNOW-1569: the notes still show the day happened."""
        user = _verified_user()
        trip = TripFactory.create(created_by=user, notes="Windy", has_happened=True)
        observation = FieldObservationFactory.create(user=user, trip=trip)
        client.force_login(user)

        client.post(_delete_url(observation), **HTMX_HEADERS)

        trip.refresh_from_db()
        assert trip.has_happened

    def test_another_users_uuid_is_a_404_not_a_deletion(self, client: Client) -> None:
        """Ownership is enforced by the query, not by trusting the URL."""
        their_location = LocationFactory.create(anonymous=True)
        theirs = FieldObservationFactory.create(location=their_location)
        client.force_login(_verified_user())

        response = client.post(_delete_url(theirs), **HTMX_HEADERS)

        assert response.status_code == 404
        assert FieldObservation.objects.filter(pk=theirs.pk).exists()
        assert Location.objects.filter(pk=their_location.pk).exists()

    def test_the_reports_anonymous_location_is_erased(self, client: Client) -> None:
        """Deleting a report erases the coordinate it minted (SNOW-1170)."""
        user = _verified_user()
        location = LocationFactory.create(anonymous=True)
        observation = FieldObservationFactory.create(user=user, location=location)
        client.force_login(user)

        response = client.post(_delete_url(observation), **HTMX_HEADERS)

        assert response.status_code == 200
        assert not Location.objects.filter(pk=location.pk).exists()

    def test_a_named_location_survives(self, client: Client) -> None:
        """A report filed at a curated place does not delete the place."""
        user = _verified_user()
        mont_fort = LocationFactory.create(name="Mont Fort")
        observation = FieldObservationFactory.create(user=user, location=mont_fort)
        client.force_login(user)

        response = client.post(_delete_url(observation), **HTMX_HEADERS)

        assert response.status_code == 200
        assert not FieldObservation.objects.filter(uuid=observation.uuid).exists()
        assert Location.objects.filter(pk=mont_fort.pk).exists()


# ---------------------------------------------------------------------------
# The optional trip (SNOW-1563)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestReportTrip:
    """A report added from a Trip notes sheet carries its trip."""

    def _post(self, client: Client, trip: str) -> Any:
        """POST a two-type GPS report naming ``trip``."""
        with patch("apps.observations.views.region_for_point", return_value=None):
            return client.post(
                SUBMIT_URL,
                {
                    "lat": "46.1",
                    "lon": "7.1",
                    "location_source": FieldObservation.LOCATION_SOURCE.GPS,
                    "observation_type": ["WHUMPFING", "WIND_SLAB"],
                    "trip": trip,
                },
                **HTMX_HEADERS,
            )

    def test_the_form_carries_the_trip(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(_verified_user())

        body = client.get(f"{FORM_URL}?trip={trip.uuid}", **HTMX_HEADERS).content

        assert f'name="trip" value="{trip.uuid}"'.encode() in body

    def test_without_one_there_is_no_trip_input(self, client: Client) -> None:
        client.force_login(_verified_user())

        plain = client.get(FORM_URL, **HTMX_HEADERS).content
        malformed = client.get(f"{FORM_URL}?trip=nope", **HTMX_HEADERS).content

        assert b'name="trip"' not in plain
        assert b'name="trip"' not in malformed

    def test_a_trip_the_reporter_is_on_links_every_row(self, client: Client) -> None:
        user = _verified_user()
        trip = TripFactory.create()
        TripParticipant.objects.create(trip=trip, user=user)
        client.force_login(user)

        response = self._post(client, str(trip.uuid))

        assert response.status_code == 200
        rows = FieldObservation.objects.filter(user=user)
        assert rows.count() == 2
        assert {row.trip_id for row in rows} == {trip.pk}

    def test_a_participant_files_one_on_a_future_plan(self, client: Client) -> None:
        """The trip panel's Add observation: anyone on it, any day (Hugo)."""
        user = _verified_user()
        trip = TripFactory.create(date=timezone.localdate() + timedelta(days=30))
        TripParticipant.objects.create(trip=trip, user=user)
        client.force_login(user)

        response = self._post(client, str(trip.uuid))

        assert response.status_code == 200
        assert set(
            FieldObservation.objects.filter(user=user).values_list("trip", flat=True)
        ) == {trip.pk}
        # SNOW-1569: an observation shows the day happened, whatever its date.
        trip.refresh_from_db()
        assert trip.has_happened

    @pytest.mark.parametrize(
        "value", ["not-a-uuid", "00000000-0000-0000-0000-000000000001"]
    )
    def test_a_malformed_or_unknown_trip_is_400(
        self, client: Client, value: str
    ) -> None:
        client.force_login(_verified_user())

        assert self._post(client, value).status_code == 400
        assert not FieldObservation.objects.exists()

    def test_a_trip_the_reporter_is_not_on_is_403(self, client: Client) -> None:
        client.force_login(_verified_user())

        response = self._post(client, str(TripFactory.create().uuid))

        assert response.status_code == 403
        assert not FieldObservation.objects.exists()
