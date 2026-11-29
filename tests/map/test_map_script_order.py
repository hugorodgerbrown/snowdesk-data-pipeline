"""
tests/map/test_map_script_order.py — the map bundle's script load order.

SNOW-647, closing a gap SNOW-610 left open. Splitting `static/js/map.js` into
thirteen classic scripts created a cross-file ordering constraint that did not
exist while it was one file, and nothing enforced it — `_load_map_bundle.js`
carried a comment *asking* the reader to keep the lists in step, which is a
comment doing a test's job.

Why the order matters. Classic scripts share one global lexical scope, so a
top-level ``let``/``const`` in one file is readable from a later one as a bare
identifier — but it sits in the TEMPORAL DEAD ZONE until its own script has
run, and every IIFE in this set runs at parse time. Load `map.js` before
`map_state.js` and its boot IIFE reads ``MAP`` before the declaration is
initialised, throws a ReferenceError, and the map never mounts.

There is incidental coverage: that failure takes the map down, so much of the
e2e suite would go red. But the symptom points at the wrong place. These tests
name the cause.

Two machine-readable places have to agree, and this module compares them
against each other rather than introducing a third:

  - what `home.html` actually renders (the browser's real order);
  - `MAP_BUNDLE` in `tests/js/_load_map_bundle.js` (Vitest's boot order).

`map.js`'s own header lists the same order in prose. That is deliberately NOT
asserted here — it is documentation, and pinning a comment's contents to a test
buys brittleness rather than safety.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client
from django.urls import reverse
from waffle.testutils import override_flag

from tests.factories import UserFactory

# The three files that only declare — they must precede the boot IIFE.
DECLARATION_FILES = frozenset(
    {"map_state.js", "map_basemap_downloads.js", "map_shared.js"}
)

# The boot IIFE itself.
BOOT_FILE = "map.js"

_BUNDLE_SOURCE = Path(__file__).resolve().parents[1] / "js" / "_load_map_bundle.js"

# `'map_state.js',` — quoted entries inside the MAP_BUNDLE array literal.
_BUNDLE_ENTRY_RE = re.compile(r"'(map[a-z_]*\.js)'")

# `<script defer src="/static/js/map.js">` — captures the bare filename.
_SCRIPT_SRC_RE = re.compile(r'<script[^>]+src="[^"]*?/static/js/([^"]+)"')


def _map_bundle() -> list[str]:
    """The MAP_BUNDLE array from `tests/js/_load_map_bundle.js`, in order.

    Parsed as text rather than imported: it is an ES module, and this is a
    Python test. The array literal is the only place in that file where
    ``map*.js`` filenames appear in single quotes, so the regex is
    unambiguous — and `test_bundle_list_is_parsed_not_empty` fails loudly if
    the shape ever changes enough to break that assumption.

    @returns The filenames, in declaration order.
    """
    return _BUNDLE_ENTRY_RE.findall(
        _BUNDLE_SOURCE.read_text(encoding="utf-8").split("export const MAP_BUNDLE")[1]
    )


def _rendered_script_filenames() -> list[str]:
    """Every `static/js/` script the map page renders, in document order.

    Document order IS execution order for deferred classic scripts, which is
    what makes rendering the page the right source rather than reading the
    template: a tag moved into a different block or an included partial still
    lands here in the order the browser will run it.

    @returns Bare filenames, e.g. ``["htmx.min.js", "map_state.js", …]``.
    """
    response = Client().get(reverse("public:map"))
    assert response.status_code == 200
    return _SCRIPT_SRC_RE.findall(response.content.decode())


@pytest.mark.django_db
class TestMapScriptOrder:
    """The rendered page and MAP_BUNDLE must agree on the map bundle's order."""

    def test_bundle_list_is_parsed_not_empty(self) -> None:
        """Guard the regex itself — an empty parse would pass everything below.

        Every other test here filters the page's scripts *by* MAP_BUNDLE, so a
        parse that silently returned ``[]`` would make them all vacuously true.
        This is the assertion that stops that.
        """
        bundle = _map_bundle()
        assert len(bundle) == 14, f"expected 14 bundle entries, parsed {bundle}"
        assert BOOT_FILE in bundle
        assert DECLARATION_FILES <= set(bundle)

    def test_rendered_order_matches_the_vitest_bundle(self) -> None:
        """The page loads the bundle in exactly MAP_BUNDLE's order.

        Catches any reorder within the set, and any bundle entry whose script
        tag is missing altogether.
        """
        bundle = _map_bundle()
        rendered = [f for f in _rendered_script_filenames() if f in bundle]
        assert rendered == bundle, (
            "home.html's map script tags and MAP_BUNDLE "
            "(tests/js/_load_map_bundle.js) have drifted apart.\n"
            f"  rendered: {rendered}\n"
            f"  MAP_BUNDLE: {bundle}"
        )

    def test_bundle_scripts_are_contiguous(self) -> None:
        """No foreign script is interleaved into the bundle's run.

        This covers the direction the test above cannot. That one filters the
        page's scripts down to MAP_BUNDLE's members, so a NEW ``map_*.js`` tag
        added to the template but never registered in MAP_BUNDLE is silently
        filtered out and passes. Breaking contiguity is what makes that fail —
        and it does so without an allowlist of the eight ``map*.js`` files
        (map_sheet, map_help, map_edit_resorts, map_layer_sync_status,
        map_overlay_offline_cache, map_overlay_bounds, map_placement_focus,
        map_downloads_manager) that legitimately sit
        outside the bundle.

        If a genuinely unrelated script ever has to be interleaved, this is the
        test to change — but it should be a deliberate edit, not a surprise.
        """
        bundle = set(_map_bundle())
        rendered = _rendered_script_filenames()
        positions = [i for i, name in enumerate(rendered) if name in bundle]
        span = rendered[positions[0] : positions[-1] + 1]
        intruders = [name for name in span if name not in bundle]
        assert not intruders, (
            "these scripts are interleaved into the map bundle's run: "
            f"{intruders}. If one is a new map module, add it to MAP_BUNDLE "
            "(tests/js/_load_map_bundle.js); if it genuinely belongs outside "
            "the bundle, move its tag above or below the run."
        )

    def test_declarations_precede_the_boot_iife(self) -> None:
        """map_state.js, map_basemap_downloads.js and map_shared.js load first.

        Redundant against `test_rendered_order_matches_the_vitest_bundle`, and
        deliberately so: that test reports "the lists differ", this one reports
        *why* the order is not arbitrary. Whoever trips it should learn the rule
        rather than reformat a list until CI goes quiet.
        """
        rendered = _rendered_script_filenames()
        boot_at = rendered.index(BOOT_FILE)
        for name in DECLARATION_FILES:
            assert rendered.index(name) < boot_at, (
                f"{name} loads after {BOOT_FILE}. It declares bindings that "
                f"{BOOT_FILE}'s boot IIFE reads at parse time; loading it later "
                "leaves those reads in the temporal dead zone, so the IIFE "
                "throws a ReferenceError and the map never mounts."
            )

    def test_surfaces_follow_the_boot_iife(self) -> None:
        """Every surface IIFE loads after map.js.

        Same reasoning in the other direction: the surfaces bind DOM that the
        boot IIFE is responsible for, and they held this position when they
        were the trailing IIFEs of the single file.
        """
        bundle = _map_bundle()
        rendered = _rendered_script_filenames()
        boot_at = rendered.index(BOOT_FILE)
        surfaces = [
            name
            for name in bundle
            if name != BOOT_FILE and name not in DECLARATION_FILES
        ]
        for name in surfaces:
            assert rendered.index(name) > boot_at, (
                f"{name} loads before {BOOT_FILE}, but it is a surface module: "
                "its IIFE runs at parse time and depends on the boot IIFE "
                "having already installed the map and its overlays."
            )


