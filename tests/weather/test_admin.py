"""
tests/weather/test_admin.py — Tests for WeatherAdmin.

Two things about this admin are not boilerplate:

* a past row renders read-only, so the immutability guard never has to fire
  from a form. Raising is right for a shell write and wrong for a curator
  who would otherwise get a 500 for opening last week's row and pressing
  Save;
* the two JSON series render as formatted, read-only blocks on **every**
  row. In a ``Textarea`` they are one unbroken line thousands of characters
  long — unreadable, and editable only by hand-writing valid JSON into it.
"""

from __future__ import annotations

import datetime
import re

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.weather.admin import (
    ForecastRecordAdmin,
    FrontAdmin,
    FrontRunAdmin,
    GridHourlyAdmin,
    GridPointAdmin,
    SnowOutlookAdmin,
    SnowStationDayAdmin,
    StormCandidateAdmin,
    WeatherAdmin,
)
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    SnowOutlook,
    SnowStationDay,
    StormCandidate,
    Weather,
)
from tests.factories import (
    ForecastRecordFactory,
    FrontFactory,
    FrontRunFactory,
    GridHourlyFactory,
    GridPointFactory,
    SnowOutlookFactory,
    SnowStationDayFactory,
    StormCandidateFactory,
    UserFactory,
    WeatherFactory,
)


@pytest.fixture
def admin_instance() -> WeatherAdmin:
    """Return a WeatherAdmin bound to a bare AdminSite."""
    return WeatherAdmin(Weather, AdminSite())


@pytest.mark.django_db
class TestWeatherAdminImmutability:
    """Tests for the read-only-when-past behaviour."""

    def test_a_past_row_has_every_field_read_only(
        self, admin_instance: WeatherAdmin
    ) -> None:
        """Nothing on a past row can be edited through the form."""
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        weather = WeatherFactory.create(observed_on=yesterday)

        readonly = admin_instance.get_readonly_fields(None, weather)  # type: ignore[arg-type]

        for field in (
            "location",
            "observed_on",
            "weather_code",
            "hourly_json",
            "lead_days",
        ):
            assert field in readonly

    def test_todays_row_stays_editable(self, admin_instance: WeatherAdmin) -> None:
        """A live row is rewritten four times a day; correcting one is normal."""
        weather = WeatherFactory.create(observed_on=timezone.localdate())

        readonly = admin_instance.get_readonly_fields(None, weather)  # type: ignore[arg-type]

        assert "weather_code" not in readonly
        assert "observed_on" not in readonly

    def test_the_add_form_is_editable(self, admin_instance: WeatherAdmin) -> None:
        """With no object there is no date to judge, so nothing is locked."""
        readonly = admin_instance.get_readonly_fields(None, None)  # type: ignore[arg-type]

        assert "weather_code" not in readonly

    def test_identity_and_timestamps_are_always_read_only(
        self, admin_instance: WeatherAdmin
    ) -> None:
        """id/uuid/created_at/updated_at are never editable, on any row."""
        weather = WeatherFactory.create(observed_on=timezone.localdate())

        readonly = admin_instance.get_readonly_fields(None, weather)  # type: ignore[arg-type]

        assert {"id", "uuid", "created_at", "updated_at"} <= set(readonly)

    def test_deletion_is_refused(self, admin_instance: WeatherAdmin) -> None:
        """A row is the record that we said something; removing it is not a fix."""
        assert admin_instance.has_delete_permission(None) is False  # type: ignore[arg-type]


