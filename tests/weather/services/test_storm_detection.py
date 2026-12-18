"""
tests/weather/services/test_storm_detection.py — finding storms on the grid (SNOW-1642).

Covers the rules in ``apps.weather.services.storm_detection``: the area
threshold and its boundary on the whole grid (SNOW-1694) — an area joined
through a point with no country, two small groups that do not add up, two
qualifying areas as one storm, an isolated snowy point that adds no
country, a storm across a border as one window with one resort count —
consecutive stormy days as one window, the pattern sectors with no cold
front, a north-west Nordstau like the one of Wed 9 Dec 2026, which records
are read (live), "N of M" resorts at each resort's own point and the
regions they lie in, the link to the previous run, the freezing-level drop
from the lead-0 baseline, the reconcile (an identical re-run changes
nothing, a changed one removes its stale candidates, a dry run touches
nothing) and an oldest-first rebuild of overlapping runs.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.locations.models import ResortLocation
from apps.regions.models import MicroRegion
from apps.weather.models import ForecastRecord, GridPoint, StormCandidate
from apps.weather.services.storm_detection import (
    Found,
    Thresholds,
    Window,
    apply_persistence,
    detect_storms,
    label_pattern,
    stormy_windows,
)
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    StormCandidateFactory,
    non_swiss_micro_region,
)

# The run before the north-west Nordstau of Wed 9 Dec 2026.
RUN = datetime.date(2026, 12, 8)
# A small area, so most tests need only a few points.
DEFAULTS = Thresholds(area_points=3, point_cm=10.0, resort_cm=20.0)
Pattern = StormCandidate.Pattern

# One 10 km square of longitude at 45.5° N, in degrees.
COLUMN_DEG = 10 / (111.195 * 0.7009)


def day(lead: int) -> datetime.date:
    """Return the day ``lead`` days after the run."""
    return RUN + datetime.timedelta(days=lead)


def grid(
    count: int, country: str = "CH", *, column: int = 0, row: int = 0
) -> list[GridPoint]:
    """Return ``count`` new grid points in ``country``, a row of touching squares.

    Each is 10 km east of the last, so the row is one connected area. It
    starts ``column`` squares east of 7° E on row ``row`` (each 10 km
    north), so two rows a few squares apart never touch.
    """
    return [
        GridPointFactory.create(
            country=country,
            latitude=round(45.5 + row * 10 / 111.195, 5),
            longitude=round(7.0 + (column + n) * COLUMN_DEG, 5),
        )
        for n in range(count)
    ]


def record(
    point: GridPoint,
    lead: int,
    snow: float | None,
    *,
    freezing: float | None = 1500.0,
    direction: float | None = 315.0,
    speed: float | None = 60.0,
    run: datetime.date = RUN,
    source: str = ForecastRecord.Source.LIVE,
) -> None:
    """Record (or re-record) one grid point's day of the run."""
    ForecastRecord.objects.update_or_create(
        grid_point=point,
        forecast_on=run,
        observed_on=run + datetime.timedelta(days=lead),
        defaults={
            "lead_days": lead,
            "source": source,
            "snowfall_cm": snow,
            "freezing_level_min_m": freezing,
            "wind_direction_700_deg": direction,
            "wind_speed_700_kmh": speed,
        },
    )


def storm(points: list[GridPoint], snowy: int, leads: list[int], **kw: Any) -> None:
    """Give the first ``snowy`` points 25 cm on each lead, the rest none."""
    for lead in leads:
        for n, point in enumerate(points):
            record(point, lead, 25.0 if n < snowy else 0.0, **kw)


def detect(**kwargs: Any) -> list[Found]:
    """Run detection on RUN and return what it found."""
    return detect_storms(RUN, thresholds=DEFAULTS, **kwargs).found


def resort_point(region: MicroRegion, role: str | None = None) -> int:
    """Return the forecast point of a new resort in ``region``.

    Its Mid or Base link when ``role`` is given, else its pin.
    """
    if role is None:
        resort = ResortFactory.create(region=region, curated=True, geocoded=True)
        assert resort.location_id is not None
        return resort.location_id
    resort = ResortFactory.create(region=region, curated=True)
    return ResortLocationFactory.create(resort=resort, role=role).location_id


def resort_snow(location_id: int, lead: int, cm: float) -> None:
    """Record ``cm`` for a resort's point at ``lead`` in the run."""
    ForecastRecordFactory.create(
        location_id=location_id,
        forecast_on=RUN,
        observed_on=day(lead),
        lead_days=lead,
        snowfall_cm=cm,
    )


