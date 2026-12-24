"""
tests/bin/test_init_worktree.py — the SessionStart worktree bootstrap script.

``bin/init-worktree`` runs before the developer has typed anything, in a
directory Django may not yet be able to boot in. That gives it two
obligations that pull against each other:

* **leave the database usable** — the schema and the waffle manifest must
  match the checkout that is about to run against them, on EVERY session
  and not merely on the one that created the database (SNOW-997). The
  failure this replaced was silent: a worktree whose checkout had moved
  past its database got an early return and a "no such column" later;
* **stay out of the way** — a fully current worktree prints nothing, and
  the data seed never runs twice. ``loaddata`` / ``import_resorts`` /
  ``seed_test_data`` insert rows rather than reconcile them, so a second
  run would duplicate the seeded dataset rather than refresh it.

The tests drive the REAL script by subprocess against a synthetic git
worktree, with ``uv``, ``npm`` and ``npx`` stubbed onto ``PATH`` by
recording shims — following ``tests/bin/test_claude_hook_deny_command.py``.
What the script decided to run, in what order, IS the contract, so asserting
on the recorded argv is asserting on the thing itself. No Django process
starts and no database is created, which is what keeps these tests fast
enough to be worth having.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "init-worktree"

# The sentences the script greps for to decide "nothing changed". They
# are duplicated here deliberately rather than imported — there is nothing
# to import from a bash script, and a test that derived them from the
# script could not notice the script getting them wrong.
NO_MIGRATIONS = "No migrations to apply."
NO_FLAG_CHANGES = "Created 0 flag(s), deleted 0 flag(s)."
NO_ROUTE_CHANGES = "Canonical routes up to date."
NO_EXAMPLE_CHANGES = "Example route up to date."
NO_EXAMPLE_TRIP_CHANGES = "Example trip up to date."

# What a run that DID change something looks like, in each command's own
# output vocabulary.
MIGRATIONS_APPLIED = "Running migrations:\n  Applying routes.0007_thing... OK"
FLAGS_CHANGED = "Created 3 flag(s), deleted 0 flag(s)."
ROUTES_CHANGED = "Created mont-fort-backside.gpx (sampled)"
EXAMPLE_CHANGED = "Example set: mont-fort-col-de-la-chaux.gpx on 2026-04-10 (share abc)"
EXAMPLE_TRIP_CHANGED = "Example trip set: Backside Mont Fort (share abc)"

# The data half of the seed recipe: the three commands that must never run
# against a database that already exists.
DATA_SEED_COMMANDS = ("loaddata", "import_resorts", "seed_test_data")

# Stands in for the main repo's real SECRET_KEY: the value no worktree file
# may ever contain.
MAIN_REPO_SECRET = "main-repo-secret"  # noqa: S105 - a test marker, not a credential

# What a worktree that has already been set up holds in place of a .env.
EXISTING_SETTINGS = "[settings]\nSECRET_KEY=already-here\n"

_UV_STUB = """#!/usr/bin/env bash
# Records every invocation, then answers as the real manage.py command
# would. "$4" is the manage.py subcommand: run python manage.py <cmd> ...
echo "$*" >> "$STUB_LOG"
case "$4" in
    adopt_squashed_migrations)
        if [ "${STUB_ADOPT_EXIT:-0}" -ne 0 ]; then
            echo "CommandError: This database stops short of the squash" >&2
            exit "$STUB_ADOPT_EXIT"
        fi
        printf '%s\\n' "${STUB_ADOPT_OUTPUT:-The squash is already adopted.}"
        ;;
    migrate)
        if [ "${STUB_MIGRATE_EXIT:-0}" -ne 0 ]; then
            echo "django.db.utils.OperationalError: no such table" >&2
            exit "$STUB_MIGRATE_EXIT"
        fi
        # The real migrate CREATES the database as a side effect, which is
        # why the script decides which path to take before calling it.
        touch db.sqlite3
        printf '%s\\n' "$STUB_MIGRATE_OUTPUT"
        ;;
    sync_waffle_flags)
        printf '%s\\n' "$STUB_WAFFLE_OUTPUT"
        ;;
    seed_canonical_routes)
        printf '%s\\n' "$STUB_ROUTES_OUTPUT"
        ;;
    set_example_route)
        printf '%s\\n' "$STUB_EXAMPLE_OUTPUT"
        ;;
    set_example_trip)
        printf '%s\\n' "$STUB_EXAMPLE_TRIP_OUTPUT"
        ;;