# ---------------------------------------------------------------------------
# SNOW-1394 — the Dated / Terrain toggle's two scripts, behind map_modes
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_map_mode_scripts_load_in_their_places_behind_the_flag() -> None:
    """The core before the bundle; the toggle after what it binds over.

    ``map_mode_core.js`` is read by ``map.js`` at parse time — the boot mode
    decides each layer's first visibility — and by ``map_shared.js``'s date
    write, so it precedes the whole bundle. ``map_mode.js`` calls the hooks
    ``map.js`` publishes and binds over ``map_calendar.js``'s date control
    and ``map_day_nav.js``'s steps, so it sits after those. Neither
    breaks the bundle's contiguous run (the class above, without the flag).
    """
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("map_modes", active=True):
        content = client.get(reverse("public:map")).content.decode()
    rendered = _SCRIPT_SRC_RE.findall(content)
    bundle = _map_bundle()
    assert rendered.index("map_mode_core.js") < rendered.index(bundle[0])
    toggle_at = rendered.index("map_mode.js")
    for before in (BOOT_FILE, "map_calendar.js", "map_day_nav.js"):
        assert rendered.index(before) < toggle_at, before
    positions = [i for i, name in enumerate(rendered) if name in set(bundle)]
    span = rendered[positions[0] : positions[-1] + 1]
    assert "map_mode.js" not in span
    assert "map_mode_core.js" not in span


