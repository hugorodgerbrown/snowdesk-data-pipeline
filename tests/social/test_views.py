"""
tests/social/test_views.py — The social briefing's staff page (SNOW-1631).

Covers ``apps/social/views.py``: anonymous and non-staff visitors sent to
the admin login; exactly fourteen rows, newest first; slides (images once
READY, else drawn live from the bulletin; never links), the newest day
featured, caption, error text and both live links;
the empty state; ``sharing=False`` page metadata; and each row action —
400 without htmx, refused to non-staff, and what Hold, Release, Publish now
and Retry Facebook answer.
"""

from __future__ import annotations

import datetime
import re
from typing import Any
from unittest import mock

import pytest
from django.test import Client
from django.urls import reverse

from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.meta import MetaClient
from tests.factories import (
    AccountFactory,
    ResortFactory,
    SocialPostFactory,
    UserFactory,
)
from tests.public.test_social_briefing import DAY, verbier_scene
from tests.social.fake_graph import FB_PERMALINK, IG_PERMALINK, FakeGraph

pytestmark = pytest.mark.django_db

STATUS = SocialPost.STATUS
DASHBOARD = "/_social/"
HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def staff_client() -> Client:
    """Return a client signed in as staff."""
    client = Client()
    client.force_login(UserFactory.create())
    return client


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    """Route Publish now's MetaClient to a FakeGraph."""
    fake = FakeGraph()
    monkeypatch.setattr(
        MetaClient, "from_settings", classmethod(lambda cls: fake.client())
    )
    return fake


def _action(post: SocialPost, action: str) -> str:
    """Return a row action's URL."""
    return reverse("social:post_action", args=[post.pk, action])


def test_the_dashboard_url() -> None:
    """The staff page lives at /_social/."""
    assert reverse("social:dashboard") == DASHBOARD


class TestAccess:
    """Staff only."""

    def test_anonymous_is_sent_to_the_admin_login(self) -> None:
        """A signed-out visitor is redirected to log in."""
        response = Client().get(DASHBOARD)
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]

    def test_non_staff_is_sent_to_the_admin_login(self) -> None:
        """A reader without staff rights is redirected too."""
        client = Client()
        client.force_login(AccountFactory.create().user)
        response = client.get(DASHBOARD)
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]


