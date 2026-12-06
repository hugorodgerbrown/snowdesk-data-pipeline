"""
tests/social/management/commands/test_prepare_social_briefing.py (SNOW-1631).

Covers the dry default (prints the pick, writes nothing), ``--commit``
(writes PENDING with the caption, or SKIPPED), the no-op on a day that
already has a row, ``--date``, the tallies in the run register, and the
non-zero exit with a clear message when the Meta settings are empty.
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from pytest_django.fixtures import Settings

from apps.core.models import CommandRun
from apps.social.models import SocialPost
from tests.factories import ResortFactory, SocialPostFactory
from tests.public.test_social_briefing import DAY, verbier_scene

pytestmark = pytest.mark.django_db

COMMAND = "prepare_social_briefing"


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


def test_dry_run_prints_the_pick_and_writes_nothing() -> None:
    """No arguments beyond the day: the pick, no row."""
    verbier_scene()
    out = _run()
    assert "verbier → PENDING" in out
    assert "Dry run" in out
    assert not SocialPost.objects.exists()
    assert _counts() == {"prepared": 1, "skipped": 0, "existing": 0}


def test_runs_with_no_arguments_at_all() -> None:
    """Today, dry: a resort with no bulletin today means SKIPPED, nothing written."""
    ResortFactory.create(name="Verbier")
    out = StringIO()
    call_command(COMMAND, stdout=out)
    assert "no resort → SKIPPED" in out.getvalue()
    assert not SocialPost.objects.exists()


def test_commit_writes_pending_with_the_caption() -> None:
    """--commit writes the day's PENDING row with its caption."""
    scene = verbier_scene()
    out = _run("--commit", "--verbosity", "2")
    post = SocialPost.objects.get(day=DAY)
    assert post.status == SocialPost.STATUS.PENDING
    assert post.resort == scene.resort
    assert "#verbier" in post.caption
    assert "wrote" in out
    assert _counts() == {"prepared": 1, "skipped": 0, "existing": 0}


def test_commit_writes_skipped_when_no_resort_qualifies() -> None:
    """No bulletin: SKIPPED, no resort."""
    ResortFactory.create(name="Verbier")
    _run("--commit")
    post = SocialPost.objects.get(day=DAY)
    assert post.status == SocialPost.STATUS.SKIPPED
    assert post.resort is None
    assert _counts() == {"prepared": 0, "skipped": 1, "existing": 0}


def test_a_day_with_a_row_is_left_alone() -> None:
    """Idempotent: the second run changes nothing."""
    post = SocialPostFactory.create(day=DAY, caption="Kept")
    out = _run("--commit")
    assert "already prepared" in out
    post.refresh_from_db()
    assert post.caption == "Kept"
    assert _counts() == {"prepared": 0, "skipped": 0, "existing": 1}


@pytest.mark.parametrize("name", ["META_PAGE_ID", "META_IG_USER_ID", "META_PAGE_TOKEN"])
def test_empty_meta_settings_exit_non_zero(settings: Settings, name: str) -> None:
    """A clear message naming the setting, no traceback, no row."""
    setattr(settings, name, "")
    with pytest.raises(CommandError, match=name):
        _run("--commit")
    assert not SocialPost.objects.exists()


def test_dry_run_needs_no_meta_settings(settings: Settings) -> None:
    """A preview works before Meta is configured, and writes nothing."""
    settings.META_PAGE_TOKEN = ""
    _run()
    assert not SocialPost.objects.exists()
