"""
tests/map/test_region_sheet.py — the phone region sheet's body
(apps.map.region_sheet.region_sheet_partial, SNOW-1098).

Covers:
  - The guards: a plain GET is a 400 (require_htmx), an unknown region a
    404, a malformed ``?d=`` a 400.
  - PEEK: the region's name, the danger tile and level, the search row's
    flag-and-code badge and area name (not the date), the two proxy
    controls and the ×, inside the ``data-sheet-peek`` header.
  - The detents: the body narrows none, so all three on every day — a
    day with no bulletin still has "On the ground" and the resorts to
    reach (``data-sheet-detents``, read by static/js/map_sheet.js).
  - SNOW-979: the "Sync with map terrain" switch (SNOW-1377; it was
    "Highlight problem terrain") below the bulletin and its key, for
    every reader — only for a region inside the terrain tiles,
    with the tiles configured, on a day with a bulletin. Since SNOW-1194
    the rules come from /api/problem-terrain/ (tests/public/
    test_problem_terrain.py), not the body.
  - SNOW-1291: "On the ground" — signed out, a sign-in link; signed in,
    the button static/js/report.js opens; each row keyed by submission.
  - SNOW-1480: the reader's own report says "You", to its author only,
    and a body that says it is sent ``no-store``.
  - TERRAIN MODE (SNOW-1422): the sheet no longer opens in Terrain, so
    the "Select a date…" panel and the ``data-dated`` marks SNOW-1394 gave
    it are gone.
  - HALF and FULL: the breadcrumb, then the bulletin page's own body for
    the day (SNOW-1164) — the same sections the page renders, without the
    page's chrome or its superuser debug block — and the region's resorts
    linked to their pages. No link on to the bulletin: the sheet is it.
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.models import Account
from apps.bulletins.models import RegionDayRating
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.ingest.public import derived_of
from apps.regions.models import Resort
from tests.factories import (
    BulletinFactory,
    FieldObservationFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    UserFactory,
)
from tests.sheet_bands import band_testids, sheet_bands


def _url(region_id: str, day: str | None = None) -> str:
    """Build the region sheet URL, with an optional ``?d=``."""
    url = reverse("public:region_sheet_partial", kwargs={"region_id": region_id})
    return f"{url}?d={day}" if day else url


def _get(client: Client, url: str) -> Any:
    """GET as HTMX does."""
    return client.get(url, HTTP_HX_REQUEST="true")


def _render_model() -> dict[str, Any]:
    """A current-version render model carrying one dry wind-slab problem."""
    problem = {
        "problem_type": "wind_slab",
        "comment_html": "<p>Wind slab comment text.</p>",
        "aspects": ["N", "NE", "E"],
        "elevation": {"lower": "2200", "upper": None, "treeline": False},
        "time_period": "all_day",
        "core_zone_text": None,
        "danger_rating_value": "considerable",
    }
    return {
        "version": RENDER_MODEL_VERSION,
        "source": "slf",
        "danger": {
            "key": "considerable",
            "number": "3",
            "subdivision": None,
            "ratings": [],
        },
        "danger_patterns": [],
        "traits": [
            {
                "category": "dry",
                "time_period": "all_day",
                "title": "Dry avalanches",
                "geography": {"source": "problems"},
                "problems": [problem],
                "prose": None,
                "danger_level": 3,
            }
        ],
        "metadata": {
            "publication_time": "2026-03-15T06:00:00+00:00",
            "valid_from": "2026-03-15T06:00:00+00:00",
            "valid_until": "2026-03-15T15:00:00+00:00",
            "next_update": "2026-03-15T15:00:00+00:00",
            "unscheduled": False,
            "lang": "en",
        },
        "prose": {
            "snowpack_structure": None,
            "weather_review": None,
            "weather_forecast": None,
            "tendency": [],
            "avalanche_activity": {"highlights": "", "comment": ""},
            "tendency_lead": None,
        },
    }


def _peek(content: str) -> str:
    """Return the header: from ``data-sheet-peek`` to the end of its name.

    The name sits under the row the × closes (2026-11-26), with nothing
    under it since the breadcrumb gave way to the flag (27 Nov 2026).
    """
    start = content.index("data-sheet-peek")
    name = content.index('data-region-sheet-slot="name"', start)
    return content[start : content.index("</h2>", name)]


def _section_days(content: str) -> list[str]:
    """Return each dated eyebrow's day tag (``section-day``), as markup."""
    return re.findall(r'<span[^>]*data-testid="section-day"[^>]*>[^<]*</span>', content)


def _text(markup: str) -> str:
    """Return ``markup``'s text, tags dropped and whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", markup).split())


def _rated_today(region: Any) -> None:
    """Give ``region`` today's rating and a bulletin valid all of today."""
    _rated_on(region, timezone.localdate())


def _rated_on(region: Any, day: datetime.date) -> None:
    """Give ``region`` a rating and a bulletin valid all of ``day``."""
    RegionDayRatingFactory.create(region=region, date=day, max_rating="considerable")
    start = datetime.datetime.combine(day, datetime.time.min, tzinfo=datetime.UTC)
    bulletin = BulletinFactory.create(
        issued_at=start,
        valid_from=start,
        valid_to=start + datetime.timedelta(days=1),
        render_model=_render_model(),
        render_model_version=RENDER_MODEL_VERSION,
    )
    RegionBulletinFactory.create(bulletin=bulletin, region=region)


def _give_zone(region: Any, level: float | None) -> None:
    """Give the region's bulletin a stored core zone at ``level`` (SNOW-1719).

    None is a bulletin with no zone, whose region is painted by its rules.
    """
    bulletin = region.bulletin_links.get().bulletin
    derived = {**derived_of(bulletin.render_model)}
    derived["core_zone"] = (
        None
        if level is None
        else {
            "level": level,
            "aspects": [7, 0, 1],
            "elevation": 2200,
            "above": True,
            "source": "bulletin",
        }
    )
    bulletin.render_model = {**bulletin.render_model, "derived": derived}
    bulletin.save()


