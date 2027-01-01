"""
tests/mcp_server/test_resolvers.py — Tests for apps.mcp_server.resolvers.

Covers ``resolve_region`` (exact ``region_id`` lookup), ``search_places``
(fuzzy name search, including the alpine-name misspelling table from the
SNOW-391 implementation plan), ``regions_for_scope`` (country /
major-region scoping for ``get_regional_snapshot``, SNOW-408), and
``find_places_near`` (radius search off each region's centre).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.core.cache import cache
from django.db.models import Max
from django.utils import timezone

from apps.mcp_server import resolvers
from apps.regions.models import RegionAlias, Resort
from tests.factories import (
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionAliasFactory,
    RegionDayRatingFactory,
    ResortFactory,
    SubRegionFactory,
)


@pytest.fixture(autouse=True)
def clear_mcp_candidate_cache() -> None:
    """Ensure the candidate-pool cache is clear before every test.

    The cache key is fingerprinted on ``max(updated_at)`` across the three
    source tables (see ``resolvers._pool_cache_key``), but two tests
    creating fixtures in quick succession could theoretically produce
    identical microsecond-resolution timestamps — clearing the cache
    removes any chance of one test's pool leaking into another's.
    """
    cache.clear()


@pytest.fixture
def alpine_fixture() -> dict[str, object]:
    """Build the alpine-name misspelling fixture set from the SNOW-391 plan.

    Returns:
        A dict of the created MicroRegion rows, keyed by short mnemonic
        names, for tests that need to assert against a specific
        ``region_id``.

    """
    valais_major = MajorRegionFactory.create(
        prefix="CH-4", country="CH", name_en="Valais", name_native="Wallis"
    )
    valais_sub = SubRegionFactory.create(prefix="CH-41", major=valais_major)
    bas_valais = MicroRegionFactory.create(
        region_id="CH-4115", name="Bas-Valais", subregion=valais_sub
    )
    ResortFactory.create(name="Val d'Isère", region=bas_valais)
    ResortFactory.create(name="Verbier", region=bas_valais)

    zermatt_major = MajorRegionFactory.create(prefix="CH-5", country="CH")
    zermatt_sub = SubRegionFactory.create(prefix="CH-52", major=zermatt_major)
    zermatt_region = MicroRegionFactory.create(
        region_id="CH-5251", name="Zermatt", subregion=zermatt_sub
    )
    ResortFactory.create(name="Zermatt", region=zermatt_region)

    at_major = MajorRegionFactory.create(prefix="AT-07", country="AT")
    at_sub = SubRegionFactory.create(prefix="AT-07-19", major=at_major)
    st_anton_region = MicroRegionFactory.create(region_id="AT-07-19", subregion=at_sub)
    ResortFactory.create(name="St. Anton am Arlberg", region=st_anton_region)

    fr_major = MajorRegionFactory.create(prefix="FR-1", country="FR")
    fr_sub = SubRegionFactory.create(prefix="FR-16", major=fr_major)
    val_thorens_region = MicroRegionFactory.create(region_id="FR-16", subregion=fr_sub)
    ResortFactory.create(name="Val Thorens", region=val_thorens_region)

    zurs_major = MajorRegionFactory.create(
        prefix="AT-02", country="AT", name_native="Zürs am Arlberg", name_en=""
    )
    zurs_sub = SubRegionFactory.create(prefix="AT-02-01", major=zurs_major)
    zurs_region = MicroRegionFactory.create(region_id="AT-02-01", subregion=zurs_sub)

    return {
        "bas_valais": bas_valais,
        "zermatt": zermatt_region,
        "st_anton": st_anton_region,
        "val_thorens": val_thorens_region,
        "zurs": zurs_region,
    }


# ---------------------------------------------------------------------------
# resolve_region
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_resolve_region_returns_the_micro_region(alpine_fixture: dict) -> None:
    """resolve_region returns the MicroRegion for a known region_id."""
    result = resolvers.resolve_region("CH-4115")
    assert result is not None
    assert result.pk == alpine_fixture["bas_valais"].pk


@pytest.mark.django_db
def test_resolve_region_is_case_insensitive(alpine_fixture: dict) -> None:
    """resolve_region matches region_id case-insensitively."""
    result = resolvers.resolve_region("ch-4115")
    assert result is not None
    assert result.pk == alpine_fixture["bas_valais"].pk


@pytest.mark.django_db
def test_resolve_region_returns_none_for_unknown_id() -> None:
    """resolve_region returns None rather than raising for an unknown id."""
    assert resolvers.resolve_region("XX-9999") is None


# ---------------------------------------------------------------------------
# search_places — basics
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_search_places_exact_region_id_short_circuit(alpine_fixture: dict) -> None:
    """An exact region_id query short-circuits straight to that region."""
    results = resolvers.search_places("CH-4115")
    assert len(results) == 1
    assert results[0]["region_id"] == "CH-4115"
    assert results[0]["kind"] == "micro"
    assert results[0]["score"] == 100.0


@pytest.mark.django_db
def test_search_places_no_match_returns_empty_list(alpine_fixture: dict) -> None:
    """A query with no plausible match returns an empty list, not an error."""
    assert resolvers.search_places("Aspen") == []


@pytest.mark.django_db
def test_search_places_blank_query_returns_empty_list(alpine_fixture: dict) -> None:
    """A blank query short-circuits to an empty list without hitting the DB."""
    assert resolvers.search_places("   ") == []


@pytest.mark.django_db
def test_search_places_results_are_score_ordered(alpine_fixture: dict) -> None:
    """Results are returned in descending score order."""
    results = resolvers.search_places("Val")
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True)


@pytest.mark.django_db
def test_search_places_ambiguous_short_query_returns_multiple(
    alpine_fixture: dict,
) -> None:
    """A short, ambiguous query returns an acceptable multi-candidate list."""
    results = resolvers.search_places("Val")
    assert 1 < len(results) <= 10


@pytest.mark.django_db
def test_search_places_reflects_a_newly_added_resort(alpine_fixture: dict) -> None:
    """The cached candidate pool picks up a resort added after the first search.

    Exercises the fingerprinted cache-key invalidation strategy in
    ``resolvers._pool_cache_key`` — a plain TTL-only cache would still
    serve the stale pool here.
    """
    assert resolvers.search_places("Sinnladen") == []
    ResortFactory.create(name="Sinnladen", region=alpine_fixture["bas_valais"])
    results = resolvers.search_places("Sinnladen")
    assert results
    assert results[0]["region_id"] == alpine_fixture["bas_valais"].region_id


@pytest.mark.django_db
def test_search_places_ties_broken_by_kind_priority() -> None:
    """Equal-scoring hits rank micro region ahead of resort."""
    major = MajorRegionFactory.create(prefix="CH-9", country="CH")
    sub = SubRegionFactory.create(prefix="CH-91", major=major)
    micro_hit = MicroRegionFactory.create(region_id="CH-9101", name="Alpha")
    resort_region = MicroRegionFactory.create(region_id="CH-9102", subregion=sub)
    ResortFactory.create(name="Alpha", region=resort_region)

    results = resolvers.search_places("Alpha")
    assert results[0]["kind"] == "micro"
    assert results[0]["region_id"] == micro_hit.region_id


# ---------------------------------------------------------------------------
# search_places — alpine-name misspelling table (SNOW-391 plan)
# ---------------------------------------------------------------------------

# Each row: (query, fixture_key_for_expected_region, pytest id, rationale).
_MISSPELLING_CASES = [
    ("Val d'Isere", "bas_valais", "accent-stripped", "ASCII-fold"),
    (
        "Val dIsere",
        "bas_valais",
        "accent-stripped-no-apostrophe",
        "apostrophe stripped",
    ),
    ("Zurs", "zurs", "umlaut-stripped", "NFKD"),
    ("Zürs", "zurs", "umlaut-supplied", "exact after normalise"),
    ("Wallis", "bas_valais", "german-name-variant", "name_native indexed"),
    ("Valais", "bas_valais", "english-name-variant", "name_en indexed"),
    ("VERBIER", "bas_valais", "case-upper", "lowercased"),
    ("verbier", "bas_valais", "case-lower-typo", "lowercased"),
    ("Verbie", "bas_valais", "single-missing-letter", "WRatio >= 70"),
    ("Zermat", "zermatt", "single-wrong-letter", "WRatio >= 70"),
    # Observed score ~76.9 (fuzz.WRatio("zremat", "zermatt")) at rapidfuzz
    # 3.14.5 — a future rapidfuzz version bump that shifts this below the
    # 70 cutoff should fail this test with a clear signal.
    ("Zremat", "zermatt", "transposed-letter", "WRatio ~76.9 observed"),
    ("St Anton", "st_anton", "st-vs-st-period", "punctuation stripped"),
    ("Sankt Anton", "st_anton", "sankt-variant", "sankt -> saint token"),
    ("Val-Thorens", "val_thorens", "hyphen-vs-space", "hyphen -> space"),
    ("Val  Thorens", "val_thorens", "collapsed-whitespace", "whitespace collapsed"),
    # Observed score 90.0 (fuzz.WRatio("verbier ski resort", "verbier")) —
    # a partial/token-ratio match against the plain resort name.
    (
        "Verbier ski resort",
        "bas_valais",
        "noise-word",
        "WRatio partial-token score ~90.0 observed",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("query", "expected_fixture_key"),
    [(c[0], c[1]) for c in _MISSPELLING_CASES],
    ids=[c[2] for c in _MISSPELLING_CASES],
)
def test_search_places_misspelling_table(
    alpine_fixture: dict, query: str, expected_fixture_key: str
) -> None:
    """The top hit for every misspelling-table query is the expected region."""
    expected_region_id = alpine_fixture[expected_fixture_key].region_id
    results = resolvers.search_places(query)
    assert results, f"expected at least one hit for {query!r}"
    assert results[0]["region_id"] == expected_region_id


# ---------------------------------------------------------------------------
# search_places — RegionAlias integration (SNOW-409)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_search_places_resolves_a_curated_alias(alpine_fixture: dict) -> None:
    """A query matching a curated alias resolves to the aliased region."""
    RegionAliasFactory.create(region=alpine_fixture["bas_valais"], alias_text="Sitten")
    results = resolvers.search_places("Sitten")
    assert results
    assert results[0]["region_id"] == alpine_fixture["bas_valais"].region_id
    assert results[0]["kind"] == "micro"


@pytest.mark.django_db
def test_search_places_dedups_alias_against_canonical_name(
    alpine_fixture: dict,
) -> None:
    """A query matching both an alias and the canonical name yields one hit.

    The dedup key is ``(kind, region_id)``; the alias row shares both with
    its region's canonical ``MicroRegion`` row, so a query that scores
    both should still return a single result for that region.
    """
    region = alpine_fixture["bas_valais"]
    RegionAliasFactory.create(region=region, alias_text=region.name)
    results = resolvers.search_places(region.name)
    matches = [
        r
        for r in results
        if r["region_id"] == region.region_id and r["kind"] == "micro"
    ]
    assert len(matches) == 1


@pytest.mark.django_db
def test_search_places_exact_region_id_returns_canonical_name_not_alias(
    alpine_fixture: dict,
) -> None:
    """An exact region_id query still returns the canonical name.

    The RegionAlias loop runs after the MicroRegion loop in
    ``_build_candidate_pool``, so ``_match_exact_region_id`` — which
    returns the first ``kind == "micro"`` row matching the id — finds the
    canonical row before the alias row.
    """
    region = alpine_fixture["bas_valais"]
    RegionAliasFactory.create(region=region, alias_text="Sitten")
    results = resolvers.search_places(region.region_id)
    assert len(results) == 1
    assert results[0]["name"] == region.name


@pytest.mark.django_db
def test_search_places_reflects_a_newly_added_alias(alpine_fixture: dict) -> None:
    """The cached candidate pool picks up an alias added after the first search.

    Exercises the ``RegionAlias`` term added to ``resolvers._pool_cache_key``
    — a plain TTL-only cache would still serve the stale pool here.
    """
    assert resolvers.search_places("Sitten") == []
    RegionAliasFactory.create(region=alpine_fixture["bas_valais"], alias_text="Sitten")
    results = resolvers.search_places("Sitten")
    assert results
    assert results[0]["region_id"] == alpine_fixture["bas_valais"].region_id


@pytest.mark.django_db
def test_search_places_reflects_an_edited_alias(alpine_fixture: dict) -> None:
    """Editing an alias's text changes the cache key and is picked up.

    Exercises the ``updated_at`` fingerprint specifically for an *edit*
    (not just a create) — ``RegionAlias.save()`` bumps ``updated_at`` via
    ``auto_now``, which changes ``_pool_cache_key``'s fingerprint.
    """
    alias = RegionAliasFactory.create(
        region=alpine_fixture["bas_valais"], alias_text="Original"
    )
    assert resolvers.search_places("Original")

    alias.alias_text = "Coire"
    alias.save()

    assert resolvers.search_places("Original") == []
    results = resolvers.search_places("Coire")
    assert results
    assert results[0]["region_id"] == alpine_fixture["bas_valais"].region_id


# ---------------------------------------------------------------------------
# regions_for_scope
# ---------------------------------------------------------------------------


@pytest.fixture
def scope_fixture() -> dict[str, Any]:
    """Build a small CH + AT region tree for regions_for_scope tests.

    CH-4 (Valais) has two MicroRegion children; CH-5 has one; AT-07 has
    one — enough to prove country scoping excludes AT and major-region
    scoping excludes CH-5.
    """
    valais = MajorRegionFactory.create(prefix="CH-4", country="CH")
    valais_sub = SubRegionFactory.create(prefix="CH-41", major=valais)
    verbier = MicroRegionFactory.create(
        region_id="CH-4115", name="Verbier", subregion=valais_sub
    )
    zermatt = MicroRegionFactory.create(
        region_id="CH-4116", name="Zermatt", subregion=valais_sub
    )
    chur_major = MajorRegionFactory.create(prefix="CH-5", country="CH")
    chur_sub = SubRegionFactory.create(prefix="CH-52", major=chur_major)
    chur = MicroRegionFactory.create(
        region_id="CH-5210", name="Chur", subregion=chur_sub
    )

    at_major = MajorRegionFactory.create(prefix="AT-07", country="AT")
    at_sub = SubRegionFactory.create(prefix="AT-07-19", major=at_major)
    st_anton = MicroRegionFactory.create(
        region_id="AT-07-19", name="St. Anton", subregion=at_sub
    )
    # SNOW-1793: only a region some bulletin has named is in scope.
    for covered in (verbier, zermatt, chur, st_anton):
        RegionDayRatingFactory.create(region=covered)
    return {
        "verbier": verbier,
        "zermatt": zermatt,
        "chur": chur,
        "st_anton": st_anton,
    }


@pytest.mark.django_db
def test_regions_for_scope_filters_by_country(scope_fixture: dict[str, Any]) -> None:
    """country='CH' returns only the CH regions, not AT."""
    result = resolvers.regions_for_scope("CH", None)
    assert {r.region_id for r in result} == {"CH-4115", "CH-4116", "CH-5210"}


@pytest.mark.django_db
def test_regions_for_scope_country_is_case_insensitive(
    scope_fixture: dict[str, Any],
) -> None:
    """country matching is case-insensitive."""
    result = resolvers.regions_for_scope("ch", None)
    assert {r.region_id for r in result} == {"CH-4115", "CH-4116", "CH-5210"}


@pytest.mark.django_db
def test_regions_for_scope_filters_by_major_region_prefix(
    scope_fixture: dict[str, Any],
) -> None:
    """major_region_id='CH-4' scopes to only that major region's children."""
    result = resolvers.regions_for_scope(None, "CH-4")
    assert {r.region_id for r in result} == {"CH-4115", "CH-4116"}