@pytest.mark.django_db
class TestArea:
    """A day is stormy when one connected area reaches the area threshold."""

    def test_the_area_threshold_is_inclusive(self) -> None:
        """40 touching points make a storm day; 39 do not."""
        points = grid(40)
        storm(points, 40, [1])
        storm(points, 39, [3])
        forty = Thresholds(area_points=40, point_cm=10.0, resort_cm=20.0)
        [found] = detect_storms(RUN, thresholds=forty).found
        assert (found.first_day, found.last_day) == (day(1), day(1))
        assert found.window.largest == 40
        assert found.window.grid_share == pytest.approx(1.0)
        assert found.points_total == 40

    def test_the_default_is_the_setting(self, settings: Any) -> None:
        """STORM_AREA_POINTS is the bar when no override is passed."""
        storm(grid(5), 5, [1])
        settings.STORM_AREA_POINTS = 6
        assert detect_storms(RUN).found == []
        settings.STORM_AREA_POINTS = 5
        assert len(detect_storms(RUN).found) == 1

    def test_the_share_is_of_every_grid_point(self) -> None:
        """A point with no record still counts in the base."""
        points = grid(10)
        storm(points[:5], 3, [1])
        [found] = detect()
        assert found.window.grid_share == pytest.approx(0.3)
        assert found.points_total == 10

    def test_the_point_threshold_is_inclusive_and_null_never_counts(self) -> None:
        """10 cm is significant; a null snowfall is not, and breaks the area."""
        points = grid(4)
        record(points[0], 1, 10.0)
        record(points[1], 1, 10.0)
        record(points[2], 1, None)
        record(points[3], 1, 9.9)
        assert detect_storms(RUN, thresholds=Thresholds(3, 10.0, 20.0)).found == []
        [found] = detect_storms(RUN, thresholds=Thresholds(2, 10.0, 20.0)).found
        assert found.window.significant[day(1)] == {points[0].pk, points[1].pk}

    def test_lead_zero_is_never_a_storm_day(self) -> None:
        """The run day is the baseline, not a window."""
        points = grid(4)
        storm(points, 4, [0])
        assert detect() == []


@pytest.mark.django_db
class TestWholeGrid:
    """Storms are connected areas on the whole grid (SNOW-1694)."""

    FORTY = Thresholds(area_points=40, point_cm=10.0, resort_cm=20.0)

    def test_an_area_joined_through_a_point_with_no_country(self) -> None:
        """20 Swiss, one unassigned and 19 Austrian points: one area of 40."""
        points = [
            *grid(20),
            *grid(1, country="", column=20),
            *grid(19, country="AT", column=21),
        ]
        storm(points, 40, [1])
        [found] = detect_storms(RUN, thresholds=self.FORTY).found
        assert found.countries == ["AT", "CH"]
        assert found.window.largest == 40

    def test_two_groups_of_twenty_do_not_add_up(self) -> None:
        """Two disconnected areas of 20 are not one of 40."""
        points = [*grid(20), *grid(20, column=25)]
        storm(points, 40, [1])
        assert detect_storms(RUN, thresholds=self.FORTY).found == []

    def test_two_qualifying_areas_are_one_storm(self) -> None:
        """A Swiss and a French area on one day: one storm listing both."""
        swiss = grid(3)
        french = grid(4, country="FR", column=10)
        storm([*swiss, *french], 7, [1])
        [found] = detect()
        assert found.countries == ["CH", "FR"]
        assert found.window.largest == 4
        assert found.window.significant[day(1)] == {p.pk for p in [*swiss, *french]}

    def test_an_isolated_snowy_point_adds_no_country(self) -> None:
        """A lone Italian point with 25 cm is not part of the storm."""
        swiss = grid(3)
        [italian] = grid(1, country="IT", column=10)
        storm([*swiss, italian], 4, [1])
        [found] = detect()
        assert found.countries == ["CH"]
        assert italian.pk not in found.window.significant[day(1)]

    def test_a_border_storm_is_one_window_with_one_resort_count(self) -> None:
        """Swiss and Austrian points in one area: one window, every resort counted."""
        points = [*grid(2), *grid(2, country="AT", column=2)]
        storm(points, 4, [1])
        swiss = resort_point(MicroRegionFactory.create(), ResortLocation.ROLE.MID)
        austrian = resort_point(non_swiss_micro_region(), ResortLocation.ROLE.MID)
        resort_snow(swiss, 1, 25.0)
        resort_snow(austrian, 1, 30.0)
        [found] = detect()
        assert found.countries == ["AT", "CH"]
        assert (found.resorts.hit, found.resorts.total) == (2, 2)

    def test_a_storm_on_points_with_no_country_lists_none(self) -> None:
        """Points outside every region still make a storm; it names no country."""
        storm(grid(4, country=""), 4, [1])
        [found] = detect()
        assert found.countries == []
        assert found.to_string().startswith("no country ")


