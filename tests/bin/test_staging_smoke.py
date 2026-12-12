"""
tests/bin/test_staging_smoke.py — the smoke test that gates an automatic release.

``bin/staging-smoke`` decides whether a staging deploy is good enough to ship
to production with no person looking (SNOW-1639). It must pass only when
staging runs the expected commit and every page answers 200, and name the
URL of anything that fails. HTTP is stubbed, so these tests run offline.
"""

from __future__ import annotations

import datetime as dt
import importlib.machinery
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "staging-smoke"
SHA = "a" * 40
BASE = "https://staging.example"
TODAY = dt.date(2026, 12, 12)
BULLETIN = f"{BASE}/ch-4115/martigny-verbier/2026-12-11/"


def _load() -> ModuleType:
    """Import the extensionless script as a module."""
    loader = importlib.machinery.SourceFileLoader("staging_smoke", str(SCRIPT))
    spec = importlib.util.spec_from_loader("staging_smoke", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["staging_smoke"] = module
    loader.exec_module(module)
    return module


smoke_module = _load()


def _site(
    current: str = SHA, overrides: dict[str, int] | None = None
) -> dict[str, tuple[int, str]]:
    """Return a stub staging site: every page 200, version naming ``current``.

    Args:
        current: The sha /api/version reports.
        overrides: URL → status for the pages that should fail.

    Returns:
        URL → (status, body).

    """
    pages = {
        f"{BASE}/api/version": (200, json.dumps({"current": current})),
        f"{BASE}/healthz": (200, "ok"),
        f"{BASE}/": (200, ""),
        f"{BASE}/map/": (200, ""),
        BULLETIN: (200, ""),
    }
    for url, status in (overrides or {}).items():
        pages[url] = (status, "")
    return pages


def _fetch(site: dict[str, tuple[int, str]]) -> Callable[[str], tuple[int, str]]:
    """Return a fetch function answering from ``site``; unknown URLs 404."""
    return lambda url: site.get(url, (404, ""))


def test_passes_when_staging_runs_the_commit_and_every_page_answers() -> None:
    """The happy path: no failures."""
    assert smoke_module.smoke(SHA, BASE, _fetch(_site()), TODAY) == []


def test_fails_when_staging_runs_another_commit() -> None:
    """A deploy of some other commit is not the one being released."""
    failures = smoke_module.smoke(SHA, BASE, _fetch(_site(current="b" * 40)), TODAY)
    assert failures == [f"{BASE}/api/version reports {'b' * 40}, expected {SHA}"]


@pytest.mark.parametrize(
    "url", [f"{BASE}/healthz", f"{BASE}/", f"{BASE}/map/", BULLETIN]
)
def test_fails_and_names_the_page_that_does_not_answer_200(url: str) -> None:
    """Each page is checked, and a failure names its URL."""
    failures = smoke_module.smoke(SHA, BASE, _fetch(_site(overrides={url: 500})), TODAY)
    assert failures == [f"{url} answered 500, expected 200"]


def test_a_redirect_is_a_failure() -> None:
    """A 302 is not a page answering, so it fails rather than being followed."""
    failures = smoke_module.smoke(
        SHA, BASE, _fetch(_site(overrides={BULLETIN: 302})), TODAY
    )
    assert failures == [f"{BULLETIN} answered 302, expected 200"]


def test_a_timeout_is_a_failure() -> None:
    """No HTTP answer at all (status 0) fails, naming the URL."""
    site = _site(overrides={f"{BASE}/map/": 0})
    failures = smoke_module.smoke(SHA, BASE, _fetch(site), TODAY)
    assert failures == [f"{BASE}/map/ answered no response, expected 200"]


def test_an_unreadable_version_reports_nothing() -> None:
    """A version endpoint that is down fails the commit check."""
    site = _site(overrides={f"{BASE}/api/version": 503})
    assert smoke_module.deployed_sha(BASE, _fetch(site)) is None
    failures = smoke_module.smoke(SHA, BASE, _fetch(site), TODAY)
    assert failures[0] == f"{BASE}/api/version reports nothing, expected {SHA}"


def test_a_version_body_that_is_not_json_reports_nothing() -> None:
    """A 200 that is not JSON is not a sha."""
    assert smoke_module.deployed_sha(BASE, lambda url: (200, "<html>")) is None


def test_reads_yesterdays_bulletin() -> None:
    """Yesterday's page, so the check never waits on the morning data pull."""
    assert smoke_module.bulletin_path(TODAY) == "/ch-4115/martigny-verbier/2026-12-11/"


def test_main_exits_zero_on_a_pass(capsys: pytest.CaptureFixture[str]) -> None:
    """The command line reports a pass and exits 0."""
    code = smoke_module.main([SHA, "--base-url", f"{BASE}/"], _fetch_today(_site()))
    assert code == 0
    assert "passed" in capsys.readouterr().out


def test_main_exits_one_and_lists_failures(capsys: pytest.CaptureFixture[str]) -> None:
    """The command line lists every failure and exits 1."""
    site = _site(overrides={f"{BASE}/healthz": 503})
    code = smoke_module.main([SHA, "--base-url", BASE], _fetch_today(site))
    assert code == 1
    assert f"{BASE}/healthz answered 503" in capsys.readouterr().out


def _fetch_today(
    site: dict[str, tuple[int, str]],
) -> Callable[[str], tuple[int, str]]:
    """Return a fetch that serves the bulletin for whatever yesterday is."""
    yesterday = smoke_module.bulletin_path(dt.datetime.now(dt.UTC).date())
    site = {**site, f"{BASE}{yesterday}": site[BULLETIN]}
    return _fetch(site)
