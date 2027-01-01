"""
tests/weather/test_models.py — Tests for the Weather model.

Covers the model kit (``to_string``, ordering, the custom queryset, the
unique constraint) and the ``save()`` immutability backstop. The service
that callers actually go through is tested in
``tests/weather/services/test_upsert.py``; these tests are about the model
holding the line on its own, for the writes that never reach the service.
"""

from __future__ import annotations

import datetime

import pytest
from django.db.utils import IntegrityError
from django.utils import timezone

from apps.weather.exceptions import ImmutableWeatherRowError
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    SnowOutlook,
    SnowStation,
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
    LocationFactory,
    SnowOutlookFactory,
    SnowStationDayFactory,
    SnowStationFactory,
    StormCandidateFactory,
    WeatherFactory,
)


@pytest.mark.django_db
class TestWeatherModel:
    """Tests for the Weather model's own behaviour."""

    def test_to_string_carries_location_date_and_code(self) -> None:
        """to_string() identifies the row by its location, day and code."""
        location = LocationFactory.create(name="Mont Fort")
        weather = WeatherFactory.create(
            location=location,
            observed_on=datetime.date(2026, 8, 30),
            weather_code=3,
        )

        assert "Mont Fort" in weather.to_string()
        assert "2026-08-30" in weather.to_string()
        assert "code=3" in weather.to_string()
        assert str(weather) == weather.to_string()

    def test_ordering_is_newest_day_first(self) -> None:
        """Meta.ordering puts the most recent observed_on first."""
        location = LocationFactory.create()
        older = WeatherFactory.create(
            location=location, observed_on=datetime.date(2026, 8, 1)
        )
        newer = WeatherFactory.create(
            location=location, observed_on=datetime.date(2026, 8, 20)
        )

        assert list(Weather.objects.all()) == [newer, older]

    def test_one_row_per_location_and_day(self) -> None:
        """The unique constraint is enforced at the database level.

        Not merely by the service: a second row for the same day is what
        every read path's ``.first()`` assumes cannot exist.
        """
        location = LocationFactory.create()
        day = datetime.date(2026, 8, 30)
        WeatherFactory.create(location=location, observed_on=day)

        with pytest.raises(IntegrityError):
            Weather.objects.create(
                location=location,
                observed_on=day,
                fetched_at=timezone.now(),
                weather_code=1,
                sunrise=timezone.now(),
                sunset=timezone.now(),
            )

    def test_two_locations_may_share_a_day(self) -> None:
        """The constraint is on the pair, not on the date alone."""
        day = datetime.date(2026, 8, 30)
        WeatherFactory.create(location=LocationFactory.create(), observed_on=day)
        WeatherFactory.create(location=LocationFactory.create(), observed_on=day)

        assert Weather.objects.on_date(day).count() == 2

    def test_table_is_not_pinned_to_the_legacy_name(self) -> None:
        """The new table takes weather_weather, not a bulletins_* legacy name.

        SNOW-654 pinned the old models' db_table to keep their bulletins_*
        names across an app move. This is a genuinely new table and must
        carry none of that.
        """
        assert Weather._meta.db_table == "weather_weather"


@pytest.mark.django_db
class TestWeatherQuerySet:
    """Tests for WeatherQuerySet."""

    def test_past_and_current_partition_on_today(self) -> None:
        """past() and current() split the table at today, with today current."""
        location = LocationFactory.create()
        today = timezone.localdate()
        yesterday = WeatherFactory.create(
            location=location, observed_on=today - datetime.timedelta(days=1)
        )
        now = WeatherFactory.create(location=location, observed_on=today)
        tomorrow = WeatherFactory.create(
            location=location, observed_on=today + datetime.timedelta(days=1)
        )

        assert list(Weather.objects.past()) == [yesterday]
        assert set(Weather.objects.current()) == {now, tomorrow}

    def test_for_location_filters_to_one_place(self) -> None:
        """for_location() returns only that location's rows."""
        wanted = LocationFactory.create()
        WeatherFactory.create(location=wanted)
        WeatherFactory.create(location=LocationFactory.create())

        assert [w.location for w in Weather.objects.for_location(wanted)] == [wanted]