@pytest.mark.django_db
class TestWindows:
    """Consecutive stormy days are one window."""

    def test_consecutive_days_merge_and_a_gap_splits(self) -> None:
        """Leads 1–2 stormy, 3 calm, 4 stormy: two windows."""
        points = grid(10)
        storm(points, 5, [1, 2, 4])
        storm(points, 0, [3])
        found = detect()
        assert [(f.first_day, f.last_day) for f in found] == [
            (day(1), day(2)),
            (day(4), day(4)),
        ]

    def test_the_share_is_the_windows_largest(self) -> None:
        """grid_share is the stormiest day's."""
        points = grid(10)
        storm(points, 4, [1])
        storm(points, 7, [2])
        [found] = detect()
        assert found.window.grid_share == pytest.approx(0.7)

    def test_no_points_no_windows(self) -> None:
        """A grid with no points has no share to take."""
        assert stormy_windows({}, RUN, {}, 0, area_points=3, point_cm=10.0) == []


class TestLabelPattern:
    """The pattern sectors, from the steering wind alone."""

    @pytest.mark.parametrize(
        ("direction", "pattern"),
        [
            (292.5, Pattern.NORDSTAU),
            (315.0, Pattern.NORDSTAU),
            (0.0, Pattern.NORDSTAU),
            (22.4, Pattern.NORDSTAU),
            (22.5, Pattern.OTHER),
            (90.0, Pattern.OTHER),
            (157.4, Pattern.OTHER),
            (157.5, Pattern.SUEDSTAU),
            (200.0, Pattern.SUEDSTAU),
            (247.5, Pattern.WESTLAGE),
            (270.0, Pattern.WESTLAGE),
            (292.4, Pattern.WESTLAGE),
            (None, Pattern.OTHER),
        ],
    )
    def test_sectors(self, direction: float | None, pattern: str) -> None:
        """Each sector is half-open; no wind is other."""
        assert label_pattern(direction) == pattern

    def test_there_is_no_cold_front(self) -> None:
        """Fronts come from SNOW-1676: the pattern has no cold front."""
        assert "COLD_FRONT" not in Pattern.values


@pytest.mark.django_db
class TestNordstau:
    """A north-west Nordstau like Wed 9 Dec 2026 is found and labelled."""

    def test_nine_december(self) -> None:
        """NW steering, a modest cooling, 40% of the Swiss grid: Nordstau."""
        points = grid(10)
        storm(points, 0, [0], freezing=1800.0)
        storm(points, 4, [1], freezing=1300.0, direction=320.0, speed=70.0)
        # A light south wind at the dry points is never read.
        for point in points[4:]:
            record(point, 1, 0.0, direction=180.0, speed=90.0, run=RUN)
        [found] = detect()
        assert found.first_day == datetime.date(2026, 12, 9)
        assert found.pattern == Pattern.NORDSTAU
        assert found.steering_direction_deg == pytest.approx(320.0)
        assert found.freezing_level_drop_m == pytest.approx(500.0)
        assert found.countries == ["CH"]

    def test_speed_weights_the_steering_wind(self) -> None:
        """A strong north-west wind outweighs a light south-west one."""
        points = grid(2)
        record(points[0], 1, 30.0, direction=315.0, speed=100.0)
        record(points[1], 1, 30.0, direction=225.0, speed=10.0)
        [found] = detect_storms(RUN, thresholds=Thresholds(2, 10.0, 20.0)).found
        assert found.steering_direction_deg is not None
        assert 300.0 < found.steering_direction_deg < 315.0


@pytest.mark.django_db
class TestWhatIsRead:
    """Only live records of the run, on every grid point."""

    def test_backfill_is_ignored(self) -> None:
        """A backfilled run on the same day finds nothing."""
        points = grid(4)
        storm(points, 4, [1], source=ForecastRecord.Source.BACKFILL)
        assert detect() == []

    def test_a_storm_in_one_country_names_it_alone(self) -> None:
        """Austrian snow beside a dry Swiss grid: an Austrian storm."""
        storm(grid(4, country="AT"), 4, [2])
        storm(grid(4, column=10), 0, [2])
        found = detect()
        assert [f.countries for f in found] == [["AT"]]

    def test_another_run_is_ignored(self) -> None:
        """Only the run asked for is read."""
        points = grid(4)
        storm(points, 4, [1], run=RUN - datetime.timedelta(days=1))
        assert detect() == []


