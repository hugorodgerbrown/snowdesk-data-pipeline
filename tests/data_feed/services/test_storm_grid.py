"""
tests/data_feed/services/test_storm_grid.py — apply the storm grid's v2 feeds (SNOW-1657).

Each apply is checked for its three outcomes and for writing nothing on a
dry run; reconciliation for touching only the runs the feed served.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from apps.data_feed.feeds import (
    serialise_grid_forecast,
    serialise_grid_point,
    serialise_storm_candidate,
)
from apps.data_feed.services.reference import CREATED, DELETED, UNCHANGED, UPDATED
from apps.data_feed.services.storm_grid import (
    SKIPPED,
    apply_grid_forecast,
    apply_grid_point,
    apply_storm_candidate,
    candidate_key,
    grid_point_index,
    is_legacy_candidate,
    reconcile_candidates,
)
from apps.weather.models import ForecastRecord, GridPoint, StormCandidate
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    StormCandidateFactory,
)

RUN = dt.date(2026, 12, 10)

pytestmark = pytest.mark.django_db


def _point_item(**fields: Any) -> dict[str, Any]:
    """A ``grid-points`` item at 46.5, 8.0."""
    return {
        "latitude": 46.5,
        "longitude": 8.0,
        "fields": {"elevation_m": 2250.0, "country": "CH", **fields},
    }


def test_a_grid_point_is_created_then_unchanged_then_updated() -> None:
    """Matched on its coordinates; a changed field updates it."""
    assert apply_grid_point(_point_item(), commit=False) == CREATED
    assert not GridPoint.objects.exists()
    assert apply_grid_point(_point_item(), commit=True) == CREATED
    assert apply_grid_point(_point_item(), commit=True) == UNCHANGED
    assert apply_grid_point(_point_item(country="AT"), commit=False) == UPDATED
    assert GridPoint.objects.get().country == "CH"
    assert apply_grid_point(_point_item(country="AT"), commit=True) == UPDATED
    assert GridPoint.objects.get().country == "AT"


def test_a_grid_record_round_trips_and_skips_an_unknown_point() -> None:
    """A served record applies onto its point; with no point it is skipped."""
    point = GridPointFactory.create(latitude=46.5, longitude=8.0)
    record = ForecastRecordFactory.create(
        location=None,
        grid_point=point,
        forecast_on=RUN,
        observed_on=RUN + dt.timedelta(days=1),
        snowfall_cm=12.5,
    )
    item = serialise_grid_forecast(record)
    assert item["grid_point"] == [46.5, 8.0]
    index = grid_point_index()
    assert apply_grid_forecast(item, commit=True, index=index) == UNCHANGED
    record.delete()
    assert apply_grid_forecast(item, commit=False, index=index) == CREATED
    assert not ForecastRecord.objects.exists()
    assert apply_grid_forecast(item, commit=True, index=index) == CREATED
    copy = ForecastRecord.objects.get()
    assert (copy.grid_point_id, copy.location_id) == (point.pk, None)
    assert copy.snowfall_cm == 12.5
    assert copy.source == ForecastRecord.Source.LIVE
    item["fields"]["snowfall_cm"] = 30.0
    assert apply_grid_forecast(item, commit=False, index=index) == UPDATED
    copy.refresh_from_db()
    assert copy.snowfall_cm == 12.5
    assert apply_grid_forecast(item, commit=True, index=index) == UPDATED
    assert apply_grid_forecast(item, commit=True, index={}) == SKIPPED


def _forecast_item(**fields: Any) -> dict[str, Any]:
    """A ``grid-forecasts`` item for 46.5, 8.0, the day after ``RUN``."""
    return {
        "grid_point": [46.5, 8.0],
        "forecast_on": RUN.isoformat(),
        "observed_on": (RUN + dt.timedelta(days=1)).isoformat(),
        "fields": {"lead_days": 1, "snowfall_cm": 12.5, **fields},
    }


def test_a_grid_record_without_the_highs_still_loads() -> None:
    """An older producer's item, with no highs, applies with them null (SNOW-1664)."""
    GridPointFactory.create(latitude=46.5, longitude=8.0)
    item = _forecast_item()
    assert apply_grid_forecast(item, commit=True, index=grid_point_index()) == CREATED
    copy = ForecastRecord.objects.get()
    assert copy.snowfall_cm == 12.5
    assert copy.temperature_max_c is None
    assert copy.freezing_level_max_m is None