@pytest.mark.django_db
class TestWeatherImmutabilityBackstop:
    """Tests for the save() guard — the path that bypasses the service."""

    def test_direct_save_on_a_past_row_raises(self) -> None:
        """A shell or admin write to a past row is refused by the model itself.

        The service is the sanctioned path, but it is not the only one, so
        the rule has to hold at the model or an admin edit walks straight
        through it.
        """
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        weather = WeatherFactory.create(observed_on=yesterday, weather_code=3)

        weather.weather_code = 71
        with pytest.raises(ImmutableWeatherRowError):
            weather.save()

    def test_a_refused_save_leaves_the_stored_row_untouched(self) -> None:
        """The guard rejects before writing — it does not half-apply."""
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        weather = WeatherFactory.create(
            observed_on=yesterday, weather_code=3, temperature_2m_max=4.5
        )

        weather.weather_code = 71
        weather.temperature_2m_max = -99.0
        with pytest.raises(ImmutableWeatherRowError):
            weather.save()

        weather.refresh_from_db()
        assert weather.weather_code == 3
        assert weather.temperature_2m_max == 4.5

    def test_creating_a_past_dated_row_is_allowed(self) -> None:
        """Recording a day never recorded is not a rewrite.

        This is what lets a historical backfill (SNOW-731) use the same
        entry point rather than needing an exception carved out of the rule.
        """
        yesterday = timezone.localdate() - datetime.timedelta(days=1)

        weather = WeatherFactory.create(observed_on=yesterday)

        assert weather.pk is not None
        assert weather.is_immutable is True

    def test_todays_row_saves_normally(self) -> None:
        """A live row is rewritten four times a day and must stay writable."""
        weather = WeatherFactory.create(
            observed_on=timezone.localdate(), weather_code=3
        )

        weather.weather_code = 71
        weather.save()

        weather.refresh_from_db()
        assert weather.weather_code == 71
        assert weather.is_immutable is False


@pytest.mark.django_db
class TestSnowOutlookModel:
    """The model kit for SnowOutlook (SNOW-1575)."""

    def test_to_string(self) -> None:
        """__str__ delegates to to_string, which names the total."""
        outlook = SnowOutlookFactory.create(total_48h_cm=32.5)
        assert str(outlook) == outlook.to_string()
        assert "32.5 cm" in str(outlook)

    def test_to_string_without_a_total(self) -> None:
        """An all-null window reads as a dash."""
        outlook = SnowOutlookFactory.create(total_48h_cm=None, onset_at=None)
        assert "- cm" in str(outlook)

    def test_latest_two_newest_first(self) -> None:
        """latest_two_by_location keeps each location's two newest fetches."""
        location = LocationFactory.create()
        now = timezone.now()
        old, middle, new = (
            SnowOutlookFactory.create(
                location=location, fetched_at=now - datetime.timedelta(hours=h)
            )
            for h in (12, 6, 0)
        )
        other = SnowOutlookFactory.create(fetched_at=now + datetime.timedelta(hours=1))
        assert SnowOutlook.objects.latest_two_by_location(
            [location.pk, other.location_id]
        ) == {location.pk: [new, middle], other.location_id: [other]}
        assert list(SnowOutlook.objects.for_location(location.pk)) == [new, middle, old]

    def test_default_ordering(self) -> None:
        """Newest row first."""
        first = SnowOutlookFactory.create()
        second = SnowOutlookFactory.create()
        assert list(SnowOutlook.objects.all()) == [second, first]