@pytest.mark.django_db
class TestWeatherAdminSeriesRendering:
    """The two JSON columns render readably, and are never editable."""

    def test_the_series_are_read_only_on_todays_row_too(
        self, admin_instance: WeatherAdmin
    ) -> None:
        """A live row is editable, but its provider series still are not.

        Everything else on today's row is a plausible manual correction; a
        24-hour series typed into a single-line textarea is not.
        """
        weather = WeatherFactory.create(observed_on=timezone.localdate())

        readonly = admin_instance.get_readonly_fields(None, weather)  # type: ignore[arg-type]

        assert "hourly_json" in readonly
        assert "lead_days" in readonly

    def test_hourly_renders_as_indented_json(
        self, admin_instance: WeatherAdmin
    ) -> None:
        """The block is indented, so a reader can see one hour per stanza."""
        weather = WeatherFactory.create(
            observed_on=timezone.localdate(),
            hourly=[{"time": "2026-08-31T00:00", "temperature_2m": 8.2}],
        )

        rendered = admin_instance.hourly_json(weather)

        assert "<pre" in rendered
        # Quotes come back escaped — the point of the assertion is the
        # indentation, which is what a Textarea does not give you.
        assert "\n  {\n    &quot;time&quot;" in rendered

    def test_a_null_series_renders_as_a_dash(
        self, admin_instance: WeatherAdmin
    ) -> None:
        """A row with no hourly series must read as absence.

        Not ``None``, not ``[]`` — those look like a bug rather than a day
        the provider gave no hours for.
        """
        weather = WeatherFactory.create(observed_on=timezone.localdate(), hourly=None)

        assert admin_instance.hourly_json(weather) == "—"

    def test_the_lead_time_is_shown(self, admin_instance: WeatherAdmin) -> None:
        """A day ahead reads as its lead time, observed_on - forecast_on."""
        weather = WeatherFactory.create(
            observed_on=timezone.localdate() + datetime.timedelta(days=3)
        )

        assert admin_instance.lead_days(weather) == 3

    def test_provider_strings_cannot_inject_markup(
        self, admin_instance: WeatherAdmin
    ) -> None:
        """The payload is upstream data, so it is escaped rather than trusted."""
        weather = WeatherFactory.create(
            observed_on=timezone.localdate(),
            hourly=[{"time": "<script>alert(1)</script>"}],
        )

        rendered = admin_instance.hourly_json(weather)

        assert "<script>" not in rendered
        assert "&lt;script&gt;" in rendered


@pytest.mark.django_db
class TestSnowOutlookAdmin:
    """SnowOutlookAdmin (SNOW-1575): a read-only history."""

    def test_changelist_and_change_page_render(self) -> None:
        """A superuser can list and open an outlook."""
        user = UserFactory.create(is_superuser=True, is_staff=True)
        client = Client()
        client.force_login(user)
        outlook = SnowOutlookFactory.create()
        assert (
            client.get(reverse("admin:weather_snowoutlook_changelist")).status_code
            == 200
        )
        change = reverse("admin:weather_snowoutlook_change", args=[outlook.pk])
        assert client.get(change).status_code == 200

    def test_no_hand_made_outlooks(self) -> None:
        """Only a fetch writes an outlook."""
        admin_view = SnowOutlookAdmin(SnowOutlook, AdminSite())
        assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]


