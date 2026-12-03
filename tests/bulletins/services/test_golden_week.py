"""
tests/bulletins/services/test_golden_week.py — Tests for the golden-week corpus.

The golden week (SNOW-528) exists to make questions about behaviour *across*
days answerable against real data. These tests assert the properties that make
it worth having, so a CAAML shape change or an archive refresh that quietly
destroys one of them fails loudly here:

  - Every selected payload round-trips through the production render-model
    builder at the current ``RENDER_MODEL_VERSION`` — the same guarantee the
    sentinels carry.
  - The week's bulletins **partition** their regions: no region is claimed by
    two bulletins of the same provider and issue. This is the invariant whose
    absence produced the false conclusion behind the cancelled SNOW-527, and
    asserting it on real data is the main reason the corpus is worth keeping.
  - At least one date carries both a previous-evening and a morning issue, and
    the day-rating service selects the morning one for every shared region.
  - Loading produces RegionDayRating rows across all seven dates with more than
    one distinct rating value — i.e. the corpus actually shows danger spread
    and change, which the factory dataset cannot.
  - Météo-France's records, translated from the BRA XML (SNOW-1539), each
    carry their own ``bulletinID``, so no two selected records share one.

Selection tests read the committed archives directly and need no database.
"""

from __future__ import annotations

import collections
import datetime
from collections.abc import Iterator

import pytest
from django.core.management import call_command
from pytest_django import DjangoDbBlocker

from apps.bulletins.models import (
    Bulletin,
    PipelineRun,
    RegionBulletin,
    RegionDayRating,
)
from apps.bulletins.services.day_rating import target_day_for_valid_from
from apps.bulletins.services.golden_week import (
    GOLDEN_WEEK_LENGTH,
    SOURCE_ALBINA,
    SOURCE_METEOFRANCE,
    SOURCE_SLF,
    SOURCES,
    golden_week_dates,
    select_records,
    target_day,
)
from apps.bulletins.services.render_model import (
    RENDER_MODEL_VERSION,
    build_render_model,
)

# Region fixtures the week spans — CH (SLF), AT + IT (ALBINA), FR (Météo-France).
_REGION_FIXTURES = ("eaws_CH", "eaws_AT", "eaws_IT", "eaws_FR")


@pytest.fixture(scope="module")
def selected() -> dict[str, list[dict]]:
    """Return the week's selected payloads per provider, read once per module.

    Reading the three archives is the slow part of these tests (~30 MB of
    NDJSON), and selection is a pure function of committed files, so it is
    safe and worthwhile to do it once.
    """
    return {source: select_records(source) for source in SOURCES}