esac
# The real commands log to stderr on every run. Emitted here so the tests
# exercise the capture that keeps it off a quiet session's console.
echo "DEBUG apps.ingest.normalise.prose prose parser registered" >&2
exit 0
"""

_RECORDING_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_LOG"
exit 0
"""


@dataclass(frozen=True)
class Sandbox:
    """A synthetic main repo, one worktree of it, and the stub call log."""

    main: Path
    worktree: Path
    log: Path
    env: dict[str, str]

    def calls(self) -> list[str]:
        """Return every stubbed invocation, in the order it was made."""
        if not self.log.exists():
            return []
        return self.log.read_text().splitlines()

    def manage_commands(self) -> list[str]:
        """Return just the manage.py subcommands the script ran, in order."""
        return [
            line.split()[3]
            for line in self.calls()
            if line.startswith("run python manage.py ")
        ]


def _git(cwd: Path, *args: str) -> None:
    """Run one git command in `cwd`, failing the test on a non-zero exit."""
    subprocess.run(  # noqa: S603 - fixed executable, test-owned arguments
        ["git", *args],  # noqa: S607 - git is resolved from PATH by design
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    """Build a real git worktree with stubbed `uv`, `npm` and `npx`.

    Real git, because the script locates itself with
    ``git rev-parse --git-common-dir`` and the main-worktree refusal turns
    on that answer — a mocked git would be testing the mock.

    Args:
        tmp_path: pytest's per-test temporary directory.

    Returns:
        The sandbox handle: both repo paths, the call log, and the
        environment the script must be run with.

    """
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-b", "main")
    _git(main, "config", "user.email", "test@example.com")
    _git(main, "config", "user.name", "Test User")
    # The developer's global config signs every commit, and a gpg-agent
    # asked for signatures by several parallel workers at once fails some
    # of them — the intermittent exit 128 at the commit below. A throwaway
    # repository has nothing to sign.
    _git(main, "config", "commit.gpgsign", "false")
    (main / "README.md").write_text("placeholder\n")
    _git(main, "add", ".")
    _git(main, "commit", "-m", "initial")
    # The main repo's real settings, which a worktree must never be handed
    # (SNOW-1028), and the one asset the script symlinks rather than builds.
    (main / ".env").write_text(f"SECRET_KEY={MAIN_REPO_SECRET}\n")
    (main / ".venv").mkdir()

    worktree = tmp_path / "worktree"
    _git(main, "worktree", "add", str(worktree), "-b", "feature")
    # Pre-built by default: the CSS branch is a separate concern from the
    # database one, and a test that is not about it should not invoke npm.
    (worktree / "static" / "css").mkdir(parents=True)
    (worktree / "static" / "css" / "output.css").write_text("/* built */\n")

    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in (
        ("uv", _UV_STUB),
        ("npm", _RECORDING_STUB),
        ("npx", _RECORDING_STUB),
    ):
        stub = stubs / name
        stub.write_text(body)
        stub.chmod(0o755)

    log = tmp_path / "calls.log"
    return Sandbox(
        main=main,
        worktree=worktree,
        log=log,
        env={
            # git is resolved from the real PATH; everything the script
            # would otherwise run for real is resolved from the stubs.
            "PATH": f"{stubs}:/usr/bin:/bin",
            "STUB_LOG": str(log),
            "STUB_MIGRATE_OUTPUT": NO_MIGRATIONS,
            "STUB_WAFFLE_OUTPUT": NO_FLAG_CHANGES,
            "STUB_ROUTES_OUTPUT": NO_ROUTE_CHANGES,
            "STUB_EXAMPLE_OUTPUT": NO_EXAMPLE_CHANGES,
            "STUB_EXAMPLE_TRIP_OUTPUT": NO_EXAMPLE_TRIP_CHANGES,
            "HOME": str(tmp_path),
        },
    )


def _run(sandbox: Sandbox, cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Run the real script in `cwd` with the sandbox environment.

    Args:
        sandbox: The fixture handle.
        cwd: Directory to run from — the worktree, or the main repo for
            the refusal case.
        **env: Overrides merged over the sandbox environment, used to set
            the stubs' canned output per test.

    Returns:
        The completed process, un-checked: several tests assert on a
        non-zero exit.

    """
    return subprocess.run(  # noqa: S603 - absolute script, test-owned env
        ["bash", str(SCRIPT)],  # noqa: S607 - bash is resolved from PATH
        cwd=cwd,
        env={**sandbox.env, **env},
        capture_output=True,
        text=True,
    )


class TestAFreshWorktree:
    """The path that already worked: no database, so seed the whole thing."""

    def test_runs_the_whole_seed_recipe_in_order(self, sandbox: Sandbox) -> None:
        """All six commands, in the order the recipe documents.

        Order is load-bearing rather than incidental: ``migrate`` has to
        build the schema before ``loaddata`` can write to it, and
        ``import_resorts`` keys against the region fixtures that
        ``loaddata`` installs.
        """
        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert sandbox.manage_commands() == [
            "migrate",
            "sync_waffle_flags",
            "loaddata",
            "import_resorts",
            "seed_test_data",
            "set_example_route",
            "set_example_trip",
        ]

    def test_links_the_venv_from_the_main_repo(self, sandbox: Sandbox) -> None:
        """Slow-changing and identical everywhere, so one source of truth."""
        _run(sandbox, sandbox.worktree)

        assert (sandbox.worktree / ".venv").is_symlink()
        assert (sandbox.worktree / ".venv").resolve() == sandbox.main / ".venv"

    def test_it_writes_its_own_settings_rather_than_linking_the_main_env(
        self, sandbox: Sandbox
    ) -> None:
        """SNOW-1028: a worktree gets a throwaway key, never the real ones.

        The symlink this replaced put the main repo's API keys inside every
        worktree, where the sandbox had to let any command read them for
        Django to start. python-decouple reads ``settings.ini`` before
        ``.env`` and stops at the first directory holding either, so this
        file is also what stops it walking up to the main repo's ``.env``.
        """
        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert not (sandbox.worktree / ".env").exists()
        assert not (sandbox.worktree / ".env").is_symlink()
        header, key_line = (sandbox.worktree / "settings.ini").read_text().splitlines()
        assert header == "[settings]"
        name, _, value = key_line.partition("=")
        assert name == "SECRET_KEY"
        # 32 random bytes as hex. Django's own check warns under 50
        # characters, and "%" would break ConfigParser's interpolation.
        assert len(value) == 64
        assert set(value) <= set("0123456789abcdef")
        assert MAIN_REPO_SECRET not in value

    def test_builds_the_stylesheet_when_it_is_absent(self, sandbox: Sandbox) -> None:
        """output.css is a gitignored artefact, so each worktree builds its own."""
        (sandbox.worktree / "static" / "css" / "output.css").unlink()

        _run(sandbox, sandbox.worktree)

        assert any(line.startswith("install") for line in sandbox.calls())
        assert any("@tailwindcss/cli" in line for line in sandbox.calls())


class TestAnExistingDatabase:
    """SNOW-997 — the path that used to return early and do nothing."""

    @pytest.fixture(autouse=True)
    def _already_bootstrapped(self, sandbox: Sandbox) -> None:
        """Put the worktree in the state every session after the first finds.

        The settings file and the symlink matter as much as the database
        here. Without them the script makes both on the way past and counts
        two actions it did not take on the database's behalf, which would
        make the quiet-run and action-count assertions below measure the
        wrong thing.
        """
        (sandbox.worktree / "db.sqlite3").write_text("")
        (sandbox.worktree / "settings.ini").write_text(EXISTING_SETTINGS)
        (sandbox.worktree / ".venv").symlink_to(sandbox.main / ".venv")

    def test_the_schema_and_the_flag_manifest_are_brought_up_to_date(
        self, sandbox: Sandbox
    ) -> None:
        """The whole point: a second session still reconciles both.

        Before SNOW-997 this list was empty — the script saw a database
        and returned, so a checkout that had moved past it stayed
        unmigrated for the rest of that worktree's life.
        """
        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert sandbox.manage_commands() == [
            "adopt_squashed_migrations",
            "migrate",
            "sync_waffle_flags",
            "seed_canonical_routes",
            "set_example_route",
            "set_example_trip",
        ]

    @pytest.mark.parametrize("command", DATA_SEED_COMMANDS)
    def test_the_data_seed_never_runs_a_second_time(
        self, sandbox: Sandbox, command: str
    ) -> None:
        """These three INSERT rows; re-running them duplicates the dataset.

        The regression guard on the fix itself. Running everything
        unconditionally would also have kept the schema current, and would
        have quietly doubled the seeded rows on every session.
        """
        _run(sandbox, sandbox.worktree)

        assert command not in sandbox.manage_commands()

    def test_it_says_nothing_when_everything_is_already_current(
        self, sandbox: Sandbox
    ) -> None:
        """A hook that chatters at every session start gets ignored.

        Both commands log to stderr on every real run, so silence here
        also pins that the script captures their output rather than
        letting it reach the console.
        """
        result = _run(sandbox, sandbox.worktree)

        assert result.stdout == ""
        assert result.stderr == ""

    def test_it_announces_migrations_it_applied(self, sandbox: Sandbox) -> None:
        """A database that WAS behind is worth a line, and the detail with it."""
        result = _run(sandbox, sandbox.worktree, STUB_MIGRATE_OUTPUT=MIGRATIONS_APPLIED)

        assert "brought db.sqlite3 up to date" in result.stdout
        assert "Applying routes.0007_thing" in result.stdout
        assert "applied 1 action(s)" in result.stdout

    def test_it_announces_a_database_moved_onto_the_squash(
        self, sandbox: Sandbox
    ) -> None:
        """SNOW-1739: the one session that adopts the migration squash says so."""
        result = _run(
            sandbox,
            sandbox.worktree,
            STUB_ADOPT_OUTPUT="Recording 21 squashed migrations as applied.",
        )

        assert "moved db.sqlite3 onto the migration squash" in result.stdout
        assert "applied 1 action(s)" in result.stdout

    def test_a_database_short_of_the_squash_stops_before_migrate(
        self, sandbox: Sandbox
    ) -> None:
        """SNOW-1739: a refused adoption fails the script and migrate never runs."""
        result = _run(sandbox, sandbox.worktree, STUB_ADOPT_EXIT="1")

        assert result.returncode == 1
        assert "stops short of the squash" in result.stderr
        assert "migrate" not in sandbox.manage_commands()

    def test_it_announces_a_changed_flag_manifest(self, sandbox: Sandbox) -> None:
        """A flag added to the manifest since seeding moves the query counts."""
        result = _run(sandbox, sandbox.worktree, STUB_WAFFLE_OUTPUT=FLAGS_CHANGED)

        assert "reconciled the waffle flag manifest" in result.stdout

    def test_it_announces_reconciled_canonical_routes(self, sandbox: Sandbox) -> None:
        """SNOW-1023: a worktree seeded before SNOW-989 gains the routes."""
        result = _run(sandbox, sandbox.worktree, STUB_ROUTES_OUTPUT=ROUTES_CHANGED)

        assert "reconciled the canonical routes" in result.stdout
        assert "mont-fort-backside.gpx" in result.stdout

    def test_it_announces_setting_the_example_route(self, sandbox: Sandbox) -> None:
        """SNOW-1273: a worktree without the example gains it, and says so."""
        result = _run(sandbox, sandbox.worktree, STUB_EXAMPLE_OUTPUT=EXAMPLE_CHANGED)

        assert "set the example route" in result.stdout
        assert "mont-fort-col-de-la-chaux.gpx" in result.stdout

    def test_it_announces_setting_the_example_trip(self, sandbox: Sandbox) -> None:
        """SNOW-1604: a worktree without the example trip gains it, and says so."""
        result = _run(
            sandbox, sandbox.worktree, STUB_EXAMPLE_TRIP_OUTPUT=EXAMPLE_TRIP_CHANGED
        )

        assert "set the example trip" in result.stdout
        assert "Backside Mont Fort" in result.stdout

    def test_unrecognised_output_is_reported_rather_than_swallowed(
        self, sandbox: Sandbox
    ) -> None:
        """The check degrades to noisy, never to silent.

        The no-op sentences belong to Django and to our own command, and
        either could be reworded. If that happens this script must start
        announcing every session — which someone notices and fixes —
        rather than concluding nothing ever changes, which is the exact
        silent-no-op failure SNOW-997 was raised for.
        """
        result = _run(
            sandbox,
            sandbox.worktree,
            STUB_MIGRATE_OUTPUT="Nothing doing, mate.",
        )

        assert "brought db.sqlite3 up to date" in result.stdout

    def test_a_failing_command_stops_the_script_and_claims_nothing(
        self, sandbox: Sandbox
    ) -> None:
        """A crash must not be read as "this changed something".

        The caller branches on a non-zero return to decide whether to
        announce, so a failure that returned rather than exiting would
        print "brought db.sqlite3 up to date" over a database that never
        migrated — and would then carry on to the next step.
        """
        result = _run(sandbox, sandbox.worktree, STUB_MIGRATE_EXIT="1")

        assert result.returncode != 0
        assert "brought db.sqlite3 up to date" not in result.stdout
        assert "no such table" in result.stderr
        assert "sync_waffle_flags" not in sandbox.manage_commands()


class TestTheMainWorktree:
    """The refusal, which is about the symlinks rather than the database."""

    def test_it_refuses_and_runs_nothing(self, sandbox: Sandbox) -> None:
        """Linking .venv to itself is meaningless, so the script declines.

        Asserted on the call log as well as the exit code: refusing but
        having already migrated something would be a worse outcome than
        either refusing or proceeding cleanly.
        """
        result = _run(sandbox, sandbox.main)

        assert result.returncode != 0
        assert "refusing to run from the main worktree" in result.stderr
        assert sandbox.calls() == []


class TestSymlinkHandling:
    """``-L`` rather than ``-e``, and the case that distinction exists for."""

    def test_a_broken_symlink_is_left_alone(self, sandbox: Sandbox) -> None:
        """A stale link is not silently re-created on top of itself.

        ``-e`` follows the link and reports a broken one as absent, which
        would make the script try to create a symlink that already exists
        and fail the whole run on the ``ln`` error.
        """
        (sandbox.worktree / ".venv").symlink_to(sandbox.main / "gone")

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert (sandbox.worktree / ".venv").is_symlink()
        assert not (sandbox.worktree / ".venv").exists()


class TestTheWorktreeSettingsFile:
    """SNOW-1028 — the main repo's keys stay out of a worktree."""

    def test_an_env_symlink_from_an_earlier_run_is_removed(
        self, sandbox: Sandbox
    ) -> None:
        """Every worktree made before this change holds one.

        Asserted on the main repo's file as well: removing the link must
        delete a link, and never the file behind it.
        """
        (sandbox.worktree / ".env").symlink_to(sandbox.main / ".env")

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert not (sandbox.worktree / ".env").is_symlink()
        assert (sandbox.worktree / "settings.ini").exists()
        assert "removed the .env symlink" in result.stdout
        assert (sandbox.main / ".env").read_text() == (
            f"SECRET_KEY={MAIN_REPO_SECRET}\n"
        )

    def test_a_developers_own_env_file_is_left_alone(self, sandbox: Sandbox) -> None:
        """A regular file was put there on purpose, so it is not ours.

        No ``settings.ini`` is written beside it either: python-decouple
        reads that one first, so writing it would silently override the
        file the developer chose.
        """
        (sandbox.worktree / ".env").write_text("SECRET_KEY=chosen\n")

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert (sandbox.worktree / ".env").read_text() == "SECRET_KEY=chosen\n"
        assert not (sandbox.worktree / "settings.ini").exists()

    def test_a_developers_own_env_symlink_is_left_alone(
        self, sandbox: Sandbox, tmp_path: Path
    ) -> None:
        """Only the link to the MAIN repo's .env is the script's to remove.

        A developer may point ``.env`` at a credentials file of their own.
        Being a symlink does not make it the legacy one; its target does.
        """
        own = tmp_path / "my-credentials.env"
        own.write_text("SECRET_KEY=mine\n")
        (sandbox.worktree / ".env").symlink_to(own)

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert (sandbox.worktree / ".env").is_symlink()
        assert (sandbox.worktree / ".env").resolve() == own
        assert "removed the .env symlink" not in result.stdout
        assert not (sandbox.worktree / "settings.ini").exists()

    def test_the_legacy_symlink_is_removed_even_when_it_is_broken(
        self, sandbox: Sandbox
    ) -> None:
        """The target string identifies it once the file behind it is gone.

        Left in place, a broken link gives python-decouple nothing to find
        in the worktree, so it would search upward instead.
        """
        (sandbox.worktree / ".env").symlink_to(sandbox.main / ".env")
        (sandbox.main / ".env").unlink()

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert not (sandbox.worktree / ".env").is_symlink()
        assert (sandbox.worktree / "settings.ini").exists()

    def test_a_link_to_the_file_the_main_env_links_to_is_not_the_legacy_one(
        self, sandbox: Sandbox, tmp_path: Path
    ) -> None:
        """The legacy link is known by its target string, not by where it ends.

        The main repo's ``.env`` may itself be a link to a credentials
        file. A developer who points a worktree's ``.env`` at that same
        file reaches the same bytes by a link of their own, and a test
        that followed both links could not tell the two apart.
        """
        shared = tmp_path / "credentials.env"
        shared.write_text("SECRET_KEY=shared\n")
        (sandbox.main / ".env").unlink()
        (sandbox.main / ".env").symlink_to(shared)
        (sandbox.worktree / ".env").symlink_to(shared)

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert (sandbox.worktree / ".env").is_symlink()
        assert "removed the .env symlink" not in result.stdout
        assert not (sandbox.worktree / "settings.ini").exists()

    def test_a_developers_broken_env_symlink_still_counts_as_theirs(
        self, sandbox: Sandbox, tmp_path: Path
    ) -> None:
        """A target that is missing for now is not a target that was never meant.

        A secret-manager mount that is not up yet leaves the link broken.
        A ``settings.ini`` written in that moment would go on overriding
        the developer's file after the mount came back, since
        python-decouple reads ``settings.ini`` first.
        """
        (sandbox.worktree / ".env").symlink_to(tmp_path / "not-mounted-yet.env")

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert (sandbox.worktree / ".env").is_symlink()
        assert not (sandbox.worktree / "settings.ini").exists()

    def test_an_existing_settings_file_is_never_rewritten(
        self, sandbox: Sandbox
    ) -> None:
        """A new key on every session would sign every dev login out."""
        (sandbox.worktree / "settings.ini").write_text(EXISTING_SETTINGS)

        _run(sandbox, sandbox.worktree)

        assert (sandbox.worktree / "settings.ini").read_text() == EXISTING_SETTINGS

    def test_a_broken_settings_symlink_is_not_written_through(
        self, sandbox: Sandbox, tmp_path: Path
    ) -> None:
        """A redirect follows a dangling link and creates the file behind it.

        A developer who manages ``settings.ini`` through a link whose
        target is missing for now must not find the throwaway key written
        into that target — outside the worktree — when it comes back.
        """
        target = tmp_path / "managed-settings.ini"
        (sandbox.worktree / "settings.ini").symlink_to(target)

        result = _run(sandbox, sandbox.worktree)

        assert result.returncode == 0, result.stderr
        assert (sandbox.worktree / "settings.ini").is_symlink()
        assert not target.exists()
        assert "wrote settings.ini" not in result.stdout
