"""
tests/data_feed/services/test_storm_grid.py — apply the storm grid's v2 feeds (SNOW-1657).

Each apply is checked for its three outcomes and for writing nothing on a
dry run; reconciliation for touching only the runs the feed served. Since
SNOW-1676 the same for a front and a run marker: a front travels by its
snapshot key, so two disconnected fronts of one kind stay two, and only a
marked run's unserved fronts are removed. SNOW-1702: a point's hours,
matched on the point alone, the newer run winning, and a malformed item
refused.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from apps.data_feed.feeds import (
    serialise_front,
    serialise_front_run,
    serialise_grid_forecast,
    serialise_grid_hourly,
    serialise_grid_point,
    serialise_storm_candidate,
)
from apps.data_feed.services.reference import CREATED, DELETED, UNCHANGED, UPDATED
from apps.data_feed.services.storm_grid import (
    SKIPPED,
    apply_front,
    apply_front_run,
    apply_grid_forecast,
    apply_grid_hourly,
    apply_grid_point,
    apply_storm_candidate,
    candidate_key,
    front_key,
    grid_point_index,
    is_legacy_candidate,
    reconcile_candidates,
    reconcile_fronts_from_feed,
)
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    StormCandidate,
)
from tests.factories import (
    ForecastRecordFactory,
    FrontFactory,
    FrontRunFactory,
    GridHourlyFactory,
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


def _wire(front: Front) -> dict[str, Any]:
    """Return a front as production serves it, through JSON types."""
    return serialise_front(front)


def test_a_front_round_trips_by_its_key() -> None:
    """SNOW-1676: created, unchanged, then updated; a dry run writes nothing."""
    front = FrontFactory.create(forecast_on=RUN, countries=["AT", "CH"])
    item = _wire(front)
    front.delete()
    assert apply_front(item, commit=False) == CREATED
    assert not Front.objects.exists()
    assert apply_front(item, commit=True) == CREATED
    copy = Front.objects.get()
    assert (copy.forecast_on, copy.valid_to, copy.kind) == (
        front.forecast_on,
        front.valid_to,
        front.kind,
    )
    assert (copy.anchor_latitude, copy.anchor_longitude) == (
        front.anchor_latitude,
        front.anchor_longitude,
    )
    assert copy.points == front.points
    assert copy.valid_from == front.valid_from
    assert apply_front(item, commit=True) == UNCHANGED
    item["fields"]["mean_change_c"] = -4.0
    assert apply_front(item, commit=True) == UPDATED
    assert Front.objects.get().mean_change_c == -4.0


def test_two_disconnected_fronts_of_one_kind_stay_two() -> None:
    """Same run, time and kind, different anchors: two rows, both kept."""
    first = FrontFactory.create(forecast_on=RUN)
    second = FrontFactory.create(
        forecast_on=RUN, valid_to=first.valid_to, kind=first.kind
    )
    items = [_wire(first), _wire(second)]
    Front.objects.all().delete()
    for item in items:
        assert apply_front(item, commit=True) == CREATED
    assert Front.objects.count() == 2
    keys = {front_key(item) for item in items}
    assert reconcile_fronts_from_feed([RUN], keys, commit=True) == []
    assert Front.objects.count() == 2


@pytest.mark.parametrize(
    "broken",
    [
        {"kind": "SQUALL"},
        {"valid_to": "2026-12-11T12:00:00"},
        {"valid_to": "tomorrow"},
    ],
)
def test_a_malformed_front_key_is_refused(broken: dict[str, Any]) -> None:
    """An unknown kind or a naive or unparsable time is a ValueError."""
    item = {**_wire(FrontFactory.create(forecast_on=RUN)), **broken}
    with pytest.raises(ValueError):
        front_key(item)


def test_a_run_marker_round_trips() -> None:
    """Matched on its run; the count updates."""
    item = serialise_front_run(FrontRunFactory.create(forecast_on=RUN, fronts_found=2))
    FrontRun.objects.all().delete()
    assert apply_front_run(item, commit=False) == CREATED
    assert not FrontRun.objects.exists()
    assert apply_front_run(item, commit=True) == CREATED
    assert apply_front_run(item, commit=True) == UNCHANGED
    item["fields"]["fronts_found"] = 0
    assert apply_front_run(item, commit=True) == UPDATED
    assert FrontRun.objects.get().fronts_found == 0


def test_a_marked_run_with_no_front_loses_its_stale_ones() -> None:
    """The run's marker is served with none of its fronts: they go."""
    stale = FrontFactory.create(forecast_on=RUN)
    assert reconcile_fronts_from_feed([RUN], set(), commit=False) == [DELETED]
    assert Front.objects.filter(pk=stale.pk).exists()
    assert reconcile_fronts_from_feed([RUN], set(), commit=True) == [DELETED]
    assert not Front.objects.exists()


def test_a_run_with_no_marker_is_left_alone() -> None:
    """Only marked runs are reconciled; another run's fronts stay."""
    kept = FrontFactory.create(forecast_on=RUN - dt.timedelta(days=1))
    served = FrontFactory.create(forecast_on=RUN)
    stale = FrontFactory.create(forecast_on=RUN)
    removed = reconcile_fronts_from_feed([RUN], {front_key(_wire(served))}, commit=True)
    assert removed == [DELETED]
    assert set(Front.objects.all()) == {kept, served}
    assert not Front.objects.filter(pk=stale.pk).exists()