@pytest.mark.django_db
class TestForecastRecordAdmin:
    """ForecastRecordAdmin (SNOW-1640): read-only, written only by a fetch."""

    def test_changelist_and_change_page_render(self) -> None:
        """A superuser can list and open a record."""
        user = UserFactory.create(is_superuser=True, is_staff=True)
        client = Client()
        client.force_login(user)
        record = ForecastRecordFactory.create()
        assert (
            client.get(reverse("admin:weather_forecastrecord_changelist")).status_code
            == 200
        )
        change = reverse("admin:weather_forecastrecord_change", args=[record.pk])
        assert client.get(change).status_code == 200

    def test_refuses_add_change_and_delete(self) -> None:
        """No hand-made, edited or deleted records."""
        admin_view = ForecastRecordAdmin(ForecastRecord, AdminSite())
        record = ForecastRecordFactory.create()
        assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]
        assert admin_view.has_change_permission(None, record) is False  # type: ignore[arg-type]
        assert admin_view.has_delete_permission(None, record) is False  # type: ignore[arg-type]

    def test_lists_and_filters_by_source(self) -> None:
        """SNOW-1646: the list shows source and ?source=BACKFILL narrows it."""
        user = UserFactory.create(is_superuser=True, is_staff=True)
        client = Client()
        client.force_login(user)
        ForecastRecordFactory.create(snowfall_cm=11.0)
        ForecastRecordFactory.create(
            snowfall_cm=77.0, source=ForecastRecord.Source.BACKFILL
        )
        url = reverse("admin:weather_forecastrecord_changelist")
        listed = client.get(url)
        assert listed.status_code == 200
        assert "column-source" in listed.content.decode()
        assert "source" in ForecastRecordAdmin.list_filter
        filtered = client.get(url, {"source__exact": "BACKFILL"})
        assert filtered.status_code == 200
        body = filtered.content.decode()
        assert "77.0" in body
        assert "11.0" not in body


@pytest.mark.django_db
class TestGridPointAdmin:
    """GridPointAdmin (SNOW-1641): the storm grid with its countries."""

    def _client(self) -> Client:
        """Return a client logged in as a superuser."""
        client = Client()
        client.force_login(UserFactory.create(is_superuser=True, is_staff=True))
        return client

    def test_changelist_shows_each_point_with_its_country(self) -> None:
        """The list carries the country column and the point's own line."""
        GridPointFactory.create(latitude=46.1234, longitude=7.5678, country="CH")
        response = self._client().get(reverse("admin:weather_gridpoint_changelist"))
        assert response.status_code == 200
        body = response.content.decode()
        assert "column-country" in body
        assert "GridPoint(46.1234,7.5678 @2250m CH)" in body

    def test_filters_by_country(self) -> None:
        """?country=FR lists only the French points."""
        GridPointFactory.create(latitude=46.1, longitude=7.1, country="CH")
        GridPointFactory.create(latitude=45.9, longitude=6.9, country="FR")
        response = self._client().get(
            reverse("admin:weather_gridpoint_changelist"), {"country": "FR"}
        )
        assert response.status_code == 200
        body = response.content.decode()
        assert "45.9000,6.9000" in body
        assert "46.1000,7.1000" not in body

    def test_change_page_renders_read_only(self) -> None:
        """A point opens, but cannot be added, edited or deleted by hand."""
        point = GridPointFactory.create()
        change = reverse("admin:weather_gridpoint_change", args=[point.pk])
        assert self._client().get(change).status_code == 200
        admin_view = GridPointAdmin(GridPoint, AdminSite())
        assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]
        assert admin_view.has_change_permission(None, point) is False  # type: ignore[arg-type]
        assert admin_view.has_delete_permission(None, point) is False  # type: ignore[arg-type]
        delete = reverse("admin:weather_gridpoint_delete", args=[point.pk])
        assert self._client().post(delete, {"post": "yes"}).status_code == 403
        assert GridPoint.objects.filter(pk=point.pk).exists()

    def test_forecast_record_list_shows_a_grid_record(self) -> None:
        """A grid point's record lists beside the locations'."""
        record = ForecastRecordFactory.create(
            location=None, grid_point=GridPointFactory.create(country="AT")
        )
        client = self._client()
        response = client.get(reverse("admin:weather_forecastrecord_changelist"))
        assert response.status_code == 200
        assert "column-grid_point" in response.content.decode()
        change = reverse("admin:weather_forecastrecord_change", args=[record.pk])
        assert client.get(change).status_code == 200


