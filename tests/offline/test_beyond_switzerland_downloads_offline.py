"""
tests/offline/test_beyond_switzerland_downloads_offline.py — a download past
the Swiss border on the Winter map draws that map offline (SNOW-1473).

Online, past the border the Winter style draws OpenStreetMap through
``osmclip://``, our relief through ``alpinerelief://`` and contour lines
through ``dem-contours://``. Each is a worker fetching real tile urls, and
until SNOW-1473 a download saved none of them: an Austrian region saved on
the Winter map drew a blank page offline while its row said it was ready.

So, with every map flag on (``map_beyond_switzerland`` and
``map_beyond_switzerland_contours`` among them), this file downloads a fixed
Austrian region and a custom area across the border, goes offline and
looks:

  - OSM, the relief and the contours are saved, the map draws inside,
    above and below the stored band, and the dot is green;
  - a DEM host that answers 503 leaves the area red (the contours have no
    second source), and a tour that answers 503 leaves it amber;
  - with the flag off, nothing past the border is saved;
  - after a worker update, the area still reads green.

The fixed subject is Kreuzeckgruppe Osttirol (AT-07-29-03): 59 tiles,
wholly outside the swisstopo extent and inside the gate the relief
covers. The seeded dataset carries Switzerland's regions alone, so the
subject fixture loads Austria's and computes the region's download blob
as ``compute_basemap_download`` would.

Scenario: D1, D3
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.core.management import call_command
from waffle.models import Flag

from apps.core.sw_shell import served_cache_version
from apps.regions.services.basemap_tiles import MICRO_BAND, build_region_blob
from tests.factories import SkiTourFactory
from tests.offline.conftest import (
    DOWNLOAD_PROXY,
    REGION_MENU_TRIGGER,
    OfflineMapPage,
)
from tests.offline.fuzz import OfflineSubject

# Every rollout flag that changes the map page, the contours among them.
_FLAGS = (
    "map_beyond_switzerland",
    "map_beyond_switzerland_contours",
    "map_3d",
    "map_modes",
    "route_drawing",
)

_REGION_ID = "AT-07-29-03"

# A frame across the border at Col de Balme, between Trient and Chamonix.
_BORDER = (6.97, 46.03)

# How long the Winter map may take to settle past the border. Its three
# workers read every tile cold on the first view of a place, and the
# conftest's 20 s timed out on the first journey of the run (2 Dec 2026),
# though the same choice settled in time in every later one.
_SETTLE_MS = 60_000

# The share of the canvas that must differ from the background for a view
# to count as drawn: test_downloaded_area_renders_offline.py's `_DREW`,
# measured there.
_DREW = 0.15

# A region's stored record, or null.
_REGION_RECORD_JS = """async (regionId) => {
    const row = await window.pwaDb.get('meta:app', 'basemap.regions');
    return ((row && row.value) || []).find((e) => e.region_id === regionId) || null;
}"""

# The hosts an area's bucket holds tiles from.
_BUCKET_HOSTS_JS = """async (areaId) => {
    const name = self.pwaBasemapDownloadCore.pinnedCacheName(areaId);
    const keys = await (await caches.open(name)).keys();
    return [...new Set(keys.map((request) => new URL(request.url).host))];
}"""

# The area's dot, as Saved > Downloads paints it.
_VERDICT_JS = """async (regionId) => {
    const records = await window.pwaDownloadsSyncAll.records();
    const key = [...records.keys()].find((id) => id.includes(regionId));
    return key ? window.pwaDownloadsSyncAll.verdict(records.get(key)) : null;
}"""


def _host(url: str) -> str:
    """Return a url template's host."""
    return urlsplit(url).hostname or ""


@pytest.fixture()
def subject(django_db_blocker: Any, _load_offline_dataset: None) -> OfflineSubject:
    """Kreuzeckgruppe Osttirol on the Winter map, with its download blob.

    Overrides the conftest's seeded ``subject`` for this module only.
    """
    from apps.regions.models import MicroRegion

    with django_db_blocker.unblock():
        call_command("loaddata", "eaws_AT", verbosity=0)
        region = MicroRegion.objects.get(region_id=_REGION_ID)
        assert region.boundary, f"{_REGION_ID} has no boundary in the fixture."
        region.basemap_download = build_region_blob(region.boundary, *MICRO_BAND)
        region.save(update_fields=["basemap_download"])
        centre = region.centre_point()
    assert centre is not None, f"{_REGION_ID} has no centre in the fixture."
    latitude, longitude = centre
    return OfflineSubject(
        seed="fixed:kreuzeckgruppe",
        region_id=region.region_id,
        region_name=region.name,
        tile_count=int(region.basemap_download["count"]),
        centre=(latitude, longitude),
        outside=(latitude + 0.5, longitude + 0.5),
        basemap_key="swisstopo_winter",
        inside_zoom=12,
        above_band_zoom=16,
        below_band_zoom=8,
    )


