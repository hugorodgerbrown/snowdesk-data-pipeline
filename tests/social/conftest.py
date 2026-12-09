"""
tests/social/conftest.py — Shared settings for the social briefing tests (SNOW-1631).

Every test here runs with the Meta settings pointing at ``FakeGraph``'s
account and Page, a render token, the bucket's public origin and one admin
to mail. A test that needs a setting empty clears it itself. The site is
not production, so nothing asks GitHub to render (SNOW-1647); a test of
``dispatch_render`` opts in with ``production_dispatch``.
"""

from __future__ import annotations

import pytest
from pytest_django.fixtures import Settings

from tests.social.fake_graph import IG_USER_ID, PAGE_ID, TOKEN, VERSION

RENDER_TOKEN = "render-token-for-tests"
IMAGE_BASE = "https://social.example.test"
ADMIN = "hugo@example.com"


@pytest.fixture(autouse=True)
def _social_settings(settings: Settings) -> None:
    """Configure Meta, the render token, the image origin and ADMINS."""
    settings.META_PAGE_ID = PAGE_ID
    settings.META_IG_USER_ID = IG_USER_ID
    settings.META_PAGE_TOKEN = TOKEN
    settings.META_GRAPH_VERSION = VERSION
    settings.SOCIAL_RENDER_TOKEN = RENDER_TOKEN
    settings.SOCIAL_IMAGE_BASE_URL = IMAGE_BASE
    settings.ADMINS = [ADMIN]
    settings.SITE_ENVIRONMENT = "test"
    settings.SOCIAL_RENDER_DISPATCH_TOKEN = ""


DISPATCH_TOKEN = "github-token-for-tests"
DISPATCH_URL = (
    "https://api.github.com/repos/example/snowdesk/actions/workflows/"
    "social-briefing.yml/dispatches"
)


@pytest.fixture
def production_dispatch(settings: Settings) -> None:
    """Make the site production, with a dispatch token and a test repository."""
    settings.SITE_ENVIRONMENT = "production"
    settings.SOCIAL_RENDER_DISPATCH_TOKEN = DISPATCH_TOKEN
    settings.SOCIAL_RENDER_REPO = "example/snowdesk"