@pytest.mark.django_db
class TestForecastRecordModel:
    """The model kit for ForecastRecord (SNOW-1640)."""

    def test_to_string_names_the_day_lead_and_snow(self) -> None:
        """__str__ delegates to to_string."""
        record = ForecastRecordFactory.create(
            observed_on=datetime.date(2026, 12, 11),
            forecast_on=datetime.date(2026, 12, 7),
            lead_days=4,
            snowfall_cm=31.0,
        )
        expected = f"ForecastRecord({record.location_id}, 2026-12-11 at D-4, 31 cm)"
        assert record.to_string() == expected
        assert str(record) == expected

    def test_to_string_without_snow(self) -> None:
        """A null snowfall reads as a dash."""
        record = ForecastRecordFactory.create(snowfall_cm=None)
        assert record.to_string().endswith(", - cm)")

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is -created_at."""
        assert ForecastRecord._meta.ordering == ["-created_at"]

    def test_one_record_per_location_run_and_day(self) -> None:
        """The same (location, forecast_on, observed_on) cannot be written twice."""
        record = ForecastRecordFactory.create()
        with pytest.raises(IntegrityError):
            ForecastRecord.objects.create(
                location=record.location,
                forecast_on=record.forecast_on,
                observed_on=record.observed_on,
                lead_days=record.lead_days,
            )

    def test_indexes_serve_the_count_and_the_prune(self) -> None:
        """(observed_on, lead_days) for forecast_history, forecast_on for the prune."""
        fields = {tuple(index.fields) for index in ForecastRecord._meta.indexes}
        assert ("observed_on", "lead_days") in fields
        assert ("forecast_on",) in fields

    def test_expired_is_by_run_date(self) -> None:
        """A run over 365 days old is expired; one at 365 days is not."""
        today = datetime.date(2026, 12, 9)
        old = ForecastRecordFactory.create(
            forecast_on=today - datetime.timedelta(days=366)
        )
        ForecastRecordFactory.create(forecast_on=today - datetime.timedelta(days=365))
        assert list(ForecastRecord.objects.expired(today)) == [old]

    def test_source_defaults_to_live(self) -> None:
        """SNOW-1646: a record written without a source is a live one."""
        record = ForecastRecordFactory.create()
        assert record.source == ForecastRecord.Source.LIVE
        assert ForecastRecord._meta.get_field("source").default == "LIVE"
        assert set(ForecastRecord.Source.values) == {"LIVE", "BACKFILL"}

    def test_expired_spares_backfilled_records(self) -> None:
        """SNOW-1646: an old backfilled run is kept; an old live one is not."""
        today = datetime.date(2026, 12, 9)
        run = today - datetime.timedelta(days=600)
        old = ForecastRecordFactory.create(forecast_on=run)
        ForecastRecordFactory.create(
            forecast_on=run, source=ForecastRecord.Source.BACKFILL
        )
        assert list(ForecastRecord.objects.expired(today)) == [old]

    def test_for_days_filters_by_forecast_day(self) -> None:
        """Only records forecasting the given days."""
        wanted = ForecastRecordFactory.create(observed_on=datetime.date(2026, 12, 11))
        ForecastRecordFactory.create(observed_on=datetime.date(2026, 12, 12))
        assert list(ForecastRecord.objects.for_days([datetime.date(2026, 12, 11)])) == [
            wanted
        ]


@pytest.mark.django_db
class TestGridPointModel:
    """The model kit for GridPoint (SNOW-1641)."""

    def test_to_string_names_the_coordinate_height_and_country(self) -> None:
        """__str__ delegates to to_string."""
        point = GridPointFactory.create(
            latitude=46.1234, longitude=7.5678, elevation_m=2241.4, country="CH"
        )
        assert point.to_string() == "GridPoint(46.1234,7.5678 @2241m CH)"
        assert str(point) == point.to_string()

    def test_to_string_outside_every_region(self) -> None:
        """A point with no country reads a dash."""
        point = GridPointFactory.create(country="")
        assert point.to_string().endswith("m -)")

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is -created_at."""
        assert GridPoint._meta.ordering == ["-created_at"]

    def test_in_country(self) -> None:
        """The queryset filters by country, blank for outside every region."""
        swiss = GridPointFactory.create(country="CH")
        outside = GridPointFactory.create(country="")
        GridPointFactory.create(country="FR")
        assert list(GridPoint.objects.in_country("CH")) == [swiss]
        assert list(GridPoint.objects.in_country("")) == [outside]

    def test_one_point_per_coordinate(self) -> None:
        """Two points cannot share a coordinate."""
        point = GridPointFactory.create()
        with pytest.raises(IntegrityError):
            GridPoint.objects.create(
                latitude=point.latitude, longitude=point.longitude, elevation_m=2100.0
            )