@pytest.mark.django_db
class TestGridHourlyAdmin:
    """GridHourlyAdmin (SNOW-1691): a grid point's latest hours, read-only."""

    def _viewer(self) -> Client:
        """Return a client logged in as staff holding only the view permission."""
        user = UserFactory.create(is_staff=True, is_superuser=False)
        user.user_permissions.add(
            Permission.objects.get(
                codename="view_gridhourly", content_type__app_label="weather"
            )
        )
        client = Client()
        client.force_login(user)
        return client

    def _row(self) -> GridHourly:
        """Return a row of three hours, the last missing both new values."""
        return GridHourlyFactory.create(
            grid_point=GridPointFactory.create(
                latitude=46.1234, longitude=7.5678, country="CH"
            ),
            forecast_on=datetime.date(2026, 12, 18),
            hours={
                "time": [
                    "2026-12-18T00:00:00+00:00",
                    "2026-12-18T01:00:00+00:00",
                    "2026-12-18T02:00:00+00:00",
                ],
                "temperature_850hpa": [-7.25, -8.5],
                "relative_humidity_700hpa": [93.5, 97.25, None],
                "snowfall": [0.4, 0.6, 0.8],
            },
        )

    def test_list_shows_the_point_the_run_and_the_hour_count(self) -> None:
        """Staff with view permission see each point's run and its hours."""
        self._row()
        response = self._viewer().get(reverse("admin:weather_gridhourly_changelist"))
        assert response.status_code == 200
        body = response.content.decode()
        assert "GridPoint(46.1234,7.5678 @2250m CH)" in body
        assert "column-forecast_on" in body
        assert "column-hour_count" in body
        assert '<td class="field-hour_count">3</td>' in body

    def test_detail_shows_the_timestamps_and_both_new_values(self) -> None:
        """The read-only detail tables every hour with its two new values."""
        row = self._row()
        change = reverse("admin:weather_gridhourly_change", args=[row.pk])
        response = self._viewer().get(change)
        assert response.status_code == 200
        body = response.content.decode()
        assert "<th>temperature_850hpa</th>" in body
        assert "<th>relative_humidity_700hpa</th>" in body
        assert "<td>2026-12-18T00:00:00+00:00</td><td>-7.25</td><td>93.5</td>" in body
        assert "<td>2026-12-18T01:00:00+00:00</td><td>-8.5</td><td>97.25</td>" in body
        # A missing or short value reads a dash, not an error.
        assert "<td>2026-12-18T02:00:00+00:00</td><td>-</td><td>-</td>" in body
        # Read-only: no form field for the hours or the run.
        assert 'name="forecast_on"' not in body
        assert 'name="hours"' not in body

    def test_provider_values_cannot_inject_markup(self) -> None:
        """Each cell is escaped."""
        row = GridHourlyFactory.create(
            hours={"time": ["<script>alert(1)</script>"], "snowfall": ["<b>"]}
        )
        html = str(GridHourlyAdmin(GridHourly, AdminSite()).hours_table(row))
        assert "<script>" not in html
        assert "&lt;script&gt;" in html
        assert "&lt;b&gt;" in html

    def test_a_row_without_hours_renders_a_dash(self) -> None:
        """No time list, no table."""
        row = GridHourlyFactory.create(hours={})
        assert str(GridHourlyAdmin(GridHourly, AdminSite()).hours_table(row)) == "-"

    def test_refuses_add_change_and_delete(self) -> None:
        """No hand-made, edited or deleted hours."""
        admin_view = GridHourlyAdmin(GridHourly, AdminSite())
        row = GridHourlyFactory.create()
        assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]
        assert admin_view.has_change_permission(None, row) is False  # type: ignore[arg-type]
        assert admin_view.has_delete_permission(None, row) is False  # type: ignore[arg-type]