@pytest.mark.django_db
def test_regions_for_scope_major_region_is_case_insensitive(
    scope_fixture: dict[str, Any],
) -> None:
    """major_region_id matching is case-insensitive."""
    result = resolvers.regions_for_scope(None, "ch-4")
    assert {r.region_id for r in result} == {"CH-4115", "CH-4116"}


@pytest.mark.django_db
def test_regions_for_scope_both_supplied_raises_value_error(
    scope_fixture: dict[str, Any],
) -> None:
    """Supplying both country and major_region_id is invalid."""
    with pytest.raises(ValueError, match="Exactly one"):
        resolvers.regions_for_scope("CH", "CH-4")


def test_regions_for_scope_neither_supplied_raises_value_error() -> None:
    """Supplying neither country nor major_region_id is invalid."""
    with pytest.raises(ValueError, match="Exactly one"):
        resolvers.regions_for_scope(None, None)


@pytest.mark.django_db
def test_regions_for_scope_unknown_country_raises_value_error(
    scope_fixture: dict[str, Any],
) -> None:
    """An unrecognised ISO-2 country code raises ValueError."""
    with pytest.raises(ValueError, match="Unknown country"):
        resolvers.regions_for_scope("XX", None)


@pytest.mark.django_db
def test_regions_for_scope_unknown_major_region_raises_value_error(
    scope_fixture: dict[str, Any],
) -> None:
    """An unrecognised major_region_id raises ValueError."""
    with pytest.raises(ValueError, match="Unknown major_region_id"):
        resolvers.regions_for_scope(None, "CH-9999")


