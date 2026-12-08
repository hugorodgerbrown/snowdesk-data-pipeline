"""
tests/social/test_models.py — SocialPost (SNOW-1631).

The model kit: to_string, ordering, defaults, one row per day, and the
queryset's recent() (newest day first, sliced).
"""

from __future__ import annotations

import datetime

import pytest
from django.db import IntegrityError

from apps.social.models import SocialPost
from tests.factories import ResortFactory, SocialPostFactory


@pytest.mark.django_db
class TestSocialPost:
    """The model kit."""

    def test_to_string_names_day_resort_and_status(self) -> None:
        """str() delegates to to_string: day, resort slug, status."""
        resort = ResortFactory.create(name="Verbier")
        post = SocialPostFactory.create(day=datetime.date(2026, 12, 7), resort=resort)
        assert str(post) == "2026-12-07 verbier PENDING"

    def test_to_string_for_a_skipped_day(self) -> None:
        """A day with no resort says so."""
        post = SocialPostFactory.create(
            day=datetime.date(2026, 12, 7),
            resort=None,
            status=SocialPost.STATUS.SKIPPED,
        )
        assert post.to_string() == "2026-12-07 — SKIPPED"

    def test_defaults(self) -> None:
        """A fresh row is pending, unheld, with no images or ids."""
        post = SocialPostFactory.create()
        assert post.status == SocialPost.STATUS.PENDING
        assert post.held is False
        assert post.image_urls == []
        assert post.ig_container_ids == []
        assert post.fb_photo_ids == []
        assert post.admins_notified_at is None

    def test_one_row_per_day(self) -> None:
        """A second row for the same day is refused."""
        day = datetime.date(2026, 12, 7)
        SocialPostFactory.create(day=day)
        with pytest.raises(IntegrityError):
            SocialPostFactory.create(day=day)

    def test_default_ordering_is_newest_created_first(self) -> None:
        """Meta.ordering is -created_at."""
        assert SocialPost._meta.ordering == ["-created_at"]

    def test_recent_is_newest_day_first_and_sliced(self) -> None:
        """recent(n) keeps the n latest days, newest first."""
        start = datetime.date(2026, 12, 1)
        for offset in range(5):
            SocialPostFactory.create(day=start + datetime.timedelta(days=offset))
        days = [post.day for post in SocialPost.objects.recent(3)]
        assert days == [
            datetime.date(2026, 12, 5),
            datetime.date(2026, 12, 4),
            datetime.date(2026, 12, 3),
        ]

    def test_ready_trait_has_five_images(self) -> None:
        """The factory's ready trait is a READY row with five images."""
        post = SocialPostFactory.create(ready=True)
        assert post.status == SocialPost.STATUS.READY
        assert len(post.image_urls) == 5
