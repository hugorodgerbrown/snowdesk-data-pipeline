"""
tests/social/services/test_briefing_post.py — The day's post's transitions (SNOW-1631).

Covers ``apps/social/services/briefing_post.py``:

- planning and preparing a day (rotation, unreadable briefing, SKIPPED,
  one row per day);
- the render callbacks (PENDING → READY, a render failure that stays
  PENDING for the next run, refusals);
- Hold and Release, repeated, and Hold on PENDING → Release → render;
- claiming: the scheduler and a person, held rows, a stale claim, and two
  claimants where the second sees PUBLISHING and posts nothing;
- the publish flow against ``FakeGraph``: Instagram's call order, the
  Facebook post's attachments, no Facebook after an Instagram failure,
  saved ids resuming a cut-off run without re-posting Instagram, a
  ``media_publish`` that went live though its answer was lost or an error,
  recovered from the account's recent media without publishing again, PARTIAL then Retry Facebook, both permalinks stored;
- Publish now: READY (held), PENDING ("Images not ready"), PUBLISHED;
- admins mailed once per row, and not marked as told when ADMINS is empty
  or the mail could not be sent;
- starting the render (SNOW-1647): the request GitHub gets, no call outside
  production, and an empty token, a refusal or a network error mailed once
  without raising; Re-render starting it only once committed and only when
  it moved the row.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest import mock

import pytest
import requests
from django.core import mail
from django.db.models import QuerySet
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.briefing_post import TransitionRefused
from tests.factories import (
    BulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    SocialPostFactory,
)
from tests.public.test_social_briefing import DAY, verbier_scene
from tests.social.conftest import DISPATCH_TOKEN, DISPATCH_URL
from tests.social.fake_graph import (
    FB_PERMALINK,
    IG_PERMALINK,
    IG_USER_ID,
    PAGE_ID,
    FakeGraph,
)

STATUS = SocialPost.STATUS
STAGE = SocialPost.ERROR_STAGE

INSTAGRAM_STEPS = ["child"] * 5 + ["carousel", "status", "publish", "ig_permalink"]
FACEBOOK_STEPS = ["photo"] * 5 + ["feed", "fb_permalink"]


def _publish(post: SocialPost, graph: FakeGraph, *, manual: bool = False) -> Any:
    """Claim and publish ``post`` against ``graph``."""
    return briefing_post.claim_and_publish(post.pk, graph.client(), manual=manual)


def _reload(post: SocialPost) -> SocialPost:
    """Return the row as stored."""
    return SocialPost.objects.get(pk=post.pk)


# ---------------------------------------------------------------------------
# Prepare
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPrepare:
    """Choosing the day's resort and writing its row."""

    def test_today_is_on_swiss_time(self) -> None:
        """23:30 UTC on 6 Dec is already 7 Dec in Zurich."""
        late = datetime.datetime(2026, 12, 6, 23, 30, tzinfo=datetime.UTC)
        with mock.patch("django.utils.timezone.now", return_value=late):
            assert briefing_post.today() == datetime.date(2026, 12, 7)

    def test_plans_the_real_briefing(self) -> None:
        """Verbier with a bulletin: PENDING, with the built caption."""
        scene = verbier_scene()
        plan = briefing_post.plan_day(DAY)
        assert plan.resort == scene.resort
        assert plan.status == STATUS.PENDING
        assert "#verbier" in plan.caption

    def test_an_unreadable_briefing_passes_to_the_next(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A covered region whose briefing does not build is passed over."""
        verbier = ResortFactory.create(name="Verbier")
        chamonix = ResortFactory.create(name="Chamonix")
        for resort in (verbier, chamonix):
            RegionDayRatingFactory.create(
                region=resort.region, date=DAY, source_bulletin=BulletinFactory.create()
            )
        built = mock.MagicMock()
        monkeypatch.setattr(
            briefing_post,
            "build_briefing",
            lambda resort, day: None if resort.slug == "verbier" else built,
        )
        monkeypatch.setattr(briefing_post, "build_caption", lambda b: "Chamonix!")
        # Whichever start DAY's ordinal gives, Verbier is tried first.
        rotation = ["verbier", "chamonix"]
        if DAY.toordinal() % 2:
            rotation.reverse()
        plan = briefing_post.plan_day(DAY, rotation)
        assert plan.resort == chamonix
        assert plan.caption == "Chamonix!"

    def test_skipped_when_none_qualifies(self) -> None:
        """No bulletin anywhere: SKIPPED, no resort, no caption."""
        ResortFactory.create(name="Verbier")
        plan = briefing_post.plan_day(DAY)
        assert plan.resort is None
        assert plan.status == STATUS.SKIPPED
        post, created = briefing_post.prepare(plan)
        assert created
        assert post.status == STATUS.SKIPPED

    def test_prepare_writes_once_per_day(self) -> None:
        """A second prepare returns the day's row unchanged."""
        resort = ResortFactory.create(name="Verbier")
        plan = briefing_post.Plan(day=DAY, resort=resort, caption="One")
        first, created = briefing_post.prepare(plan)
        again, created_again = briefing_post.prepare(
            briefing_post.Plan(day=DAY, resort=None, caption="")
        )
        assert created and not created_again
        assert again.pk == first.pk
        assert again.status == STATUS.PENDING
        assert again.caption == "One"


# ---------------------------------------------------------------------------
# Render callbacks
# ---------------------------------------------------------------------------

URLS = [f"https://social.example.test/briefing/{n}.jpg" for n in range(1, 6)]


@pytest.mark.django_db
class TestRenderCallbacks:
    """PENDING → READY, and the render failure."""

    def test_ready(self) -> None:
        """The images are stored and the row is READY."""
        post = SocialPostFactory.create()
        outcome = briefing_post.mark_ready(post.pk, URLS)
        assert outcome.changed
        stored = _reload(post)
        assert stored.status == STATUS.READY
        assert stored.image_urls == URLS

    def test_ready_again_is_a_no_op(self) -> None:
        """The same images twice: unchanged."""
        post = SocialPostFactory.create()
        briefing_post.mark_ready(post.pk, URLS)
        assert briefing_post.mark_ready(post.pk, URLS).changed is False

    def test_ready_past_pending_is_refused(self) -> None:
        """A published row is not made READY again."""
        post = SocialPostFactory.create(status=STATUS.PUBLISHED)
        with pytest.raises(TransitionRefused):
            briefing_post.mark_ready(post.pk, URLS)

    def test_render_failure_stays_pending_and_mails_once(self) -> None:
        """PENDING with the error at RENDER; one mail, even reported twice."""
        post = SocialPostFactory.create()
        briefing_post.mark_render_failed(post.pk, "Playwright timed out")
        briefing_post.mark_render_failed(post.pk, "Playwright timed out")
        stored = _reload(post)
        assert stored.status == STATUS.PENDING
        assert stored.error_stage == STAGE.RENDER
        assert stored.error == "Playwright timed out"
        assert stored.admins_notified_at is not None
        assert len(mail.outbox) == 1
        assert "render" in mail.outbox[0].subject
        assert mail.outbox[0].to == ["hugo@example.com"]

    def test_the_next_render_succeeds(self) -> None:
        """A retried render clears the error and makes the row READY."""
        post = SocialPostFactory.create()
        briefing_post.mark_render_failed(post.pk, "Playwright timed out")
        briefing_post.mark_ready(post.pk, URLS)
        stored = _reload(post)
        assert stored.status == STATUS.READY
        assert (stored.error, stored.error_stage) == ("", "")
        assert stored.admins_notified_at is None

    def test_the_deadline_still_fails_a_failed_render(self) -> None:
        """Still PENDING at 08:55 after a failed render: FAILED at DEADLINE."""
        post = SocialPostFactory.create()
        briefing_post.mark_render_failed(post.pk, "Playwright timed out")
        assert briefing_post.mark_deadline_failed(_reload(post)).changed
        stored = _reload(post)
        assert stored.status == STATUS.FAILED
        assert stored.error_stage == STAGE.DEADLINE
        assert len(mail.outbox) == 1

    def test_a_failed_row_ignores_a_late_render_report(self) -> None:
        """Already FAILED: a no-op."""
        post = SocialPostFactory.create(
            status=STATUS.FAILED, error_stage=STAGE.DEADLINE, error="images not ready"
        )
        assert not briefing_post.mark_render_failed(post.pk, "late").changed

    def test_render_failure_past_pending_is_refused(self) -> None:
        """A READY row does not fail at render."""
        post = SocialPostFactory.create(ready=True)
        with pytest.raises(TransitionRefused):
            briefing_post.mark_render_failed(post.pk, "late")

    def test_the_alert_is_sent_from_a_deliverable_address(
        self, settings: Settings
    ) -> None:
        """Not Django's root@localhost, which the mail relay refuses."""
        post = SocialPostFactory.create()
        briefing_post.mark_render_failed(post.pk, "R2 upload failed")
        assert mail.outbox[0].from_email == settings.DEFAULT_FROM_EMAIL

    def test_a_mail_failure_does_not_undo_the_state(self) -> None:
        """SMTP down: the error is still recorded."""
        post = SocialPostFactory.create()
        with mock.patch.object(
            briefing_post, "mail_admins", side_effect=OSError("smtp down")
        ):
            briefing_post.mark_render_failed(post.pk, "boom")
        assert _reload(post).error == "boom"

    def test_a_failed_send_gives_the_guard_back(self) -> None:
        """SMTP down: admins_notified_at stays empty; the next failure mails."""
        post = SocialPostFactory.create()
        with mock.patch.object(
            briefing_post, "mail_admins", side_effect=OSError("smtp down")
        ):
            briefing_post.mark_render_failed(post.pk, "boom")
        assert _reload(post).admins_notified_at is None
        assert mail.outbox == []
        briefing_post.mark_deadline_failed(_reload(post))
        assert len(mail.outbox) == 1
        assert _reload(post).admins_notified_at is not None

    def test_empty_admins_warns_and_leaves_the_row_unmarked(
        self, settings: Settings, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No ADMINS: a warning, no mail, and admins_notified_at stays empty."""
        settings.ADMINS = []
        post = SocialPostFactory.create()
        assert not briefing_post.notify_admins(post, "subject", "body")
        assert mail.outbox == []
        assert _reload(post).admins_notified_at is None
        assert "nobody was told" in caplog.text

    def test_admins_added_later_are_still_told(self, settings: Settings) -> None:
        """A failure while ADMINS was empty does not use up the row's one mail."""
        settings.ADMINS = []
        post = SocialPostFactory.create()
        briefing_post.mark_render_failed(post.pk, "boom")
        settings.ADMINS = ["hugo@example.com"]
        briefing_post.mark_deadline_failed(_reload(post))
        assert len(mail.outbox) == 1
        assert _reload(post).admins_notified_at is not None


# ---------------------------------------------------------------------------
# Hold and Release
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestHoldAndRelease:
    """Holding is a flag; Release restores the row exactly."""

    def test_hold_pending_release_then_render(self) -> None:
        """Hold on PENDING → Release → render: READY and unheld."""
        post = SocialPostFactory.create()
        assert briefing_post.hold(post.pk).changed
        assert _reload(post).held
        assert _reload(post).held_at is not None
        assert briefing_post.release(post.pk).changed
        briefing_post.mark_ready(post.pk, URLS)
        stored = _reload(post)
        assert stored.status == STATUS.READY
        assert stored.held is False

    def test_render_runs_while_held(self) -> None:
        """A held PENDING row still becomes READY, and stays held."""
        post = SocialPostFactory.create()
        briefing_post.hold(post.pk)
        briefing_post.mark_ready(post.pk, URLS)
        stored = _reload(post)
        assert stored.status == STATUS.READY
        assert stored.held

    def test_hold_ready_then_release(self) -> None:
        """READY keeps its status through Hold and Release."""
        post = SocialPostFactory.create(ready=True)
        briefing_post.hold(post.pk)
        assert _reload(post).status == STATUS.READY
        briefing_post.release(post.pk)
        stored = _reload(post)
        assert stored.status == STATUS.READY
        assert stored.held is False

    def test_repeated_hold_and_release_are_no_ops(self) -> None:
        """The second press of each changes nothing."""
        post = SocialPostFactory.create(ready=True)
        assert briefing_post.hold(post.pk).changed
        again = briefing_post.hold(post.pk)
        assert not again.changed
        assert again.message == briefing_post.MSG_ALREADY_HELD
        assert briefing_post.release(post.pk).changed
        assert not briefing_post.release(post.pk).changed
        assert _reload(post).held is False

    @pytest.mark.parametrize(
        "status", [STATUS.PUBLISHED, STATUS.PARTIAL, STATUS.FAILED, STATUS.SKIPPED]
    )
    def test_cannot_hold_what_is_not_waiting(self, status: str) -> None:
        """Only PENDING and READY can be held."""
        post = SocialPostFactory.create(status=status)
        outcome = briefing_post.hold(post.pk)
        assert not outcome.changed
        assert _reload(post).held is False


# ---------------------------------------------------------------------------
# Re-render
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRerender:
    """READY back to PENDING, so the render job photographs it again."""

    def test_ready_goes_back_to_pending(self) -> None:
        """The URLs are cleared, the hold kept, and the render can run again."""
        post = SocialPostFactory.create(ready=True)
        briefing_post.hold(post.pk)
        outcome = briefing_post.rerender(post.pk)
        assert outcome.changed
        assert outcome.message == briefing_post.MSG_RERENDER
        stored = _reload(post)
        assert stored.status == STATUS.PENDING
        assert stored.image_urls == []
        assert stored.held
        briefing_post.mark_ready(post.pk, URLS)
        assert _reload(post).status == STATUS.READY

    @pytest.mark.parametrize(
        "status",
        [
            STATUS.PENDING,
            STATUS.PUBLISHING,
            STATUS.PUBLISHED,
            STATUS.PARTIAL,
            STATUS.FAILED,
            STATUS.SKIPPED,
        ],
    )
    def test_only_ready_is_rerendered(self, status: str) -> None:
        """Any other status is left alone."""
        post = SocialPostFactory.create(status=status)
        outcome = briefing_post.rerender(post.pk)
        assert not outcome.changed
        assert outcome.message == briefing_post.MSG_CANNOT_RERENDER
        assert _reload(post).status == status


# ---------------------------------------------------------------------------
# Claiming
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestClaim:
    """Only one claimant ever posts."""

    def test_the_scheduler_claims_ready_unheld(self) -> None:
        """READY → PUBLISHING."""
        post = SocialPostFactory.create(ready=True)
        claimed = briefing_post.claim(post.pk, manual=False)
        assert claimed is not None
        assert _reload(post).status == STATUS.PUBLISHING

    def test_the_scheduler_leaves_a_held_row(self) -> None:
        """Held READY: no claim."""
        post = SocialPostFactory.create(ready=True, held=True)
        assert briefing_post.claim(post.pk, manual=False) is None
        assert _reload(post).status == STATUS.READY

    def test_a_person_claims_a_held_row_and_clears_the_hold(self) -> None:
        """Publish now on held READY claims it and releases it."""
        post = SocialPostFactory.create(ready=True, held=True)
        assert briefing_post.claim(post.pk, manual=True) is not None
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHING
        assert stored.held is False

    def test_the_scheduler_never_claims_partial(self) -> None:
        """Retry Facebook is a person's call."""
        post = SocialPostFactory.create(status=STATUS.PARTIAL)
        assert briefing_post.claim(post.pk, manual=False) is None
        assert briefing_post.claim(post.pk, manual=True) is not None

    def test_the_second_claimant_sees_publishing_and_posts_nothing(self) -> None:
        """Two claims: the second finds PUBLISHING and calls nobody."""
        post = SocialPostFactory.create(ready=True)
        assert briefing_post.claim(post.pk, manual=False) is not None
        graph = FakeGraph()
        outcome = _publish(post, graph, manual=True)
        assert outcome.changed is False
        assert outcome.message == briefing_post.MSG_PUBLISHING
        assert graph.calls == []

    def test_losing_the_conditional_update_claims_nothing(self) -> None:
        """Read READY, but another claimant moved it first: no claim."""
        post = SocialPostFactory.create(ready=True)
        stale = _reload(post)
        SocialPost.objects.filter(pk=post.pk).update(status=STATUS.PUBLISHING)
        with mock.patch.object(QuerySet, "first", return_value=stale):
            assert briefing_post.claim(post.pk, manual=False) is None

    def test_a_stale_claim_can_be_taken_again(self) -> None:
        """PUBLISHING with no write for STALE_CLAIM: claimable."""
        post = SocialPostFactory.create(status=STATUS.PUBLISHING)
        old = timezone.now() - briefing_post.STALE_CLAIM - datetime.timedelta(minutes=1)
        SocialPost.objects.filter(pk=post.pk).update(updated_at=old)
        assert briefing_post.claim(post.pk, manual=False) is not None

    def test_a_missing_row_is_not_claimed(self) -> None:
        """No row: None."""
        assert briefing_post.claim(999_999, manual=False) is None


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPublish:
    """Instagram first, then Facebook, saving every id."""

    def test_publishes_to_both_in_order(self) -> None:
        """Every Instagram step, then every Facebook step; both permalinks."""
        post = SocialPostFactory.create(ready=True)
        graph = FakeGraph()
        outcome = _publish(post, graph)
        assert outcome.changed
        assert graph.steps() == INSTAGRAM_STEPS + FACEBOOK_STEPS
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.published_at is not None
        assert stored.ig_permalink == IG_PERMALINK
        assert stored.fb_permalink == FB_PERMALINK
        assert stored.ig_container_ids == [
            "child-1",
            "child-2",
            "child-3",
            "child-4",
            "child-5",
        ]
        assert stored.ig_carousel_id == "carousel-1"
        assert stored.ig_media_id == "media-1"
        assert stored.fb_photo_ids == [
            "photo-1",
            "photo-2",
            "photo-3",
            "photo-4",
            "photo-5",
        ]
        assert stored.fb_post_id == "page-post-1"
        assert mail.outbox == []

    def test_instagram_calls_carry_the_images_and_caption(self) -> None:
        """Each child has its image; the carousel has the children and caption."""
        post = SocialPostFactory.create(ready=True, caption="Today at Verbier")
        graph = FakeGraph()
        _publish(post, graph)
        children = [c for c in graph.calls if c.step == "child"]
        assert [c.params["image_url"] for c in children] == post.image_urls
        assert all(c.path == f"{IG_USER_ID}/media" for c in children)
        carousel = next(c for c in graph.calls if c.step == "carousel")
        assert carousel.params["children"] == "child-1,child-2,child-3,child-4,child-5"
        assert carousel.params["caption"] == "Today at Verbier"
        publish = next(c for c in graph.calls if c.step == "publish")
        assert publish.params == {"creation_id": "carousel-1"}

    def test_facebook_attaches_the_five_photos(self) -> None:
        """Unpublished photos, then one feed post attaching them in order."""
        post = SocialPostFactory.create(ready=True, caption="Today at Verbier")
        graph = FakeGraph()
        _publish(post, graph)
        photos = [c for c in graph.calls if c.step == "photo"]
        assert all(c.params["published"] == "false" for c in photos)
        assert all(c.path == f"{PAGE_ID}/photos" for c in photos)
        feed = next(c for c in graph.calls if c.step == "feed")
        assert feed.params["message"] == "Today at Verbier"
        assert [feed.params[f"attached_media[{i}]"] for i in range(5)] == [
            f'{{"media_fbid": "photo-{n}"}}' for n in range(1, 6)
        ]

    @pytest.mark.parametrize("step", ["child", "carousel", "status", "publish"])
    def test_an_instagram_failure_stops_before_facebook(self, step: str) -> None:
        """FAILED at INSTAGRAM; no Facebook call; admins mailed."""
        post = SocialPostFactory.create(ready=True)
        graph = FakeGraph(fail={step})
        _publish(post, graph)
        stored = _reload(post)
        assert stored.status == STATUS.FAILED
        assert stored.error_stage == STAGE.INSTAGRAM
        assert f"{step} refused" in stored.error
        assert not {"photo", "feed", "fb_permalink"} & set(graph.steps())
        assert len(mail.outbox) == 1

    def test_an_unexpected_error_still_fails_the_row(self) -> None:
        """A bug mid-flow leaves FAILED, never PUBLISHING."""
        post = SocialPostFactory.create(ready=True)
        client = FakeGraph().client()
        with mock.patch.object(
            client, "create_image_container", side_effect=KeyError("x")
        ):
            briefing_post.claim_and_publish(post.pk, client, manual=False)
        assert _reload(post).status == STATUS.FAILED

    def test_a_row_without_five_images_fails(self) -> None:
        """Never posts a short carousel."""
        post = SocialPostFactory.create(
            status=STATUS.READY, image_urls=["https://social.example.test/1.jpg"]
        )
        graph = FakeGraph()
        _publish(post, graph)
        assert _reload(post).status == STATUS.FAILED
        assert graph.calls == []

    def test_a_four_image_row_from_before_the_snow_slide_publishes(self) -> None:
        """SNOW-1637: a row rendered before the snow slide still posts its four."""
        post = SocialPostFactory.create(status=STATUS.READY, image_urls=URLS[:4])
        graph = FakeGraph()
        _publish(post, graph)
        assert _reload(post).status == STATUS.PUBLISHED
        assert graph.steps().count("child") == 4
        assert graph.steps().count("photo") == 4

    def test_a_four_image_partial_row_finishes_facebook(self) -> None:
        """A four-image row left PARTIAL at the deploy finishes on retry."""
        post = SocialPostFactory.create(status=STATUS.READY, image_urls=URLS[:4])
        _publish(post, FakeGraph(fail={"feed"}))
        assert _reload(post).status == STATUS.PARTIAL
        retry = FakeGraph()
        assert _publish(post, retry, manual=True).changed
        assert retry.steps() == ["feed", "fb_permalink"]
        assert _reload(post).status == STATUS.PUBLISHED

    def test_three_images_fail(self) -> None:
        """Any other count is refused before Meta is called."""
        post = SocialPostFactory.create(status=STATUS.READY, image_urls=URLS[:3])
        graph = FakeGraph()
        _publish(post, graph)
        assert _reload(post).status == STATUS.FAILED
        assert graph.calls == []

    def test_a_cut_off_run_resumes_without_reposting_instagram(self) -> None:
        """Ids saved before the cut: the retry skips every step done."""
        post = SocialPostFactory.create(ready=True)
        first = FakeGraph(fail={"photo"})
        _publish(post, first)
        stored = _reload(post)
        assert stored.status == STATUS.PARTIAL
        assert stored.ig_media_id == "media-1"
        # Cut off: left PUBLISHING with the ids saved, long ago.
        old = timezone.now() - briefing_post.STALE_CLAIM - datetime.timedelta(minutes=1)
        SocialPost.objects.filter(pk=post.pk).update(
            status=STATUS.PUBLISHING, updated_at=old
        )
        retry = FakeGraph()
        _publish(post, retry)
        assert "publish" not in retry.steps()
        assert "child" not in retry.steps()
        assert retry.steps() == FACEBOOK_STEPS
        assert _reload(post).status == STATUS.PUBLISHED

    @pytest.mark.parametrize("fault", ["lose", "misreport"])
    def test_a_publish_that_went_live_despite_its_answer_is_recovered(
        self, fault: str
    ) -> None:
        """Meta published but said otherwise: found at once, no alert."""
        graph = FakeGraph()
        getattr(graph, fault).add("publish")
        post = SocialPostFactory.create(ready=True)
        _publish(post, graph)
        assert graph.steps().count("publish") == 1
        assert graph.steps()[-10:] == [
            "publish",
            "recent_media",
            "ig_permalink",
            *FACEBOOK_STEPS,
        ]
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.ig_media_id == "media-1"
        assert stored.ig_permalink == IG_PERMALINK
        assert stored.fb_permalink == FB_PERMALINK
        assert mail.outbox == []

    def test_a_retry_recovers_an_earlier_publish_without_publishing_again(
        self,
    ) -> None:
        """A FAILED row whose carousel is live: the retry finds it."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.FAILED,
            error_stage=STAGE.INSTAGRAM,
            ig_container_ids=["child-1", "child-2", "child-3", "child-4", "child-5"],
            ig_carousel_id="carousel-1",
        )
        graph = FakeGraph(caption=post.caption, published_at=timezone.now())
        assert _publish(post, graph, manual=True).changed
        assert graph.steps() == [
            "status",
            "recent_media",
            "ig_permalink",
            *FACEBOOK_STEPS,
        ]
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.ig_media_id == "media-1"

    def test_a_published_carousel_that_cannot_be_found_fails_without_publishing(
        self,
    ) -> None:
        """No recent carousel matches: FAILED at Instagram, still no publish."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.FAILED,
            error_stage=STAGE.INSTAGRAM,
            ig_container_ids=["child-1", "child-2", "child-3", "child-4", "child-5"],
            ig_carousel_id="carousel-1",
        )
        graph = FakeGraph(
            caption="Another day's caption",
            published_at=timezone.now(),
        )
        _publish(post, graph, manual=True)
        stored = _reload(post)
        assert stored.status == STATUS.FAILED
        assert stored.error_stage == STAGE.INSTAGRAM
        assert "could not be found" in stored.error
        assert "publish" not in graph.steps()
        assert "photo" not in graph.steps()

    def test_ids_are_saved_after_each_step(self) -> None:
        """Failing at the carousel keeps the five child ids; the retry reuses them."""
        post = SocialPostFactory.create(ready=True)
        _publish(post, FakeGraph(fail={"carousel"}))
        stored = _reload(post)
        assert stored.ig_container_ids == [
            "child-1",
            "child-2",
            "child-3",
            "child-4",
            "child-5",
        ]
        assert stored.ig_carousel_id == ""
        # Back to READY (as a stale claim would be retaken): the flow
        # reuses the saved children rather than making new ones.
        SocialPost.objects.filter(pk=post.pk).update(status=STATUS.READY)
        retry = FakeGraph()
        _publish(post, retry)
        assert "child" not in retry.steps()
        assert retry.steps()[0] == "carousel"

    def test_partial_then_retry_facebook(self) -> None:
        """Facebook fails: PARTIAL; Retry Facebook posts Facebook only."""
        post = SocialPostFactory.create(ready=True)
        _publish(post, FakeGraph(fail={"feed"}))
        stored = _reload(post)
        assert stored.status == STATUS.PARTIAL
        assert stored.error_stage == STAGE.FACEBOOK
        assert stored.ig_permalink == IG_PERMALINK
        assert stored.fb_photo_ids == [
            "photo-1",
            "photo-2",
            "photo-3",
            "photo-4",
            "photo-5",
        ]
        assert len(mail.outbox) == 1
        assert "Instagram only" in mail.outbox[0].subject

        retry = FakeGraph()
        outcome = _publish(post, retry, manual=True)
        assert outcome.changed
        assert retry.steps() == ["feed", "fb_permalink"]
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.error == ""
        assert stored.fb_permalink == FB_PERMALINK
        assert len(mail.outbox) == 1

    def test_a_failed_instagram_permalink_still_posts_facebook(self) -> None:
        """Live on Instagram without a permalink: Facebook still goes."""
        post = SocialPostFactory.create(ready=True)
        graph = FakeGraph(fail={"ig_permalink"})
        _publish(post, graph)
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.ig_media_id == "media-1"
        assert stored.ig_permalink == ""


# ---------------------------------------------------------------------------
# Publish now
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    """Make every MetaClient built from settings call one FakeGraph."""
    graph = FakeGraph()
    monkeypatch.setattr(
        briefing_post.MetaClient,
        "from_settings",
        classmethod(lambda cls: graph.client()),
    )
    return graph


@pytest.mark.django_db
class TestPublishNow:
    """Staff's Publish now, through the task (immediate in tests)."""

    def test_held_ready_goes_out(self, fake_graph: FakeGraph) -> None:
        """Held READY: published, and no longer held."""
        post = SocialPostFactory.create(ready=True, held=True)
        outcome = briefing_post.publish_now(post.pk)
        assert outcome.changed
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.held is False

    def test_pending_says_images_not_ready(self, fake_graph: FakeGraph) -> None:
        """PENDING: "Images not ready", nothing changes, nothing called."""
        post = SocialPostFactory.create()
        before = _reload(post)
        outcome = briefing_post.publish_now(post.pk)
        assert outcome.message == "Images not ready"
        assert not outcome.changed
        after = _reload(post)
        assert after.status == STATUS.PENDING
        assert after.updated_at == before.updated_at
        assert fake_graph.calls == []

    def test_published_is_a_no_op(self, fake_graph: FakeGraph) -> None:
        """PUBLISHED: nothing called."""
        post = SocialPostFactory.create(status=STATUS.PUBLISHED)
        outcome = briefing_post.publish_now(post.pk)
        assert not outcome.changed
        assert outcome.message == briefing_post.MSG_ALREADY_PUBLISHED
        assert fake_graph.calls == []

    def test_retry_facebook_on_partial(self, fake_graph: FakeGraph) -> None:
        """PARTIAL with Instagram live: Facebook only, then PUBLISHED."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.PARTIAL,
            ig_media_id="media-1",
            ig_permalink=IG_PERMALINK,
        )
        briefing_post.publish_now(post.pk)
        assert fake_graph.steps() == FACEBOOK_STEPS
        assert _reload(post).status == STATUS.PUBLISHED

    def test_not_configured(self, settings: Settings, fake_graph: FakeGraph) -> None:
        """Empty Meta settings: refused with a message, nothing queued."""
        settings.META_PAGE_TOKEN = ""
        post = SocialPostFactory.create(ready=True)
        outcome = briefing_post.publish_now(post.pk)
        assert outcome.message == briefing_post.MSG_NOT_CONFIGURED
        assert _reload(post).status == STATUS.READY

    def test_the_task_logs_a_misconfigured_worker(self, settings: Settings) -> None:
        """The task itself, with no settings, leaves the row alone."""
        settings.META_PAGE_TOKEN = ""
        post = SocialPostFactory.create(ready=True)
        result = briefing_post.publish_post_task.call(post.pk)
        assert result == STATUS.READY


@pytest.mark.django_db
class TestDeadline:
    """The final attempt fails a row still PENDING, once."""

    def test_pending_fails_with_one_mail(self) -> None:
        """FAILED at DEADLINE, "images not ready"; a repeat changes nothing."""
        post = SocialPostFactory.create()
        assert briefing_post.mark_deadline_failed(post).changed
        assert not briefing_post.mark_deadline_failed(post).changed
        stored = _reload(post)
        assert stored.status == STATUS.FAILED
        assert stored.error_stage == STAGE.DEADLINE
        assert stored.error == "images not ready"
        assert len(mail.outbox) == 1

    def test_a_held_pending_row_is_left(self) -> None:
        """Held: it can still go out later with Publish now."""
        post = SocialPostFactory.create(held=True)
        assert not briefing_post.mark_deadline_failed(post).changed
        assert _reload(post).status == STATUS.PENDING


@pytest.mark.django_db
class TestRetryFailed:
    """Publish now on a FAILED row whose Instagram or Facebook step failed."""

    def test_retry_after_instagram_failure_reuses_saved_containers(
        self, fake_graph: FakeGraph
    ) -> None:
        """The five child ids are reused; the error is cleared; it publishes."""
        post = SocialPostFactory.create(ready=True)
        _publish(post, FakeGraph(fail={"carousel"}))
        failed = _reload(post)
        assert failed.status == STATUS.FAILED
        assert failed.error_stage == STAGE.INSTAGRAM
        assert briefing_post.is_retriable(failed)
        assert failed.ig_container_ids == [
            "child-1",
            "child-2",
            "child-3",
            "child-4",
            "child-5",
        ]

        outcome = briefing_post.publish_now(post.pk)
        assert outcome.changed
        assert "child" not in fake_graph.steps()
        assert fake_graph.steps()[0] == "carousel"
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHED
        assert stored.error == ""
        assert stored.error_stage == ""

    def test_the_claim_clears_the_last_error(self) -> None:
        """A won claim starts the retry with no error recorded."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.FAILED,
            error_stage=STAGE.INSTAGRAM,
            error="publish refused",
        )
        claimed = briefing_post.claim(post.pk, manual=True)
        assert claimed is not None
        stored = _reload(post)
        assert stored.status == STATUS.PUBLISHING
        assert (stored.error, stored.error_stage) == ("", "")

    @pytest.mark.parametrize("stage", [STAGE.RENDER, STAGE.DEADLINE])
    def test_render_and_deadline_failures_are_refused(
        self, fake_graph: FakeGraph, stage: str
    ) -> None:
        """No images were made: nothing to retry, nothing called."""
        post = SocialPostFactory.create(
            ready=True, status=STATUS.FAILED, error_stage=stage, error="x"
        )
        outcome = briefing_post.publish_now(post.pk)
        assert not outcome.changed
        assert outcome.message == briefing_post.MSG_CANNOT_RETRY
        assert fake_graph.calls == []
        assert _reload(post).status == STATUS.FAILED
        assert briefing_post.claim(post.pk, manual=True) is None

    def test_a_failed_row_without_images_is_refused(self) -> None:
        """An Instagram failure with no images saved is not retriable."""
        post = SocialPostFactory.create(
            status=STATUS.FAILED, error_stage=STAGE.INSTAGRAM, image_urls=[]
        )
        assert not briefing_post.is_retriable(post)

    def test_the_scheduler_never_retries_a_failed_row(self) -> None:
        """Retry is a person's call."""
        post = SocialPostFactory.create(
            ready=True, status=STATUS.FAILED, error_stage=STAGE.INSTAGRAM
        )
        assert briefing_post.claim(post.pk, manual=False) is None