@pytest.fixture()
def every_flag_on(django_db_blocker: Any, _load_offline_dataset: None) -> None:
    """Switch every map rollout flag on, before the page renders."""
    with django_db_blocker.unblock():
        for name in _FLAGS:
            Flag.objects.update_or_create(name=name, defaults={"everyone": True})


@pytest.fixture()
def flags_on_but_beyond(django_db_blocker: Any, _load_offline_dataset: None) -> None:
    """Every map flag on except the map past the border."""
    with django_db_blocker.unblock():
        for name in _FLAGS:
            Flag.objects.update_or_create(
                name=name,
                defaults={"everyone": not name.startswith("map_beyond_switzerland")},
            )


@pytest.fixture()
def one_tour(
    subject: OfflineSubject, django_db_blocker: Any, _load_offline_dataset: None
) -> str:
    """One SAC tour at the region's centre; return its Feature's path."""
    latitude, longitude = subject.centre
    with django_db_blocker.unblock():
        tour = SkiTourFactory.create(
            geometry={
                "type": "MultiLineString",
                "coordinates": [
                    [[longitude, latitude], [longitude + 0.002, latitude + 0.001]]
                ],
            },
            west=longitude,
            south=latitude,
            east=longitude + 0.002,
            north=latitude + 0.001,
        )
    return f"/routes/ski-tours/{tour.source_uuid}/feature.json"


def _start_download(page: Any) -> str:
    """Press the region sheet's Download and return the roundel's last state."""
    page.locator(REGION_MENU_TRIGGER).click()
    page.locator(DOWNLOAD_PROXY).click()
    page.wait_for_function(
        """() => {
            const state = document.getElementById('map-download-control')
                ?.dataset.downloadState;
            return state === 'done' || state === 'error' || state === 'partial'
                || state === 'incomplete';
        }""",
        timeout=240_000,
    )
    return str(page.get_attribute("#map-download-control", "data-download-state"))


def _download_region(surface: OfflineMapPage) -> dict[str, Any]:
    """Download the subject on the Winter map and return its record."""
    surface.choose_basemap("swisstopo_winter", idle_timeout=_SETTLE_MS)
    surface.select_region(surface.subject.region_name)
    surface.download_selected_region()
    record: dict[str, Any] = surface.page.evaluate(
        _REGION_RECORD_JS, surface.subject.region_id
    )
    return record


def _assert_green(surface: OfflineMapPage) -> None:
    """Fail unless the subject's dot reads ready."""
    verdict = surface.page.evaluate(_VERDICT_JS, surface.subject.region_id)
    assert verdict and verdict["verdict"] == "ready", (
        f"{surface.subject.region_name} reads {verdict!r}, not ready.\n  "
        + surface.diagnostics()
    )


