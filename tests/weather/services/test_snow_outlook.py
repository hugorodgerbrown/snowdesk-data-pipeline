"""
tests/weather/services/test_snow_outlook.py — the next 48 hours of snow (SNOW-1575).

The window is exactly 48 hours from the fetch instant across three day
rows; the onset is the first hour with 0.5 cm or more; a null hour counts
as none and an all-null window has no total; outlooks older than 72 hours
are pruned.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.weather.models import SnowOutlook
from apps.weather.services.snow_outlook import (
    LOCAL_TZ,
    OUTLOOK_RETENTION,
    outlook_from_rows,
    record_outlook,
)
from tests.factories import LocationFactory, SnowOutlookFactory, WeatherFactory

DAY = datetime.date(2026, 1, 16)
# 10:00 local on DAY: the window runs to 10:00 on DAY + 2.
FETCHED = datetime.datetime(2026, 1, 16, 10, 0, tzinfo=LOCAL_TZ)


def series(day: datetime.date, cm: float | None) -> list[dict[str, Any]]:
    """Return a day's 24 hourly entries, each with ``cm`` of snow."""
    return [
        {"time": f"{day.isoformat()}T{hour:02d}:00+01:00", "snowfall": cm}
        for hour in range(24)
    ]


class Row:
    """A stand-in for a Weather row: only its hourly series."""

    def __init__(self, hourly: Any) -> None:
        """Hold the series."""
        self.hourly = hourly


class TestOutlookFromRows:
    """The pure window, total and onset."""

    def test_window_is_exactly_48_hours_across_three_rows(self) -> None:
        """Hours before the fetch and from 48 h on are left out."""
        rows = [Row(series(DAY + datetime.timedelta(days=n), 1.0)) for n in range(3)]
        outlook = outlook_from_rows(rows, FETCHED)
        # 10:00 on DAY to 09:00 on DAY + 2, inclusive: 48 hours of 1 cm.
        assert outlook.total_48h_cm == 48.0
        assert outlook.onset_at == FETCHED

    def test_onset_needs_half_a_centimetre(self) -> None:
        """Hours under 0.5 cm add to the total but do not start the snow."""
        hourly = series(DAY, 0.4)
        hourly[15]["snowfall"] = 0.5
        outlook = outlook_from_rows([Row(hourly)], FETCHED)
        assert outlook.onset_at == datetime.datetime(2026, 1, 16, 15, tzinfo=LOCAL_TZ)
        # 14 hours in the window (10:00–23:00): 13 × 0.4 + 0.5.
        assert outlook.total_48h_cm == pytest.approx(13 * 0.4 + 0.5)

    def test_no_onset_without_a_heavy_enough_hour(self) -> None:
        """A dusting all window long has a total and no onset."""
        outlook = outlook_from_rows([Row(series(DAY, 0.2))], FETCHED)
        assert outlook.onset_at is None
        assert outlook.total_48h_cm == pytest.approx(14 * 0.2)

    def test_null_hours_count_as_none(self) -> None:
        """A null hour adds nothing; the others still sum."""
        hourly = series(DAY, 2.0)
        for entry in hourly[10:20]:
            entry["snowfall"] = None
        outlook = outlook_from_rows([Row(hourly)], FETCHED)
        assert outlook.total_48h_cm == 8.0
        assert outlook.onset_at == datetime.datetime(2026, 1, 16, 20, tzinfo=LOCAL_TZ)

    def test_an_all_null_window_has_no_total(self) -> None:
        """Every hour null: no figure, not zero."""
        outlook = outlook_from_rows([Row(series(DAY, None))], FETCHED)
        assert outlook.total_48h_cm is None and outlook.onset_at is None

    def test_rows_without_a_series_have_no_total(self) -> None:
        """No hourly series at all: no figure."""
        outlook = outlook_from_rows(
            [Row(None), Row([{"time": "bad"}, "not an hour"])], FETCHED
        )
        assert outlook.total_48h_cm is None

    def test_an_hour_without_an_offset_is_alpine_time(self) -> None:
        """A naive timestamp is read in Europe/Zurich."""
        hourly = [{"time": "2026-01-16T12:00", "snowfall": 3.0}]
        outlook = outlook_from_rows([Row(hourly)], FETCHED)
        assert outlook.onset_at == datetime.datetime(2026, 1, 16, 12, tzinfo=LOCAL_TZ)


@pytest.mark.django_db
class TestRecordOutlook:
    """The writer: one outlook per fetch, the old ones pruned."""

    def test_records_from_the_stored_rows(self) -> None:
        """The location's rows for the fetch's day and two after are read."""
        location = LocationFactory.create()
        for n in range(4):
            day = DAY + datetime.timedelta(days=n)
            WeatherFactory.create(
                location=location, observed_on=day, hourly=series(day, 1.0)
            )
        outlook = record_outlook(location, FETCHED)
        assert outlook.total_48h_cm == 48.0
        assert outlook.onset_at == FETCHED
        assert SnowOutlook.objects.get().location == location

    def test_prunes_past_72_hours(self) -> None:
        """Outlooks older than the retention go; younger ones stay."""
        location = LocationFactory.create()
        old = SnowOutlookFactory.create(
            location=location,
            fetched_at=FETCHED - OUTLOOK_RETENTION - datetime.timedelta(minutes=1),
        )
        kept = SnowOutlookFactory.create(
            location=location, fetched_at=FETCHED - OUTLOOK_RETENTION
        )
        elsewhere = SnowOutlookFactory.create(
            fetched_at=FETCHED - datetime.timedelta(days=10)
        )
        record_outlook(location, FETCHED)
        remaining = set(SnowOutlook.objects.values_list("pk", flat=True))
        assert old.pk not in remaining
        assert {kept.pk, elsewhere.pk} <= remaining
        assert len(remaining) == 3
