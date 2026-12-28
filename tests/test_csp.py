"""Tests for the Content Security Policy wiring (django-csp-plus).

Dev/test settings (``config.settings.development``) enable CSP in
report-only mode, so every HTML response should carry
``Content-Security-Policy-Report-Only`` with our baseline directives.
``/admin/`` is explicitly exempted; JSON responses do not receive the
header (built-in content-type filter).

``CSP_ENABLED`` and ``CSP_REPORT_ONLY`` are read at middleware import
time by django-csp-plus, so these tests deliberately do not use
``override_settings`` to toggle them — they assert the dev baseline
instead.

The basemap-origin tests do the opposite (SNOW-626): they name the
origin they exercise via ``_basemap_style_url`` rather than asserting
the packaged default, because ``OPENFREEMAP_STYLE_URL`` is env-derived
and any developer whose ``.env`` carries the self-hosted production
value would otherwise see them fail for reasons unrelated to their work.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import pytest
from csp.policy import clear_cache
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, override_settings

from config.settings.base import basemap_origin, csp_defaults, optional_basemap_origin

REPORT_ONLY_HEADER = "Content-Security-Policy-Report-Only"
ENFORCING_HEADER = "Content-Security-Policy"


def _csp(response: Any) -> str:
    """Return the CSP-Report-Only header as a string, or empty if absent."""
    return str(response.headers.get(REPORT_ONLY_HEADER, ""))


def _sources(policy: str, directive: str) -> set[str]:
    """Return one directive's source expressions as a set of whole tokens.

    Asserting ``"https://host" in policy`` instead is a substring test over
    the entire header, and it passes on an origin that merely *contains*
    the expected one — ``https://host.example.invalid`` satisfies it, as
    does a match inside some other directive entirely. CodeQL flags that
    shape as ``py/incomplete-url-substring-sanitization``; here it is a
    weak assertion rather than a vulnerability, since the policy is one we
    generate, but the exact-token form is both stronger and quieter.

    Args:
        policy: A CSP header value, directives separated by ``;``.
        directive: The directive name to read, e.g. ``"connect-src"``.

    Returns:
        The directive's source expressions, or an empty set when the
        directive is absent — which fails the caller's membership
        assertion, as it should.

    """
    for chunk in policy.split(";"):
        name, _, sources = chunk.strip().partition(" ")
        if name == directive:
            return set(sources.split())
    return set()


@contextmanager
def _basemap_style_url(style_url: str) -> Generator[str, None, None]:
    """Point the basemap settings — and the derived CSP — at ``style_url``.

    ``OPENFREEMAP_ORIGIN`` and ``CSP_DEFAULTS`` are both computed once at
    ``config.settings.base`` import time, so overriding
    ``OPENFREEMAP_STYLE_URL`` on its own recomputes neither. All three are
    overridden together here, with the derived pair built by the same two
    callables the settings module itself calls — so the override cannot
    encode a different derivation from production's.

    django-csp-plus caches the assembled policy (``csp::rules``), which
    outlives a single request, so the cache is cleared on both entry and
    exit; the surrounding tests must not see this policy either.
    """
    origin = basemap_origin(style_url)
    with override_settings(
        OPENFREEMAP_STYLE_URL=style_url,
        OPENFREEMAP_ORIGIN=origin,
        CSP_DEFAULTS=csp_defaults(origin),
    ):
        clear_cache()
        try:
            yield origin
        finally:
            clear_cache()


@pytest.mark.django_db
def test_csp_header_present_on_home_page() -> None:
    """The home page carries a report-only CSP header."""
    response = Client().get("/")
    assert response.status_code == 200
    assert REPORT_ONLY_HEADER in response.headers
    # And not the enforcing variant — report-only is the initial posture.
    assert ENFORCING_HEADER not in response.headers


@pytest.mark.django_db
def test_csp_header_present_on_map_page() -> None:
    """The canonical map page (/) carries a report-only CSP header.

    SNOW-344: /map/ is now a 301 redirect; the live map page is /.
    """
    response = Client().get("/")
    assert response.status_code == 200
    assert REPORT_ONLY_HEADER in response.headers


@pytest.mark.django_db
def test_csp_allows_maplibre_tile_origin() -> None:
    """The baseline policy allowlists the MapLibre tile origin in connect-src."""
    with _basemap_style_url("https://tiles.example.test/styles/liberty") as origin:
        response = Client().get("/")
        policy = _csp(response)
    assert "connect-src" in policy
    assert origin in policy


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("style_url", "expected_origin"),
    [
        # The packaged default (the public OpenFreeMap volunteer tier)...
        (
            "https://tiles.openfreemap.org/styles/liberty",
            "https://tiles.openfreemap.org",
        ),
        # ...the self-hosted production origin (SNOW-485)...
        (
            "https://tiles.snowdesk-data.info/styles/liberty",
            "https://tiles.snowdesk-data.info",
        ),
        # ...and a port-bearing URL, which is a valid origin too.
        ("http://localhost:8080/styles/liberty", "http://localhost:8080"),
    ],
)
def test_csp_connect_src_derived_from_openfreemap_style_url(
    style_url: str, expected_origin: str
) -> None:
    """connect-src allowlists OPENFREEMAP_ORIGIN, derived from OPENFREEMAP_STYLE_URL.

    SNOW-242: the two settings are derived from a single env-configurable
    value so they never drift. SNOW-626: driving several values through
    the derivation pins that contract without depending on which one the
    ambient environment happens to carry.
    """
    with _basemap_style_url(style_url) as origin:
        assert origin == expected_origin
        assert settings.OPENFREEMAP_ORIGIN == expected_origin
        assert settings.OPENFREEMAP_STYLE_URL.startswith(settings.OPENFREEMAP_ORIGIN)

        response = Client().get("/")
        policy = _csp(response)

    assert expected_origin in policy


@pytest.mark.django_db
def test_csp_allows_the_origin_of_every_basemap_in_the_catalogue() -> None:
    """SNOW-833: every BASEMAP_STYLES entry's own origin reaches connect-src.

    A basemap the user can pick from the ``#basemap-menu`` popover but whose
    origin the policy omits renders blank under enforcement. Adding a
    candidate is a two-line change — one in the catalogue, one in the policy
    — and nothing but this test connects them.

    Origins only. The tiles a style *points at* can live on other hosts
    entirely (swisstopo's five shards are exactly that case) and are not
    discoverable without fetching the style, which a unit test must not do;
    ``test_csp_allows_every_swisstopo_tile_shard`` pins those separately.
    """
    connect_src = _sources(_csp(Client().get("/")), "connect-src")

    for key, style_url in settings.BASEMAP_STYLES.items():
        origin = basemap_origin(style_url)
        assert origin in connect_src, (
            f"BASEMAP_STYLES[{key!r}] is served from {origin}, which is not in "
            f"the CSP connect-src list — the basemap will render blank once "
            f"CSP_REPORT_ONLY is False."
        )


@pytest.mark.django_db
def test_csp_allows_every_swisstopo_tile_shard() -> None:
    """SNOW-833: connect-src names all five sharded swisstopo tile hosts.

    The swisstopo style JSON names only ``vectortiles.geo.admin.ch``, but
    the ``tiles`` array in each source's TileJSON fans the tiles themselves
    out across ``vectortiles0…4.geo.admin.ch``. Allowlisting the host in the
    style URL is therefore not enough, and CSP has no wildcard that matches
    a subdomain prefix — every shard has to be named.

    The failure this pins is silent while the policy is report-only, which
    is how it survived: the shards were missing for the whole life of the
    swisstopo basemaps and nothing broke, because nothing was enforcing.
    """
    connect_src = _sources(_csp(Client().get("/")), "connect-src")

    # Spelled out here rather than imported from settings: asserting
    # SWISSTOPO_TILE_SHARDS against a policy built from SWISSTOPO_TILE_SHARDS
    # would only prove the constant equals itself. These are the hosts the
    # live TileJSONs actually name.
    expected = {"https://vectortiles.geo.admin.ch"} | {
        f"https://vectortiles{shard}.geo.admin.ch" for shard in range(5)
    }

    # Subset comparison, not a per-host ``in`` test: a URL literal on the
    # left of ``in`` is the shape CodeQL reports as
    # py/incomplete-url-substring-sanitization, and the set difference names
    # every missing host at once when this fails.
    assert expected <= connect_src, (
        f"connect-src is missing {sorted(expected - connect_src)} — the "
        f"swisstopo basemaps will render blank once CSP_REPORT_ONLY is False."
    )


@pytest.mark.django_db
def test_csp_allows_both_3d_elevation_origins() -> None:
    """SNOW-1445: /map/'s 3D view reads Mapterhorn's tiles and falls back to AWS's.

    Both are fetched by the map's ``map3ddem://`` protocol handler, so both
    belong in connect-src; a missing fallback would only show during a
    Mapterhorn outage, as a flat map.
    """
    connect_src = _sources(_csp(Client().get("/")), "connect-src")
    expected = {"https://tiles.mapterhorn.com", "https://s3.amazonaws.com"}
    assert expected <= connect_src, (
        f"connect-src is missing {sorted(expected - connect_src)}"
    )


@pytest.mark.django_db
def test_csp_dem_origin_is_derived_from_the_setting_and_moves_with_it() -> None:
    """SNOW-1444: connect-src names the origin of ``MAP_3D_DEM_TILE_URL``.

    The 3D map moves to our own copy of the elevation tiles by changing
    the setting, so the policy has to follow it rather than name Mapterhorn
    itself; otherwise the switch blanks the terrain once CSP enforces.
    """
    assert settings.MAP_3D_DEM_TILE_ORIGIN == basemap_origin(
        settings.MAP_3D_DEM_TILE_URL
    )
    origin = "https://tiles.example.test"
    tile_origin = basemap_origin(settings.OPENFREEMAP_STYLE_URL)
    with override_settings(
        CSP_DEFAULTS=csp_defaults(tile_origin, dem_origin=origin),
    ):
        clear_cache()
        try:
            connect_src = _sources(_csp(Client().get("/")), "connect-src")
        finally:
            clear_cache()
    assert origin in connect_src
    assert "https://tiles.mapterhorn.com" not in connect_src


def test_csp_names_no_slope_raster_origin() -> None:
    """SNOW-1073: swisstopo's slope raster is gone.

    The map's slope layer is painted from the terrain-class tiles now, and
    the settings that derived its origin no longer exist to drift back in.
    SNOW-1260 put ``wmts.geo.admin.ch`` back in the policy for a different
    layer — the ski-touring routes the route draw mode shows — under its own
    fixed ``SWISSTOPO_WMTS_ORIGIN``, so the origin's presence is asserted
    as that one value and nothing derived from a slope setting.
    """
    policy = settings.CSP_DEFAULTS
    for directive in ("connect-src", "img-src"):
        hosts = [src for src in policy[directive] if "wmts.geo.admin.ch" in src]
        assert hosts == [settings.SWISSTOPO_WMTS_ORIGIN]
    assert not hasattr(settings, "SLOPE_TILE_URL")
    assert not hasattr(settings, "SLOPE_TILE_ORIGIN")


def test_csp_defaults_take_no_slope_origin() -> None:
    """The ``slope_origin`` keyword went with the layer.

    A caller still passing it is a caller that still thinks the raster is
    there, so it must fail loudly rather than be ignored.
    """
    with pytest.raises(TypeError):
        # Passed as a mapping so the stale keyword reaches the call at run
        # time without the call site itself reading as a mistake.
        stale: dict[str, str] = {"slope_origin": "https://x.test"}
        csp_defaults("https://tiles.example.test", **stale)


@pytest.mark.django_db
def test_csp_allows_terrain_class_origin_in_connect_and_img_src() -> None:
    """SNOW-978: the terrain-class tile origin reaches connect-src AND img-src.

    The map's protocol handler ``fetch()``es each class tile and decodes it
    with ``createImageBitmap``, so both directives must name the origin.
    """
    origin = "https://tiles.example.test"
    tile_origin = basemap_origin(settings.OPENFREEMAP_STYLE_URL)
    with override_settings(
        CSP_DEFAULTS=csp_defaults(tile_origin, terrain_class_origin=origin),
    ):
        clear_cache()
        try:
            policy = _csp(Client().get("/"))
        finally:
            clear_cache()

    connect_src = policy.split("connect-src")[1].split(";")[0]
    img_src = policy.split("img-src")[1].split(";")[0]
    assert origin in connect_src
    assert origin in img_src


def test_csp_defaults_omit_the_terrain_class_origin_when_unset() -> None:
    """No terrain-class origin means no extra token in either directive."""
    policy = csp_defaults("https://tiles.example.test", terrain_class_origin=None)
    assert policy["img-src"] == ["'self'", "data:", settings.SWISSTOPO_WMTS_ORIGIN]
    assert None not in policy["connect-src"]


def test_csp_lists_the_40_m_tile_origin_once() -> None:
    """SNOW-1728: in both directives, and not twice on the class tiles' host."""
    tiles = "https://tiles.example.test"
    other = csp_defaults(
        "https://style.example.test",
        terrain_class_origin=tiles,
        terrain_msa_origin="https://msa.example.test",
    )
    same = csp_defaults(
        "https://style.example.test",
        terrain_class_origin=tiles,
        terrain_msa_origin=tiles,
    )
    alone = csp_defaults("https://style.example.test", terrain_msa_origin=tiles)
    for directive in ("img-src", "connect-src"):
        assert "https://msa.example.test" in other[directive]
        assert same[directive].count(tiles) == 1
        assert alone[directive].count(tiles) == 1
    assert settings.TERRAIN_MSA_TILE_ORIGIN == optional_basemap_origin(
        settings.TERRAIN_MSA_TILE_URL
    )


def test_an_empty_terrain_class_url_derives_no_origin_and_does_not_raise() -> None:
    """SNOW-978: ``TERRAIN_CLASS_TILE_URL`` defaults to "" — the feature off.

    ``basemap_origin("")`` raises ``ImproperlyConfigured``, so the setting
    goes through ``optional_basemap_origin``; an empty value yields None
    and a set one is still held to the absolute-URL guard, including a
    local http origin with a port (the dev fixture's shape).
    """
    assert optional_basemap_origin("") is None
    assert (
        optional_basemap_origin(
            "http://localhost:3000/dev/terrain-class/v1/{z}/{x}/{y}.png"
        )
        == "http://localhost:3000"
    )
    with pytest.raises(ImproperlyConfigured):
        optional_basemap_origin("tiles.example.test/{z}/{x}/{y}.png")
    assert settings.TERRAIN_CLASS_TILE_ORIGIN == optional_basemap_origin(
        settings.TERRAIN_CLASS_TILE_URL
    )


def test_openfreemap_style_url_validation_failure_mode() -> None:
    """A scheme-less OPENFREEMAP_STYLE_URL trips base.py's startup guard.

    SNOW-242: an absolute URL is required because the CSP origin is
    derived from it — a bare host would yield ``://`` in connect-src and
    break tile loading at runtime instead of at startup. SNOW-626: the
    guard lives in ``basemap_origin()``, so this drives it directly
    rather than re-deriving ``urlsplit``'s behaviour by hand.
    """
    with pytest.raises(ImproperlyConfigured):
        basemap_origin("tiles.openfreemap.org/styles/liberty")

    # A port-bearing URL is still a valid origin — scheme + host:port.
    assert (
        basemap_origin("https://host.example:8080/styles/liberty")
        == "https://host.example:8080"
    )

    # And the value the running environment supplied is itself absolute:
    # settings imported at all means the guard passed.
    assert settings.OPENFREEMAP_ORIGIN == basemap_origin(settings.OPENFREEMAP_STYLE_URL)


@pytest.mark.django_db
def test_csp_contains_script_nonce() -> None:
    """script-src includes a concrete nonce (placeholder replaced at request time)."""
    response = Client().get("/")
    policy = _csp(response)
    assert "script-src" in policy
    # "'nonce-{nonce}'" in CSP_DEFAULTS is replaced with a real base64 value;
    # the literal placeholder must not leak into the emitted header.
    assert "{nonce}" not in policy
    assert "'nonce-" in policy


@pytest.mark.django_db
def test_csp_media_src_allows_our_own_clip() -> None:
    """The first-launch intro plays its weather clip from our own origin."""
    assert "media-src 'self'" in _csp(Client().get("/"))


@pytest.mark.django_db
def test_csp_worker_src_allows_blob_and_self() -> None:
    """worker-src covers blob: (MapLibre) and 'self' (our /sw.js)."""
    response = Client().get("/")
    policy = _csp(response)
    assert "worker-src" in policy
    assert "blob:" in policy


@pytest.mark.django_db
def test_csp_defaults_are_locked_down() -> None:
    """default-src is 'none' and frame-ancestors 'none' (clickjacking)."""
    response = Client().get("/")
    policy = _csp(response)
    assert "default-src 'none'" in policy
    assert "frame-ancestors 'none'" in policy


@pytest.mark.django_db
def test_csp_header_absent_on_admin() -> None:
    """CSP is intentionally skipped on /admin/ via CSP_FILTER_REQUEST_FUNC."""
    from tests.factories import UserFactory

    UserFactory.create(email="admin@example.com", is_superuser=True, is_staff=True)
    client = Client()
    client.login(username="admin@example.com", password="pass")  # noqa: S106
    response = client.get("/admin/")
    assert response.status_code == 200
    assert REPORT_ONLY_HEADER not in response.headers
    assert ENFORCING_HEADER not in response.headers


@override_settings(
    ADMIN_HOST="admin.example.test",
    ALLOWED_HOSTS=["admin.example.test", "testserver"],
)
def test_csp_is_skipped_on_the_admin_host() -> None:
    """SNOW-1612: every path on ADMIN_HOST is exempted, as /admin/ is."""
    from django.test import RequestFactory

    skip = settings.CSP_FILTER_REQUEST_FUNC
    assert skip(RequestFactory(HTTP_HOST="admin.example.test").get("/")) is False
    assert skip(RequestFactory(HTTP_HOST="admin.example.test").get("/x/")) is False
    assert skip(RequestFactory().get("/")) is True
    assert skip(RequestFactory().get("/admin/")) is False


@pytest.mark.django_db
def test_csp_header_absent_on_json_response() -> None:
    """The built-in response filter limits CSP to text/html responses."""
    response = Client().get("/api/regions.geojson?country=ch")
    assert response.status_code == 200
    assert REPORT_ONLY_HEADER not in response.headers
    assert ENFORCING_HEADER not in response.headers


@pytest.mark.django_db
def test_csp_nonce_token_not_double_wrapped() -> None:
    """script-src nonce must be well-formed and not double-wrapped.

    CSP_DEFAULTS used to carry ``'nonce-{nonce}'`` (with surrounding single
    quotes), which caused django-csp-plus to emit ``'nonce-'nonce-<b64>''``
    — a double-wrapped value that browsers reject.  After the fix the
    placeholder is bare ``{nonce}`` and django-csp-plus emits a correctly
    quoted ``'nonce-<b64>'``.
    """
    response = Client().get("/")
    policy = _csp(response)
    # Well-formed nonce present.
    assert "'nonce-" in policy
    # Malformed double-wrap must not appear.
    assert "'nonce-'nonce-" not in policy


@pytest.mark.django_db
def test_csp_no_unpkg_origin() -> None:
    """unpkg.com must not appear in CSP headers now that assets are self-hosted.

    htmx and MapLibre GL are vendored into static/ (SNOW-169), so there is no
    longer any reason to allowlist the unpkg CDN in script-src or style-src.
    """
    # SNOW-344: /map/ is now a 301 redirect; only test the live page at /.
    response = Client().get("/")
    policy = _csp(response)
    assert "unpkg.com" not in policy, (
        f"unpkg.com unexpectedly present in CSP header for /: {policy}"
    )


@pytest.mark.django_db
def test_home_template_renders_nonce_on_inline_script() -> None:
    """templates/includes/theme_head.html injects request.csp_nonce."""
    response = Client().get("/")
    assert response.status_code == 200
    body = response.content.decode()
    # The dark-mode init script appears on every public page; its nonce
    # attribute must be populated with the same value that appears in
    # the CSP header.
    assert '<script nonce="' in body
    # Extract the script nonce and confirm it appears in the policy.
    script_nonce = body.split('<script nonce="', 1)[1].split('"', 1)[0]
    assert script_nonce
    assert f"'nonce-{script_nonce}'" in _csp(response)


def test_csp_defaults_admit_the_analytics_origin_to_script_and_connect_src() -> None:
    """SNOW-1180: the fivebar origin loads the tag's script and takes its sends."""
    origin = "https://fiveb.ar"
    policy = csp_defaults("https://tiles.example.test", analytics_origin=origin)
    assert origin in policy["script-src"]
    assert origin in policy["connect-src"]
    assert origin not in policy["img-src"]


def test_csp_defaults_omit_the_analytics_origin_when_unset() -> None:
    """No FIVEBAR_DOMAIN means fivebar is in no directive."""
    policy = csp_defaults("https://tiles.example.test")
    assert policy["script-src"] == ["'self'", "{nonce}"]
    assert all("fiveb.ar" not in src for src in policy["connect-src"])


def test_csp_defaults_admit_the_site_origin_to_form_action() -> None:
    """SNOW-1541: the explorer's sign-out form posts to Snowdesk's origin."""
    policy = csp_defaults(
        "https://tiles.example.test", site_origin="https://snowdesk.info"
    )
    assert policy["form-action"] == ["'self'", "https://snowdesk.info"]


def test_csp_defaults_keep_form_action_to_self_without_a_site_origin() -> None:
    """No site origin leaves form-action at 'self' alone."""
    policy = csp_defaults("https://tiles.example.test")
    assert policy["form-action"] == ["'self'"]


def test_the_settings_policy_names_site_base_urls_origin_in_form_action() -> None:
    """The live policy's form-action follows SITE_BASE_URL."""
    origin = basemap_origin(settings.SITE_BASE_URL)
    assert origin in settings.CSP_DEFAULTS["form-action"]


@pytest.mark.django_db
def test_the_explorer_hosts_policy_lets_its_sign_out_form_post_to_snowdesk() -> None:
    """SNOW-1541: on gpx.snowdesk.info, form-action admits snowdesk.info.

    'self' there is the explorer's own origin, so without the site origin a
    browser enforcing the policy would block the account menu's sign-out
    POST to Snowdesk.
    """
    host = "gpx.example.test"
    with override_settings(
        EXPLORER_HOST=host,
        ALLOWED_HOSTS=[host, "testserver"],
        SITE_BASE_URL="https://snowdesk.example.test",
        CSP_DEFAULTS=csp_defaults(
            settings.OPENFREEMAP_ORIGIN,
            site_origin="https://snowdesk.example.test",
        ),
    ):
        clear_cache()
        try:
            policy = _csp(Client(HTTP_HOST=host).get("/"))
        finally:
            clear_cache()
    assert "https://snowdesk.example.test" in _sources(policy, "form-action")
