"""
tests/bin/test_auto_release.py — the automatic release after a staging smoke test.

``bin/auto-release`` ships a ``main`` commit to production with no person in
the loop (SNOW-1639), so each of its decisions is tested here: a release's
own merge releases nothing, a newer commit always wins, a failed smoke test
opens nothing, and the release PR merges only while ``main`` is still the
commit that was smoke tested. GitHub, staging and the clock are fakes, so
nothing waits or reaches the network.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "auto-release"
SHA = "a" * 40
NEWER = "b" * 40
HEAD = "c" * 40
BRANCH = "release-v105"


def _load() -> ModuleType:
    """Import the extensionless script as a module."""
    loader = importlib.machinery.SourceFileLoader("auto_release", str(SCRIPT))
    spec = importlib.util.spec_from_loader("auto_release", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["auto_release"] = module
    loader.exec_module(module)
    return module


auto = _load()


@dataclass
class FakeGitHub:
    """Answers the calls bin/auto-release makes, and records the writes."""

    tips: list[str] = field(default_factory=lambda: [SHA])
    files: set[str] | None = field(default_factory=lambda: {"apps/x.py"})
    pr: dict[str, Any] | None = field(
        default_factory=lambda: {"number": 7, "head_sha": HEAD}
    )
    merge_after: int = 0
    failed: list[str] = field(default_factory=list)
    merged: list[tuple[int, str]] = field(default_factory=list)
    closed: list[tuple[int, str]] = field(default_factory=list)
    merge_attempts: int = 0
    production: str | None = "0" * 40
    release_pr: int | None = None
    smoke_state: str | None = None
    statuses: list[tuple[str, bool]] = field(default_factory=list)

    def release_tip(self) -> str | None:
        """Return the configured production sha."""
        return self.production

    def open_release_pr(self) -> int | None:
        """Return the configured open release PR."""
        return self.release_pr

    def smoke_status(self, sha: str) -> str | None:
        """Return the configured smoke status."""
        return self.smoke_state

    def set_smoke_status(self, sha: str, passed: bool) -> None:
        """Record a status write."""
        self.statuses.append((sha, passed))

    def main_tip(self) -> str | None:
        """Return the next tip, repeating the last one."""
        return self.tips.pop(0) if len(self.tips) > 1 else self.tips[0]

    def changed_files(self, sha: str) -> set[str] | None:
        """Return the configured file list."""
        return self.files

    def open_pr(self, branch: str) -> dict[str, Any] | None:
        """Return the configured PR for the release branch."""
        return self.pr if branch == BRANCH else None

    def failed_checks(self, sha: str) -> list[str]:
        """Return the configured failed checks."""
        return self.failed

    def merge(self, number: int, head_sha: str) -> bool:
        """Merge on the ``merge_after``-th attempt."""
        self.merge_attempts += 1
        if self.merge_attempts > self.merge_after:
            self.merged.append((number, head_sha))
            return True
        return False

    def close(self, number: int, branch: str) -> None:
        """Record a close."""
        self.closed.append((number, branch))


@dataclass
class FakeStaging:
    """Staging reports each sha in turn, then a smoke result."""

    deployed: list[str | None] = field(default_factory=lambda: [SHA])
    passes: bool = True
    smoked: list[str] = field(default_factory=list)

    def deployed_sha(self) -> str | None:
        """Return the next deployed sha, repeating the last one."""
        return self.deployed.pop(0) if len(self.deployed) > 1 else self.deployed[0]

    def smoke(self, sha: str) -> bool:
        """Record and return the configured result."""
        self.smoked.append(sha)
        return self.passes


class FakeClock:
    """A clock that advances only when slept."""

    def __init__(self) -> None:
        """Start at zero."""
        self.t = 0.0

    def now(self) -> float:
        """Return the current fake time."""
        return self.t

    def sleep(self, seconds: float) -> None:
        """Advance time instead of waiting."""
        self.t += seconds


def _clock() -> Any:
    """Return a Clock wired to a fresh fake."""
    fake = FakeClock()
    return auto.Clock(now=fake.now, sleep=fake.sleep)


def _cut(
    stdout: str = f"Branch:       {BRANCH}\n",
    code: int = 0,
    stderr: str = "",
    calls: list[Sequence[str]] | None = None,
) -> Callable[[Sequence[str]], subprocess.CompletedProcess[str]]:
    """Return a runner standing in for bin/cut-release."""

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if calls is not None:
            calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), code, stdout, stderr)

    return run


@pytest.fixture
def outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point GITHUB_OUTPUT at a temp file and return it."""
    path = tmp_path / "out"
    path.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(path))
    return path


