"""
tests/bin/test_codex_scope_review.py — the script that runs Codex's scope review.

``bin/codex-scope-review`` prints text that Claude posts on a ticket as Codex's
review, so it must print nothing unless Codex returned one, and it must run
Codex read-only with none of the user's MCP servers. A stub ``codex`` on PATH
stands in for the CLI, so these tests run offline.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "codex-scope-review"
REVIEW = "## Codex scope review\n\n**Verdict:** Approved\n\n### Suggestions\nNone."

STUB = """#!{python}
import pathlib, sys
if sys.argv[1] == "login":
    sys.exit({login})
here = pathlib.Path(__file__).parent
(here / "args").write_text("\\n".join(sys.argv[1:]))
(here / "prompt").write_text(sys.stdin.read())
for arg in sys.argv:
    if arg.startswith("--output-last-message="):
        pathlib.Path(arg.split("=", 1)[1]).write_text({message!r})
sys.stderr.write("stub error")
sys.exit({code})
"""


def _load() -> ModuleType:
    """Import the extensionless script as a module."""
    loader = importlib.machinery.SourceFileLoader("codex_scope_review", str(SCRIPT))
    spec = importlib.util.spec_from_loader("codex_scope_review", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["codex_scope_review"] = module
    loader.exec_module(module)
    return module


script = _load()


@pytest.fixture
def scope(tmp_path: Path) -> str:
    """Write a scope file and return its path."""
    path = tmp_path / "scope.md"
    path.write_text("## User scope\nA {braced} line.\n\n## Technical scope\nFiles.")
    return str(path)


def _stub_codex(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    message: str = REVIEW,
    code: int = 0,
    login: int = 0,
) -> None:
    """Put a stub codex first on PATH.

    Args:
        tmp_path: The directory that holds the stub and what it records.
        monkeypatch: The pytest fixture.
        message: The final message the stub writes.
        code: The exit code of ``codex exec``.
        login: The exit code of ``codex login status``.

    """
    stub = tmp_path / "codex"
    stub.write_text(
        STUB.format(python=sys.executable, message=message, code=code, login=login)
    )
    stub.chmod(0o755)
    monkeypatch.setattr(script.shutil, "which", lambda name: str(stub))


def test_prints_the_review_and_the_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scope: str,
) -> None:
    """Any preamble is dropped, and the footer names the commit reviewed."""
    _stub_codex(tmp_path, monkeypatch, message=f"Here it is.\n\n{REVIEW}\n")
    assert script.main(["SNOW-1", scope]) == 0
    out = capsys.readouterr().out
    assert out.startswith(REVIEW)
    assert "_Codex CLI, at commit `" in out


def test_runs_codex_read_only_without_user_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """The sandbox and config flags hold, and the scope reaches Codex verbatim."""
    _stub_codex(tmp_path, monkeypatch)
    script.main(["SNOW-1", scope])
    args = (tmp_path / "args").read_text().splitlines()
    assert "--sandbox=read-only" in args
    assert "--ignore-user-config" in args
    prompt = (tmp_path / "prompt").read_text()
    assert Path(scope).read_text() in prompt
    assert "SNOW-1" in prompt


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("I looked at the scope and it is fine.", 0),
        ("## Codex scope review\n\nLooks fine.", 0),
        ("", 0),
        (REVIEW, 1),
    ],
    ids=["no-heading", "no-verdict", "empty", "codex-failed"],
)
def test_prints_nothing_without_a_review(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scope: str,
    message: str,
    code: int,
) -> None:
    """A failed run or an unusable reply exits 1 with stdout empty."""
    _stub_codex(tmp_path, monkeypatch, message=message, code=code)
    assert script.main(["SNOW-1", scope]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "No review:" in captured.err


def test_a_timeout_is_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """Codex running past the limit exits 1 rather than raising."""
    _stub_codex(tmp_path, monkeypatch)
    monkeypatch.setattr(script, "codex_ready", lambda codex: True)
    monkeypatch.setattr(script, "TIMEOUT_SECONDS", 0)
    assert script.main(["SNOW-1", scope]) == 1


def test_exits_69_when_codex_is_missing_or_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """A cloud session gets its own exit code, so a skill can tell why."""
    _stub_codex(tmp_path, monkeypatch, login=1)
    assert script.main(["SNOW-1", scope]) == 69
    monkeypatch.setattr(script.shutil, "which", lambda name: None)
    assert script.main(["SNOW-1", scope]) == 69


def test_usage_errors(tmp_path: Path, scope: str) -> None:
    """A bad identifier, a missing file and an empty scope exit 64."""
    empty = tmp_path / "empty.md"
    empty.write_text("\n")
    assert script.main(["1620", scope]) == 64
    assert script.main(["SNOW-1", str(tmp_path / "absent.md")]) == 64
    assert script.main(["SNOW-1", str(empty)]) == 64