@pytest.mark.django_db
class TestGridHourlyModel:
    """The model kit for GridHourly (SNOW-1691)."""

    def test_to_string_names_the_point_run_and_hours(self) -> None:
        """__str__ delegates to to_string."""
        row = GridHourlyFactory.create(forecast_on=datetime.date(2026, 12, 18))
        assert row.to_string() == (
            f"GridHourly(grid {row.grid_point_id}, run 2026-12-18, 2 h)"
        )
        assert str(row) == row.to_string()

    def test_hour_count_is_zero_without_a_time_list(self) -> None:
        """A row with no hours counts none, whatever else it holds."""
        assert GridHourlyFactory.create(hours={}).hour_count == 0
        assert GridHourlyFactory.create(hours={"time": "x"}).hour_count == 0
        assert GridHourlyFactory.create(hours=[]).hour_count == 0

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is -created_at."""
        assert GridHourly._meta.ordering == ["-created_at"]

    def test_one_row_per_point(self) -> None:
        """A point holds one run's hours, never two."""
        row = GridHourlyFactory.create()
        with pytest.raises(IntegrityError):
            GridHourly.objects.create(
                grid_point=row.grid_point, forecast_on=row.forecast_on, hours={}
            )

    def test_in_country(self) -> None:
        """The queryset filters by the point's country."""
        swiss = GridHourlyFactory.create(grid_point=GridPointFactory.create())
        GridHourlyFactory.create(grid_point=GridPointFactory.create(country="FR"))
        assert list(GridHourly.objects.in_country("CH")) == [swiss]

    def test_deleting_the_point_deletes_its_hours(self) -> None:
        """The hours cascade with their point."""
        row = GridHourlyFactory.create()
        row.grid_point.delete()
        assert not GridHourly.objects.exists()


@pytest.mark.django_db
class TestForecastRecordOwner:
    """A record is a location's or a grid point's, never both (SNOW-1641)."""

    def test_a_grid_record_names_its_point(self) -> None:
        """to_string copes with a record with no location."""
        point = GridPointFactory.create()
        record = ForecastRecordFactory.create(
            location=None,
            grid_point=point,
            forecast_on=datetime.date(2026, 12, 7),
            observed_on=datetime.date(2026, 12, 9),
            snowfall_cm=12.0,
        )
        assert record.to_string() == (
            f"ForecastRecord(grid {point.pk}, 2026-12-09 at D-2, 12 cm)"
        )

    def test_both_owners_are_refused(self) -> None:
        """A record cannot be a location's and a grid point's at once."""
        with pytest.raises(IntegrityError):
            ForecastRecordFactory.create(grid_point=GridPointFactory.create())

    def test_no_owner_is_refused(self) -> None:
        """A record must be somebody's."""
        with pytest.raises(IntegrityError):
            ForecastRecord.objects.create(
                forecast_on=datetime.date(2026, 12, 7),
                observed_on=datetime.date(2026, 12, 9),
                lead_days=2,
            )

    def test_one_record_per_grid_point_run_and_day(self) -> None:
        """The same (grid_point, forecast_on, observed_on) cannot be written twice."""
        record = ForecastRecordFactory.create(
            location=None, grid_point=GridPointFactory.create()
        )
        with pytest.raises(IntegrityError):
            ForecastRecord.objects.create(
                grid_point=record.grid_point,
                forecast_on=record.forecast_on,
                observed_on=record.observed_on,
                lead_days=record.lead_days,
            )

    def test_two_grid_points_share_a_run_and_day(self) -> None:
        """The uniqueness binds per point, so neighbours each keep a record."""
        first = ForecastRecordFactory.create(
            location=None, grid_point=GridPointFactory.create()
        )
        second = ForecastRecordFactory.create(
            location=None, grid_point=GridPointFactory.create()
        )
        assert first.pk != second.pk
        assert ForecastRecord.objects.count() == 2