def _proceed(path: Path) -> str:
    """Read the last ``proceed`` value written to GITHUB_OUTPUT."""
    lines = [ln for ln in path.read_text().splitlines() if ln.startswith("proceed=")]
    return lines[-1].split("=", 1)[1]


# ── check ───────────────────────────────────────────────────────────


def _outputs(path: Path) -> dict[str, str]:
    """Read the last value of each key written to GITHUB_OUTPUT."""
    return dict(
        line.split("=", 1) for line in path.read_text().splitlines() if "=" in line
    )


def test_ready_tip_is_smoke_tested_once_and_proceeds(outputs: Path) -> None:
    """Staging on the tip, nothing open: smoke, record success, proceed."""
    staging, gh = FakeStaging(), FakeGitHub()
    assert auto.check(gh, staging) == 0
    assert staging.smoked == [SHA]
    assert gh.statuses == [(SHA, True)]
    assert _outputs(outputs) == {"proceed": "true", "sha": SHA}


def test_a_failed_smoke_test_is_recorded_and_fails(outputs: Path) -> None:
    """A smoke failure goes red, records the status and does not proceed."""
    gh = FakeGitHub()
    assert auto.check(gh, FakeStaging(passes=False)) == 1
    assert gh.statuses == [(SHA, False)]
    assert _proceed(outputs) == "false"


def test_a_commit_that_already_failed_is_not_tested_again(outputs: Path) -> None:
    """One email per bad commit, not one per scheduled run."""
    staging = FakeStaging()
    assert auto.check(FakeGitHub(smoke_state="failure"), staging) == 0
    assert staging.smoked == []
    assert _proceed(outputs) == "false"


def test_a_commit_that_already_passed_proceeds_without_retesting(
    outputs: Path,
) -> None:
    """A pass recorded earlier (say, before the App existed) is reused."""
    staging, gh = FakeStaging(), FakeGitHub(smoke_state="success")
    assert auto.check(gh, staging) == 0
    assert staging.smoked == []
    assert gh.statuses == []
    assert _proceed(outputs) == "true"


@pytest.mark.parametrize(
    ("gh", "staging"),
    [
        # main's tip unreadable
        (FakeGitHub(tips=[None]), FakeStaging()),  # type: ignore[list-item]
        # production already runs the tip
        (FakeGitHub(production=SHA), FakeStaging()),
        # a release's own merge
        (FakeGitHub(files={"VERSION", "DEPLOY_STEPS"}), FakeStaging()),
        # staging is not on the tip yet: never wait, try next run
        (FakeGitHub(), FakeStaging(deployed=[NEWER])),
        # a release PR is already open
        (FakeGitHub(release_pr=12), FakeStaging()),
    ],
    ids=["no-tip", "released", "release-merge", "staging-behind", "pr-open"],
)
def test_nothing_to_do_ends_green_without_testing(
    outputs: Path, gh: FakeGitHub, staging: FakeStaging
) -> None:
    """Each "not yet" stops at once, green, with no smoke test."""
    assert auto.check(gh, staging) == 0
    assert staging.smoked == []
    assert _proceed(outputs) == "false"


def test_a_version_change_beside_code_is_still_released(outputs: Path) -> None:
    """Only a VERSION-only diff counts as a release merge."""
    gh = FakeGitHub(files={"VERSION", "apps/x.py"})
    assert auto.check(gh, FakeStaging()) == 0
    assert _proceed(outputs) == "true"


# ── release ─────────────────────────────────────────────────────────────


def test_merges_the_pr_it_opened_with_its_head_sha() -> None:
    """The happy path: cut, then squash-merge that PR at that head."""
    calls: list[Sequence[str]] = []
    gh = FakeGitHub(merge_after=2)
    assert auto.release(SHA, gh, _clock(), _cut(calls=calls)) == 0
    assert gh.merged == [(7, HEAD)]
    assert gh.closed == []
    assert calls[0][1:] == ["--commit", "--unsigned"]


def test_a_newer_commit_before_cutting_opens_nothing() -> None:
    """No PR is opened for a commit main has already moved past."""
    calls: list[Sequence[str]] = []
    gh = FakeGitHub(tips=[NEWER])
    assert auto.release(SHA, gh, _clock(), _cut(calls=calls)) == 0
    assert calls == []


def test_a_newer_commit_while_checks_run_closes_the_pr() -> None:
    """main moving on while the PR waits closes it and deletes its branch."""
    gh = FakeGitHub(tips=[SHA, SHA, NEWER], merge_after=5)
    assert auto.release(SHA, gh, _clock(), _cut()) == 0
    assert gh.merged == []
    assert gh.closed == [(7, BRANCH)]


def test_the_tip_is_read_again_right_before_merging() -> None:
    """A newer tip at the pre-merge read means no merge at all."""
    gh = FakeGitHub(tips=[SHA, NEWER])
    assert auto.release(SHA, gh, _clock(), _cut()) == 0
    assert gh.merge_attempts == 0
    assert gh.closed == [(7, BRANCH)]