@pytest.mark.django_db
class TestStormCandidateAdmin:
    """StormCandidateAdmin (SNOW-1642): the storms a run found, read-only."""

    URL = "admin:weather_stormcandidate_changelist"

    def _client(self) -> Client:
        """Return a client logged in as a superuser."""
        client = Client()
        client.force_login(UserFactory.create(is_superuser=True, is_staff=True))
        return client

    def test_lists_candidates_with_n_of_m(self) -> None:
        """The list shows each candidate's window and its resorts."""
        candidate = StormCandidateFactory.create(resorts_hit=18, resorts_total=41)
        response = self._client().get(reverse(self.URL))
        assert response.status_code == 200
        body = response.content.decode()
        assert "18 of 41" in body
        assert "Nordstau" in body
        change = reverse("admin:weather_stormcandidate_change", args=[candidate.pk])
        assert self._client().get(change).status_code == 200

    def test_filters_by_country_pattern_and_confirmed(self) -> None:
        """Each filter narrows the list; country matches any of a storm's."""
        swiss = StormCandidateFactory.create(
            countries=["CH"], resorts_hit=11, runs_seen=1
        )
        StormCandidateFactory.create(
            countries=["AT", "CH"],
            first_day=swiss.first_day + datetime.timedelta(days=2),
            resorts_hit=22,
            runs_seen=2,
            pattern=StormCandidate.Pattern.SUEDSTAU,
        )
        client = self._client()
        for params in (
            {"country": "AT"},
            {"pattern__exact": "SUEDSTAU"},
            {"confirmed": "yes"},
        ):
            body = client.get(reverse(self.URL), params).content.decode()
            assert "22 of 41" in body
            assert "11 of 41" not in body
        body = client.get(reverse(self.URL), {"confirmed": "no"}).content.decode()
        assert "11 of 41" in body
        assert "22 of 41" not in body
        body = client.get(reverse(self.URL), {"country": "CH"}).content.decode()
        assert "11 of 41" in body
        assert "22 of 41" in body
        assert "AT, CH" in body

    def test_refuses_add_change_and_delete(self) -> None:
        """Only detect_storms writes or removes a candidate."""
        admin_view = StormCandidateAdmin(StormCandidate, AdminSite())
        candidate = StormCandidateFactory.create()
        assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]
        assert admin_view.has_change_permission(None, candidate) is False  # type: ignore[arg-type]
        assert admin_view.has_delete_permission(None, candidate) is False  # type: ignore[arg-type]


