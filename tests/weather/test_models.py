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
from apps.weather.models import ForecastRecord, SnowOutlook, Weather
from tests.factories import (
    ForecastRecordFactory,
    LocationFactory,
    SnowOutlookFactory,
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

    def test_for_days_filters_by_forecast_day(self) -> None:
        """Only records forecasting the given days."""
        wanted = ForecastRecordFactory.create(observed_on=datetime.date(2026, 12, 11))
        ForecastRecordFactory.create(observed_on=datetime.date(2026, 12, 12))
        assert list(ForecastRecord.objects.for_days([datetime.date(2026, 12, 11)])) == [
            wanted
        ]
