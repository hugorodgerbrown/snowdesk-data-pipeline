"""
tests/bin/test_ci_release_already_tested.py — the release check in CI.

``bin/ci-release-already-tested`` lets the merged release commit on ``main``
skip the suites when ``main``'s previous commit passed them. It may answer
"tested" only for a push to ``main`` of a one-parent commit that changes
``VERSION`` and at most ``DEPLOY_STEPS``, whose parent's named checks all
concluded ``success``. Every other case, an API error included, must answer
"not tested", because a wrong "tested" ships code the release gate never saw.

The script calls ``gh``; these tests put a stub ``gh`` first on ``PATH`` that
answers from a small fixture, so they run offline.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "ci-release-already-tested"
BASH = shutil.which("bash") or "/bin/bash"
PARENT = "p" * 40

# Answers each gh call the script makes, from fixture.json beside it.
STUB = """\
import json, sys
from pathlib import Path

fixture = json.loads((Path(__file__).parent / "fixture.json").read_text())
args = sys.argv[1:]
if fixture.get("fail"):
    sys.exit(1)
jq = args[args.index("--jq") + 1]
if "check_name" in " ".join(args):
    name = next(a.split("=", 1)[1] for a in args if a.startswith("check_name="))
    print("\\n".join(fixture["checks"].get(name, [])))
elif jq == ".parents | length":
    print(fixture["parents"])
elif jq == ".parents[0].sha":
    print(fixture["parent"])
elif jq == ".files[].filename":
    print("\\n".join(fixture["files"]))
else:
    sys.exit(f"unexpected gh call: {args}")
"""

GREEN = {"Run tests": ["success"], "Static analysis": ["success"]}


def _run(
    tmp_path: Path,
    *,
    files: list[str] | None = None,
    checks: dict[str, list[str]] | None = None,
    parents: int = 1,
    event: str = "push",
    ref: str = "refs/heads/main",
    fail: bool = False,
) -> str:
    """Run the script against a stub ``gh`` and return its ``tested`` answer.

    Args:
        tmp_path: Scratch directory for the stub, its fixture and the output.
        files: The paths the commit changes.
        checks: Latest conclusions on the parent, by check name.
        parents: How many parents the commit has.
        event: ``GITHUB_EVENT_NAME``.
        ref: ``GITHUB_REF``.
        fail: Whether every ``gh`` call fails.

    Returns:
        ``"true"`` or ``"false"``, as written to ``GITHUB_OUTPUT``.

    """
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    (stub_dir / "gh").write_text(f"#!{sys.executable}\n{STUB}", encoding="utf-8")
    (stub_dir / "gh").chmod(0o755)
    (stub_dir / "fixture.json").write_text(
        json.dumps(
            {
                "files": ["VERSION", "DEPLOY_STEPS"] if files is None else files,
                "checks": GREEN if checks is None else checks,
                "parents": parents,
                "parent": PARENT,
                "fail": fail,
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "github_output"
    output.touch()
    subprocess.run(  # noqa: S603 - absolute bash, our own script, test-made env
        [BASH, str(SCRIPT), "Static analysis", "Run tests"],
        env={
            "PATH": f"{stub_dir}:/usr/bin:/bin",
            "GITHUB_OUTPUT": str(output),
            "GITHUB_EVENT_NAME": event,
            "GITHUB_REF": ref,
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_SHA": "c" * 40,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return output.read_text(encoding="utf-8").strip().removeprefix("tested=")


def test_a_release_on_a_green_main_is_already_tested(tmp_path: Path) -> None:
    """VERSION and DEPLOY_STEPS on a parent that passed both checks."""
    assert _run(tmp_path) == "true"


def test_a_bare_version_bump_is_already_tested(tmp_path: Path) -> None:
    """DEPLOY_STEPS is optional; VERSION alone is still a release."""
    assert _run(tmp_path, files=["VERSION"]) == "true"


@pytest.mark.parametrize(
    "conclusions",
    [["failure"], ["cancelled"], ["skipped"], ["pending"], [], ["success", "failure"]],
)
def test_a_parent_that_is_not_green_means_run(
    tmp_path: Path, conclusions: list[str]
) -> None:
    """Failed, cancelled, skipped, unfinished or missing: run the suite."""
    checks = {**GREEN, "Run tests": conclusions}
    assert _run(tmp_path, checks=checks) == "false"


@pytest.mark.parametrize(
    "files",
    [["VERSION", "apps/x.py"], ["DEPLOY_STEPS"], ["README.md"], []],
)
def test_a_commit_that_is_not_only_a_release_means_run(
    tmp_path: Path, files: list[str]
) -> None:
    """Code beside the bump, steps without a bump, or no files: run."""
    assert _run(tmp_path, files=files) == "false"


def test_a_merge_commit_means_run(tmp_path: Path) -> None:
    """Two parents: the diff against the first does not describe the tree."""
    assert _run(tmp_path, parents=2) == "false"


@pytest.mark.parametrize(
    ("event", "ref"),
    [("pull_request", "refs/heads/main"), ("push", "refs/heads/release")],
)
def test_only_a_push_to_main_qualifies(tmp_path: Path, event: str, ref: str) -> None:
    """A PR or a push to release is never answered from main's history."""
    assert _run(tmp_path, event=event, ref=ref) == "false"


def test_an_api_error_means_run(tmp_path: Path) -> None:
    """When gh fails, fail open: the suite runs."""
    assert _run(tmp_path, fail=True) == "false"


@pytest.mark.parametrize(
    ("workflow", "jobs"),
    [
        ("ci.yml", ["static", "test"]),
        ("e2e.yml", ["e2e"]),
        ("js.yml", ["js"]),
    ],
)
def test_each_workflow_asks_about_its_own_checks(
    workflow: str, jobs: list[str]
) -> None:
    """The names a workflow passes are its jobs' check names.

    A renamed job that kept the old name here would look for a check the
    parent never ran, and quietly stop skipping. ci.yml's shards reuse the
    ``changes`` job's step through a YAML anchor, so the same call may
    appear more than once, but only ever as one call.
    """
    path = SCRIPT.parents[1] / ".github" / "workflows" / workflow
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    calls = [
        step["run"]
        for job in spec["jobs"].values()
        for step in job["steps"]
        if step.get("id") == "tested"
    ]
    assert len(set(calls)) == 1
    names = shlex.split(calls[0])[1:]
    assert sorted(names) == sorted(spec["jobs"][j]["name"] for j in jobs)