def _hours_item(
    run: dt.date = RUN, *, snowfall: float = 0.5, **extra: list[Any]
) -> dict[str, Any]:
    """A ``grid-hourly`` item for 46.5, 8.0: three hours of ``run``."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    return {
        "grid_point": [46.5, 8.0],
        "forecast_on": run.isoformat(),
        "updated_at": "2026-12-10T06:00:00+00:00",
        "fields": {
            "hours": {
                "time": [(start + dt.timedelta(hours=n)).isoformat() for n in range(3)],
                "snowfall": [snowfall] * 3,
                **extra,
            }
        },
    }


class TestGridHourly:
    """SNOW-1702: one point's latest run, hour by hour."""

    @pytest.fixture
    def index(self) -> dict[tuple[float, float], int]:
        """A grid of one point at 46.5, 8.0."""
        GridPointFactory.create(latitude=46.5, longitude=8.0)
        return grid_point_index()

    def test_created_then_unchanged_then_updated(
        self, index: dict[tuple[float, float], int]
    ) -> None:
        """A new point's row is created; a replay is unchanged; new hours update."""
        item = _hours_item()
        assert apply_grid_hourly(item, commit=True, index=index) == CREATED
        row = GridHourly.objects.get()
        assert row.forecast_on == RUN
        assert row.hours == item["fields"]["hours"]
        assert apply_grid_hourly(item, commit=True, index=index) == UNCHANGED
        assert apply_grid_hourly(
            _hours_item(snowfall=2.0), commit=True, index=index
        ) == (UPDATED)
        row.refresh_from_db()
        assert row.hours["snowfall"] == [2.0] * 3

    def test_a_dry_run_writes_nothing(
        self, index: dict[tuple[float, float], int]
    ) -> None:
        """Created and updated are reported, nothing is written."""
        assert apply_grid_hourly(_hours_item(), commit=False, index=index) == CREATED
        assert not GridHourly.objects.exists()
        apply_grid_hourly(_hours_item(), commit=True, index=index)
        newer = _hours_item(RUN + dt.timedelta(days=1))
        assert apply_grid_hourly(newer, commit=False, index=index) == UPDATED
        assert GridHourly.objects.get().forecast_on == RUN

    def test_an_unknown_point_is_skipped(self) -> None:
        """Its point is not here (a dry run before the grid is written)."""
        assert apply_grid_hourly(_hours_item(), commit=True, index={}) == SKIPPED
        assert not GridHourly.objects.exists()

    def test_the_run_advances_with_identical_hours(
        self, index: dict[tuple[float, float], int]
    ) -> None:
        """A newer run updates the point's one row, even with the same hours."""
        apply_grid_hourly(_hours_item(), commit=True, index=index)
        newer = _hours_item()
        newer["forecast_on"] = (RUN + dt.timedelta(days=1)).isoformat()
        assert apply_grid_hourly(newer, commit=True, index=index) == UPDATED
        row = GridHourly.objects.get()
        assert row.forecast_on == RUN + dt.timedelta(days=1)
        assert apply_grid_hourly(newer, commit=True, index=index) == UNCHANGED

    def test_an_older_run_never_replaces_a_newer_row(
        self, index: dict[tuple[float, float], int]
    ) -> None:
        """The newer run wins: an older item is unchanged and writes nothing."""
        point = GridPoint.objects.get()
        held = GridHourlyFactory.create(
            grid_point=point,
            forecast_on=RUN + dt.timedelta(days=1),
            hours={"time": [], "snowfall": []},
        )
        assert apply_grid_hourly(_hours_item(), commit=True, index=index) == UNCHANGED
        row = GridHourly.objects.get()
        assert row.forecast_on == held.forecast_on
        assert row.hours == {"time": [], "snowfall": []}

    def test_only_the_sent_series_are_stored(
        self, index: dict[tuple[float, float], int]
    ) -> None:
        """A series the contract does not send is dropped, not stored."""
        item = _hours_item(relative_humidity_700hpa=[90.0] * 3)
        apply_grid_hourly(item, commit=True, index=index)
        assert set(GridHourly.objects.get().hours) == {"time", "snowfall"}

    @pytest.mark.parametrize(
        "broken",
        [
            {"hours": {"snowfall": [1.0]}},
            {"hours": {"time": "2026-12-10T00:00:00+00:00"}},
            {"hours": None},
            {},
            {"hours": {"time": [], "snowfall": 1.0}},
        ],
    )
    def test_hours_without_a_time_list_are_refused(
        self, index: dict[tuple[float, float], int], broken: dict[str, Any]
    ) -> None:
        """Raised, so the pull counts the item failed."""
        item = _hours_item()
        item["fields"] = broken
        with pytest.raises(ValueError, match="time list|is not a list"):
            apply_grid_hourly(item, commit=True, index=index)
        assert not GridHourly.objects.exists()

    def test_a_run_day_that_does_not_parse_is_refused(
        self, index: dict[tuple[float, float], int]
    ) -> None:
        """Raised, so the pull counts the item failed."""
        item = _hours_item()
        item["forecast_on"] = "yesterday"
        with pytest.raises(ValueError):
            apply_grid_hourly(item, commit=True, index=index)
        assert not GridHourly.objects.exists()

    def test_a_served_row_round_trips(self) -> None:
        """The feed's own item replays onto its point unchanged, and back."""
        point = GridPointFactory.create(latitude=46.5, longitude=8.0)
        row = GridHourlyFactory.create(
            grid_point=point,
            forecast_on=RUN,
            hours=_hours_item()["fields"]["hours"],
        )
        item = serialise_grid_hourly(row)
        index = grid_point_index()
        assert apply_grid_hourly(item, commit=True, index=index) == UNCHANGED
        row.delete()
        assert apply_grid_hourly(item, commit=True, index=index) == CREATED
        copy = GridHourly.objects.get()
        assert (copy.grid_point_id, copy.forecast_on) == (point.pk, RUN)
        assert copy.hours == row.hours