@pytest.mark.django_db
class TestStormCandidateModel:
    """The model kit for StormCandidate (SNOW-1642)."""

    def test_to_string_names_the_run_window_pattern_and_resorts(self) -> None:
        """__str__ delegates to to_string."""
        candidate = StormCandidateFactory.create(
            forecast_on=datetime.date(2026, 12, 8),
            first_day=datetime.date(2026, 12, 9),
            last_day=datetime.date(2026, 12, 10),
            pattern=StormCandidate.Pattern.SUEDSTAU,
            countries=["AT", "CH"],
        )
        assert candidate.to_string() == (
            "StormCandidate(AT, CH 2026-12-08: 12-09..12-10 Südstau, 18 of 41)"
        )
        assert str(candidate) == candidate.to_string()

    def test_a_storm_with_no_country_says_so(self) -> None:
        """A storm only on points outside every region names no country."""
        assert StormCandidateFactory.create(countries=[]).countries_label == (
            "no country"
        )

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is -created_at."""
        assert StormCandidate._meta.ordering == ["-created_at"]

    def test_confirmed_needs_two_runs(self) -> None:
        """confirmed() and the property agree: two runs or more."""
        once = StormCandidateFactory.create(runs_seen=1)
        twice = StormCandidateFactory.create(
            runs_seen=2, first_day=once.first_day + datetime.timedelta(days=1)
        )
        assert list(StormCandidate.objects.confirmed()) == [twice]
        assert (once.confirmed, twice.confirmed) == (False, True)

    def test_one_candidate_per_run_and_first_day(self) -> None:
        """A run holds one window per first day, whatever its countries."""
        candidate = StormCandidateFactory.create(countries=["CH"])
        with pytest.raises(IntegrityError):
            StormCandidateFactory.create(
                forecast_on=candidate.forecast_on,
                first_day=candidate.first_day,
                countries=["AT"],
            )

    def test_a_deleted_predecessor_leaves_a_null_link(self) -> None:
        """continues is SET_NULL: deleting the earlier run keeps this one."""
        earlier = StormCandidateFactory.create(
            forecast_on=timezone.localdate() - datetime.timedelta(days=1)
        )
        later = StormCandidateFactory.create(continues=earlier, runs_seen=2)
        earlier.delete()
        later.refresh_from_db()
        assert later.continues is None
        assert later.runs_seen == 2


@pytest.mark.django_db
class TestFrontModel:
    """The model kit for Front and FrontRun (SNOW-1676)."""

    RUN = datetime.date(2026, 12, 18)

    def test_to_string_names_the_kind_countries_run_hours_and_points(self) -> None:
        """__str__ delegates to to_string."""
        front = FrontFactory.create(
            forecast_on=self.RUN,
            valid_to=datetime.datetime(2026, 12, 19, 12, tzinfo=datetime.UTC),
            countries=["AT", "CH"],
        )
        assert front.to_string() == (
            "Front(Cold AT, CH run 2026-12-18: 12-19 06:00..12:00, 3 points)"
        )
        assert str(front) == front.to_string()
        assert FrontFactory.create(countries=[]).countries_label == "no country"

    def test_ordering(self) -> None:
        """A front by -valid_to, a run marker by -forecast_on."""
        assert Front._meta.ordering == ["-valid_to"]
        assert FrontRun._meta.ordering == ["-forecast_on"]
        early = FrontFactory.create(
            valid_to=datetime.datetime(2026, 12, 19, 6, tzinfo=datetime.UTC)
        )
        late = FrontFactory.create(
            valid_to=datetime.datetime(2026, 12, 19, 18, tzinfo=datetime.UTC)
        )
        assert list(Front.objects.all()) == [late, early]

    def test_one_snapshot_per_run_time_kind_and_anchor(self) -> None:
        """The snapshot key is unique; another kind at the same anchor is not a clash."""
        front = FrontFactory.create()
        FrontFactory.create(
            forecast_on=front.forecast_on,
            valid_to=front.valid_to,
            kind=Front.Kind.WARM,
            anchor_latitude=front.anchor_latitude,
            anchor_longitude=front.anchor_longitude,
        )
        with pytest.raises(IntegrityError):
            FrontFactory.create(
                forecast_on=front.forecast_on,
                valid_to=front.valid_to,
                kind=front.kind,
                anchor_latitude=front.anchor_latitude,
                anchor_longitude=front.anchor_longitude,
            )

    def test_the_queryset(self) -> None:
        """for_run and of_kind filter; for_runs finds the markers."""
        cold = FrontFactory.create(forecast_on=self.RUN)
        warm = FrontFactory.create(forecast_on=self.RUN, kind=Front.Kind.WARM)
        FrontFactory.create(forecast_on=self.RUN - datetime.timedelta(days=1))
        assert set(Front.objects.for_run(self.RUN)) == {cold, warm}
        assert list(Front.objects.for_run(self.RUN).of_kind(Front.Kind.WARM)) == [warm]
        marker = FrontRunFactory.create(forecast_on=self.RUN, fronts_found=2)
        assert list(FrontRun.objects.for_runs([self.RUN])) == [marker]
        assert marker.to_string() == "FrontRun(2026-12-18: 2 fronts)"
        assert str(marker) == marker.to_string()
        with pytest.raises(IntegrityError):
            FrontRun.objects.create(forecast_on=self.RUN)


@pytest.mark.django_db
class TestSnowStationModel:
    """SNOW-1725: SLF's stations and their latest depth."""

    def test_to_string_names_the_station_and_its_depth(self) -> None:
        """to_string() and __str__ give the network, code, name, height and depth."""
        station = SnowStationFactory.create(
            code="DAV2", label="Bärentälli", elevation_m=2558, snow_depth_cm=65.4
        )
        assert station.to_string() == "SnowStation(IMIS DAV2 Bärentälli @2558m: 65 cm)"
        assert str(station) == station.to_string()

    def test_to_string_shows_a_dash_without_a_depth(self) -> None:
        """A station with no depth reads ``-``."""
        station = SnowStationFactory.create(snow_depth_cm=None, measured_at=None)
        assert station.to_string().endswith(": -)")

    def test_network_and_code_are_unique(self) -> None:
        """Two rows cannot share a network and code."""
        SnowStationFactory.create(code="VER2")
        with pytest.raises(IntegrityError):
            SnowStationFactory.create(code="VER2")

    def test_the_same_code_may_appear_in_both_networks(self) -> None:
        """A code is unique within its network only."""
        SnowStationFactory.create(code="VER2")
        SnowStationFactory.create(code="VER2", network=SnowStation.Network.STUDY_PLOT)
        assert SnowStation.objects.count() == 2

    def test_depth_capable_drops_ridge_stations(self) -> None:
        """Flat, slope and study-plot stations measure the ground; wind and drift do not."""
        kept = {
            SnowStationFactory.create(station_type="SNOW_FLAT").pk,
            SnowStationFactory.create(station_type="SNOW_SLOPE").pk,
            SnowStationFactory.create(
                network=SnowStation.Network.STUDY_PLOT, station_type=""
            ).pk,
        }
        SnowStationFactory.create(station_type="WIND")
        SnowStationFactory.create(station_type="FLOWCAPT")
        assert (
            set(SnowStation.objects.depth_capable().values_list("pk", flat=True))
            == kept
        )

    def test_reporting_since_needs_a_recent_depth(self) -> None:
        """Only a depth measured at or after the cut-off counts."""
        now = timezone.now()
        fresh = SnowStationFactory.create(measured_at=now)
        SnowStationFactory.create(measured_at=now - datetime.timedelta(days=3))
        SnowStationFactory.create(snow_depth_cm=None, measured_at=now)
        since = now - datetime.timedelta(hours=1)
        assert list(SnowStation.objects.reporting_since(since)) == [fresh]

    def test_within_box_keeps_the_stations_inside(self) -> None:
        """The box bounds are inclusive and filter both axes."""
        inside = SnowStationFactory.create(latitude=46.1, longitude=7.2)
        SnowStationFactory.create(latitude=47.0, longitude=7.2)
        SnowStationFactory.create(latitude=46.1, longitude=8.5)
        assert list(SnowStation.objects.within_box(46.0, 7.0, 46.2, 7.4)) == [inside]

    def test_ordering_is_newest_first(self) -> None:
        """Meta.ordering is -created_at."""
        older = SnowStationFactory.create()
        newer = SnowStationFactory.create()
        assert list(SnowStation.objects.all()) == [newer, older]