@pytest.mark.django_db
class TestGuards:
    """The request guards."""

    def test_plain_get_is_rejected(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        assert client.get(_url(region.region_id.lower())).status_code == 400

    def test_unknown_region_is_404(self, client: Client) -> None:
        assert _get(client, _url("xx-9999")).status_code == 404

    def test_malformed_date_is_400(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        response = _get(client, _url(region.region_id.lower(), "not-a-date"))
        assert response.status_code == 400


@pytest.mark.django_db
class TestPeek:
    """What shows at peek: the header."""

    def test_header_names_the_region_and_its_level(self, client: Client) -> None:
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert "data-sheet-peek" in content
        assert "Martigny-Verbier" in content
        assert 'data-testid="region-sheet-rating"' in content
        assert 'data-level="considerable"' in content
        assert "Considerable" in content

    def test_the_kind_line_names_an_avalanche_region(self, client: Client) -> None:
        """Every map panel names its kind above its title (25 Oct 2026)."""
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        start = content.index('data-testid="sheet-kind"')
        assert "Avalanche region" in content[start : content.index("</p>", start)]

    def test_another_day_dates_the_bulletin_heading(self, client: Client) -> None:
        """Hugo, 29 Oct 2026: no "Data from" row, and no "Back to today" in
        the sheet — the bulletin's first heading names the day, in the info
        colours, and the date control is the way back.
        """
        region = MicroRegionFactory.create()
        _rated_on(region, datetime.date(2026, 2, 3))
        content = _get(
            client, _url(region.region_id.lower(), "2026-02-03")
        ).content.decode()
        assert 'data-testid="another-day-strip"' not in content
        assert "Data from" not in content
        assert "data-back-to-today" not in content
        (day,) = _section_days(content)
        assert "data-another-day" in day
        assert _text(day) == "Tue 3 Feb"

    def test_today_dates_the_bulletin_heading_quietly(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        (day,) = _section_days(content)
        assert "data-another-day" not in day
        assert _text(day) == "Today"

    def test_today_shows_no_strip(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="another-day-strip"' not in content

    def test_header_is_the_tile_and_the_name(self, client: Client) -> None:
        """Hugo, 21 Oct: no code, level or area squeezed under the name."""
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-meta"' not in content
        assert "search-result-badge" not in content
        assert "Data from" not in content

    def test_header_is_one_menu_and_a_close(self, client: Client) -> None:
        """SNOW-1524: Save, Download and Share in one "…", then the ×."""
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        peek = _peek(content)
        assert peek.count("data-overflow-menu") == 1
        assert 'id="region-sheet-actions"' in peek
        assert 'data-action="dismiss"' in peek
        menu = peek[peek.index('role="menu"') :]
        save_at = menu.index('data-region-sheet-proxy="map-region-pin-control"')
        download_at = menu.index('data-region-sheet-proxy="map-download-control"')
        share_at = menu.index("data-region-sheet-share")
        assert save_at < download_at < share_at
        # The × follows the menu.
        assert peek.index("data-overflow-menu") < peek.index('data-action="dismiss"')

    def test_no_separate_pin_or_download_roundels(self, client: Client) -> None:
        """The two roundels the header carried became the menu's items."""
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        for target in ("map-region-pin-control", "map-download-control"):
            proxy = re.search(
                rf'<button\b[^>]*data-region-sheet-proxy="{target}"[^>]*>', content
            )
            assert proxy is not None
            assert 'role="menuitem"' in proxy.group(0)
            assert "map-glass-roundel" not in proxy.group(0)

    def test_share_is_the_regions_evergreen_url(self, client: Client) -> None:
        """Hugo, 16 Nov 2026: the region's page, never a dated bulletin."""
        region = MicroRegionFactory.create()
        response = _get(client, _url(region.region_id.lower()))
        expected = f"{settings.SITE_BASE_URL.rstrip('/')}{region.get_absolute_url()}"
        assert response.context["share_url"] == expected
        assert f'data-share-url="{expected}"' in response.content.decode()

    def test_share_is_the_same_on_a_past_day(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        _rated_on(region, datetime.date(2026, 2, 3))
        response = _get(client, _url(region.region_id.lower(), "2026-02-03"))
        expected = f"{settings.SITE_BASE_URL.rstrip('/')}{region.get_absolute_url()}"
        assert response.context["share_url"] == expected
        assert "2026-02-03" not in response.context["share_url"]

    def test_mid_is_the_bulletins_top(self, client: Client) -> None:
        """SNOW-1524: the region's mid marks nothing — it is the bulletin's
        top, up to half the screen (map_sheet.js's cap).
        """
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert "data-sheet-half" not in content

    def test_header_has_the_shared_anatomy(self, client: Client) -> None:
        """SNOW-1524: tile, kind label, flag and the menu on one row; then the name."""
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        _rated_today(region)
        peek = _peek(_get(client, _url(region.region_id.lower())).content.decode())
        tile_at = peek.index("danger-tile")
        kind_at = peek.index('data-testid="sheet-kind"')
        flag_at = peek.index('data-testid="sheet-flag"')
        menu_at = peek.index("data-overflow-menu")
        name_at = peek.index("<h2")
        assert tile_at < kind_at < flag_at < menu_at < name_at
        assert "Martigny-Verbier" in _text(peek[name_at:])

    def test_an_unrated_day_has_no_tile(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-rating"' not in content
        assert 'data-level="no_rating"' in content

    def test_a_region_no_provider_rates_says_not_forecast(self, client: Client) -> None:
        """SNOW-1196: its "–" must not read as a day without a bulletin."""
        cache.clear()  # covered_region_ids() is cached across tests.
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-not-forecast"' in content
        assert "Not forecast" in content
        # 27 Nov 2026: beside the name, in the name's row, not a line under it.
        name = content.index('data-region-sheet-slot="name"')
        chip = content.index('data-testid="region-sheet-not-forecast"')
        assert content.index("</h2>", name) < chip
        assert "<p" not in content[content.index("</h2>", name) : chip]

    def test_a_covered_region_on_an_unrated_day_does_not(self, client: Client) -> None:
        cache.clear()
        region = MicroRegionFactory.create()
        RegionDayRatingFactory.create(
            region=region,
            date=timezone.localdate() - datetime.timedelta(days=3),
            max_rating="low",
        )
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-not-forecast"' not in content


@pytest.mark.django_db
class TestDetents:
    """All three detents on every day; FULL fits the content (map_sheet.js)."""

    def test_rated_day_narrows_nothing(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert "data-sheet-detents" not in content

    def test_unrated_day_can_still_reach_full(self, client: Client) -> None:
        """Hugo, 29 Oct: with no bulletin the resorts sat below a half-only
        sheet, out of reach. FULL fits the content, so nothing is lost by
        offering it on a short body.
        """
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert "data-sheet-detents" not in content


@pytest.mark.django_db
class TestHalf:
    """What half adds: where it is, the problems, the resorts."""

    def test_the_body_is_the_bulletin_pages_body(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        _rated_today(region)
        sheet = _get(client, _url(region.region_id.lower())).content.decode()
        page = client.get(region.get_absolute_url()).content.decode()
        assert 'data-testid="region-sheet-bulletin"' in sheet
        for testid in (
            "panel-title-level",
            "avalanche-problems-heading",
            "metadata-strip",
        ):
            assert f'data-testid="{testid}"' in sheet
            assert f'data-testid="{testid}"' in page
        assert "Wind slab comment text." in sheet

    def test_the_body_leaves_the_pages_chrome_behind(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="bulletin-map-link"' not in content
        assert "Open bulletin for" not in content

    def test_superuser_debug_stays_on_the_page(
        self, client: Client, django_user_model: Any
    ) -> None:
        region = MicroRegionFactory.create()
        _rated_today(region)
        admin = django_user_model.objects.create_superuser("root", "r@example.com", "x")
        client.force_login(admin)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="superuser-debug"' not in content

    def test_no_bulletin_means_no_body_sections(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="avalanche-problems-heading"' not in content

    def test_resorts_link_to_their_pages(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(
            region=region, name="Verbier", kind=Resort.Kind.RESORT
        )
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-resorts"' in content
        assert f'href="{resort.get_absolute_url()}"' in content

    def test_each_resort_is_a_row_that_opens_its_panel(self, client: Client) -> None:
        """Hugo, 25 Oct 2026: a region lists its resorts as rows, round tiles."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(
            region=region, name="Verbier", kind=Resort.Kind.RESORT, num_lifts=34
        )
        content = _get(client, _url(region.region_id.lower())).content.decode()
        start = content.index('data-testid="region-sheet-resorts"')
        section = content[start : content.index("</section>", start)]
        assert 'data-panel-open="resort"' in section
        assert f'data-panel-id="{resort.slug}"' in section
        assert f'data-resort-slug="{resort.slug}"' in section
        assert 'data-testid="resort-tile"' in section
        assert "34 lifts" in section

    def test_the_body_carries_its_panel_key(self, client: Client) -> None:
        """The back pill names the panel a row was followed from."""
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert f'data-panel-key="region:{region.region_id}"' in content
        assert 'data-panel-label="Martigny-Verbier"' in content

    def test_the_flag_names_the_country(self, client: Client) -> None:
        """27 Nov 2026: the flag says the country, to the eye and the ear."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        peek = _peek(_get(client, _url(region.region_id.lower())).content.decode())
        flag = re.search(
            r'<svg\b[^>]*data-testid="sheet-flag"[^>]*>(.*?)</svg>', peek, re.S
        )
        assert flag is not None
        assert 'aria-label="Switzerland"' in flag.group(0)
        assert 'href="#flag-ch"' in flag.group(1)

    def test_nothing_sits_under_the_name(self, client: Client) -> None:
        """27 Nov 2026 (Hugo: "do we need that line?"): no breadcrumb."""
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert "region-sheet-breadcrumb" not in content
        peek = content[content.index("data-sheet-peek") :]
        peek = peek[: peek.index('data-testid="section-day"')]
        assert region.subregion.name_en not in _text(peek)


@pytest.mark.django_db
class TestNoBulletin:
    """A day with no bulletin says so, in the body's own words."""

    def test_unrated_day_says_no_bulletin(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert (
            "No bulletin available" in content
            or "Avalanche data is not published" in content
        )

    def test_dated_request_shows_that_day(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        day = datetime.date(2026, 2, 3)
        RegionDayRatingFactory.create(region=region, date=day, max_rating="moderate")
        response = _get(client, _url(region.region_id.lower(), day.isoformat()))
        assert response.context["page_date"] == day


@pytest.mark.django_db
class TestMapPage:
    """The map page carries the sheet, its script and the endpoint."""

    def test_map_renders_the_region_sheet_with_detents(self, client: Client) -> None:
        content = client.get(reverse("public:map")).content.decode()
        assert 'id="region-sheet"' in content
        assert 'data-detents="peek,half,full"' in content
        # SNOW-1524: every object sheet opens at half.
        sheet = re.search(r'<[^>]*id="region-sheet"[^>]*>', content)
        assert sheet is not None
        assert 'data-detent-initial="half"' in sheet.group(0)
        assert "js/map_region_sheet.js" in content
        assert 'data-region-sheet-url="/partials/region-sheet/XX-0000/"' in content

    def test_map_carries_the_blank_peek_for_the_page_to_fill(
        self, client: Client
    ) -> None:
        content = client.get(reverse("public:map")).content.decode()
        match = re.search(
            r'<template id="region-sheet-peek-template">(.*?)</template>', content, re.S
        )
        assert match, "the map has no blank peek row"
        row = match.group(1)
        assert "data-sheet-peek" in row
        for slot in ("rating", "name"):
            assert f'data-region-sheet-slot="{slot}"' in row
        assert 'data-region-sheet-proxy="map-region-pin-control"' in row
        # SNOW-1524: no body yet, so no link — Share waits for it, disabled.
        share = re.search(r"<button\b[^>]*data-region-sheet-share[^>]*>", row)
        assert share is not None
        assert "disabled" in share.group(0)
        assert "data-share-url" not in share.group(0)
        # No day to fill: the body's dated headings name it (29 Oct 2026).
        assert "data-sheet-date-day" not in row
        # All four flags, hidden, for map_region_sheet.js to pick from by the
        # region id (27 Nov 2026); no line under the name to hold a place for.
        for code in ("ch", "at", "fr", "it"):
            flag = re.search(rf'<svg\b[^>]*data-region-sheet-flag="{code}"[^>]*>', row)
            assert flag is not None, code
            assert "hidden" in flag.group(0)
        assert "region-sheet-breadcrumb" not in row
        # One root element: map_region_sheet.js clones only the first.
        assert len(re.findall(r"^<div>", row.strip(), re.M)) == 1


@pytest.mark.django_db
class TestCaching:
    """A body is privately cacheable: a day for a past day, ten minutes otherwise."""

    def _cache_control(self, client: Client, day: str | None) -> str:
        region = MicroRegionFactory.create()
        response = _get(client, _url(region.region_id.lower(), day))
        assert response.status_code == 200
        return str(response["Cache-Control"])

    def test_a_past_day_keeps_for_a_day(self, client: Client) -> None:
        yesterday = (timezone.localdate() - datetime.timedelta(days=1)).isoformat()
        header = self._cache_control(client, yesterday)
        assert "private" in header
        assert "max-age=86400" in header

    def test_today_keeps_for_ten_minutes(self, client: Client) -> None:
        header = self._cache_control(client, None)
        assert "private" in header
        assert "max-age=600" in header

    def test_a_forecast_day_keeps_for_ten_minutes(self, client: Client) -> None:
        tomorrow = (timezone.localdate() + datetime.timedelta(days=1)).isoformat()
        assert "max-age=600" in self._cache_control(client, tomorrow)


def _tag(content: str, testid: str) -> str:
    """Return the opening tag of the element carrying ``data-testid``."""
    start = content.rindex("<", 0, content.index(f'data-testid="{testid}"'))
    return content[start : content.index(">", start) + 1]


@pytest.mark.django_db
class TestTerrainMode:
    """SNOW-1422: the sheet does not open in Terrain, so it has no Terrain parts."""

    def test_the_terrain_panel_is_gone(self, client: Client, settings: Any) -> None:
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert "region-sheet-to-dated" not in content
        assert "data-map-mode-to-dated" not in content
        assert "data-terrain-only" not in content
        assert "data-dated" not in content
        assert "Select a date to view current weather" not in content

    def test_the_blank_peek_has_no_terrain_marks(self, client: Client) -> None:
        content = client.get(reverse("public:map")).content.decode()
        row = re.search(
            r'<template id="region-sheet-peek-template">(.*?)</template>', content, re.S
        )
        assert row
        assert "data-dated" not in row.group(1)
        assert "data-terrain-only" not in row.group(1)


_TILES = "https://tiles.example/terrain-class/v1/{z}/{x}/{y}.png"


@pytest.mark.django_db
class TestProblemTerrainSwitch:
    """SNOW-979: the "Highlight problem terrain" switch below the bulletin.

    SNOW-1377 took SNOW-1374's flag off, so every test here reads the sheet
    as an anonymous reader.
    """

    def test_rated_swiss_region_carries_the_switch_and_its_key(
        self, client: Client, settings: Any
    ) -> None:
        """The switch and this region's key; the rules come from the feed."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        _give_zone(region, None)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-terrain"' in content
        assert 'id="region-sheet-terrain-toggle"' in content
        # The layers menu's row's name: one state, one name (SNOW-1377).
        assert "Highlight problem terrain" in content
        assert "Sync with map terrain" not in content
        # SNOW-1194: the map paints every region from /api/problem-terrain/,
        # so the body no longer carries its own region's rules.
        assert "region-sheet-terrain-rules" not in content
        key = content[content.index("data-region-sheet-terrain-key") :]
        # SNOW-1769: one purple for described ground, whatever the level.
        assert "map-legend-swatch--terrain-slabs-high" in key
        assert "map-legend-swatch--terrain-slabs-elevated" not in key
        assert "Described in the bulletin" in _text(key)
        assert "Additional steep terrain (>30°)" not in _text(key)
        # No undecided rule, so no undecided swatch.
        assert "map-legend-swatch--terrain-undecided" not in key

    def test_switch_sits_below_the_bulletin(
        self, client: Client, settings: Any
    ) -> None:
        """Hugo, 23 Oct: the bulletin comes first, the switch after it."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert content.index('data-testid="region-sheet-terrain"') > content.index(
            'data-testid="region-sheet-bulletin"'
        )

    def test_key_renders_hidden_and_the_second_line_shown(
        self, client: Client, settings: Any
    ) -> None:
        """The script shows the key once it has read the switch's state.

        SNOW-1377: the switch's second line is fixed — "From zoom 12,
        Switzerland", the layers-menu row's — so it renders shown.
        """
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert re.search(r"data-region-sheet-terrain-key\s+hidden", content)
        strip = content[content.index('data-testid="region-sheet-terrain"') :]
        toggle = strip[: strip.index("data-region-sheet-terrain-key")]
        detail = re.search(r"<span[^>]*data-panel-overlay-toggle-detail[^>]*>", toggle)
        assert detail is not None
        assert "hidden" not in detail.group(0)
        assert "From zoom 11, Switzerland" in toggle
        # SNOW-1769: shown instead while the bulletin is off the map.
        reason = re.search(
            r"<span[^>]*data-panel-overlay-toggle-reason[^>]*>([^<]*)<", toggle
        )
        assert reason is not None
        assert "hidden" in reason.group(0)
        assert reason.group(1).strip() == "Needs the bulletin"
        assert "Zoom in on the map to see it" not in toggle

    def test_key_and_explainer_start_closed(
        self, client: Client, settings: Any
    ) -> None:
        """Hugo, 23 Oct: read once, so folded behind one question."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        _give_zone(region, None)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        details = re.search(
            r"<details[^>]*data-region-sheet-terrain-key[^>]*>", content
        )
        assert details is not None
        assert " open" not in details.group(0)
        body = content[details.end() :]
        summary = body[: body.index("</summary>")]
        assert "What is problem terrain?" in _text(summary)
        assert "Zoom in" not in summary
        inside = body[body.index("</summary>") : body.index("</details>")]
        assert "Described in the bulletin" in _text(inside)
        assert "Highlighted terrain is over 30°" in _text(inside)
        assert "How to read it" in inside

    @pytest.mark.parametrize(("level", "modelled"), [(3.0, True), (4.0, False)])
    def test_the_key_and_sentence_follow_the_paint(
        self, client: Client, settings: Any, level: float, modelled: bool
    ) -> None:
        """SNOW-1720: the model's pair where it rates the region, else one row."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        _give_zone(region, level)
        sheet = _get(client, _url(region.region_id.lower())).content.decode()
        sheet = sheet[sheet.index("data-region-sheet-terrain-key") :]
        notice = _get(client, _key_url(region.region_id.lower())).content.decode()
        for key in (sheet[: sheet.index("</details>")], notice):
            assert "map-legend-swatch--terrain-slabs-high" in key
            assert ("map-legend-swatch--terrain-slabs-elevated" in key) is modelled
            assert ("Described in the bulletin" in _text(key)) is not modelled
        assert ("a planning starting point, not a verdict" in _text(sheet)) is modelled
        assert ("matching the aspect and elevations" in _text(sheet)) is not modelled
        # SNOW-1728: the model colours gentle ground beside steep ground, so
        # only the rules' sentence may say the highlight is over 30°.
        beside = "Ground beside a steep slope is highlighted too."
        assert (beside in _text(sheet)) is modelled
        assert ("Highlighted terrain is over 30°" in _text(sheet)) is not modelled

    def test_no_switch_while_the_terrain_tiles_are_unconfigured(
        self, client: Client, settings: Any
    ) -> None:
        """The terrain filter's own gate."""
        settings.TERRAIN_CLASS_TILE_URL = ""
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-terrain"' not in content
        assert "region-sheet-terrain-rules" not in content

    def test_no_switch_outside_the_terrain_tiles(
        self, client: Client, settings: Any
    ) -> None:
        """A region outside Switzerland: a switch that paints nothing is a promise."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create(region_id="AT-07-01")
        region.subregion.major.country = "AT"
        region.subregion.major.save()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-terrain"' not in content

    def test_switch_on_a_day_whose_bulletin_describes_no_ground(
        self, client: Client, settings: Any
    ) -> None:
        """No rules is not no switch: steep ground is undescribed."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        bulletin = region.bulletin_links.get().bulletin
        bulletin.render_model = {**bulletin.render_model, "traits": []}
        bulletin.save()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-terrain"' in content
        key = content[content.index("data-region-sheet-terrain-key") :]
        assert "map-legend-swatch--terrain-considerable" not in key
        assert "Additional steep terrain (>30°)" not in _text(key)

    def test_no_switch_on_a_day_without_a_bulletin(
        self, client: Client, settings: Any
    ) -> None:
        """Nothing to describe, nothing to paint."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-terrain"' not in content


@pytest.mark.django_db
class TestProblemTerrainForEveryReader:
    """SNOW-1377: the flag is gone, so signed in or out, the switch renders."""

    @pytest.mark.parametrize("signed_in", [False, True])
    def test_every_reader_gets_the_switch(
        self, client: Client, settings: Any, signed_in: bool
    ) -> None:
        """Wherever the tiles cover the region, whoever is reading."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        if signed_in:
            client.force_login(UserFactory.create())
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="region-sheet-terrain"' in content
        assert "Highlight problem terrain" in content


@pytest.mark.django_db
class TestOnTheGround:
    """SNOW-1291: the sheet's "On the ground" section and its call to report."""

    def test_the_sheet_carries_both_calls_to_report(self, client: Client) -> None:
        """SNOW-1317: the body renders both forms; the map page picks one."""
        region = MicroRegionFactory.create()
        FieldObservationFactory.create(region=region, observed_at=timezone.now())
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="on-the-ground"' in content
        signed_in = _cta(content, "signed-in")
        assert 'data-action="open-report"' in signed_in
        assert "Add observation" in signed_in
        signed_out = _cta(content, "signed-out")
        assert "Sign in to add an observation" in signed_out
        assert reverse("accounts:sign_in") in signed_out
        # The sheet IS the map: no link back to it.
        assert "Add observation on the map" not in content

    def test_the_section_is_headed_observations(self, client: Client) -> None:
        """SNOW-1522: the section takes the map's one name for reports."""
        region = MicroRegionFactory.create()
        FieldObservationFactory.create(region=region, observed_at=timezone.now())
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert re.search(
            r'data-testid="on-the-ground-heading"\s*>Observations<', content
        )
        assert "On the ground" not in content

    def test_empty_today_is_one_row_with_short_calls(self, client: Client) -> None:
        """SNOW-1296: no reports is one row, not a sentence and a button."""
        region = MicroRegionFactory.create()
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert 'data-testid="on-the-ground-empty"' in content
        assert "No observations in 3 days" in content
        assert re.search(r">\s*Sign in\s*<", _cta(content, "signed-out"))
        assert re.search(r">\s*Add observation\s*<", _cta(content, "signed-in"))
        assert "Sign in to add an observation" not in content

    def test_a_report_row_carries_its_submission(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        report = FieldObservationFactory.create(
            region=region, observed_at=timezone.now()
        )
        content = _get(client, _url(region.region_id.lower())).content.decode()
        assert f'data-observation-submission="{report.submission}"' in content


@pytest.mark.django_db
class TestYourOwnReport:
    """SNOW-1480: the reader's own report says "You", to them alone."""

    MINE = 'data-testid="on-the-ground-mine"'

    def _url_with_report(self) -> tuple[str, Any]:
        """A region with one report today, and the report's author."""
        region = MicroRegionFactory.create()
        author = UserFactory.create()
        FieldObservationFactory.create(
            region=region, user=author, observed_at=timezone.now()
        )
        return _url(region.region_id.lower()), author

    def test_the_author_reads_you(self, client: Client) -> None:
        url, author = self._url_with_report()
        client.force_login(author)
        content = _get(client, url).content.decode()
        assert self.MINE in content
        assert re.search(r'on-the-ground-mine"\s*>\s*You\s*<', content)

    def test_another_reader_does_not(self, client: Client) -> None:
        url, _author = self._url_with_report()
        client.force_login(UserFactory.create())
        assert self.MINE not in _get(client, url).content.decode()

    def test_a_signed_out_reader_does_not(self, client: Client) -> None:
        url, _author = self._url_with_report()
        assert self.MINE not in _get(client, url).content.decode()

    def test_a_body_that_says_you_is_never_kept(self, client: Client) -> None:
        """The worker would serve it to whoever opens the map offline."""
        url, author = self._url_with_report()
        client.force_login(author)
        header = _get(client, url)["Cache-Control"]
        assert "no-store" in header
        assert "private" in header
        assert "max-age" not in header

    def test_a_body_without_you_stays_keepable(self, client: Client) -> None:
        url, _author = self._url_with_report()
        client.force_login(UserFactory.create())
        header = _get(client, url)["Cache-Control"]
        assert "no-store" not in header
        assert "max-age=600" in header


# SNOW-1317: one call to report's wrapper — the report button for a
# signed-in reader, the sign-in link for anyone else.
def _cta(body: str, reader: str) -> str:
    """Return the ``data-reader-cta="<reader>"`` wrapper in ``body``."""
    # Up to the call's closing tag, so a span inside the button cannot cut it.
    match = re.search(
        rf'<span\b[^>]*data-reader-cta="{reader}"[^>]*>.*?</(?:a|button)>',
        body,
        re.DOTALL,
    )
    assert match, f"no {reader} call to report"
    return match.group(0)


# The EAWS glossary popovers number their ids from a counter that runs on
# across renders (``g-lee-slope-1`` here, ``-5`` the next time), which says
# nothing about the reader.
_GLOSSARY_ID = re.compile(r"\b(g-[a-z0-9-]+?)-\d+\b")


def _comparable(body: str) -> str:
    """Return ``body`` with the glossary's run-on ids evened out."""
    return _GLOSSARY_ID.sub(r"\1-N", body)


@pytest.mark.django_db
class TestOfflineCopy:
    """SNOW-1312: an area download keeps this body unstamped, so the worker
    serves the copy it saved to whoever opens the sheet offline. That is
    sound only while the body carries nothing about the reader.

    Since SNOW-1317 it is byte-identical for every reader but the glossary
    popovers' run-on ids: "On the ground"'s call to report carries both its
    forms, and the map page's ``data-reader`` picks one. Anything about the
    reader reaching the body fails here. The one exception is the reader's
    own report, which says "You" and is never kept (SNOW-1480,
    ``TestYourOwnReport``); the report here is someone else's.
    """

    def _bodies(self, client: Client, django_user_model: Any) -> tuple[str, str]:
        """Render one region's sheet signed out, then signed in.

        The clock is frozen so the observation's relative time ("now",
        "a second ago") reads the same in both renders: without it the two
        requests could straddle a second and differ for no reason to do
        with the reader.
        """
        with freeze_time(timezone.now()):
            region = MicroRegionFactory.create()
            _rated_today(region)
            FieldObservationFactory.create(region=region, observed_at=timezone.now())
            url = _url(region.region_id.lower(), timezone.localdate().isoformat())
            anonymous = _get(client, url).content.decode()
            user = django_user_model.objects.create_user(
                "reader", "reader@example.com", first_name="Zebedee"
            )
            client.force_login(user)
            signed_in = _get(client, url).content.decode()
        return anonymous, signed_in

    def test_the_body_is_the_same_for_every_reader(
        self, client: Client, django_user_model: Any
    ) -> None:
        anonymous, signed_in = self._bodies(client, django_user_model)

        for body in (anonymous, signed_in):
            assert 'data-action="open-report"' in _cta(body, "signed-in")
            assert reverse("accounts:sign_in") in _cta(body, "signed-out")
        assert _comparable(anonymous) == _comparable(signed_in)

    def test_the_body_names_nothing_about_the_reader(
        self, client: Client, django_user_model: Any
    ) -> None:
        _anonymous, signed_in = self._bodies(client, django_user_model)

        for detail in ("reader@example.com", "Zebedee", 'name="csrfmiddlewaretoken"'):
            assert detail not in signed_in

    def _failed_bulletin_url(self) -> str:
        """A region whose today's bulletin failed processing (version 0)."""
        region = MicroRegionFactory.create()
        day = timezone.localdate()
        RegionDayRatingFactory.create(
            region=region, date=day, max_rating="considerable"
        )
        start = datetime.datetime.combine(day, datetime.time.min, tzinfo=datetime.UTC)
        bulletin = BulletinFactory.create(
            issued_at=start,
            valid_from=start,
            valid_to=start + datetime.timedelta(days=1),
            render_model={"version": 0, "error": "Synthetic processing error"},
            render_model_version=RENDER_MODEL_VERSION,
        )
        RegionBulletinFactory.create(bulletin=bulletin, region=region)
        return _url(region.region_id.lower(), day.isoformat())

    def test_a_staff_body_with_the_error_callout_is_never_kept(
        self, client: Client, django_user_model: Any
    ) -> None:
        """The staff callout names the admin and the error: never stored."""
        url = self._failed_bulletin_url()
        staff = django_user_model.objects.create_user("staff", is_staff=True)
        client.force_login(staff)

        response = _get(client, url)

        assert "Synthetic processing error" in response.content.decode()
        assert "no-store" in response["Cache-Control"]

    def test_everyone_else_gets_a_keepable_failed_bulletin(
        self, client: Client, django_user_model: Any
    ) -> None:
        """Only the staff variant is refused; the public one stays offline."""
        url = self._failed_bulletin_url()
        client.force_login(django_user_model.objects.create_user("plain"))

        response = _get(client, url)

        assert "Synthetic processing error" not in response.content.decode()
        assert "no-store" not in response["Cache-Control"]


@pytest.mark.django_db
class TestReaderPicksTheCall:
    """SNOW-1317: the map page, not the body, says who is reading."""

    def test_a_signed_out_map_marks_the_sheet_signed_out(self, client: Client) -> None:
        content = client.get(reverse("public:map")).content.decode()
        assert re.search(r'id="region-sheet"[^>]*data-reader="signed-out"', content)

    def test_a_signed_in_map_marks_the_sheet_signed_in(
        self, client: Client, django_user_model: Any
    ) -> None:
        client.force_login(django_user_model.objects.create_user("u", "u@example.com"))
        content = client.get(reverse("public:map")).content.decode()
        assert re.search(r'id="region-sheet"[^>]*data-reader="signed-in"', content)

    def test_a_signed_in_reader_with_no_account_is_marked_signed_in(
        self, client: Client, django_user_model: Any
    ) -> None:
        """The no-Account case: the mark follows ``is_authenticated``.

        A user with no ``Account`` row (an operator made by
        ``createsuperuser``) is marked signed in, so online they see Report
        and the report sheet's verify gate, as before SNOW-1317. Offline they
        share the anonymous worker partition — the accepted limit in
        docs/decisions/a-download-looks-forward-and-carries-the-region-sheet.md.
        """
        user = django_user_model.objects.create_user("op", "op@example.com")
        assert not Account.objects.filter(user=user).exists()
        client.force_login(user)
        content = client.get(reverse("public:map")).content.decode()
        assert re.search(r'id="region-sheet"[^>]*data-reader="signed-in"', content)

    def test_one_css_rule_hides_the_call_that_is_not_the_readers(self) -> None:
        css = (Path(settings.BASE_DIR) / "src" / "css" / "main.css").read_text()
        rule = re.search(
            r'\[data-reader="signed-in"\] \[data-reader-cta="signed-out"\],\s*'
            r'\[data-reader="signed-out"\] \[data-reader-cta="signed-in"\]\s*'
            r"\{\s*display: none;\s*\}",
            css,
        )
        assert rule


@pytest.mark.django_db
class TestIssueFromTheDayRating:
    """SNOW-1341: the sheet's bulletin is the one that rated the day."""

    def _bulletin(self, region: Any, start: datetime.datetime) -> Any:
        """A current-model bulletin from ``start``, linked to ``region``."""
        bulletin = BulletinFactory.create(
            issued_at=start,
            valid_from=start,
            valid_to=start + datetime.timedelta(hours=9),
            render_model=_render_model(),
            render_model_version=RENDER_MODEL_VERSION,
        )
        RegionBulletinFactory.create(bulletin=bulletin, region=region)
        return bulletin

    def test_the_rated_issue_comes_with_the_rating(self, client: Client) -> None:
        """No separate issue lookup when the rating names its bulletin."""
        region = MicroRegionFactory.create()
        day = timezone.localdate()
        start = datetime.datetime.combine(day, datetime.time(6), tzinfo=datetime.UTC)
        bulletin = self._bulletin(region, start)
        RegionDayRatingFactory.create(
            region=region, date=day, max_rating="considerable", source_bulletin=bulletin
        )
        with patch("apps.map.region_sheet.issues_for_date") as lookup:
            response = _get(client, _url(region.region_id.lower()))
        assert response.status_code == 200
        lookup.assert_not_called()
        assert response.context["bulletin"].pk == bulletin.pk

    def test_a_day_with_no_rated_issue_asks_the_pages_rule(
        self, client: Client
    ) -> None:
        """A failed issue is unrated, but the page still shows its error card."""
        region = MicroRegionFactory.create()
        day = timezone.localdate()
        start = datetime.datetime.combine(day, datetime.time(6), tzinfo=datetime.UTC)
        failed = BulletinFactory.create(
            issued_at=start,
            valid_from=start,
            valid_to=start + datetime.timedelta(hours=9),
        )
        RegionBulletinFactory.create(bulletin=failed, region=region)
        RegionDayRatingFactory.create(region=region, date=day, source_bulletin=None)
        response = _get(client, _url(region.region_id.lower()))
        assert response.status_code == 200
        assert response.context["bulletin"].pk == failed.pk
        # SNOW-1368: nothing built, so nothing was passed over.
        assert response.context.get("skipped_issue") is None
        assert 'data-testid="skipped-issue-notice"' not in response.content.decode()


@pytest.mark.django_db
def test_a_failed_morning_update_falls_back_to_the_evening(client: Client) -> None:
    """SNOW-1368: evening built, morning failed — both surfaces show the evening.

    The rating names the evening (a failed build is never rated), and the
    page and the sheet now pick the day's latest built issue too, so the
    chip, the body and the map describe one issue. The body names both
    issues' times in a notice above the bulletin.
    """
    from tests.map.test_problem_terrain import (  # noqa: PLC0415 — the shared fixture lives with the feed's tests
        _evening_and_failed_morning,
    )

    region = MicroRegionFactory.create()
    day = timezone.localdate()
    evening, morning = _evening_and_failed_morning(day, region)
    page = client.get(region.get_absolute_url(day))
    sheet = _get(client, _url(region.region_id.lower()))
    assert page.context["bulletin"].pk == evening.pk
    assert page.context["skipped_issue"].pk == morning.pk
    assert sheet.status_code == 200
    assert sheet.context["bulletin"].pk == evening.pk
    assert sheet.context["skipped_issue"].pk == morning.pk
    body = sheet.content.decode()
    assert 'data-testid="skipped-issue-notice"' in body
    assert f"The {morning.valid_from:%-d %b %H:%M} UTC update couldn" in body
    assert f"Showing the bulletin issued {evening.valid_from:%-d %b %H:%M} UTC." in body
    assert "We couldn" not in body


@pytest.mark.django_db
def test_a_requested_failed_issue_shows_its_error_card(client: Client) -> None:
    """SNOW-1368: ``?issue=`` naming the failed issue shows it, with no notice."""
    from tests.map.test_problem_terrain import (  # noqa: PLC0415 — the shared fixture lives with the feed's tests
        _evening_and_failed_morning,
    )

    region = MicroRegionFactory.create()
    day = timezone.localdate()
    _, morning = _evening_and_failed_morning(day, region)
    page = client.get(f"{region.get_absolute_url(day)}?issue={morning.bulletin_id}")
    assert page.context["bulletin"].pk == morning.pk
    assert page.context["skipped_issue"] is None
    body = page.content.decode()
    assert "We couldn" in body
    assert 'data-testid="skipped-issue-notice"' not in body


@pytest.mark.django_db
def test_three_issues_show_the_latest_built_and_name_the_failed_one(
    client: Client,
) -> None:
    """Codex on #1406: rated A, newer built B, newest failed C — B, naming C.

    A day can carry a third issue (an unscheduled reissue). The rating may
    not yet have caught up with B; the sheet must still show what the page
    shows, the latest built issue, and name the newest failed one after it.
    """
    from tests.map.test_problem_terrain import (  # noqa: PLC0415 — the shared fixture lives with the feed's tests
        _evening_and_failed_morning,
    )

    region = MicroRegionFactory.create()
    day = timezone.localdate()
    evening, morning = _evening_and_failed_morning(day, region)
    built_start = morning.valid_from - datetime.timedelta(hours=2)
    reissue = BulletinFactory.create(
        issued_at=built_start,
        valid_from=built_start,
        valid_to=built_start + datetime.timedelta(hours=9),
        render_model=evening.render_model,
        render_model_version=RENDER_MODEL_VERSION,
    )
    RegionBulletinFactory.create(bulletin=reissue, region=region)
    # The rating still names the evening issue: it has not been recomputed.
    assert RegionDayRating.objects.get(region=region, date=day).source_bulletin_id == (
        evening.pk
    )
    page = client.get(region.get_absolute_url(day))
    sheet = _get(client, _url(region.region_id.lower()))
    assert page.context["bulletin"].pk == reissue.pk
    assert sheet.context["bulletin"].pk == reissue.pk
    assert sheet.context["skipped_issue"].pk == morning.pk


def _key_url(region_id: str, day: str | None = None) -> str:
    """Build the slopes notice's key URL (SNOW-1378), with an optional ``?d=``."""
    url = reverse("public:slopes_notice_key_partial", kwargs={"region_id": region_id})
    return f"{url}?d={day}" if day else url


@pytest.mark.django_db
class TestSlopesNoticeKey:
    """SNOW-1378: the slopes notice's key is the region sheet's own key."""

    def test_plain_get_is_rejected(self, client: Client, settings: Any) -> None:
        """A fragment: require_htmx gives a plain request a 400."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        assert client.get(_key_url(region.region_id.lower())).status_code == 400

    def test_unknown_region_is_404(self, client: Client) -> None:
        assert _get(client, _key_url("xx-9999")).status_code == 404

    def test_malformed_date_is_400(self, client: Client) -> None:
        region = MicroRegionFactory.create()
        response = _get(client, _key_url(region.region_id.lower(), "not-a-date"))
        assert response.status_code == 400

    def test_the_described_ground_then_no_data(
        self, client: Client, settings: Any
    ) -> None:
        """The ground its bulletin describes today, then the hatch."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        _give_zone(region, None)
        response = _get(client, _key_url(region.region_id.lower()))
        assert response.status_code == 200
        content = response.content.decode()
        assert "Described in the bulletin" in _text(content)
        # No danger colour: the region under the slopes has that.
        assert "map-legend-swatch--terrain-considerable" not in content
        assert "map-legend-swatch--terrain-undecided" not in content
        assert content.index("terrain-slabs-high") < content.index("terrain-nodata")
        # Steep ground no problem describes is left clear (14 Nov 2026), so
        # it has no row.
        assert "terrain-undescribed" not in content
        assert "Additional steep terrain (>30°)" not in _text(content)
        assert "No terrain data" in _text(content)
        assert "private" in response["Cache-Control"]

    def test_the_same_key_as_the_sheet(self, client: Client, settings: Any) -> None:
        """Built exactly as the sheet builds its own, so the rows match."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        _rated_today(region)
        key = _get(client, _key_url(region.region_id.lower())).content.decode()
        sheet = _get(client, _url(region.region_id.lower())).content.decode()
        sheet = sheet[sheet.index("data-region-sheet-terrain-key") :]
        sheet_key = sheet[: sheet.index("</details>")]
        swatch = r"map-legend-swatch--terrain-[a-z_]+"
        assert re.findall(swatch, key) == re.findall(swatch, sheet_key)

    def test_reads_the_day_asked_for(self, client: Client, settings: Any) -> None:
        """``?d=`` picks the day, as the sheet's does."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        day = timezone.localdate() - datetime.timedelta(days=3)
        _rated_on(region, day)
        _give_zone(region, None)
        assert not _get(client, _key_url(region.region_id.lower())).content.strip()
        content = _get(
            client, _key_url(region.region_id.lower(), day.isoformat())
        ).content.decode()
        assert "map-legend-swatch--terrain-slabs-high" in content

    def test_empty_outside_the_terrain_countries(
        self, client: Client, settings: Any
    ) -> None:
        """No slopes are painted outside the tiles, so no key."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create(region_id="AT-07-01")
        region.subregion.major.country = "AT"
        region.subregion.major.save()
        _rated_today(region)
        response = _get(client, _key_url(region.region_id.lower()))
        assert response.status_code == 200
        assert response.content == b""

    def test_empty_while_the_terrain_tiles_are_unconfigured(
        self, client: Client, settings: Any
    ) -> None:
        """The terrain filter's own gate."""
        settings.TERRAIN_CLASS_TILE_URL = ""
        region = MicroRegionFactory.create()
        _rated_today(region)
        assert _get(client, _key_url(region.region_id.lower())).content == b""

    def test_empty_on_a_day_without_a_bulletin(
        self, client: Client, settings: Any
    ) -> None:
        """Nothing painted, so the card keeps its whole-scale key."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        region = MicroRegionFactory.create()
        assert _get(client, _key_url(region.region_id.lower())).content == b""


def test_the_menu_rows_are_not_sized_as_roundels() -> None:
    """Save and Download are "…" menu rows (SNOW-1524), not 32px roundels.

    A phone-sheet rule once sized ``[data-region-sheet-proxy]`` 32px square,
    which squeezed "Remove from saved places" one word per line over the
    Download row.
    """
    css = (Path(settings.BASE_DIR) / "static" / "css" / "map.css").read_text(
        encoding="utf-8"
    )
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{[^{}]*\b(?:width|height):\s*32px", css)
    assert not [r for r in rules if "data-region-sheet-proxy" in r]


@pytest.mark.django_db
class TestSectionBands:
    """Each section below the peek is one band (Hugo, 1 Jan 2027, option C)."""

    def test_the_bulletin_switches_and_resorts_are_sibling_bands(
        self, client: Client
    ) -> None:
        """Alternation counts siblings, so every section shares one container."""
        region = MicroRegionFactory.create()
        _rated_today(region)
        ResortFactory.create(region=region, name="Verbier", kind=Resort.Kind.RESORT)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        (container,) = sheet_bands(content)
        assert container.testid == "region-sheet-bulletin"
        owners = [band_testids(band) for band in container.bands]
        danger = next(i for i, ids in enumerate(owners) if "bulletin-day-danger" in ids)
        tail = next(i for i, ids in enumerate(owners) if "bulletin-tail" in ids)
        resorts = next(
            i for i, ids in enumerate(owners) if "region-sheet-resorts" in ids
        )
        assert "avalanche-problems-heading" in owners[danger]
        assert "panel-title-level" in owners[danger]
        assert "metadata-strip" in owners[tail]
        assert danger < tail < resorts

    def test_the_peek_is_not_a_band(self, client: Client) -> None:
        """The peek row names the region; it sits above the bands."""
        region = MicroRegionFactory.create()
        _rated_today(region)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        (container,) = sheet_bands(content)
        for band in container.bands:
            assert "sheet-kind" not in band_testids(band)

    def test_a_region_without_a_bulletin_still_draws_bands(
        self, client: Client
    ) -> None:
        """Uncovered: the note and the resorts are bands, with no bulletin testid."""
        region = MicroRegionFactory.create()
        ResortFactory.create(region=region, name="Verbier", kind=Resort.Kind.RESORT)
        content = _get(client, _url(region.region_id.lower())).content.decode()
        containers = sheet_bands(content)
        assert len(containers) == 1
        assert [
            b for b in containers[0].bands if "region-sheet-resorts" in band_testids(b)
        ]

    def test_the_bulletin_page_draws_no_bands(self, client: Client) -> None:
        """The page shares the body but keeps its own look, rule and all."""
        region = MicroRegionFactory.create()
        _rated_today(region)
        page = client.get(region.get_absolute_url()).content.decode()
        assert sheet_bands(page) == []
        assert "first:border-t-0" not in page