@pytest.mark.django_db
class TestResorts:
    """N of M resorts, each at its own point, and their regions."""

    def test_n_of_m_at_mid_base_and_pin(self) -> None:
        """Mid, Base and pin-only resorts count; one with no point is not in M."""
        storm(grid(4), 4, [1, 2])
        region = MicroRegionFactory.create(name="Obergoms")
        mid = resort_point(region, ResortLocation.ROLE.MID)
        base = resort_point(region, ResortLocation.ROLE.BASE)
        pin = resort_point(region)
        dry = resort_point(region, ResortLocation.ROLE.MID)
        ResortFactory.create(region=region, curated=False)
        resort_snow(mid, 1, 20.0)
        resort_snow(base, 2, 35.0)
        resort_snow(pin, 1, 12.0)
        resort_snow(pin, 2, 12.0)  # 24 cm over two days, never 20 in one.
        resort_snow(dry, 1, 0.0)
        resort_snow(dry, 3, 40.0)  # Outside the window.
        [found] = detect()
        assert (found.resorts.hit, found.resorts.total) == (2, 4)
        assert "2 of 4 resorts" in found.to_string()
        assert found.threshold_cm == 20.0

    def test_regions_are_counted_most_first(self) -> None:
        """Each counted resort's avalanche region, with a count."""
        storm(grid(4), 4, [1])
        goms = MicroRegionFactory.create(name="Obergoms")
        saas = MicroRegionFactory.create(name="Saas")
        for region, count in ((goms, 1), (saas, 2)):
            for _ in range(count):
                resort_snow(resort_point(region, ResortLocation.ROLE.MID), 1, 30.0)
        [found] = detect()
        assert found.resorts.regions == [
            {"region_id": saas.region_id, "name": "Saas", "count": 2},
            {"region_id": goms.region_id, "name": "Obergoms", "count": 1},
        ]

    def test_the_resort_threshold_is_a_setting(self, settings: Any) -> None:
        """STORM_RESORT_SNOW_CM moves the bar when no override is passed."""
        storm(grid(4), 4, [1])
        resort_snow(
            resort_point(MicroRegionFactory.create(), ResortLocation.ROLE.MID), 1, 25.0
        )
        settings.STORM_RESORT_SNOW_CM = 30.0
        settings.STORM_AREA_POINTS = 4
        [found] = detect_storms(RUN).found
        assert (found.resorts.hit, found.threshold_cm) == (0, 30.0)


def _found(first: int, last: int) -> Found:
    """Return a bare window found by RUN over leads ``first``..``last``."""
    days: dict[datetime.date, frozenset[int]] = {
        day(lead): frozenset() for lead in range(first, last + 1)
    }
    return Found(
        countries=["CH"],
        forecast_on=RUN,
        window=Window(day(first), day(last), days, 0.5),
        pattern=Pattern.OTHER,
        points_total=1,
        steering_direction_deg=None,
        freezing_level_drop_m=None,
        resorts=None,  # type: ignore[arg-type]
        threshold_cm=20.0,
    )