class TestDashboard:
    """The last fourteen days."""

    def test_exactly_fourteen_rows_newest_first(self, staff_client: Client) -> None:
        """Sixteen days stored, fourteen shown, newest first."""
        start = datetime.date(2026, 11, 1)
        for offset in range(16):
            SocialPostFactory.create(day=start + datetime.timedelta(days=offset))
        html = staff_client.get(DASHBOARD).content.decode()
        days = re.findall(r'data-testid="social-post"\s+data-day="([\d-]+)"', html)
        assert len(days) == 14
        assert days == sorted(days, reverse=True)
        assert days[0] == "2026-11-16"
        assert "2026-11-02" not in days

    def test_ready_row_shows_images_caption_and_actions(
        self, staff_client: Client
    ) -> None:
        """READY: the five images, the caption, Hold and Publish now."""
        post = SocialPostFactory.create(ready=True, caption="Today at Verbier")
        html = staff_client.get(DASHBOARD).content.decode()
        for url in post.image_urls:
            assert f'src="{url}"' in html
        for n, label in enumerate(
            ["Cover", "Snow", "Avalanche", "Weather", "Snowpack"], start=1
        ):
            assert f"Slide {n}: {label}" in html
        assert "Today at Verbier" in html
        assert _action(post, "hold") in html
        assert _action(post, "publish") in html
        assert _action(post, "rerender") in html
        assert _action(post, "retry-facebook") not in html

    def test_pending_row_draws_the_slides_live(self, staff_client: Client) -> None:
        """PENDING with a bulletin: all five slides on the page, no links out."""
        scene = verbier_scene()
        post = SocialPostFactory.create(resort=scene.resort, day=DAY)
        html = staff_client.get(DASHBOARD).content.decode()
        assert 'data-testid="social-slides-live"' in html
        assert 'data-testid="social-slides"' not in html
        for n in range(1, 6):
            assert f'data-briefing-slide="{n}"' in html
        assert "Martigny-Verbier region" in html
        slide_page = reverse(
            "public:briefing_slide", args=["verbier", post.day.isoformat(), 1]
        )
        assert slide_page not in html

    def test_pending_row_without_a_bulletin_says_so(self, staff_client: Client) -> None:
        """PENDING with no bulletin: a line saying so, no slides."""
        SocialPostFactory.create(resort=ResortFactory.create(name="Verbier"))
        html = staff_client.get(DASHBOARD).content.decode()
        assert 'data-testid="social-no-slides"' in html
        assert "no bulletin for this day" in html
        assert "data-briefing-slide=" not in html

    def test_images_are_shown_not_linked(self, staff_client: Client) -> None:
        """Uploaded images are drawn on the page, with no link around them."""
        post = SocialPostFactory.create(ready=True)
        html = staff_client.get(DASHBOARD).content.decode()
        assert 'data-testid="social-slides"' in html
        for url in post.image_urls:
            assert f'src="{url}"' in html
            assert f'href="{url}"' not in html

    def test_newest_day_is_featured(self, staff_client: Client) -> None:
        """The newest day is drawn large with its caption open; older under Earlier."""
        SocialPostFactory.create(
            day=datetime.date(2026, 12, 7), ready=True, caption="Older day"
        )
        SocialPostFactory.create(
            day=datetime.date(2026, 12, 8), ready=True, caption="Newest day"
        )
        html = staff_client.get(DASHBOARD).content.decode()
        assert html.count("data-featured") == 1
        assert html.count("social-slide--featured") == 5
        assert (
            html.index("Newest day") < html.index("Earlier") < html.index("Older day")
        )
        assert "<details>" in html.split("Earlier")[1]

    def test_partial_row_shows_the_error_live_link_and_retry(
        self, staff_client: Client
    ) -> None:
        """PARTIAL: "Posted to Instagram only", the error, Retry Facebook."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.PARTIAL,
            error="feed refused",
            error_stage=SocialPost.ERROR_STAGE.FACEBOOK,
            ig_permalink=IG_PERMALINK,
        )
        html = staff_client.get(DASHBOARD).content.decode()
        assert "Posted to Instagram only" in html
        assert "feed refused" in html
        assert IG_PERMALINK in html
        assert _action(post, "retry-facebook") in html
        assert _action(post, "publish") not in html

    def test_published_row_shows_both_live_links(self, staff_client: Client) -> None:
        """PUBLISHED: both permalinks, no actions."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.PUBLISHED,
            ig_permalink=IG_PERMALINK,
            fb_permalink=FB_PERMALINK,
        )
        html = staff_client.get(DASHBOARD).content.decode()
        assert IG_PERMALINK in html
        assert FB_PERMALINK in html
        assert _action(post, "hold") not in html

    def test_failed_row_shows_its_stage_and_error(self, staff_client: Client) -> None:
        """FAILED: the stage and the error text."""
        SocialPostFactory.create(
            status=STATUS.FAILED,
            error="Playwright timed out",
            error_stage=SocialPost.ERROR_STAGE.RENDER,
        )
        html = staff_client.get(DASHBOARD).content.decode()
        assert "Failed at Render" in html
        assert "Playwright timed out" in html

    def test_held_row_shows_held_and_release(self, staff_client: Client) -> None:
        """Held: the flag and Release, no Hold."""
        post = SocialPostFactory.create(held=True)
        html = staff_client.get(DASHBOARD).content.decode()
        assert 'data-testid="social-held"' in html
        assert _action(post, "release") in html
        assert _action(post, "hold") not in html

    def test_the_empty_state(self, staff_client: Client) -> None:
        """No posts yet: says so."""
        html = staff_client.get(DASHBOARD).content.decode()
        assert 'data-testid="social-empty"' in html

    def test_page_metadata_never_unfurls(self, staff_client: Client) -> None:
        """sharing=False: no share card; noindex."""
        html = staff_client.get(DASHBOARD).content.decode()
        assert "<title>Social briefing" in html
        for tag in ("og:title", "og:description", "twitter:title"):
            assert f'"{tag}"' not in html
        assert 'name="robots" content="noindex' in html


