"""
tests/mcp_server/test_ui_resources.py — Tests for apps.mcp_server.ui_resources.

Checks the registry's ``resources/list`` and ``resources/read`` shapes
against the MCP Apps spec (2026-01-26): a ``ui://`` URI, the
``text/html;profile=mcp-app`` MIME type, and CSP metadata on the content
item. The protocol-level round trip is in ``test_protocol.py``. For the
Alps' week view (SNOW-1795): every origin it loads is declared, and its
copied colours, dot sizes and grid thresholds equal their sources.
"""

from __future__ import annotations

import re

from django.conf import settings

from apps.mcp_server.ui_resources import (
    ALPS_WEEK_URI,
    DANGER_MAP_URI,
    RESOURCE_MIME_TYPE,
    UI_RESOURCES,
)
from apps.weather_site.services import snowfall


def test_every_resource_uses_the_ui_scheme_and_its_own_key() -> None:
    """Each registry key is its resource's ``ui://`` URI."""
    for uri, resource in UI_RESOURCES.items():
        assert uri.startswith("ui://")
        assert resource.uri == uri


def test_listing_omits_the_html() -> None:
    """The listing is metadata only — the HTML comes from ``resources/read``."""
    listing = UI_RESOURCES[DANGER_MAP_URI].listing()
    assert listing["mimeType"] == RESOURCE_MIME_TYPE
    assert "text" not in listing


def test_contents_carries_html_csp_and_border() -> None:
    """The content item holds the document and its ``_meta.ui`` block."""
    contents = UI_RESOURCES[DANGER_MAP_URI].contents()
    assert contents["mimeType"] == RESOURCE_MIME_TYPE
    assert "<title>Avalanche danger map</title>" in contents["text"]
    ui = contents["_meta"]["ui"]
    assert ui["prefersBorder"] is True
    assert {"https://cdn.jsdelivr.net"} <= set(ui["csp"]["resourceDomains"])


def test_view_loads_only_origins_its_csp_declares() -> None:
    """Every https:// origin the view's src/href attributes load is in the CSP."""
    resource = UI_RESOURCES[DANGER_MAP_URI]
    html = resource.contents()["text"]
    declared = set(resource.csp["resourceDomains"])
    for marker in ('src="https://', 'href="https://'):
        for chunk in html.split(marker)[1:]:
            origin = "https://" + chunk.split("/", 1)[0]
            assert origin in declared


def test_fallback_tile_origins_are_declared() -> None:
    """Every raster tile template the SVG fallback builds is in the CSP.

    The templates are JavaScript template literals, not ``src`` attributes,
    so the attribute scan above does not see them.
    """
    resource = UI_RESOURCES[DANGER_MAP_URI]
    html = resource.contents()["text"]
    declared = set(resource.csp["resourceDomains"])
    templates = html.split("`https://")[1:]
    assert len(templates) == 2
    for chunk in templates:
        assert "https://" + chunk.split("/", 1)[0] in declared


# ---------------------------------------------------------------------------
# The Alps' week view (SNOW-1795)
# ---------------------------------------------------------------------------


def _alps_week_html() -> str:
    """Return the Alps' week view's document."""
    return str(UI_RESOURCES[ALPS_WEEK_URI].contents()["text"])


def test_alps_week_loads_only_origins_its_csp_declares() -> None:
    """Every origin the view loads from is declared, and nothing more.

    It loads MapLibre from src/href attributes, the raster tiles from a
    template literal, and the positron style (fetched, so under
    ``connectDomains``) from a string constant.
    """
    resource = UI_RESOURCES[ALPS_WEEK_URI]
    html = _alps_week_html()
    declared = set(resource.csp["resourceDomains"])
    loaded = set()
    for marker in ('src="https://', 'href="https://', "`https://"):
        for chunk in html.split(marker)[1:]:
            loaded.add("https://" + chunk.split("/", 1)[0])
    assert loaded == {"https://cdn.jsdelivr.net", "https://tile.openstreetmap.org"}
    assert loaded <= declared
    style = re.search(r'BASEMAP_STYLE = "(https://[^/"]+)/', html)
    assert style is not None
    assert style.group(1) in resource.csp["connectDomains"]
    assert style.group(1) in declared
    assert declared == {
        "https://cdn.jsdelivr.net",
        "https://tiles.openfreemap.org",
        "https://tile.openstreetmap.org",
    }


def _light_tokens() -> dict[str, str]:
    """Return each ``--color-*`` token's light value: its first in main.css."""
    css = (settings.BASE_DIR / "src" / "css" / "main.css").read_text(encoding="utf-8")
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"--color-([\w-]+):\s*(#[0-9a-fA-F]{3,8})", css):
        tokens.setdefault(name, value.lower())
    return tokens


def test_alps_week_colours_are_the_snow_tokens() -> None:
    """The view's one TOKENS block equals src/css/main.css's light values."""
    html = _alps_week_html()
    block = re.search(r"const TOKENS = Object\.freeze\(\{(.*?)\}\);", html, re.DOTALL)
    assert block is not None
    copied = dict(re.findall(r'"([\w-]+)":\s*"(#[0-9a-f]{6})"', block.group(1)))
    assert {f"snow-{n}" for n in ("dry", "1", "2", "3", "4", "5")} <= set(copied)
    tokens = _light_tokens()
    for name, hex_value in copied.items():
        assert tokens[name] == hex_value, name
    # Nowhere else in the script does a snow colour appear as a literal.
    script = html.split("<script>", 1)[1]
    outside = script.replace(block.group(0), "")
    for hex_value in copied.values():
        assert hex_value not in outside


def test_alps_week_grid_key_numbers_are_snowfalls() -> None:
    """The grid key's cm bounds are the snowfall table's thresholds."""
    html = _alps_week_html()
    found = re.search(
        r"LEVEL_CM = Object\.freeze\(\{ light: (\d+), moderate: (\d+), heavy: (\d+) \}\)",
        html,
    )
    assert found is not None
    assert [float(n) for n in found.groups()] == [
        snowfall.LIGHT_FROM_CM,
        snowfall.MODERATE_FROM_CM,
        snowfall.HEAVY_FROM_CM,
    ]


def test_alps_week_dot_sizes_are_storm_maps() -> None:
    """DOT and RING are copied from static/js/storm_map.js unchanged."""
    html = _alps_week_html()
    page = (settings.BASE_DIR / "static" / "js" / "storm_map.js").read_text(
        encoding="utf-8"
    )
    for name in ("DOT", "RING"):
        pattern = rf"var {name} = Object\.freeze\(\{{(.*?)\}}\);"
        source = re.search(pattern, page, re.DOTALL)
        copy = re.search(pattern.replace("var", "const"), html, re.DOTALL)
        assert source is not None
        assert copy is not None
        assert copy.group(1).split() == source.group(1).split(), name
