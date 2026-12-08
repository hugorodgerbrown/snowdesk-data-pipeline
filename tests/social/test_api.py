"""
tests/social/test_api.py — The render job's endpoints (SNOW-1631).

Covers ``apps/social/api.py``: 401 without the bearer token, with the wrong
one, and whenever ``SOCIAL_RENDER_TOKEN`` is empty; the GET writing nothing,
including the rotation preview when the day has no row; 400 on a bad
payload; 409 when ``SOCIAL_IMAGE_BASE_URL`` is empty; ``PENDING → READY``; the failure callback recording the error at RENDER (the row stays
PENDING for the next run) and mailing admins; 409 when the row is past PENDING; 404 for no row.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from pytest_django.fixtures import Settings

from apps.social.models import SocialPost
from tests.factories import ResortFactory, SocialPostFactory
from tests.public.test_social_briefing import DAY, verbier_scene
from tests.social.conftest import IMAGE_BASE, RENDER_TOKEN

pytestmark = pytest.mark.django_db

STATUS = SocialPost.STATUS
URLS = [f"{IMAGE_BASE}/briefing/{DAY}/verbier-{n}.jpg" for n in range(1, 6)]


def _auth(token: str = RENDER_TOKEN) -> dict[str, Any]:
    """Return the Authorization header for ``token``."""
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def _get(day: str = DAY.isoformat(), **headers: Any) -> Any:
    """GET the day's briefing."""
    url = reverse("social:api_briefing_day", args=[day])
    return Client().get(url, **headers)


def _post(name: str, pk: int, body: Any, **headers: Any) -> Any:
    """POST JSON to ``social:<name>`` for row ``pk``."""
    payload = body if isinstance(body, str) else json.dumps(body)
    return Client(enforce_csrf_checks=True).post(
        reverse(f"social:{name}", args=[pk]),
        data=payload,
        content_type="application/json",
        **headers,
    )


class TestAuth:
    """Only the render job's token gets in."""

    def test_no_token_is_401(self) -> None:
        """No Authorization header."""
        assert _get().status_code == 401

    def test_the_wrong_token_is_401(self) -> None:
        """A different bearer token."""
        assert _get(**_auth("guess")).status_code == 401

    def test_a_non_bearer_scheme_is_401(self) -> None:
        """Basic is not Bearer."""
        assert _get(HTTP_AUTHORIZATION=f"Basic {RENDER_TOKEN}").status_code == 401

    def test_an_empty_setting_refuses_everyone(self, settings: Settings) -> None:
        """Empty SOCIAL_RENDER_TOKEN: even an empty bearer is refused."""
        settings.SOCIAL_RENDER_TOKEN = ""
        assert _get(HTTP_AUTHORIZATION="Bearer ").status_code == 401

    def test_the_posts_need_the_token_too(self) -> None:
        """ready and failed refuse without it, and change nothing."""
        post = SocialPostFactory.create(day=DAY)
        assert (
            _post("api_briefing_ready", post.pk, {"image_urls": URLS}).status_code
            == 401
        )
        assert (
            _post(
                "api_briefing_failed", post.pk, {"stage": "render", "message": "x"}
            ).status_code
            == 401
        )
        post.refresh_from_db()
        assert post.status == STATUS.PENDING


class TestBriefingDay:
    """GET /api/social/briefing/<date>/ writes nothing."""

    def test_returns_the_day_s_row(self) -> None:
        """The row, its slide paths and caption."""
        resort = ResortFactory.create(name="Verbier")
        post = SocialPostFactory.create(day=DAY, resort=resort, caption="Hi")
        body = _get(**_auth()).json()
        assert body["id"] == post.pk
        assert body["status"] == "PENDING"
        assert body["resort"] == "verbier"
        assert body["caption"] == "Hi"
        assert body["preview"] is False
        assert body["slides"] == [
            reverse("public:briefing_slide", args=["verbier", DAY.isoformat(), n])
            for n in range(1, 6)
        ]

    def test_previews_the_rotation_without_writing(self) -> None:
        """No row: the rotation's pick, and still no row."""
        verbier_scene()
        response = _get(**_auth())
        assert response.status_code == 200
        body = response.json()
        assert body["id"] is None
        assert body["preview"] is True
        assert body["resort"] == "verbier"
        assert len(body["slides"]) == 5
        assert not SocialPost.objects.exists()

    def test_preview_with_no_resort(self) -> None:
        """Nothing qualifies: no resort, no slides, nothing written."""
        body = _get(**_auth()).json()
        assert body["resort"] is None
        assert body["slides"] == []
        assert not SocialPost.objects.exists()

    def test_a_skipped_row_has_no_slides(self) -> None:
        """SKIPPED: no resort."""
        SocialPostFactory.create(day=DAY, resort=None, status=STATUS.SKIPPED)
        body = _get(**_auth()).json()
        assert body["status"] == "SKIPPED"
        assert body["slides"] == []

    def test_a_bad_date_is_400(self) -> None:
        """Not a date."""
        assert _get("2026-13-40", **_auth()).status_code == 400

    def test_post_is_not_allowed(self) -> None:
        """Read-only."""
        url = reverse("social:api_briefing_day", args=[DAY.isoformat()])
        assert Client().post(url, **_auth()).status_code == 405


