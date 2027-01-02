"""
tests/public/test_llms_txt.py — Tests for the /llms.txt endpoint.

``/llms.txt`` is a machine-readable Markdown index following the
llmstxt.org convention (H1, blockquote summary, ``##`` link sections). It
gives an LLM or agent a single low-token entry point describing the site
and where the structured data lives. These tests guard the document shape
and that every link is an absolute URL derived from
``settings.SITE_BASE_URL`` so it resolves per environment.

Tests fetch the file over HTTP via the test ``Client`` so the assertions
cover the live response shape, headers, and templated URL substitution.
"""

from __future__ import annotations

from django.test import Client, override_settings


def _body() -> str:
    """Fetch ``/llms.txt`` via the test client and return the decoded body."""
    response = Client().get("/llms.txt")
    assert response.status_code == 200
    return response.content.decode("utf-8")


def test_llms_served_as_markdown() -> None:
    """``/llms.txt`` returns 200 with a ``text/markdown`` content type."""
    response = Client().get("/llms.txt")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/markdown")


def test_llms_starts_with_h1_project_name() -> None:
    """The document opens with the H1 project name, per the llmstxt.org spec."""
    body = _body()
    assert body.lstrip().startswith("# Snowdesk")


def test_llms_has_blockquote_summary() -> None:
    """A blockquote summary follows the H1."""
    body = _body()
    assert "\n> " in body


def test_llms_lists_core_pages() -> None:
    """The Pages section links the map and the how-to-read guide."""
    body = _body()
    assert "## Pages" in body
    assert "Avalanche map" in body
    assert "How to read a bulletin" in body
    assert "How accurate are snow forecasts?" in body
    assert "/forecast-accuracy/" in body


def test_llms_names_the_resorts_index_without_swiss() -> None:
    """SNOW-1509: the index lists resorts beyond Switzerland, so the line says so."""
    body = _body()
    assert "- [Ski resorts](" in body
    assert "Swiss ski resorts" not in body
    assert "by country and canton or area" in body


def test_llms_blockquote_names_all_three_providers() -> None:
    """SNOW-392: blockquote must name SLF, ALBINA, and Météo-France.

    llms.txt is the site's LLM-facing summary — if it still calls Snowdesk
    "Swiss avalanche bulletins" any LLM discovering the site through the
    llmstxt.org convention gets a stale picture of coverage.
    """
    body = _body()
    assert "SLF" in body
    assert "ALBINA" in body
    assert "Météo-France" in body
    assert "CAAML" in body


def test_llms_has_regions_section_with_one_url_per_country() -> None:
    """SNOW-392: ## Regions section carries one evergreen URL per country.

    Each URL is form-2 (no date segment) so it always resolves to today's
    bulletin. The four representative regions are chosen to reliably have
    a bulletin every day of the season.
    """
    body = _body()
    assert "## Regions" in body
    # One evergreen URL per country — form 2, no date segment.
    assert "/ch-4115/martigny-verbier/" in body
    assert "/at-07-12/silvretta-ost/" in body
    assert "/it-32-bz-18/dolomiti-di-gardena/" in body
    assert "/fr-03/mont-blanc/" in body
    # None of the region URLs carry a date segment.
    import re

    region_urls = re.findall(r"/(?:ch|at|it|fr)-[a-z0-9-]+/[a-z0-9-]+/", body)
    date_segment = re.compile(r"/\d{4}-\d{2}-\d{2}/?$")
    for url in region_urls:
        assert not date_segment.search(url), (
            f"region URL in llms.txt has a date segment: {url!r}"
        )


def test_llms_section_order_reads_top_down() -> None:
    """Pages → Regions → Data → Legal — the sections read top-down."""
    body = _body()
    pages = body.index("## Pages")
    regions = body.index("## Regions")
    data = body.index("## Data")
    legal = body.index("## Legal")
    assert pages < regions < data < legal


def test_llms_lists_data_endpoints() -> None:
    """The Data section surfaces the sitemap and the public JSON endpoints."""
    body = _body()
    assert "## Data" in body
    assert "/sitemap.xml" in body
    assert "/api/ratings/" in body
    assert "/api/regions.geojson" in body


def test_llms_lists_mcp_endpoint() -> None:
    """SNOW-391: the MCP server section links the JSON-RPC endpoint."""
    body = _body()
    assert "## MCP server" in body
    assert "/api/mcp/" in body
    assert "Model Context Protocol" in body


def test_llms_says_mcp_requires_an_account() -> None:
    """SNOW-1035: the MCP entry says OAuth is required and links discovery."""
    body = _body()
    assert "Requires a Snowdesk account" in body
    assert "OAuth 2.1" in body
    assert "/.well-known/oauth-protected-resource/api/mcp/" in body


def test_llms_mcp_section_mentions_trip_planning() -> None:
    """SNOW-1512: the MCP entry names the trip tools and the trips scope."""
    body = _body()
    mcp = body[body.index("## MCP server") : body.index("## Legal")]
    assert "Trip planning" in mcp
    assert "`find_trip_options`" in mcp
    assert "`trips` OAuth scope" in mcp


def test_llms_mcp_section_mentions_the_weather_tools() -> None:
    """SNOW-1794: the MCP entry names the six weather tools."""
    body = _body()
    mcp = body[body.index("## MCP server") : body.index("## Legal")]
    for tool in (
        "get_alps_week",
        "get_place_forecast",
        "get_measured_snow",
        "get_forecast_accuracy",
        "get_forecast_changes",
        "get_observations",
    ):
        assert f"`{tool}`" in mcp, tool


def test_llms_links_are_absolute_and_host_pinned() -> None:
    """Every Markdown link uses an absolute URL built from SITE_BASE_URL.

    The avalanche-map bullet links to /map/; the homepage bullet to /.
    """
    with override_settings(SITE_BASE_URL="https://snowdesk.info"):
        body = _body()
    assert "[Home](https://snowdesk.info/)" in body
    assert "[Avalanche map](https://snowdesk.info/map/)" in body
    assert "https://snowdesk.info/api/ratings/" in body
    # No environment-relative paths leaked in as bare links.
    assert "](/" not in body


def test_llms_url_derives_from_site_base_url() -> None:
    """Links are host-pinned per environment, not hard-coded to production.

    The avalanche-map bullet links to /map/; the homepage bullet to /.
    """
    with override_settings(SITE_BASE_URL="http://localhost:8000"):
        body = _body()
    assert "[Avalanche map](http://localhost:8000/map/)" in body


def test_llms_is_cacheable() -> None:
    """A short public Cache-Control header is set so agents can cache the index."""
    response = Client().get("/llms.txt")
    assert "max-age" in response["Cache-Control"]


def test_llms_no_cookie_vary_with_analytics_enabled() -> None:
    """SNOW-338 regression: Vary: Cookie absent on /llms.txt even (SNOW-1182: no analytics middleware).

    Nothing on this path may read request.user: that would make
    SessionMiddleware append Vary: Cookie and defeat Cache-Control: public
    CDN caching. (Until SNOW-1182 PostHog's middleware did, behind an
    exemption list; the test now guards the property itself.)
    """
    response = Client().get("/llms.txt")
    assert "public" in response.get("Cache-Control", ""), (
        f"Expected public in Cache-Control; got: {response.get('Cache-Control', '')!r}"
    )
    vary = response.get("Vary", "")
    assert "Cookie" not in vary, f"Vary: Cookie must not be set ; got: {vary!r}"