class TestActions:
    """partials/_social/<id>/<action>/."""

    @pytest.mark.parametrize(
        "action", ["hold", "release", "publish", "retry-facebook", "retry", "rerender"]
    )
    def test_without_htmx_is_400(self, staff_client: Client, action: str) -> None:
        """A plain POST is refused, and nothing changes."""
        post = SocialPostFactory.create(ready=True)
        response = staff_client.post(_action(post, action))
        assert response.status_code == 400
        post.refresh_from_db()
        assert post.held is False
        assert post.status == STATUS.READY

    @pytest.mark.parametrize(
        "action", ["hold", "release", "publish", "retry-facebook", "retry", "rerender"]
    )
    def test_non_staff_is_refused(self, action: str) -> None:
        """A signed-in reader is sent to the admin login; nothing changes."""
        post = SocialPostFactory.create(ready=True)
        client = Client()
        client.force_login(AccountFactory.create().user)
        response = client.post(_action(post, action), **HTMX)
        assert response.status_code == 302
        post.refresh_from_db()
        assert post.held is False

    def test_get_is_not_allowed(self, staff_client: Client) -> None:
        """POST only."""
        post = SocialPostFactory.create()
        assert staff_client.get(_action(post, "hold"), **HTMX).status_code == 405

    def test_an_unknown_action_is_404(self, staff_client: Client) -> None:
        """Only the four actions exist."""
        post = SocialPostFactory.create()
        assert staff_client.post(_action(post, "delete"), **HTMX).status_code == 404

    def test_an_unknown_row_is_404(self, staff_client: Client) -> None:
        """No such post."""
        url = reverse("social:post_action", args=[999_999, "hold"])
        assert staff_client.post(url, **HTMX).status_code == 404

    def test_hold_then_release(self, staff_client: Client) -> None:
        """Each answers the row partial with its message."""
        post = SocialPostFactory.create(ready=True)
        held = staff_client.post(_action(post, "hold"), **HTMX).content.decode()
        assert "Held: the scheduled post will not go out." in held
        assert _action(post, "release") in held
        assert "<html" not in held
        post.refresh_from_db()
        assert post.held is True
        released = staff_client.post(_action(post, "release"), **HTMX).content.decode()
        assert "Released." in released
        post.refresh_from_db()
        assert post.held is False

    def test_an_action_keeps_the_row_its_size(self, staff_client: Client) -> None:
        """The answered row is featured only when it is the newest day."""
        older = SocialPostFactory.create(day=datetime.date(2026, 12, 7), ready=True)
        newest = SocialPostFactory.create(day=datetime.date(2026, 12, 8), ready=True)
        assert (
            "data-featured"
            in staff_client.post(_action(newest, "hold"), **HTMX).content.decode()
        )
        assert (
            "data-featured"
            not in staff_client.post(_action(older, "hold"), **HTMX).content.decode()
        )

    def test_rerender(self, staff_client: Client) -> None:
        """Re-render sends a READY row back to PENDING and says so."""
        post = SocialPostFactory.create(ready=True)
        html = staff_client.post(_action(post, "rerender"), **HTMX).content.decode()
        assert briefing_post.MSG_RERENDER in html
        assert _action(post, "rerender") not in html
        post.refresh_from_db()
        assert post.status == STATUS.PENDING
        assert post.image_urls == []

    @pytest.mark.usefixtures("production_dispatch")
    def test_rerender_starts_the_render(
        self, staff_client: Client, django_capture_on_commit_callbacks: Any
    ) -> None:
        """SNOW-1647: pressing Re-render asks GitHub to render the day."""
        post = SocialPostFactory.create(ready=True)
        with (
            mock.patch(
                "apps.social.services.briefing_post.requests.post",
                return_value=mock.Mock(status_code=204),
            ) as post_mock,
            django_capture_on_commit_callbacks(execute=True),
        ):
            staff_client.post(_action(post, "rerender"), **HTMX)
        post_mock.assert_called_once()
        assert post_mock.call_args.kwargs["json"]["inputs"]["date"] == (
            post.day.isoformat()
        )

    def test_publish_now_on_pending(
        self, staff_client: Client, graph: FakeGraph
    ) -> None:
        """PENDING answers "Images not ready"; nothing changes or is called."""
        post = SocialPostFactory.create()
        html = staff_client.post(_action(post, "publish"), **HTMX).content.decode()
        assert "Images not ready" in html
        assert graph.calls == []
        post.refresh_from_db()
        assert post.status == STATUS.PENDING

    def test_publish_now_on_held_ready(
        self, staff_client: Client, graph: FakeGraph
    ) -> None:
        """Held READY goes out, with both live links in the answer."""
        post = SocialPostFactory.create(ready=True, held=True)
        html = staff_client.post(_action(post, "publish"), **HTMX).content.decode()
        post.refresh_from_db()
        assert post.status == STATUS.PUBLISHED
        assert IG_PERMALINK in html
        assert FB_PERMALINK in html

    def test_retry_facebook(self, staff_client: Client, graph: FakeGraph) -> None:
        """PARTIAL: Facebook only, then PUBLISHED."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.PARTIAL,
            ig_media_id="media-1",
            ig_permalink=IG_PERMALINK,
        )
        staff_client.post(_action(post, "retry-facebook"), **HTMX)
        assert "child" not in graph.steps()
        post.refresh_from_db()
        assert post.status == STATUS.PUBLISHED


class TestRetryButton:
    """Retry on a FAILED row whose Instagram or Facebook step failed."""

    def test_shown_for_an_instagram_failure(self, staff_client: Client) -> None:
        """Labelled Retry, posting to the retry action."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.FAILED,
            error_stage=SocialPost.ERROR_STAGE.INSTAGRAM,
            error="publish refused",
        )
        html = staff_client.get(DASHBOARD).content.decode()
        assert _action(post, "retry") in html
        assert "Retry" in html

    @pytest.mark.parametrize("stage", ["RENDER", "DEADLINE"])
    def test_hidden_for_render_and_deadline(
        self, staff_client: Client, stage: str
    ) -> None:
        """No images to post: no Retry."""
        post = SocialPostFactory.create(
            ready=True, status=STATUS.FAILED, error_stage=stage, error="x"
        )
        html = staff_client.get(DASHBOARD).content.decode()
        assert _action(post, "retry") not in html

    def test_retry_publishes(self, staff_client: Client, graph: FakeGraph) -> None:
        """Pressed: the row goes out."""
        post = SocialPostFactory.create(
            ready=True,
            status=STATUS.FAILED,
            error_stage=SocialPost.ERROR_STAGE.INSTAGRAM,
            error="publish refused",
        )
        staff_client.post(_action(post, "retry"), **HTMX)
        post.refresh_from_db()
        assert post.status == STATUS.PUBLISHED
