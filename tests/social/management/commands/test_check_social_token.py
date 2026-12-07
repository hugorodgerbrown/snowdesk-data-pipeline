"""
tests/social/management/commands/test_check_social_token.py (SNOW-1631).

Covers each answer ``debug_token`` can give — a never-expiring token, one
expiring outside and inside the seven-day window, an invalid one — the mail
to admins on both warnings with ``--commit`` and none without it or with
``ADMINS`` empty (a warning that nobody was told), the
tallies, and the non-zero exit when the token is empty, invalid or Meta
cannot be asked.
"""

from __future__ import annotations

import datetime
from io import StringIO

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.core.models import CommandRun
from apps.social.services.meta import MetaClient
from tests.social.fake_graph import FakeGraph

pytestmark = pytest.mark.django_db

COMMAND = "check_social_token"


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    """Route the command's MetaClient to a FakeGraph."""
    fake = FakeGraph()
    monkeypatch.setattr(
        MetaClient, "from_settings", classmethod(lambda cls, names=(): fake.client())
    )
    return fake


def _expires_in(days: float) -> int:
    """Return a Unix time ``days`` from now."""
    return int((timezone.now() + datetime.timedelta(days=days)).timestamp())


def _run(*args: str) -> str:
    """Run the command and return its stdout."""
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the last run's tallies."""
    counts: dict[str, int] = (
        CommandRun.objects.filter(command=COMMAND).latest("id").counts
    )
    return counts


def test_a_never_expiring_token(graph: FakeGraph) -> None:
    """expires_at 0: says it never expires; no mail."""
    graph.debug_data = {"is_valid": True, "expires_at": 0}
    assert "never expires" in _run("--commit")
    assert mail.outbox == []
    assert _counts() == {"valid": 1, "expiring": 0, "invalid": 0, "emails": 0}


def test_outside_the_window(graph: FakeGraph) -> None:
    """Thirty days left: valid until a date; no mail."""
    graph.debug_data = {"is_valid": True, "expires_at": _expires_in(30)}
    assert "valid until" in _run("--commit")
    assert mail.outbox == []


def test_inside_the_window_mails_admins(graph: FakeGraph) -> None:
    """Three days left: a warning, mailed with --commit."""
    graph.debug_data = {"is_valid": True, "expires_at": _expires_in(3.5)}
    out = _run("--commit")
    assert "expires on" in out
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["hugo@example.com"]
    assert "Meta token" in mail.outbox[0].subject
    assert _counts() == {"valid": 1, "expiring": 1, "invalid": 0, "emails": 1}


def test_empty_admins_warns_that_nobody_was_told(
    graph: FakeGraph, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """No ADMINS: --commit sends nothing, says so, and logs a warning."""
    settings.ADMINS = []
    graph.debug_data = {"is_valid": True, "expires_at": _expires_in(3)}
    out = _run("--commit")
    assert "nobody was told" in out
    assert "ADMINS is empty; nobody was told" in caplog.text
    assert mail.outbox == []
    assert _counts() == {"valid": 1, "expiring": 1, "invalid": 0, "emails": 0}


def test_inside_the_window_without_commit_sends_nothing(graph: FakeGraph) -> None:
    """No arguments: the warning is printed, not mailed."""
    graph.debug_data = {"is_valid": True, "expires_at": _expires_in(2)}
    out = _run()
    assert "expires on" in out
    assert "no email sent" in out
    assert mail.outbox == []
    assert _counts() == {"valid": 1, "expiring": 1, "invalid": 0, "emails": 0}


def test_an_invalid_token_mails_and_exits_non_zero(graph: FakeGraph) -> None:
    """Invalid: mailed at once, and the run fails."""
    graph.debug_data = {
        "is_valid": False,
        "error": {"message": "Session has expired"},
    }
    with pytest.raises(CommandError, match="Session has expired"):
        _run("--commit")
    assert len(mail.outbox) == 1
    assert "invalid" in mail.outbox[0].body
    assert _counts() == {"valid": 0, "expiring": 0, "invalid": 1, "emails": 1}


def test_meta_unreachable_exits_non_zero(graph: FakeGraph) -> None:
    """A Graph failure is a clear non-zero exit."""
    graph.fail = {"debug_token"}
    with pytest.raises(CommandError, match="debug_token refused"):
        _run("--commit")


def test_an_empty_token_exits_non_zero(settings: Settings) -> None:
    """No token: a clear message, no traceback."""
    settings.META_PAGE_TOKEN = ""
    with pytest.raises(CommandError, match="META_PAGE_TOKEN"):
        _run()