@pytest.mark.django_db
def test_regions_for_scope_leaves_out_a_region_never_rated(
    scope_fixture: dict[str, Any],
) -> None:
    """A region with no RegionDayRating on any date is not in scope (SNOW-1793)."""
    MicroRegionFactory.create(
        region_id="CH-4100",
        name="Valais parent",
        subregion=scope_fixture["verbier"].subregion,
    )

    for scoped in (
        resolvers.regions_for_scope("CH", None),
        resolvers.regions_for_scope(None, "CH-4"),
    ):
        assert "CH-4100" not in {r.region_id for r in scoped}


@pytest.mark.django_db
def test_regions_for_scope_known_major_region_with_no_covered_region_is_empty(
    scope_fixture: dict[str, Any],
) -> None:
    """A real major region whose regions were never rated is empty, not unknown."""
    major = MajorRegionFactory.create(prefix="CH-8", country="CH")
    sub = SubRegionFactory.create(prefix="CH-82", major=major)
    MicroRegionFactory.create(region_id="CH-8214", name="Jura", subregion=sub)

    assert resolvers.regions_for_scope(None, "CH-8") == []


@pytest.mark.django_db
def test_regions_for_scope_prefetches_major_region(
    scope_fixture: dict[str, Any], django_assert_num_queries: Any
) -> None:
    """Reading .subregion.major off every result issues no extra queries.

    regions_for_scope's whole point is one indexed lookup for a scope
    that can be up to 153 regions (AT) — select_related must cover the
    parent major region so downstream reads don't N+1.
    """
    with django_assert_num_queries(1):
        result = resolvers.regions_for_scope("CH", None)
        for region in result:
            assert region.subregion.major.country == "CH"