@pytest.mark.django_db
class TestPersistence:
    """A window carries on the previous run's overlapping candidate."""

    def _previous(self, first: int, last: int, runs_seen: int = 1) -> StormCandidate:
        """Return yesterday's candidate over leads ``first``..``last`` of RUN."""
        return StormCandidateFactory.create(
            forecast_on=RUN - datetime.timedelta(days=1),
            first_day=day(first),
            last_day=day(last),
            runs_seen=runs_seen,
        )

    def test_an_overlap_confirms(self) -> None:
        """Yesterday's window overlapping today's: run two, confirmed."""
        previous = self._previous(1, 2)
        storm(grid(4), 4, [2, 3])
        [found] = detect()
        assert (found.continues, found.runs_seen) == (previous, 2)
        assert found.confirmed is True

    def test_no_overlap_starts_again(self) -> None:
        """Yesterday's window ending before today's: run one."""
        self._previous(0, 0)
        storm(grid(4), 4, [1])
        [found] = detect()
        assert (found.continues, found.runs_seen) == (None, 1)

    def test_only_the_day_before_counts(self) -> None:
        """A candidate two runs back is never carried on."""
        StormCandidateFactory.create(
            forecast_on=RUN - datetime.timedelta(days=2),
            first_day=day(1),
            last_day=day(1),
        )
        storm(grid(4), 4, [1])
        assert detect()[0].runs_seen == 1

    def test_a_merge_picks_the_most_overlapping_days(self) -> None:
        """Two predecessors merged: most shared days wins."""
        one = self._previous(1, 1, runs_seen=5)
        two = self._previous(2, 3)
        found = [_found(1, 3)]
        apply_persistence(found, [one, two])
        assert (found[0].continues, found[0].runs_seen) == (two, 2)

    def test_a_tie_goes_to_the_one_seen_more(self) -> None:
        """Equal overlap: the higher runs_seen."""
        one = self._previous(1, 1)
        two = self._previous(2, 2, runs_seen=3)
        found = [_found(1, 2)]
        apply_persistence(found, [one, two])
        assert (found[0].continues, found[0].runs_seen) == (two, 4)

    def test_then_to_the_earlier(self) -> None:
        """Equal overlap and runs_seen: the earlier first_day."""
        two = self._previous(2, 2)
        one = self._previous(1, 1)
        found = [_found(1, 2)]
        apply_persistence(found, [two, one])
        assert found[0].continues == one


@pytest.mark.django_db
class TestFreezingLevel:
    """The drop is measured from the day before the window."""

    def test_lead_zero_is_the_baseline_and_a_big_drop_labels_nothing(self) -> None:
        """From 2,400 m to 1,400 m: a 1,000 m drop, stored; the wind names it."""
        points = grid(4)
        storm(points, 4, [0], freezing=2400.0)
        storm(points, 4, [1], freezing=1600.0, direction=270.0)
        storm(points, 4, [2], freezing=1400.0, direction=270.0)
        [found] = detect()
        assert found.freezing_level_drop_m == pytest.approx(1000.0)
        assert found.pattern == Pattern.WESTLAGE

    def test_a_later_window_uses_its_own_day_before(self) -> None:
        """A window at lead 3 is measured from lead 2."""
        points = grid(4)
        storm(points, 0, [2], freezing=1500.0)
        storm(points, 4, [3], freezing=1200.0)
        [found] = detect()
        assert found.freezing_level_drop_m == pytest.approx(300.0)

    def test_a_missing_baseline_gives_no_drop(self) -> None:
        """No lead-0 record at all: the drop is null, the wind decides."""
        points = grid(4)
        storm(points, 4, [1], freezing=200.0, direction=270.0)
        [found] = detect()
        assert found.freezing_level_drop_m is None
        assert found.pattern == Pattern.WESTLAGE

    def test_a_null_baseline_gives_no_drop(self) -> None:
        """A lead-0 record with no freezing level is no baseline."""
        points = grid(4)
        storm(points, 4, [0], freezing=None)
        storm(points, 4, [1], freezing=200.0)
        assert detect()[0].freezing_level_drop_m is None

    def test_no_level_in_the_window_gives_no_drop(self) -> None:
        """A baseline with nothing to compare it to is no drop."""
        points = grid(4)
        storm(points, 4, [0], freezing=2400.0)
        storm(points, 4, [1], freezing=None)
        assert detect()[0].freezing_level_drop_m is None


