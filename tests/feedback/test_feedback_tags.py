"""
tests/feedback/test_feedback_tags.py — {% feedback_url %} (SNOW-1503).

The tag carries the current page as ?from=, and falls back to the bare page
when there is no real request. On the sign-in and feedback pages it carries
the page they were reached from instead, so it never nests (SNOW-1587).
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


def test_on_the_feedback_page_it_names_the_origin(rf: RequestFactory) -> None:
    """The footer link on /feedback/ points back to the page, not to itself."""
    request = rf.get("/feedback/", {"from": "/resorts/saas-fee/"})
    out = Template("{% load feedback_tags %}{% feedback_url %}").render(
        Context({"request": request})
    )
    assert out == "/feedback/?from=%2Fresorts%2Fsaas-fee%2F"


def test_on_the_sign_in_page_it_names_the_origin(rf: RequestFactory) -> None:
    """The feedback link on sign-in names the page sign-in was reached from."""
    request = rf.get("/account/sign-in/", {"next": "/map/"})
    out = Template("{% load feedback_tags %}{% feedback_url %}").render(
        Context({"request": request})
    )
    assert out == "/feedback/?from=%2Fmap%2F"