# ---------------------------------------------------------------------------
# Candidate-pool invalidation on delete (SNOW-552)
# ---------------------------------------------------------------------------


# Backdating below uses a queryset ``update()`` rather than ``save()`` so
# ``auto_now`` doesn't immediately undo it — the row becomes genuinely older
# than its siblings rather than merely appearing so.
_YESTERDAY = timedelta(days=1)


@pytest.mark.django_db
def test_deleting_a_non_newest_alias_invalidates_the_pool(
    alpine_fixture: dict,
) -> None:
    """SNOW-552: a delete that doesn't move max(updated_at) still busts the key.

    The fingerprint used to be ``Max("updated_at")`` alone, so deleting a
    row that was not the newest left the aggregate — and the cache key —
    identical, and the stale pre-deletion pool kept being served for up to
    ``_POOL_TTL`` (one hour). The row count closes that gap.
    """
    region = alpine_fixture["bas_valais"]
    stale = RegionAliasFactory.create(region=region, alias_text="Sitten")
    RegionAlias.objects.filter(pk=stale.pk).update(
        updated_at=timezone.now() - _YESTERDAY
    )
    RegionAliasFactory.create(region=region, alias_text="Coire")

    key_before = resolvers._pool_cache_key()
    newest_before = RegionAlias.objects.aggregate(latest=Max("updated_at"))["latest"]
    assert resolvers.search_places("Sitten"), "precondition: the alias is findable"

    stale.delete()

    # The bug this covers only exists because the timestamp doesn't move.
    newest_after = RegionAlias.objects.aggregate(latest=Max("updated_at"))["latest"]
    assert newest_after == newest_before, "test no longer targets the reported bug"

    assert resolvers._pool_cache_key() != key_before
    assert resolvers.search_places("Sitten") == []