@pytest.mark.django_db
def test_map_mode_toggle_loads_for_everyone_but_renders_only_behind_the_flag() -> None:
    """Off, the toggle's markup is absent, so a stored or linked ?mode= has
    nothing to apply it. Its script still loads (SNOW-1412): it is a member of the map bundle, and
    it returns early without ``#map-conditions-switch``. The pure core loads
    before the bundle's contiguous run, as every core map.js reads does.
    """
    client = Client()
    content = client.get(reverse("public:map")).content.decode()
    rendered = _SCRIPT_SRC_RE.findall(content)
    assert ' id="map-conditions-switch"' not in content
    assert "map_mode.js" in rendered
    assert rendered.index("map_mode_core.js") < rendered.index(_map_bundle()[0])


@pytest.mark.django_db
def test_map_view_scripts_load_in_their_places() -> None:
    """SNOW-1449: the view's core before the bundle, its runner after it.

    ``map_view_core.js`` is read by ``map.js`` at parse time (the boot
    basemap and camera) and reads nothing but the coverage box it is passed
    from ``terrain_filter_core.js``, so it loads after that core and before
    the bundle, for everyone. ``map_compass.js`` reads the map at parse
    time, so it follows the bundle, for everyone. ``map_view_3d.js``, only
    inside map_3d, follows the bundle and the two 3-D helpers it reads at
    parse time. None of them sits inside the contiguous run.
    """
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("map_3d", active=True), override_flag("map_modes", active=True):
        content = client.get(reverse("public:map")).content.decode()
    rendered = _SCRIPT_SRC_RE.findall(content)
    bundle = _map_bundle()
    core_at = rendered.index("map_view_core.js")
    assert (
        rendered.index("terrain_filter_core.js") < core_at < rendered.index(bundle[0])
    )
    runner_at = rendered.index("map_view_3d.js")
    for before in (BOOT_FILE, "map_3d_core.js", "map_3d_terrain.js", "map_mode.js"):
        assert rendered.index(before) < runner_at, before
    assert rendered.index("map_zoom_control.js") < rendered.index("map_compass.js")
    positions = [i for i, name in enumerate(rendered) if name in set(bundle)]
    span = rendered[positions[0] : positions[-1] + 1]
    for outside in ("map_view_core.js", "map_view_3d.js", "map_compass.js"):
        assert outside not in span, outside


@pytest.mark.django_db
def test_map_view_scripts_load_with_map_3d_alone() -> None:
    """SNOW-1451: without map_modes the runner still follows the bundle and helpers.

    The 3D test follows the runner.
    """
    client = Client()
    client.force_login(UserFactory.create())
    with override_flag("map_3d", active=True), override_flag("map_modes", active=False):
        content = client.get(reverse("public:map")).content.decode()
    rendered = _SCRIPT_SRC_RE.findall(content)
    runner_at = rendered.index("map_view_3d.js")
    for before in (BOOT_FILE, "map_3d_core.js", "map_3d_terrain.js"):
        assert rendered.index(before) < runner_at, before
    assert runner_at < rendered.index("map_3d_test.js")


