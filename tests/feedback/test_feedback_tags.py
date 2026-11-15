"""
tests/feedback/test_feedback_tags.py — {% feedback_url %} (SNOW-1503).

The tag carries the current page as ?from=, and falls back to the bare page
when there is no real request.
"""

from __future__ import annotations

from django.template import Context, Template
from django.test import RequestFactory


def test_carries_the_current_page(rf: RequestFactory) -> None:
    """The URL names the page it was rendered on, encoded."""
    request = rf.get("/map/", {"d": "2026-12-01"})
    out = Template("{% load feedback_tags %}{% feedback_url %}").render(
        Context({"request": request})
    )
    assert out == "/feedback/?from=%2Fmap%2F%3Fd%3D2026-12-01"


def test_without_a_request_it_is_the_bare_page() -> None:
    """An email or a request-less render gets the plain URL."""
    out = Template("{% load feedback_tags %}{% feedback_url %}").render(Context({}))
    assert out == "/feedback/"