@pytest.mark.django_db
def test_deleting_a_non_newest_resort_invalidates_the_pool(
    alpine_fixture: dict,
) -> None:
    """The same guarantee for the Resort table."""
    region = alpine_fixture["bas_valais"]
    stale = ResortFactory.create(name="Sinnladen", region=region)
    Resort.objects.filter(pk=stale.pk).update(updated_at=timezone.now() - _YESTERDAY)
    ResortFactory.create(name="Zweitladen", region=region)

    key_before = resolvers._pool_cache_key()
    assert resolvers.search_places("Sinnladen"), "precondition: the resort is findable"

    stale.delete()

    assert resolvers._pool_cache_key() != key_before
    assert resolvers.search_places("Sinnladen") == []


@pytest.mark.django_db
def test_pool_cache_key_is_stable_when_nothing_changes(
    alpine_fixture: dict,
) -> None:
    """The key must only move on real change — otherwise the cache is useless."""
    RegionAliasFactory.create(region=alpine_fixture["bas_valais"], alias_text="Sitten")
    assert resolvers._pool_cache_key() == resolvers._pool_cache_key()


@pytest.mark.django_db
class TestFindPlacesNearReadsCentroidLocations:
    """find_places_near measures from ``centre_point()``.

    The radius search is the reader most exposed to a null centre: without
    a guard a region with no anchor would raise and empty the whole result
    set rather than simply not being ranked.
    """

    def _region(self, **kwargs: Any) -> Any:
        """Create a CH micro-region under its own major region."""
        major = MajorRegionFactory.create(prefix="CH-4", country="CH")
        subregion = SubRegionFactory.create(major=major)
        return MicroRegionFactory.create(subregion=subregion, **kwargs)

    def test_finds_a_region_by_its_centroid_location(self) -> None:
        """A region anchored to a centroid Location is ranked by that point."""
        location = LocationFactory.create(anonymous=True, latitude=46.1, longitude=7.2)
        region = self._region(centroid_location=location, centre=None)

        hits = resolvers.find_places_near(46.1, 7.2, radius_km=10, limit=5)

        assert [hit["region_id"] for hit in hits] == [region.region_id]

    def test_a_region_with_no_centre_is_skipped_not_fatal(self) -> None:
        """One unanchored region must not empty the result set.

        Before the centroid backfill runs, a partially seeded environment
        has regions with neither anchor. Raising there would take every
        other region's hit down with it.
        """
        location = LocationFactory.create(anonymous=True, latitude=46.1, longitude=7.2)
        found = self._region(centroid_location=location, centre=None)
        self._region(centroid_location=None, centre=None)

        hits = resolvers.find_places_near(46.1, 7.2, radius_km=10, limit=5)

        assert [hit["region_id"] for hit in hits] == [found.region_id]

    def test_a_region_outside_the_radius_is_excluded(self) -> None:
        """The radius bound still applies through the new reader."""
        far = LocationFactory.create(anonymous=True, latitude=60.0, longitude=20.0)
        self._region(centroid_location=far, centre=None)

        hits = resolvers.find_places_near(46.1, 7.2, radius_km=10, limit=5)

        assert hits == []

    def test_the_centroid_location_wins_over_the_legacy_column(self) -> None:
        """A stale ``centre`` must not decide the distance."""
        location = LocationFactory.create(anonymous=True, latitude=46.1, longitude=7.2)
        region = self._region(
            centroid_location=location,
            # If this were still read the region would be ~14,000 km away
            # and would fall outside the radius entirely.
            centre={"lon": 170.0, "lat": -80.0},
        )

        hits = resolvers.find_places_near(46.1, 7.2, radius_km=10, limit=5)

        assert [hit["region_id"] for hit in hits] == [region.region_id]