@pytest.mark.django_db
class TestSnowStationDayModel:
    """SNOW-1782: one station's measured new snow and depth on one day."""

    def test_to_string_names_the_station_day_and_figures(self) -> None:
        """to_string() and __str__ give the network, code, day, new snow and depth."""
        row = SnowStationDayFactory.create(
            station=SnowStationFactory.create(code="DAV2"),
            day=datetime.date(2026, 12, 25),
            new_snow_cm=12.5,
            snow_depth_cm=80.0,
        )
        assert row.to_string() == (
            "SnowStationDay(IMIS DAV2, 2026-12-25: +12.5 cm new, 80 cm)"
        )
        assert str(row) == row.to_string()

    def test_to_string_shows_dashes_without_figures(self) -> None:
        """A day with nothing reported reads ``-`` for both."""
        row = SnowStationDayFactory.create(new_snow_cm=None, snow_depth_cm=None)
        assert row.to_string().endswith(": -, -)")

    def test_one_row_per_station_and_day(self) -> None:
        """A station cannot have two rows for one day."""
        first = SnowStationDayFactory.create(day=datetime.date(2026, 12, 25))
        with pytest.raises(IntegrityError):
            SnowStationDayFactory.create(
                station=first.station, day=datetime.date(2026, 12, 25)
            )

    def test_expired_keeps_a_season(self) -> None:
        """365 days are kept; the day before that has expired."""
        today = datetime.date(2027, 1, 1)
        kept = SnowStationDayFactory.create(day=today - datetime.timedelta(days=365))
        gone = SnowStationDayFactory.create(day=today - datetime.timedelta(days=366))
        expired = SnowStationDay.objects.expired(today)
        assert list(expired) == [gone]
        assert kept not in expired

    def test_expired_defaults_to_today(self) -> None:
        """Without a day, it measures from the local date."""
        SnowStationDayFactory.create(day=timezone.localdate())
        assert not SnowStationDay.objects.expired().exists()

    def test_for_day_and_ordering(self) -> None:
        """for_day narrows to one day; the newest day lists first."""
        older = SnowStationDayFactory.create(day=datetime.date(2026, 12, 24))
        newer = SnowStationDayFactory.create(day=datetime.date(2026, 12, 25))
        assert list(SnowStationDay.objects.for_day(older.day)) == [older]
        assert list(SnowStationDay.objects.all()) == [newer, older]