@pytest.mark.django_db
class TestFrontAdmin:
    """FrontAdmin and FrontRunAdmin (SNOW-1676): the fronts a run found, read-only."""

    URL = "admin:weather_front_changelist"
    RUN = datetime.date(2026, 12, 18)

    def _client(self) -> Client:
        """Return a client logged in as a superuser."""
        client = Client()
        client.force_login(UserFactory.create(is_superuser=True, is_staff=True))
        return client

    def _front(self, day: int, **kwargs: object) -> Front:
        """A front of the run ending at noon ``day`` days after it."""
        return FrontFactory.create(
            forecast_on=self.RUN,
            valid_to=datetime.datetime.combine(
                self.RUN + datetime.timedelta(days=day),
                datetime.time(12),
                tzinfo=datetime.UTC,
            ),
            **kwargs,
        )

    def _changes(self, client: Client, params: dict[str, str]) -> set[str]:
        """Return the mean changes the filtered list shows, one per front."""
        body = client.get(reverse(self.URL), params).content.decode()
        return set(re.findall(r'field-mean_change_c">([^<]*)<', body))

    def test_filters_by_kind_run_and_valid_day_and_searches_by_country(self) -> None:
        """Each filter narrows the list; the search matches any country."""
        cold = self._front(1, countries=["CH"], mean_change_c=-2.1)
        self._front(2, countries=["AT", "CH"], kind=Front.Kind.WARM, mean_change_c=3.7)
        FrontFactory.create(
            forecast_on=self.RUN - datetime.timedelta(days=1), mean_change_c=-9.9
        )
        client = self._client()
        assert self._changes(client, {}) == {"-2.1", "3.7", "-9.9"}
        for params in (
            {"kind__exact": "WARM"},
            {"valid_day": "2026-12-20"},
            {"q": "at"},
        ):
            assert self._changes(client, params) == {"3.7"}
        assert self._changes(client, {"forecast_on": self.RUN.isoformat()}) == {
            "-2.1",
            "3.7",
        }
        assert self._changes(client, {"valid_day": "not-a-day"}) == set()
        change = reverse("admin:weather_front_change", args=[cold.pk])
        assert client.get(change).status_code == 200

    def test_the_storm_column_and_panel(self) -> None:
        """A matching storm is named, with the caveat; a front with none shows a dash."""
        storm = StormCandidateFactory.create(
            forecast_on=self.RUN,
            first_day=self.RUN + datetime.timedelta(days=1),
            last_day=self.RUN + datetime.timedelta(days=1),
            countries=["CH"],
        )
        crossing = self._front(1)
        alone = self._front(3)
        admin_view = FrontAdmin(Front, AdminSite())
        assert admin_view.matching_storms(crossing) == "CH 12-19..12-19 Nordstau"
        assert admin_view.matching_storms(alone) == "-"
        panel = str(admin_view.matching_storms_panel(crossing))
        assert "approximate: same run, same day, shared country" in panel
        assert reverse("admin:weather_stormcandidate_change", args=[storm.pk]) in panel
        assert "None" in str(admin_view.matching_storms_panel(alone))
        body = self._client().get(reverse(self.URL)).content.decode()
        assert "Matching storms (approximate)" in body
        assert "CH 12-19..12-19 Nordstau" in body
        detail = self._client().get(
            reverse("admin:weather_front_change", args=[crossing.pk])
        )
        assert (
            "approximate: same run, same day, shared country" in detail.content.decode()
        )

    def test_refuses_add_change_and_delete(self) -> None:
        """Only detect_fronts writes or removes a front or a run marker."""
        front = FrontFactory.create()
        marker = FrontRunFactory.create()
        for admin_view, row in (
            (FrontAdmin(Front, AdminSite()), front),
            (FrontRunAdmin(FrontRun, AdminSite()), marker),
        ):
            assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]
            assert admin_view.has_change_permission(None, row) is False  # type: ignore[arg-type]
            assert admin_view.has_delete_permission(None, row) is False  # type: ignore[arg-type]
        body = self._client().get(reverse("admin:weather_frontrun_changelist"))
        assert body.status_code == 200
        detail = self._client().get(
            reverse("admin:weather_frontrun_change", args=[marker.pk])
        )
        assert detail.status_code == 200


@pytest.mark.django_db
class TestSnowStationDayAdmin:
    """SnowStationDayAdmin (SNOW-1782): read-only, written only by fetch_snow_depths."""

    def test_refuses_add_change_and_delete(self) -> None:
        """No hand-made, edited or deleted days, and every field is read-only."""
        admin_view = SnowStationDayAdmin(SnowStationDay, AdminSite())
        row = SnowStationDayFactory.create()
        assert admin_view.has_add_permission(None) is False  # type: ignore[arg-type]
        assert admin_view.has_change_permission(None, row) is False  # type: ignore[arg-type]
        assert admin_view.has_delete_permission(None, row) is False  # type: ignore[arg-type]
        readonly = admin_view.get_readonly_fields(None, row)  # type: ignore[arg-type]
        assert {"station", "day", "new_snow_cm", "snow_depth_cm"} <= set(readonly)

    def test_changelist_and_change_page_render(self) -> None:
        """A superuser can list and open a day."""
        user = UserFactory.create(is_superuser=True, is_staff=True)
        client = Client()
        client.force_login(user)
        row = SnowStationDayFactory.create(new_snow_cm=17.5)
        listed = client.get(reverse("admin:weather_snowstationday_changelist"))
        assert listed.status_code == 200
        assert "17.5" in listed.content.decode()
        change = reverse("admin:weather_snowstationday_change", args=[row.pk])
        assert client.get(change).status_code == 200
