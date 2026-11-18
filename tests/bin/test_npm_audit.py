"""
tests/bin/test_npm_audit.py — the npm audit ignore-list wrapper (SNOW-1528).

Imports the extensionless script as a module, as test_migrations_lint.py
does, and feeds `advisories` and `check` the shape `npm audit --json` emits.
`main` is driven with `subprocess.run` stubbed, so no test calls npm.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
NPM_AUDIT = REPO_ROOT / "bin" / "npm-audit"

PICOMATCH = "GHSA-fc5q-39xc-vjpf"


def _load() -> ModuleType:
    """Import the extensionless script as a module."""
    spec = importlib.util.spec_from_loader(
        "npm_audit",
        importlib.machinery.SourceFileLoader("npm_audit", str(NPM_AUDIT)),
    )
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["npm_audit"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


npm_audit = _load()


def _advisory(ghsa: str, name: str = "picomatch") -> dict[str, Any]:
    """Build one advisory object as it appears in a `via` list."""
    return {
        "name": name,
        "title": "ReDoS",
        "url": f"https://github.com/advisories/{ghsa}",
        "severity": "high",
    }


def _report(*ghsas: str) -> dict[str, Any]:
    """Build a report: one package per advisory, plus a parent that inherits it."""
    vulns: dict[str, Any] = {}
    for ghsa in ghsas:
        vulns[ghsa] = {"via": [_advisory(ghsa)]}
    if ghsas:
        # A parent package lists the child's name, not a second advisory.
        vulns["vite"] = {"via": ["picomatch", _advisory(ghsas[0])]}
    return {"vulnerabilities": vulns}


class TestAdvisories:
    """`advisories` reads GHSA ids out of the report."""

    def test_empty_report(self) -> None:
        """A clean lockfile reports nothing."""
        assert npm_audit.advisories({"vulnerabilities": {}}) == {}

    def test_inherited_entries_count_once(self) -> None:
        """A package name in `via` is not an advisory; a repeat is one id."""
        found = npm_audit.advisories(_report(PICOMATCH))
        assert list(found) == [PICOMATCH]
        assert found[PICOMATCH].startswith(f"{PICOMATCH} high picomatch")


class TestCheck:
    """`check` fails on what is not ignored, and on stale ignores."""

    def test_clean(self) -> None:
        """Nothing found and nothing ignored passes."""
        assert npm_audit.check({}, set()) == []

    def test_unignored_advisory_fails(self) -> None:
        """A reported advisory with no ignore is a failure."""
        found = npm_audit.advisories(_report(PICOMATCH))
        assert npm_audit.check(found, set()) == [found[PICOMATCH]]

    def test_ignored_advisory_passes(self) -> None:
        """An ignored advisory that is still reported passes."""
        found = npm_audit.advisories(_report(PICOMATCH))
        assert npm_audit.check(found, {PICOMATCH}) == []

    def test_stale_ignore_fails(self) -> None:
        """An ignore whose advisory is gone has to be removed."""
        failures = npm_audit.check({}, {PICOMATCH})
        assert failures == [
            f"{PICOMATCH} is ignored but no longer reported; remove the ignore"
        ]


class TestMain:
    """`main` turns npm's JSON into an exit code."""

    def _stub(self, monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
        """Make `subprocess.run` return `stdout` as npm's output."""

        def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            """Return a canned npm audit result."""
            return subprocess.CompletedProcess(args, 1, stdout=stdout, stderr="")

        monkeypatch.setattr(npm_audit.subprocess, "run", fake_run)

    def test_ignored_advisory_exits_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The picomatch advisory, ignored, gives a green run."""
        self._stub(monkeypatch, json.dumps(_report(PICOMATCH)))
        assert npm_audit.main(["--ignore", PICOMATCH]) == 0

    def test_new_advisory_exits_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An advisory nobody ignored fails the run."""
        self._stub(monkeypatch, json.dumps(_report(PICOMATCH, "GHSA-new0-new0-new0")))
        assert npm_audit.main(["--ignore", PICOMATCH]) == 1

    def test_npm_error_exits_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An npm error object (no lockfile, registry down) fails the run."""
        self._stub(monkeypatch, json.dumps({"error": {"code": "ENOLOCK"}}))
        assert npm_audit.main([]) == 1

    def test_non_json_exits_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Output that is not JSON fails the run rather than passing it."""
        self._stub(monkeypatch, "npm ERR! something")
        assert npm_audit.main([]) == 1
