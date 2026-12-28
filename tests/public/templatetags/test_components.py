"""
tests/public/templatetags/test_components.py — class strings for form controls.

``select_classes`` replaces the browser's own arrow, which sat hard against
the right border. These tests hold the two halves together: a select drawn
without the native arrow always has the drawn one and room for it, and every
``<select>`` styled as an input takes the select's classes.

SNOW-1742: ``keep_figures_whole`` keeps each figure of the map key's Your
season line on one line, so it breaks only after a " · ".
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Template
from django.utils.safestring import SafeString

from apps.accounts.forms import TimeZoneForm
from apps.public.templatetags.components import (
    input_classes,
    keep_figures_whole,
    select_classes,
)

_SELECT_TAG = re.compile(r"<select\b(?:\{%.*?%\}|[^>])*>", re.S)


@pytest.mark.parametrize(("size", "room"), [("standard", "pr-10"), ("compact", "pr-7")])
def test_select_swaps_the_native_arrow_for_ours(size: str, room: str) -> None:
    """Each size drops the native arrow, draws the chevron and leaves it room."""
    classes = select_classes(size=size).split()

    assert {"appearance-none", "bg-(image:--select-chevron)", room} <= set(classes)


def test_select_keeps_the_input_chrome_and_the_extras() -> None:
    """A select is an input plus the chevron, with the call site's own extras."""
    classes = select_classes(size="compact", extra="mt-0.5").split()

    assert set(input_classes(size="compact").split()) < set(classes)
    assert classes[-1] == "mt-0.5"


def test_an_unknown_size_falls_back_to_standard() -> None:
    """An unknown size gives the standard select, as it does for an input."""
    assert select_classes(size="huge") == select_classes(size="standard")


def test_the_time_zone_select_draws_the_chevron() -> None:
    """Settings' time-zone field, styled in Python, takes the select's classes."""
    assert "bg-(image:--select-chevron)" in str(TimeZoneForm()["time_zone"])


def test_no_template_styles_a_select_as_a_text_input() -> None:
    """``input_classes`` on a ``<select>`` brings back the jammed native arrow."""
    root = Path(settings.BASE_DIR)
    offenders = [
        str(path.relative_to(root))
        for folder in ("apps", "templates")
        for path in (root / folder).rglob("*.html")
        for tag in _SELECT_TAG.findall(path.read_text())
        if "input_classes" in tag
    ]

    assert offenders == []


_NBSP = "\u00a0"


def test_keep_figures_whole_breaks_only_after_a_separator() -> None:
    """Spaces inside a figure, and before each "·", no longer break."""
    line = "Your recordings · Sun 21 Dec · 22.8 km · 2,322 m ↓"

    kept = keep_figures_whole(line)

    assert kept == (
        f"Your{_NBSP}recordings{_NBSP}· Sun{_NBSP}21{_NBSP}Dec{_NBSP}· "
        f"22.8{_NBSP}km{_NBSP}· 2,322{_NBSP}m{_NBSP}↓"
    )
    assert kept.count(" ") == 3


def test_keep_figures_whole_leaves_a_line_without_separators() -> None:
    """A translation that drops the separator wraps as it always did."""
    assert keep_figures_whole("Saison 22,8 km") == "Saison 22,8 km"
    assert keep_figures_whole(None) == ""


def test_keep_figures_whole_keeps_a_safe_line_safe() -> None:
    """``is_safe``: a line ``blocktrans asvar`` escaped is not escaped twice."""
    rendered = Template("{% load components %}{{ line|keep_figures_whole }}").render(
        Context({"line": SafeString("A &amp; B · C")})
    )

    assert rendered == f"A{_NBSP}&amp;{_NBSP}B{_NBSP}· C"