def test_a_failed_check_leaves_the_pr_open() -> None:
    """A red check on the PR needs a person: exit 1, PR left open."""
    gh = FakeGitHub(merge_after=99, failed=["Run tests"])
    assert auto.release(SHA, gh, _clock(), _cut()) == 1
    assert gh.closed == []


def test_a_merge_refused_until_the_deadline_leaves_the_pr_open() -> None:
    """A merge the ruleset never allows fails red with the PR left open."""
    gh = FakeGitHub(merge_after=10_000)
    assert auto.release(SHA, gh, _clock(), _cut()) == 1
    assert gh.merged == []
    assert gh.closed == []


def test_waits_out_a_release_still_syncing() -> None:
    """cut-release's in-flight refusal is waited out, then the PR is cut."""
    attempts: list[int] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        attempts.append(1)
        if len(attempts) == 1:
            return subprocess.CompletedProcess(
                list(argv), 1, "", f"Error: {auto.IN_FLIGHT}. Wait…"
            )
        return subprocess.CompletedProcess(list(argv), 0, f"Branch: {BRANCH}\n", "")

    gh = FakeGitHub()
    assert auto.release(SHA, gh, _clock(), run) == 0
    assert len(attempts) == 2
    assert gh.merged == [(7, HEAD)]


def test_any_other_cut_release_refusal_fails() -> None:
    """A leftover release branch, say, needs a person."""
    run = _cut(code=1, stderr="Error: origin/release-v105 already exists")
    assert auto.release(SHA, FakeGitHub(), _clock(), run) == 1


def test_nothing_to_release_is_not_a_failure() -> None:
    """release already equal to main opens no PR and stops green."""
    run = _cut(
        stdout="origin/release already equals origin/main — nothing to release.\n"
    )
    assert auto.release(SHA, FakeGitHub(), _clock(), run) == 0


def test_a_pr_that_cannot_be_found_fails() -> None:
    """cut-release said it opened a branch, but no PR is there: red."""
    assert auto.release(SHA, FakeGitHub(pr=None), _clock(), _cut()) == 1


# ── the GitHub client ───────────────────────────────────────────────────


def _gh(answers: dict[str, Any], calls: list[list[str]]) -> Any:
    """Return a GitHub client whose `gh api` answers from ``answers``.

    Args:
        answers: First path argument → JSON answer, or None to fail.
        calls: Receives each argv.

    """

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        path = next(a for a in argv[2:] if a.startswith("repos/"))
        answer = answers.get(path.split("?")[0])
        if answer is None:
            return subprocess.CompletedProcess(list(argv), 1, "", "HTTP 405")
        return subprocess.CompletedProcess(list(argv), 0, json.dumps(answer), "")

    return auto.GitHub("o/r", run)


def test_client_reads_the_tip_files_pr_and_checks() -> None:
    """Each read maps the REST answer to what the script needs."""
    calls: list[list[str]] = []
    gh = _gh(
        {
            "repos/o/r/git/ref/heads/main": {"object": {"sha": SHA}},
            f"repos/o/r/commits/{SHA}": {"files": [{"filename": "VERSION"}]},
            "repos/o/r/pulls": [{"number": 7, "head": {"sha": HEAD}}],
            f"repos/o/r/commits/{HEAD}/check-runs": {
                "check_runs": [
                    {"name": "Run tests", "conclusion": "failure"},
                    {"name": "Lint", "conclusion": "success"},
                    {"name": "E2E", "conclusion": None},
                ]
            },
        },
        calls,
    )
    assert gh.main_tip() == SHA
    assert gh.changed_files(SHA) == {"VERSION"}
    assert gh.open_pr(BRANCH) == {"number": 7, "head_sha": HEAD}
    assert gh.failed_checks(HEAD) == ["Run tests"]
    assert f"repos/o/r/pulls?state=open&head=o:{BRANCH}" in calls[2]


def test_client_merges_by_squash_at_the_head_sha() -> None:
    """The merge passes the head sha, so a moved PR is refused."""
    calls: list[list[str]] = []
    gh = _gh({"repos/o/r/pulls/7/merge": {"merged": True}}, calls)
    assert gh.merge(7, HEAD) is True
    assert "merge_method=squash" in calls[0]
    assert f"sha={HEAD}" in calls[0]


def test_client_reads_a_refused_merge_as_not_merged() -> None:
    """A 405 (checks pending, say) is False, not an exception."""
    gh = _gh({}, [])
    assert gh.merge(7, HEAD) is False
    assert gh.main_tip() is None
    assert gh.changed_files(SHA) is None
    assert gh.open_pr(BRANCH) is None
    assert gh.failed_checks(HEAD) == []


