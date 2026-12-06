"""
tests/social/management/commands/test_publish_social_briefing.py (SNOW-1631).

Covers the dry default (says what it would do, calls nothing), ``--commit``
posting a READY row through ``FakeGraph``, a held row skipped, a PENDING row
waiting and, on ``--final``, failing at DEADLINE with admins mailed exactly
once across repeated runs, the non-zero exit on a failed or partial post,
the tallies, and the clear message when the Meta settings are empty.
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from pytest_django.fixtures import Settings

from apps.core.models import CommandRun
from apps.social.models import SocialPost
from apps.social.services.meta import MetaClient
from tests.factories import SocialPostFactory
from tests.public.test_social_briefing import DAY
from tests.social.fake_graph import FakeGraph

pytestmark = pytest.mark.django_db

COMMAND = "publish_social_briefing"
STATUS = SocialPost.STATUS
ZEROS = {
    "published": 0,
    "partial": 0,
    "failed": 0,
    "held": 0,
    "waiting": 0,
    "deadline": 0,
}


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    """Route the command's MetaClient to a FakeGraph."""
    fake = FakeGraph()
    monkeypatch.setattr(
        MetaClient, "from_settings", classmethod(lambda cls: fake.client())
    )
    return fake


def _run(*args: str) -> str:
    """Run the command for DAY and return its stdout."""
    out = StringIO()
    call_command(COMMAND, "--date", DAY.isoformat(), *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the last run's tallies."""
    counts: dict[str, int] = (
        CommandRun.objects.filter(command=COMMAND).latest("id").counts
    )
    return counts


def test_runs_with_no_arguments(graph: FakeGraph) -> None:
    """Today, dry, nothing prepared: says so and calls nothing."""
    out = StringIO()
    call_command(COMMAND, stdout=out)
    assert "no post prepared" in out.getvalue()
    assert graph.calls == []
    assert _counts() == ZEROS


def test_dry_run_calls_nothing(graph: FakeGraph) -> None:
    """READY without --commit: would publish, no call, unchanged."""
    post = SocialPostFactory.create(day=DAY, ready=True)
    assert "would publish" in _run()
    assert graph.calls == []
    post.refresh_from_db()
    assert post.status == STATUS.READY


def test_commit_publishes(graph: FakeGraph) -> None:
    """READY with --commit: PUBLISHED, both permalinks printed."""
    post = SocialPostFactory.create(day=DAY, ready=True)
    out = _run("--commit")
    post.refresh_from_db()
    assert post.status == STATUS.PUBLISHED
    assert post.ig_permalink in out
    assert _counts() == {**ZEROS, "published": 1}


def test_a_held_row_is_skipped(graph: FakeGraph) -> None:
    """Held READY: not posted."""
    post = SocialPostFactory.create(day=DAY, ready=True, held=True)
    assert "held" in _run("--commit")
    assert graph.calls == []
    post.refresh_from_db()
    assert post.status == STATUS.READY
    assert _counts() == {**ZEROS, "held": 1}


def test_pending_waits_before_the_final_attempt(graph: FakeGraph) -> None:
    """PENDING at 08:15 or 08:35: waits, unchanged."""
    post = SocialPostFactory.create(day=DAY)
    assert "waiting" in _run("--commit")
    post.refresh_from_db()
    assert post.status == STATUS.PENDING
    assert _counts() == {**ZEROS, "waiting": 1}


def test_the_final_dry_run_fails_nothing(graph: FakeGraph) -> None:
    """--final without --commit: says it would fail, writes nothing."""
    post = SocialPostFactory.create(day=DAY)
    assert "would fail" in _run("--final")
    post.refresh_from_db()
    assert post.status == STATUS.PENDING
    assert mail.outbox == []


def test_the_final_attempt_fails_pending_and_mails_once(graph: FakeGraph) -> None:
    """--final: FAILED at DEADLINE, non-zero, one mail across repeated runs."""
    post = SocialPostFactory.create(day=DAY)
    with pytest.raises(CommandError, match="images not ready"):
        _run("--commit", "--final")
    assert _counts() == {**ZEROS, "deadline": 1, "failed": 1}
    _run("--commit", "--final")
    _run("--commit", "--final")
    post.refresh_from_db()
    assert post.status == STATUS.FAILED
    assert post.error_stage == SocialPost.ERROR_STAGE.DEADLINE
    assert post.error == "images not ready"
    assert len(mail.outbox) == 1


def test_an_instagram_failure_exits_non_zero(graph: FakeGraph) -> None:
    """FAILED: non-zero with the error, tallied failed."""
    graph.fail = {"publish"}
    SocialPostFactory.create(day=DAY, ready=True)
    with pytest.raises(CommandError, match="publish refused"):
        _run("--commit")
    assert _counts() == {**ZEROS, "failed": 1}


def test_a_facebook_failure_exits_non_zero(graph: FakeGraph) -> None:
    """PARTIAL: non-zero, "Instagram only", tallied partial and failed."""
    graph.fail = {"feed"}
    SocialPostFactory.create(day=DAY, ready=True)
    with pytest.raises(CommandError, match="Instagram only"):
        _run("--commit")
    assert _counts() == {**ZEROS, "partial": 1, "failed": 1}


def test_published_and_skipped_rows_are_left(graph: FakeGraph) -> None:
    """Nothing to publish: exit 0, no call."""
    SocialPostFactory.create(day=DAY, status=STATUS.PUBLISHED)
    assert "nothing to publish" in _run("--commit")
    assert graph.calls == []


def test_a_fresh_claim_is_not_posted_twice(graph: FakeGraph) -> None:
    """Another publisher holds the row: this run posts nothing."""
    SocialPostFactory.create(day=DAY, ready=True, status=STATUS.PUBLISHING)
    assert "Already publishing" in _run("--commit")
    assert graph.calls == []


def test_empty_meta_settings_exit_non_zero(settings: Settings) -> None:
    """A clear message naming the settings, no traceback."""
    settings.META_PAGE_TOKEN = ""
    settings.META_PAGE_ID = ""
    SocialPostFactory.create(day=DAY, ready=True)
    with pytest.raises(CommandError, match="META_PAGE_ID, META_PAGE_TOKEN"):
        _run("--commit")