# ---------------------------------------------------------------------------
# Starting the render (SNOW-1647)
# ---------------------------------------------------------------------------


def _response(status_code: int, text: str = "") -> mock.Mock:
    """A stand-in for a ``requests`` response."""
    return mock.Mock(status_code=status_code, text=text)


@pytest.mark.django_db
class TestDispatchRender:
    """``dispatch_render`` asks GitHub to render, in production only."""

    @pytest.mark.usefixtures("production_dispatch")
    def test_production_asks_github_for_the_day(self) -> None:
        """The workflow's dispatch endpoint, the day, dry_run off, the token."""
        post = SocialPostFactory.create()
        with mock.patch(
            "apps.social.services.briefing_post.requests.post",
            return_value=_response(204),
        ) as post_mock:
            assert briefing_post.dispatch_render(post) is True
        post_mock.assert_called_once_with(
            DISPATCH_URL,
            json={
                "ref": "main",
                "inputs": {"date": post.day.isoformat(), "dry_run": "false"},
            },
            headers={
                "Authorization": f"Bearer {DISPATCH_TOKEN}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=briefing_post.DISPATCH_TIMEOUT_SECONDS,
        )
        assert mail.outbox == []

    def test_elsewhere_nothing_calls_github(
        self, settings: Settings, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Staging with a token set: no request, a log line, no mail."""
        settings.SITE_ENVIRONMENT = "staging"
        settings.SOCIAL_RENDER_DISPATCH_TOKEN = DISPATCH_TOKEN
        post = SocialPostFactory.create()
        with (
            caplog.at_level("INFO", logger="apps.social.services.briefing_post"),
            mock.patch("apps.social.services.briefing_post.requests.post") as post_mock,
        ):
            assert briefing_post.dispatch_render(post) is False
        post_mock.assert_not_called()
        assert "render not started" in caplog.text
        assert mail.outbox == []

    @pytest.mark.usefixtures("production_dispatch")
    def test_production_without_a_token_mails_admins_once(
        self, settings: Settings
    ) -> None:
        """No request; one mail however often it is tried."""
        settings.SOCIAL_RENDER_DISPATCH_TOKEN = ""
        post = SocialPostFactory.create()
        with mock.patch(
            "apps.social.services.briefing_post.requests.post"
        ) as post_mock:
            assert briefing_post.dispatch_render(post) is False
            assert briefing_post.dispatch_render(post) is False
        post_mock.assert_not_called()
        assert len(mail.outbox) == 1
        assert "render not started" in mail.outbox[0].subject
        assert "SOCIAL_RENDER_DISPATCH_TOKEN" in mail.outbox[0].body
        assert _reload(post).status == STATUS.PENDING

    @pytest.mark.usefixtures("production_dispatch")
    @pytest.mark.parametrize("status_code", [401, 404, 422, 500])
    def test_a_refusal_mails_admins_and_does_not_raise(self, status_code: int) -> None:
        """GitHub's status and answer reach the mail; the row stays PENDING."""
        post = SocialPostFactory.create()
        with mock.patch(
            "apps.social.services.briefing_post.requests.post",
            return_value=_response(status_code, "Bad credentials"),
        ):
            assert briefing_post.dispatch_render(post) is False
        assert len(mail.outbox) == 1
        assert f"GitHub answered {status_code}: Bad credentials" in mail.outbox[0].body
        assert _reload(post).status == STATUS.PENDING

    @pytest.mark.usefixtures("production_dispatch")
    def test_a_network_error_mails_admins_and_does_not_raise(self) -> None:
        """A ``RequestException`` is caught."""
        post = SocialPostFactory.create()
        with mock.patch(
            "apps.social.services.briefing_post.requests.post",
            side_effect=requests.ConnectionError("no route"),
        ):
            assert briefing_post.dispatch_render(post) is False
        assert len(mail.outbox) == 1
        assert "could not be reached: no route" in mail.outbox[0].body

    @pytest.mark.usefixtures("production_dispatch")
    def test_a_failed_start_is_shown_and_does_not_silence_later_failures(
        self,
    ) -> None:
        """Recorded at RENDER; once the cron renders it, a publish failure mails."""
        post = SocialPostFactory.create(caption="Caption")
        with mock.patch(
            "apps.social.services.briefing_post.requests.post",
            return_value=_response(401, "Bad credentials"),
        ):
            briefing_post.dispatch_render(post)
        stored = _reload(post)
        assert stored.error_stage == STAGE.RENDER
        assert "GitHub answered 401" in stored.error
        assert len(mail.outbox) == 1
        briefing_post.mark_ready(post.pk, URLS)
        _publish(_reload(post), FakeGraph(fail={"carousel"}))
        assert _reload(post).status == STATUS.FAILED
        assert len(mail.outbox) == 2


@pytest.mark.django_db
class TestRerenderStartsTheRender:
    """Re-render starts the render once committed, only when it moved the row."""

    def test_rerender_dispatches_after_commit(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """READY → PENDING, then the render is started."""
        post = SocialPostFactory.create(ready=True)
        with (
            mock.patch.object(briefing_post, "dispatch_render") as dispatch,
            django_capture_on_commit_callbacks(execute=True),
        ):
            briefing_post.rerender(post.pk)
        dispatch.assert_called_once()
        assert dispatch.call_args.args[0].pk == post.pk

    def test_a_refused_rerender_does_not_dispatch(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """A row that is not READY is left alone, and nothing is started."""
        post = SocialPostFactory.create(status=STATUS.PUBLISHED)
        with (
            mock.patch.object(briefing_post, "dispatch_render") as dispatch,
            django_capture_on_commit_callbacks(execute=True) as callbacks,
        ):
            briefing_post.rerender(post.pk)
        assert callbacks == []
        dispatch.assert_not_called()