@pytest.mark.django_db
class TestReconcile:
    """Each run is reconciled as a whole, on (run, first day)."""

    def test_a_dry_run_writes_nothing(self) -> None:
        """Without commit no candidate is written."""
        storm(grid(4), 4, [1])
        assert len(detect()) == 1
        assert not StormCandidate.objects.exists()

    def test_commit_writes_and_an_identical_rerun_changes_nothing(self) -> None:
        """The same run twice leaves the same row, unchanged."""
        storm(grid(4), 4, [1, 2])
        first = detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        assert (len(first.found), first.removed) == (1, 0)
        fields = [f.name for f in StormCandidate._meta.fields if f.name != "updated_at"]
        before = list(StormCandidate.objects.values_list(*fields))
        second = detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        assert second.removed == 0
        assert list(StormCandidate.objects.values_list(*fields)) == before
        candidate = StormCandidate.objects.get()
        assert (candidate.first_day, candidate.last_day) == (day(1), day(2))
        assert candidate.pattern == Pattern.NORDSTAU
        assert candidate.points_total == 4

    def test_a_changed_rerun_removes_stale_candidates(self) -> None:
        """A window that moved is replaced; a dry run would remove, not remove."""
        points = grid(4)
        storm(points, 4, [1, 2])
        detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        # The refined forecast moves the storm a day later.
        storm(points, 0, [1])
        storm(points, 4, [3])
        dry = detect_storms(RUN, thresholds=DEFAULTS)
        assert dry.removed == 1
        assert StormCandidate.objects.get().first_day == day(1)
        wet = detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        assert wet.removed == 1
        candidate = StormCandidate.objects.get()
        assert (candidate.first_day, candidate.last_day) == (day(2), day(3))

    def test_a_storm_gone_is_removed(self) -> None:
        """A rerun that finds nothing removes the run's candidates."""
        points = grid(4)
        storm(points, 4, [1])
        detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        storm(points, 0, [1])
        assert detect_storms(RUN, thresholds=DEFAULTS, commit=True).removed == 1
        assert not StormCandidate.objects.exists()

    def test_a_run_with_no_records_removes_nothing(self) -> None:
        """A run that has not landed is not a clear sky."""
        grid(4)
        held = StormCandidateFactory.create(forecast_on=RUN)
        detection = detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        assert (detection.records, detection.removed) == (0, 0)
        assert list(StormCandidate.objects.all()) == [held]

    def test_other_runs_are_left_alone_and_every_country_reconciled(self) -> None:
        """This run's candidates go whatever their countries; other runs stay."""
        storm(grid(4), 0, [1])
        yesterday = StormCandidateFactory.create(
            forecast_on=RUN - datetime.timedelta(days=1)
        )
        StormCandidateFactory.create(countries=["AT"], forecast_on=RUN)
        detection = detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        assert detection.removed == 1
        assert list(StormCandidate.objects.all()) == [yesterday]

    def test_a_border_storm_is_written_once(self) -> None:
        """Two countries' points in one area: one row listing both."""
        storm([*grid(2), *grid(2, country="AT", column=2)], 4, [1])
        detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        candidate = StormCandidate.objects.get()
        assert candidate.countries == ["AT", "CH"]

    def test_a_link_is_written(self) -> None:
        """The written candidate keeps its predecessor and run count."""
        previous = StormCandidateFactory.create(
            forecast_on=RUN - datetime.timedelta(days=1),
            first_day=day(1),
            last_day=day(1),
            runs_seen=2,
        )
        storm(grid(4), 4, [1])
        detect_storms(RUN, thresholds=DEFAULTS, commit=True)
        candidate = StormCandidate.objects.get(forecast_on=RUN)
        assert (candidate.continues, candidate.runs_seen) == (previous, 3)
        assert StormCandidate.objects.confirmed().filter(pk=candidate.pk).exists()


@pytest.mark.django_db
class TestRebuild:
    """Rebuilding overlapping runs oldest first restores the chain (SNOW-1694)."""

    def _runs(self) -> list[datetime.date]:
        """Record a storm on 11 Dec in the 8, 9 and 10 Dec runs; return them."""
        points = grid(4)
        storm_day = datetime.date(2026, 12, 11)
        runs = [storm_day - datetime.timedelta(days=lead) for lead in (3, 2, 1)]
        for run in runs:
            storm(points, 4, [(storm_day - run).days], run=run)
        return runs

    def test_oldest_first_restores_continues_and_runs_seen(self) -> None:
        """Three runs: runs_seen 1, 2, 3, each continuing the one before."""
        runs = self._runs()
        for run in runs:
            detect_storms(run, thresholds=DEFAULTS, commit=True)
        chain = [StormCandidate.objects.get(forecast_on=run) for run in runs]
        assert [c.runs_seen for c in chain] == [1, 2, 3]
        assert [c.continues for c in chain] == [None, chain[0], chain[1]]

    def test_a_repeat_creates_no_duplicates(self) -> None:
        """The same rebuild again leaves the same rows and links."""
        runs = self._runs()
        for run in runs:
            detect_storms(run, thresholds=DEFAULTS, commit=True)
        before = list(
            StormCandidate.objects.order_by("forecast_on").values_list(
                "pk", "forecast_on", "runs_seen", "continues"
            )
        )
        for run in runs:
            detect_storms(run, thresholds=DEFAULTS, commit=True)
        after = list(
            StormCandidate.objects.order_by("forecast_on").values_list(
                "pk", "forecast_on", "runs_seen", "continues"
            )
        )
        assert after == before