class TestWeekShape:
    """The week is seven consecutive days covered by all three providers."""

    def test_week_is_seven_consecutive_days(self) -> None:
        """The date list is contiguous, ascending, and starts on a Monday."""
        dates = golden_week_dates()
        assert len(dates) == GOLDEN_WEEK_LENGTH
        assert dates == sorted(dates)
        assert dates[0].weekday() == 0, "the week should start on a Monday"
        for earlier, later in zip(dates, dates[1:], strict=False):
            assert later - earlier == datetime.timedelta(days=1)

    def test_every_provider_covers_every_day(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """Each provider contributes at least one bulletin on all seven dates.

        A provider missing a day would make that day's map silently partial,
        which is the failure mode the corpus exists to rule out.
        """
        for source in SOURCES:
            covered = {target_day(source, raw) for raw in selected[source]}
            assert covered == set(golden_week_dates()), (
                f"{source} does not cover every day of the golden week"
            )

    def test_selection_falls_entirely_inside_the_week(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """No selected record targets a day outside the week."""
        week = set(golden_week_dates())
        for source in SOURCES:
            for raw in selected[source]:
                assert target_day(source, raw) in week


class TestTargetDayResolution:
    """Each provider's target day is read from that provider's own day key."""

    def test_slf_evening_issue_targets_the_following_day(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """An SLF issue published after noon forecasts the next calendar day.

        This is the rule that makes selection agree with the day a persisted
        bulletin is later rated against; getting it wrong shifts SLF by a day.
        """
        evening = [
            raw
            for raw in selected[SOURCE_SLF]
            if raw["validTime"]["startTime"][11:13] >= "12"
        ]
        assert evening, "expected the week to contain SLF evening issues"
        for raw in evening:
            start = datetime.datetime.fromisoformat(
                raw["validTime"]["startTime"].replace("Z", "+00:00")
            )
            assert target_day(SOURCE_SLF, raw) == start.date() + datetime.timedelta(
                days=1
            )

    def test_albina_uses_main_date_not_valid_from(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """ALBINA's target day comes from customData.ALBINA.mainDate.

        Its ``validTime.startTime`` is 16:00 on the *previous* day, so reading
        the day from that field would shift the whole provider back by one.
        """
        for raw in selected[SOURCE_ALBINA]:
            main_date = raw["customData"]["ALBINA"]["mainDate"]
            assert target_day(SOURCE_ALBINA, raw) == datetime.date.fromisoformat(
                main_date
            )

    def test_meteofrance_covers_its_end_time_day_in_paris(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """Météo-France's target day is validTime.endTime's day in Paris.

        It is also the day the translator writes into the bulletinID.
        """
        for raw in selected[SOURCE_METEOFRANCE]:
            day = target_day(SOURCE_METEOFRANCE, raw)
            assert day is not None
            assert raw["bulletinID"].startswith(
                f"{raw['regions'][0]['regionID']}-{day}"
            )

    def test_meteofrance_end_time_is_read_in_paris(self) -> None:
        """A late-evening UTC end time is the next day in Paris."""
        raw = {"validTime": {"endTime": "2026-02-09T23:30:00Z"}}
        assert target_day(SOURCE_METEOFRANCE, raw) == datetime.date(2026, 2, 10)

    def test_meteofrance_without_an_end_time_has_no_day(self) -> None:
        """A missing or malformed end time is undeterminable, not a crash."""
        assert target_day(SOURCE_METEOFRANCE, {}) is None
        assert (
            target_day(SOURCE_METEOFRANCE, {"validTime": {"endTime": "nonsense"}})
            is None
        )

    def test_unknown_source_is_rejected(self) -> None:
        """A source outside the known providers raises rather than returning None."""
        with pytest.raises(ValueError, match="Unknown bulletin source"):
            target_day("NOT_A_PROVIDER", {})


class TestMeteoFranceIdentity:
    """Each selected Météo-France record is its own bulletin."""

    def test_selected_meteofrance_ids_are_unique(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """No two selected MF records share a bulletinID.

        Two that did would make ``upsert_bulletin`` write one then overwrite
        it with the other, the survivor decided by line order in the file.
        """
        ids = [raw["bulletinID"] for raw in selected[SOURCE_METEOFRANCE]]
        assert len(ids) == len(set(ids))


class TestRenderModelRoundTrip:
    """Every selected payload builds a render model at the current version."""

    def test_every_payload_builds_a_render_model(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """No selected record fails ``build_render_model``.

        Mirrors the sentinel round-trip guarantee: a CAAML shape change that
        the builder cannot handle fails here rather than surfacing as an
        error-sentinel render model in a seeded database.
        """
        for source in SOURCES:
            for raw in selected[source]:
                render_model = build_render_model(raw)
                assert render_model, f"{source} {raw.get('bulletinID')} built nothing"


class TestRegionPartition:
    """A single issue never claims the same region twice (the SNOW-527 trap)."""

    def test_regions_partition_within_each_issue(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """For any provider, day and issue time, regions appear at most once.

        Two bulletins of the same issue claiming one region cannot happen
        upstream; a fixture that manufactures it invites exactly the false
        conclusion that killed SNOW-527. Grouping by issue time — not just by
        day — is what makes this meaningful, since a day legitimately carries
        both a previous-evening and a morning issue covering the same regions.
        """
        for source in SOURCES:
            claims: dict[tuple, collections.Counter] = collections.defaultdict(
                collections.Counter
            )
            for raw in selected[source]:
                issue = raw.get("publicationTime") or ""
                key = (target_day(source, raw), issue)
                for region in raw.get("regions", []):
                    claims[key][region["regionID"]] += 1

            for key, counter in claims.items():
                overlaps = {r: n for r, n in counter.items() if n > 1}
                assert not overlaps, (
                    f"{source} issue {key} claims region(s) more than once: {overlaps}"
                )


@pytest.fixture(scope="class")
def _loaded_golden_week(
    django_db_setup: None,
    django_db_blocker: DjangoDbBlocker,
) -> Iterator[None]:
    """Load the realistic corpus once for the read-only integration assertions.

    The previous function-scoped setup loaded the same region fixtures and
    ingested the same archive once per assertion. The assertions do not mutate
    the corpus, so a class-scoped load preserves isolation while avoiding four
    identical production ingest passes. The explicit flush prevents the
    persistent fixture rows leaking into later tests on the worker.
    """
    del django_db_setup
    with django_db_blocker.unblock():
        call_command("loaddata", *_REGION_FIXTURES, verbosity=0)
        call_command("seed_test_week", commit=True, verbosity=0)

    yield

    with django_db_blocker.unblock():
        call_command("flush", interactive=False, verbosity=0)


@pytest.mark.django_db
@pytest.mark.xdist_group(name="golden_week_loaded")
@pytest.mark.usefixtures("_loaded_golden_week")
class TestGoldenWeekLoad:
    """Loading the week through the production ingest path."""

    def test_commit_loads_every_selected_record(
        self, selected: dict[str, list[dict]]
    ) -> None:
        """--commit persists one Bulletin per selected record, none failed."""
        expected = sum(len(records) for records in selected.values())
        assert Bulletin.objects.count() == expected

    def test_commit_records_a_successful_run(self) -> None:
        """The load is recorded as one successful ``seed_test_week`` run."""
        run = PipelineRun.objects.get()
        assert run.status == PipelineRun.Status.SUCCESS
        assert run.records_created == Bulletin.objects.count()
        assert run.triggered_by.startswith("seed_test_week:")

    def test_rerun_updates_rather_than_duplicating(self) -> None:
        """Loading twice is idempotent — the second run updates in place.

        ``upsert_bulletin`` keys on ``bulletinID``, so re-seeding a populated
        database must not multiply the corpus. The second load's writes roll
        back with this test, so the other tests still read the first load.
        """
        first = Bulletin.objects.count()

        call_command("seed_test_week", commit=True, verbosity=0)
        assert Bulletin.objects.count() == first

        latest = PipelineRun.objects.order_by("-started_at").first()
        assert latest is not None
        assert latest.records_created == 0
        assert latest.records_updated == first

    def test_every_loaded_bulletin_has_a_current_render_model(self) -> None:
        """No bulletin lands with the version-0 error sentinel."""
        stale = Bulletin.objects.exclude(render_model_version=RENDER_MODEL_VERSION)
        assert not stale.exists(), (
            f"{stale.count()} bulletin(s) did not build a current render model"
        )

    def test_ratings_span_the_week_with_real_spread(self) -> None:
        """Every date gets ratings, and the week shows more than one level.

        This is what the factory dataset cannot do: ``seed_test_data`` rates
        every map-date region ``moderate``, so nothing that depends on danger
        spread or change over time can be tested against it.
        """
        rated_days = set(
            RegionDayRating.objects.values_list("date", flat=True).distinct()
        )
        assert set(golden_week_dates()) <= rated_days

        levels = set(
            RegionDayRating.objects.filter(date__in=golden_week_dates()).values_list(
                "max_rating", flat=True
            )
        )
        meaningful = levels - {None, RegionDayRating.Rating.NO_RATING}
        assert len(meaningful) > 1, f"expected a danger spread, got {levels}"

    def test_morning_issue_supersedes_the_previous_evening(self) -> None:
        """Where both issues cover a day, the rating comes from the morning one.

        The day-rating service picks the candidate with the latest
        ``valid_from``, so a morning issue must win over the previous evening's
        for every region the two share. This is the cross-day behaviour the
        corpus exists to make testable.
        """
        contested = 0
        for day in golden_week_dates():
            previous_evening = day - datetime.timedelta(days=1)

            # MicroRegion PKs covered by an issue published the previous
            # evening (which forecasts `day`) and by a morning issue on `day`.
            evening_regions = set(
                RegionBulletin.objects.filter(
                    bulletin__valid_from__date=previous_evening,
                    bulletin__valid_from__hour__gte=12,
                ).values_list("region_id", flat=True)
            )
            morning_regions = set(
                RegionBulletin.objects.filter(
                    bulletin__valid_from__date=day,
                    bulletin__valid_from__hour__lt=12,
                ).values_list("region_id", flat=True)
            )
            both = evening_regions & morning_regions
            if not both:
                continue

            ratings = RegionDayRating.objects.filter(
                date=day, region_id__in=both
            ).select_related("source_bulletin")
            for rating in ratings:
                source = rating.source_bulletin
                if source is None:
                    continue
                assert target_day_for_valid_from(source.valid_from) == day
                assert source.target_date == day
                assert (
                    source.valid_from.date() == day and source.valid_from.hour < 12
                ), (
                    f"{rating.region} on {day} was rated from the "
                    f"{source.valid_from:%Y-%m-%d %H:%M} issue, but a morning "
                    "issue for that day exists and should have won"
                )
                contested += 1

        assert contested, (
            "expected at least one region covered by both a previous-evening "
            "and a morning issue"
        )