def test_a_grid_record_with_the_highs_saves_them() -> None:
    """The day's high and highest freezing level are applied (SNOW-1664)."""
    GridPointFactory.create(latitude=46.5, longitude=8.0)
    item = _forecast_item(temperature_max_c=3.2, freezing_level_max_m=2810.0)
    assert apply_grid_forecast(item, commit=True, index=grid_point_index()) == CREATED
    copy = ForecastRecord.objects.get()
    assert copy.temperature_max_c == 3.2
    assert copy.freezing_level_max_m == 2810.0


def test_a_storm_round_trips_without_its_continues_link() -> None:
    """Matched on run and first day (SNOW-1694); ``continues`` is not sent."""
    earlier = StormCandidateFactory.create(forecast_on=RUN - dt.timedelta(days=1))
    storm = StormCandidateFactory.create(
        forecast_on=RUN, continues=earlier, countries=["AT", "CH"]
    )
    item = serialise_storm_candidate(storm)
    assert "continues" not in item["fields"]
    assert "country" not in item
    assert item["fields"]["countries"] == ["AT", "CH"]
    assert candidate_key(item) == (RUN, storm.first_day)
    assert apply_storm_candidate(item, commit=True) == UNCHANGED
    storm.delete()
    assert apply_storm_candidate(item, commit=False) == CREATED
    assert not StormCandidate.objects.filter(forecast_on=RUN).exists()
    assert apply_storm_candidate(item, commit=True) == CREATED
    copy = StormCandidate.objects.get(forecast_on=RUN)
    assert copy.continues is None
    assert copy.regions == storm.regions
    assert copy.countries == ["AT", "CH"]
    item["fields"]["resorts_hit"] = 99
    assert apply_storm_candidate(item, commit=False) == UPDATED
    copy.refresh_from_db()
    assert copy.resorts_hit != 99
    assert apply_storm_candidate(item, commit=True) == UPDATED
    copy.refresh_from_db()
    assert copy.resorts_hit == 99


def test_reconcile_removes_only_unserved_storms_of_served_runs() -> None:
    """A run the feed served nothing for is left alone."""
    kept = StormCandidateFactory.create(forecast_on=RUN)
    stale = StormCandidateFactory.create(
        forecast_on=RUN, first_day=kept.first_day + dt.timedelta(days=2)
    )
    other_run = StormCandidateFactory.create(forecast_on=RUN - dt.timedelta(days=3))
    served = [candidate_key(serialise_storm_candidate(kept))]
    assert reconcile_candidates(served, commit=False) == [DELETED]
    assert StormCandidate.objects.count() == 3
    assert reconcile_candidates(served, commit=True) == [DELETED]
    assert set(StormCandidate.objects.values_list("pk", flat=True)) == {
        kept.pk,
        other_run.pk,
    }
    assert not StormCandidate.objects.filter(pk=stale.pk).exists()
    assert reconcile_candidates([], commit=True) == []


def test_an_old_country_row_is_skipped() -> None:
    """SNOW-1694: an item with no countries is never written, so two can't collide."""
    item = serialise_storm_candidate(StormCandidateFactory.create(forecast_on=RUN))
    StormCandidate.objects.all().delete()
    del item["fields"]["countries"]
    for country in ("CH", "AT"):
        legacy = {**item, "country": country}
        assert is_legacy_candidate(legacy)
        assert apply_storm_candidate(legacy, commit=True) == SKIPPED
    assert not StormCandidate.objects.exists()


def test_a_grid_point_serialises_by_its_coordinates() -> None:
    """The coordinates are the key; the fields carry the rest."""
    point = GridPointFactory.create(latitude=46.5, longitude=8.0, country="IT")
    item = serialise_grid_point(point)
    assert (item["latitude"], item["longitude"]) == (46.5, 8.0)
    assert item["fields"] == {"elevation_m": 2250.0, "country": "IT"}