def test_client_closes_the_pr_and_deletes_its_branch() -> None:
    """Stepping aside frees the branch name for the newer run."""
    calls: list[list[str]] = []
    gh = _gh({"repos/o/r/pulls/7": {}, f"repos/o/r/git/refs/heads/{BRANCH}": {}}, calls)
    gh.close(7, BRANCH)
    assert [
        "gh",
        "api",
        "-X",
        "PATCH",
        "repos/o/r/pulls/7",
        "-f",
        "state=closed",
    ] in calls
    assert ["gh", "api", "-X", "DELETE", f"repos/o/r/git/refs/heads/{BRANCH}"] in calls


# ── command line and helpers ────────────────────────────────────────────


def test_release_branch_is_read_from_cut_release_output() -> None:
    """The branch line of the dry-run header names the PR's head."""
    assert (
        auto.release_branch("Release: v1\nBranch:       release-v9\n") == "release-v9"
    )
    assert auto.release_branch("no header") is None


def test_usage_error_exits_64(capsys: pytest.CaptureFixture[str]) -> None:
    """A wrong step name is a usage error."""
    assert auto.main(["wait", SHA]) == 64
    assert "Usage" in capsys.readouterr().err


def test_output_falls_back_to_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Outside Actions the output is printed."""
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    auto.output("proceed", "true")
    assert capsys.readouterr().out == "proceed=true\n"


def test_staging_smoke_runs_the_smoke_script() -> None:
    """The staging client calls bin/staging-smoke with the sha and host."""
    calls: list[Sequence[str]] = []
    staging = auto.Staging(run=_cut(stdout="passed\n", calls=calls))
    assert staging.smoke(SHA) is True
    assert calls[0][1].endswith("bin/staging-smoke")
    assert calls[0][2:] == [SHA, "--base-url", auto.STAGING_URL]


def test_staging_reads_the_deployed_sha_through_the_smoke_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """deployed_sha delegates to bin/staging-smoke's reader."""
    staging = auto.Staging()
    monkeypatch.setattr(
        "urllib.request.OpenerDirector.open",
        lambda *a, **k: (_ for _ in ()).throw(OSError("offline")),
    )
    assert staging.deployed_sha() is None


def test_an_unreadable_tip_before_cutting_is_asked_again() -> None:
    """A failed tip read is not a newer commit: retry, then cut."""
    gh = FakeGitHub(tips=[None, SHA])  # type: ignore[list-item]
    calls: list[Sequence[str]] = []
    assert auto.release(SHA, gh, _clock(), _cut(calls=calls)) == 0
    assert len(calls) == 1
    assert gh.merged == [(7, HEAD)]


def test_an_unreadable_tip_while_waiting_neither_merges_nor_closes() -> None:
    """A failed tip read during the merge wait never merges or closes the PR."""
    gh = FakeGitHub(tips=[SHA, None, SHA])  # type: ignore[list-item]
    assert auto.release(SHA, gh, _clock(), _cut()) == 0
    assert gh.closed == []
    assert gh.merge_attempts == 1
    assert gh.merged == [(7, HEAD)]


def test_client_reads_production_open_release_pr_and_smoke_status() -> None:
    """The reads `check` makes map the REST answers it needs."""
    calls: list[list[str]] = []
    gh = _gh(
        {
            "repos/o/r/git/ref/heads/release": {"object": {"sha": SHA}},
            "repos/o/r/pulls": [
                {"number": 3, "head": {"ref": "feature/SNOW-1-x"}},
                {"number": 9, "head": {"ref": BRANCH}},
            ],
            f"repos/o/r/commits/{SHA}/status": {
                "statuses": [
                    {"context": "other", "state": "failure"},
                    {"context": auto.SMOKE_CONTEXT, "state": "success"},
                ]
            },
        },
        calls,
    )
    assert gh.release_tip() == SHA
    assert gh.open_release_pr() == 9
    assert gh.smoke_status(SHA) == "success"
    assert gh.smoke_status(NEWER) is None


def test_client_has_no_release_pr_when_none_is_open() -> None:
    """Only a release-vNN head counts as a release PR."""
    gh = _gh({"repos/o/r/pulls": [{"number": 3, "head": {"ref": "fix/x"}}]}, [])
    assert gh.open_release_pr() is None


def test_client_records_the_smoke_result_as_a_commit_status() -> None:
    """The status names the context the next run looks for."""
    calls: list[list[str]] = []
    gh = _gh({f"repos/o/r/statuses/{SHA}": {}}, calls)
    gh.set_smoke_status(SHA, passed=False)
    assert "state=failure" in calls[0]
    assert f"context={auto.SMOKE_CONTEXT}" in calls[0]
