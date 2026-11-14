"""
tests/templates/includes/test_map_overlay_toggle.py — the map panel switch strip.

Renders ``includes/_map_overlay_toggle.html`` with ``render_to_string``, with
no test client and no database. SNOW-1498 taught it to pass ``checked`` and
``name`` through to ``includes/_switch.html`` for the region alerts switch.
These tests pin both halves of that: a caller that passes them gets them on
the input, and the existing map controls, which pass neither, render an
unnamed, unchecked input as before.
"""

from __future__ import annotations

import re

from django.template.loader import render_to_string

TEMPLATE = "includes/_map_overlay_toggle.html"


def _input_tag(html: str) -> str:
    """
    Return the strip's one checkbox ``<input>`` tag.

    Args:
        html: The rendered strip.

    Returns:
        The input tag's source.

    """
    tags: list[str] = re.findall(r"<input\b[^>]*>", html)
    assert len(tags) == 1, tags
    return tags[0]


def test_existing_callers_render_an_unnamed_unchecked_input() -> None:
    """With neither parameter, the input has no name and is not checked."""
    html = render_to_string(
        TEMPLATE, {"id": "map-routes-overlay-toggle", "label": "Show on the map"}
    )
    tag = _input_tag(html)
    assert 'id="map-routes-overlay-toggle"' in tag
    assert "name=" not in tag
    assert "checked" not in tag
    assert '<label for="map-routes-overlay-toggle"' in html


def test_checked_and_name_reach_the_input() -> None:
    """Both parameters pass straight through to the switch's input."""
    html = render_to_string(
        TEMPLATE,
        {
            "id": "region-alerts-toggle",
            "label": "Alerts for this region",
            "checked": True,
            "name": "alerts",
        },
    )
    tag = _input_tag(html)
    assert 'name="alerts"' in tag
    assert "checked" in tag


def test_name_without_checked_stays_unchecked() -> None:
    """A named switch that is off renders unchecked."""
    html = render_to_string(
        TEMPLATE,
        {
            "id": "region-alerts-toggle",
            "label": "Alerts for this region",
            "checked": False,
            "name": "alerts",
        },
    )
    tag = _input_tag(html)
    assert 'name="alerts"' in tag
    assert "checked" not in tag