# ---------------------------------------------------------------------------
# SNOW-894 — the error reporter must register before any page's boot scripts
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_saved_flyout_follows_saved_and_the_collapse_script_is_gone() -> None:
    """SNOW-1520: saved_flyout.js runs after saved_panel.js, in its bundle.

    The flyout folds the row on a choice's click, which saved_panel.js's
    listener on the roundel must have answered first, and asks Saved whether
    it is open; it registers with the overlay registry. The collapse script
    went with the "yours" capsule it folded, from the bundle and the page.
    """
    surfaces = [
        line.strip()
        for line in Path(settings.BASE_DIR, "static/js/bundles/map_surfaces.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert surfaces.index("saved_panel.js") < surfaces.index("saved_flyout.js")
    assert surfaces.index("map_overlay_exclusivity.js") < surfaces.index(
        "saved_flyout.js"
    )
    main = Path(settings.BASE_DIR, "static/js/bundles/map.txt").read_text(
        encoding="utf-8"
    )
    assert "map_controls_collapse.js" not in main
    assert not Path(settings.BASE_DIR, "static/js/map_controls_collapse.js").exists()

    rendered = _rendered_script_filenames()
    assert rendered.index("saved_panel.js") < rendered.index("saved_flyout.js")
    assert "map_controls_collapse.js" not in rendered


@pytest.mark.django_db
def test_error_reporter_loads_before_the_map_bundle() -> None:
    """``error_reporting.js`` precedes every map script in document order.

    Deferred classic scripts execute in document order, and ``home.html``
    puts the whole map bundle inside ``{% block content %}``. A reporter tag
    placed with the other shell scripts — which render *after* that block —
    registers its listeners only once ``map.js``'s boot IIFE has already run,
    so a throw during that boot goes unreported. That is the exact failure
    the reporter exists to catch, which made the placement self-defeating.

    Caught in review on the SNOW-894 PR rather than by a test, hence this
    one: the ordering is invisible in either file on its own, and only the
    rendered page shows it.
    """
    html = Client().get(reverse("public:map")).content.decode()

    reporter = html.index("js/error_reporting")
    first_map_script = min(
        html.index(f"js/{name}") for name in ("map_state", "map.js", "map_shared")
    )

    assert reporter < first_map_script, (
        "error_reporting.js must load before the map bundle — deferred "
        "scripts run in document order, so a later tag misses the boot."
    )


# ---------------------------------------------------------------------------
# SNOW-1460 — the winter map beyond Switzerland, after the bundle
# ---------------------------------------------------------------------------

# SNOW-1478 moved swisstopo_extent.js into the map bundle.
_BEYOND_ORDER = [
    "beyond_switzerland_core.js",
    "osm_clip_core.js",
    "alpine_relief_core.js",
    "map_beyond_switzerland.js",
]


@pytest.mark.django_db
@pytest.mark.parametrize("bundles", [False, True])
def test_beyond_switzerland_scripts_load_after_the_map_bundle_in_order(
    bundles: bool, settings: object
) -> None:
    """SNOW-1460: the four load after the map bundle and the 3D view, in order.

    ``map_beyond_switzerland.js`` takes ``window.snowdeskMap`` and hands the
    3D view its coverage, so it follows both; the three cores
    it reads come first. The same in development (one tag per member) and
    production (the built bundle).
    """
    settings.JS_BUNDLES = bundles  # type: ignore[attr-defined]
    client = Client()
    client.force_login(UserFactory.create())
    with (
        override_flag("map_beyond_switzerland", active=True),
        override_flag("map_3d", active=True),
    ):
        content = client.get(reverse("public:map")).content.decode()
    rendered = _SCRIPT_SRC_RE.findall(content)
    positions = [rendered.index(name) for name in _BEYOND_ORDER]
    assert positions == sorted(positions)
    first = positions[0]
    if bundles:
        assert not set(_map_bundle()) & set(rendered)
        # The built bundle is the one ``/static/bundles/`` tag; everything in
        # ``rendered`` (``/static/js/``) after it is what follows it.
        bundle_at = content.index("/static/bundles/map.bundle.js")
        assert bundle_at < content.index("/static/js/beyond_switzerland_core.js")
    else:
        for before in (BOOT_FILE, *_map_bundle()):
            assert rendered.index(before) < first, before
    assert rendered.index("map_view_3d.js") < first


@pytest.mark.django_db
@pytest.mark.parametrize("bundles", [False, True])
def test_relief_tuning_loads_after_map_beyond_switzerland_for_staff_only(
    bundles: bool, settings: object
) -> None:
    """The staff tuning panel's script follows the runtime it tunes, and only
    a staff reader in the flag gets it.
    """
    settings.JS_BUNDLES = bundles  # type: ignore[attr-defined]
    rendered = {}
    for staff in (True, False):
        client = Client()
        client.force_login(UserFactory.create(is_staff=staff, is_superuser=staff))
        with override_flag("map_beyond_switzerland", active=True):
            content = client.get(reverse("public:map")).content.decode()
        rendered[staff] = _SCRIPT_SRC_RE.findall(content)
    staff_scripts = rendered[True]
    assert staff_scripts.count("map_relief_tuning.js") == 1
    assert staff_scripts.index("map_beyond_switzerland.js") < staff_scripts.index(
        "map_relief_tuning.js"
    )
    assert "map_relief_tuning.js" not in rendered[False]


@pytest.mark.django_db
@pytest.mark.parametrize("bundles", [False, True])
def test_layer_tuning_loads_after_the_map_bundle_for_staff_only(
    bundles: bool, settings: object
) -> None:
    """The staff overlay panel's core, then its script, after the bundle whose
    map they tune; a reader who is not staff gets neither.
    """
    settings.JS_BUNDLES = bundles  # type: ignore[attr-defined]
    pages = {}
    for staff in (True, False):
        client = Client()
        client.force_login(UserFactory.create(is_staff=staff, is_superuser=staff))
        pages[staff] = client.get(reverse("public:map")).content.decode()
    staff_scripts = _SCRIPT_SRC_RE.findall(pages[True])
    assert staff_scripts.count("map_layer_tuning.js") == 1
    core_at = staff_scripts.index("map_layer_tuning_core.js")
    assert core_at < staff_scripts.index("map_layer_tuning.js")
    if bundles:
        assert pages[True].index("/static/bundles/map.bundle.js") < pages[True].index(
            "/static/js/map_layer_tuning_core.js"
        )
    else:
        for before in _map_bundle():
            assert staff_scripts.index(before) < core_at, before
    for name in ("map_layer_tuning.js", "map_layer_tuning_core.js"):
        assert name not in _SCRIPT_SRC_RE.findall(pages[False]), name