@pytest.mark.django_db
def test_search_places_leaves_out_a_retired_resort() -> None:
    """SNOW-1404: a retired resort drops out of search, cache and all."""
    resort = ResortFactory.create(name="Ovronnaz")
    assert [hit["name"] for hit in resolvers.search_places("Ovronnaz")] == ["Ovronnaz"]

    resort.retired_at = timezone.now()
    resort.retired_reason = "CLOSED"
    resort.save()

    assert resolvers.search_places("Ovronnaz") == []


# ---------------------------------------------------------------------------
# resolve_place / lead_point (SNOW-1794)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestResolvePlace:
    """A resort by name, a public point by short_id, never a private pin."""

    def test_a_name_finds_the_best_resort(self, alpine_fixture: dict) -> None:
        """A resort name, even misspelled, is that resort and no exact point."""
        place = resolvers.resolve_place("Verbeir")
        assert place.resort is not None
        assert place.resort.name == "Verbier"
        assert place.location is None
        assert place.name == "Verbier"
        assert place.country == "CH"
        assert place.url.endswith(place.resort.get_absolute_url())

    def test_a_short_id_a_resort_stands_at_is_that_point_and_resort(self) -> None:
        """A resort's pin: the exact point, and the resort it stands for."""
        resort = ResortFactory.create(name="Nendaz", geocoded=True)
        assert resort.location is not None
        place = resolvers.resolve_place(str(resort.location.short_id))
        assert place.location == resort.location
        assert place.resort == resort
        assert place.name == "Nendaz"
        assert place.coordinates == (46.1, 7.4)

    def test_a_short_id_elsewhere_is_that_point(self) -> None:
        """A listed place is public: the point alone, named for itself."""
        point = LocationFactory.create(name="Champex", place=True)
        place = resolvers.resolve_place(point.short_id)
        assert (place.location, place.resort, place.name) == (point, None, "Champex")
        assert place.url.endswith(point.get_absolute_url())
        assert str(place) == f"Champex ({point.short_id})"

    def test_a_private_pin_is_refused(self) -> None:
        """A point only a favourite reaches is not public: nothing matches."""
        private = LocationFactory.create(name="", kind="")
        with pytest.raises(resolvers.PlaceNotFound, match="No resort or location"):
            resolvers.resolve_place(private.short_id)

    def test_a_region_only_match_points_to_list_locations(
        self, alpine_fixture: dict
    ) -> None:
        """A region with no resort hit names list_locations_in_region."""
        with pytest.raises(resolvers.PlaceNotFound) as caught:
            resolvers.resolve_place("Bas-Valais")
        assert "list_locations_in_region" in str(caught.value)
        assert "CH-4115" in str(caught.value)

    def test_a_weak_resort_beside_an_exact_region_is_not_taken(self) -> None:
        """ "Valais" is a region: the resort Vals, a weaker hit, never answers."""
        major = MajorRegionFactory.create(
            prefix="CH-4", country="CH", name_en="Valais", name_native="Wallis"
        )
        sub = SubRegionFactory.create(prefix="CH-41", major=major)
        MicroRegionFactory.create(region_id="CH-4115", name="Bas", subregion=sub)
        ResortFactory.create(name="Vals")
        hits = resolvers.search_places("Valais")
        assert hits[0]["kind"] != "resort"
        assert any(hit["name"] == "Vals" for hit in hits)
        with pytest.raises(resolvers.PlaceNotFound, match="matches the region"):
            resolvers.resolve_place("Valais")

    def test_a_nonsense_query_is_refused(self) -> None:
        """A weak match on a resort alone is not found, not that resort."""
        ResortFactory.create(name="Sils-Maria")
        with pytest.raises(resolvers.PlaceNotFound, match="No resort or location"):
            resolvers.resolve_place("Narnia")

    def test_an_exact_name_wins_over_another_resorts_alternative_name(
        self,
    ) -> None:
        """ "Samnaun" is Samnaun, not the resort that lists it as name_alt."""
        region = MicroRegionFactory.create()
        ResortFactory.create(name="Ischgl", name_alt="Samnaun", region=region)
        samnaun = ResortFactory.create(name="Samnaun", region=region)
        assert resolvers.resolve_place("Samnaun").resort == samnaun

    def test_an_alternative_name_still_resolves(self) -> None:
        """With no resort of that name, name_alt finds it."""
        resort = ResortFactory.create(name="Saas-Fee", name_alt="Saas Fee Allalin")
        assert resolvers.resolve_place("Saas Fee Allalin").resort == resort

    def test_an_unknown_place(self, alpine_fixture: dict) -> None:
        """Nothing matches: say so."""
        with pytest.raises(resolvers.PlaceNotFound, match="No resort"):
            resolvers.resolve_place("Qwxzpt")


@pytest.mark.parametrize(
    ("points", "index"),
    [
        # The highest point in 2,000–3,000 m, upper-case roles as stored.
        ([("BASE", 1500), ("MID", 2400), ("TOP", 3300)], 1),
        ([("BASE", 1500), ("MID", 2200), ("TOP", 2900)], 2),
        # None in the band: Top.
        ([("BASE", 1200), ("MID", 1800), ("TOP", 3300)], 2),
        # No Top: the highest.
        ([("BASE", 1200), ("MID", 1800)], 1),
        ([("BASE", None)], 0),
        ([], 0),
    ],
)
def test_lead_point_is_the_resort_pages_rule(
    points: list[tuple[str, int | None]], index: int
) -> None:
    """SNOW-1794: one point, chosen as the snow week chooses it."""
    assert resolvers.lead_point(points) == index