def test_an_austrian_region_saves_and_draws_the_map_past_the_border(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """OSM, relief and contours are saved; offline the map draws; dot green."""
    page = offline_map_page.page
    subject = offline_map_page.subject
    latitude, longitude = subject.centre

    record = _download_region(offline_map_page)
    assert [entry["key"] for entry in record["basemaps"]] == ["swisstopo_winter"]
    beyond = record["basemaps"][0].get("beyond")
    assert beyond and beyond["contours"] is True, record["basemaps"]
    assert record["outcome"] == "complete", record
    hosts = page.evaluate(_BUCKET_HOSTS_JS, f"region-{subject.region_id}")
    assert _host(beyond["osm"]["template"]) in hosts, hosts
    assert _host(settings.MAP_3D_DEM_TILE_URL) in hosts, hosts
    _assert_green(offline_map_page)

    offline_map_page.wait_for_base_layer()
    offline_map_page.discard_passive_basemap_cache()
    offline_map_page.go_offline()
    page.reload()
    page.wait_for_load_state("load")
    for zoom in (subject.inside_zoom, subject.above_band_zoom, subject.below_band_zoom):
        offline_map_page.jump_to(longitude, latitude, zoom)
        assert page.evaluate(
            "() => !!(window.snowdeskMap && window.snowdeskMap.getSource('beyond-osm'))"
        ), "The map has no beyond-osm source: the flag's map did not draw."
        ink = offline_map_page.basemap_ink()
        assert ink >= _DREW, (
            f"Offline at z{zoom}, {subject.region_name} drew only {ink:.1%} of "
            "the canvas: the map past the border was not saved with the area.\n  "
            + offline_map_page.diagnostics()
        )


def test_a_custom_area_across_the_border_saves_the_map_past_it(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """A frame over Col de Balme saves Swisstopo and the map past the border."""
    page = offline_map_page.page
    offline_map_page.choose_basemap("swisstopo_winter", idle_timeout=_SETTLE_MS)
    longitude, latitude = _BORDER
    plus = '#map-downloads-sheet [data-saved-tab-row] [data-testid="saved-add-roundel"]'
    page.goto(offline_map_page.live_server_url + "/map/?downloads=open")
    page.wait_for_load_state("load")
    page.wait_for_selector(plus, state="visible")
    offline_map_page.jump_to(longitude, latitude, 13, idle_timeout=_SETTLE_MS)
    page.click(plus)
    confirm = page.locator("#map-frame-confirm")
    confirm.wait_for(state="visible", timeout=15_000)
    page.wait_for_function(
        "() => !document.getElementById('map-frame-confirm').disabled", timeout=30_000
    )
    confirm.click()
    page.wait_for_function(
        """() => {
            const state = document.getElementById('map-frame-overlay')?.dataset.runState;
            return state === 'done' || state === 'error';
        }""",
        timeout=240_000,
    )
    state = page.get_attribute("#map-frame-overlay", "data-run-state")
    assert state == "done", (
        f"The area over Col de Balme finished {state!r}.\n  "
        + offline_map_page.diagnostics()
    )
    entry = page.evaluate(
        """async () => {
            const row = await window.pwaDb.get('meta:app', 'basemap.customAreas');
            const areas = (row && row.value) || [];
            const last = areas[areas.length - 1];
            return last && last.basemaps ? last.basemaps[0] : null;
        }"""
    )
    assert entry and entry["key"] == "swisstopo_winter", entry
    assert entry.get("beyond"), entry


def test_a_dem_host_that_503s_leaves_the_area_red(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """The contours read our DEM alone, so with it refused the map is not whole."""
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    offline_map_page.network.refuse_host(_host(settings.MAP_3D_DEM_TILE_URL))
    state = _start_download(page)
    record = page.evaluate(_REGION_RECORD_JS, subject.region_id)
    assert state == "error" and record and record["outcome"] == "unusable", (
        f"A download with the DEM host answering 503 ended {state!r}, "
        f"{record and record.get('outcome')!r}.\n  " + offline_map_page.diagnostics()
    )


def test_a_tour_that_503s_leaves_the_area_amber(
    every_flag_on: None, one_tour: str, offline_map_page: OfflineMapPage
) -> None:
    """A tour is not the map: one that 503s leaves the area amber."""
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.network.answer_unavailable(one_tour)
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    state = _start_download(page)
    record = page.evaluate(_REGION_RECORD_JS, subject.region_id)
    assert state == "partial" and record["outcome"] == "usable", (
        f"A download with one tour answering 503 ended {state!r}, "
        f"{record and record.get('outcome')!r}.\n  " + offline_map_page.diagnostics()
    )
    assert record["basemaps"][0].get("beyond"), record["basemaps"]


def test_with_the_flag_off_nothing_past_the_border_is_saved(
    flags_on_but_beyond: None, offline_map_page: OfflineMapPage
) -> None:
    """Flag off, a download past the border saves no part past it.

    With the flag off the Winter map declares Switzerland alone, so the
    page never loads Austria's regions and search cannot find one. They
    are loaded the way the download's own content plan loads them
    (``pwaMapCountries.ensureAllLoaded``). The region then saves the map
    it saved before this ticket, OpenFreeMap, and nothing from the DEM
    hosts the part past the border reads.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.choose_basemap("swisstopo_winter")
    page.evaluate("() => window.pwaMapCountries.ensureAllLoaded()")
    offline_map_page.select_region(subject.region_name)
    _start_download(page)
    record = page.evaluate(_REGION_RECORD_JS, subject.region_id)
    assert record, offline_map_page.diagnostics()
    assert not any(entry.get("beyond") for entry in record.get("basemaps") or [])
    hosts = page.evaluate(_BUCKET_HOSTS_JS, f"region-{subject.region_id}")
    assert _host(settings.MAP_3D_DEM_TILE_URL) not in hosts, hosts
    assert not any("amazonaws" in host for host in hosts), hosts


def test_the_area_stays_green_after_a_worker_update(
    every_flag_on: None,
    offline_map_page: OfflineMapPage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deploy's new worker keeps what the area saved past the border."""
    page = offline_map_page.page
    _download_region(offline_map_page)
    _assert_green(offline_map_page)

    new = f"{served_cache_version()}-next"
    for module in (
        "apps.public.views",
        "apps.public.api",
        "apps.public.context_processors",
    ):
        monkeypatch.setattr(f"{module}.served_cache_version", lambda: new)
    offline_map_page.apply_worker_update(new)
    page.reload()
    page.wait_for_load_state("load")
    page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=20_000)
    offline_map_page.wait_for_boot()
    _assert_green(offline_map_page)
