"""
tests/public/templatetags/test_components.py — class strings for form controls.

``select_classes`` replaces the browser's own arrow, which sat hard against
the right border. These tests hold the two halves together: a select drawn
without the native arrow always has the drawn one and room for it, and every
``<select>`` styled as an input takes the select's classes.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings

from apps.accounts.forms import TimeZoneForm
from apps.public.templatetags.components import input_classes, select_classes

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