class TestReady:
    """POST …/<id>/ready/ moves PENDING → READY."""

    def test_pending_becomes_ready(self) -> None:
        """The images are stored; CSRF does not apply."""
        post = SocialPostFactory.create(day=DAY)
        response = _post("api_briefing_ready", post.pk, {"image_urls": URLS}, **_auth())
        assert response.status_code == 200
        assert response.json()["status"] == "READY"
        post.refresh_from_db()
        assert post.status == STATUS.READY
        assert post.image_urls == URLS

    def test_repeating_it_is_a_no_op(self) -> None:
        """The same images again: 200, unchanged."""
        post = SocialPostFactory.create(day=DAY)
        _post("api_briefing_ready", post.pk, {"image_urls": URLS}, **_auth())
        again = _post("api_briefing_ready", post.pk, {"image_urls": URLS}, **_auth())
        assert again.status_code == 200

    @pytest.mark.parametrize(
        "body",
        [
            "not json",
            [],
            {},
            {"image_urls": URLS[:3]},
            {"image_urls": URLS[:4]},
            {"image_urls": "x"},
            {"image_urls": [*URLS[:4], 5]},
            {"image_urls": [*URLS[:4], "http://social.example.test/5.jpg"]},
            {"image_urls": [*URLS[:4], "https://elsewhere.test/5.jpg"]},
        ],
    )
    def test_a_bad_payload_is_400(self, body: Any) -> None:
        """Five https URLs under the image origin, or 400; nothing changes."""
        post = SocialPostFactory.create(day=DAY)
        response = _post("api_briefing_ready", post.pk, body, **_auth())
        assert response.status_code == 400
        post.refresh_from_db()
        assert post.status == STATUS.PENDING

    def test_an_empty_image_base_refuses_every_url(self, settings: Settings) -> None:
        """No SOCIAL_IMAGE_BASE_URL: 409 naming it, and the row stays PENDING."""
        settings.SOCIAL_IMAGE_BASE_URL = ""
        post = SocialPostFactory.create(day=DAY)
        response = _post("api_briefing_ready", post.pk, {"image_urls": URLS}, **_auth())
        assert response.status_code == 409
        assert "SOCIAL_IMAGE_BASE_URL" in response.json()["error"]
        post.refresh_from_db()
        assert post.status == STATUS.PENDING
        assert post.image_urls == []

    def test_past_pending_is_409(self) -> None:
        """A published row is not made READY again."""
        post = SocialPostFactory.create(day=DAY, status=STATUS.PUBLISHED)
        response = _post("api_briefing_ready", post.pk, {"image_urls": URLS}, **_auth())
        assert response.status_code == 409
        assert response.json()["status"] == "PUBLISHED"

    def test_no_row_is_404(self) -> None:
        """Unknown id."""
        response = _post("api_briefing_ready", 999_999, {"image_urls": URLS}, **_auth())
        assert response.status_code == 404


class TestFailed:
    """POST …/<id>/failed/ records a render failure."""

    def test_records_the_render_error_and_mails_admins(self) -> None:
        """Still PENDING for the next run, RENDER, the message; one mail."""
        post = SocialPostFactory.create(day=DAY)
        response = _post(
            "api_briefing_failed",
            post.pk,
            {"stage": "render", "message": "Timeout on slide 3"},
            **_auth(),
        )
        assert response.status_code == 200
        post.refresh_from_db()
        assert post.status == STATUS.PENDING
        assert post.error_stage == SocialPost.ERROR_STAGE.RENDER
        assert post.error == "Timeout on slide 3"
        assert len(mail.outbox) == 1
        assert "Timeout on slide 3" in mail.outbox[0].body

    @pytest.mark.parametrize(
        "body",
        [
            "{",
            {"stage": "instagram", "message": "x"},
            {"stage": "render"},
            {"stage": "render", "message": "  "},
        ],
    )
    def test_a_bad_payload_is_400(self, body: Any) -> None:
        """Stage render and a message, or 400."""
        post = SocialPostFactory.create(day=DAY)
        assert _post("api_briefing_failed", post.pk, body, **_auth()).status_code == 400

    def test_past_pending_is_409(self) -> None:
        """A READY row does not fail at render."""
        post = SocialPostFactory.create(day=DAY, ready=True)
        body = {"stage": "render", "message": "late"}
        assert _post("api_briefing_failed", post.pk, body, **_auth()).status_code == 409

    def test_no_row_is_404(self) -> None:
        """Unknown id."""
        body = {"stage": "render", "message": "x"}
        assert _post("api_briefing_failed", 999_999, body, **_auth()).status_code == 404
