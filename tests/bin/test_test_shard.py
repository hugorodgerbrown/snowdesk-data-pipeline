"""
tests/bin/test_test_shard.py — how bin/test-shard splits the Python suite.

ci.yml runs the full suite as three shards (docs/decisions/
the-full-python-suite-runs-in-shards.md). These tests pin what makes that
safe and balanced: every test file lands in exactly one shard whatever the
weights say, the split is the same on every runner, the heaviest files are
spread first, a file the weights do not list still runs, and
the migration tests go to one shard as a bundle, and ``--record`` reads
pytest's JUnit reports into per-file seconds. The last
test holds ci.yml's matrix, its job name and its coverage combine to the
same shard count.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TEST_SHARD = REPO_ROOT / "bin" / "test-shard"


def _load() -> ModuleType:
    """Import the extensionless script as a module."""
    spec = importlib.util.spec_from_loader(
        "test_shard",
        importlib.machinery.SourceFileLoader("test_shard", str(TEST_SHARD)),
    )
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["test_shard"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


shard = _load()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return a repository root holding five unit tests and two browser ones."""
    for path in (
        "tests/test_a.py",
        "tests/app/test_b.py",
        "tests/app/test_c.py",
        "tests/app/test_d.py",
        "tests/test_e.py",
        "tests/app/helpers.py",
        "tests/e2e/test_browser.py",
        "tests/offline/test_offline.py",
    ):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("")
    return tmp_path


class TestSplit:
    """The split itself."""

    def test_every_unit_test_file_runs_in_exactly_one_shard(self, root: Path) -> None:
        """The shards partition the suite, and skip the browser suites."""
        shards = [shard.files_for(n, 3, root) for n in (1, 2, 3)]
        every = [path for files in shards for path in files]
        assert sorted(every) == shard.test_files(root)
        assert len(every) == len(set(every)) == 5

    def test_stale_weights_still_run_every_file(self, root: Path) -> None:
        """A weight for a deleted file, and none for a new one, lose nothing."""
        (root / "tests/shard-weights.json").write_text(
            json.dumps({"tests/gone/test_old.py": 99.0, "tests/test_a.py": 5.0})
        )
        every = [p for n in (1, 2) for p in shard.files_for(n, 2, root)]
        assert sorted(every) == shard.test_files(root)

    def test_the_heaviest_files_go_to_different_shards(self) -> None:
        """Longest first, each to the lightest shard so far."""
        weights = {"a": 10.0, "b": 9.0, "c": 8.0, "d": 1.0}
        assert shard.assign(["a", "b", "c", "d"], weights, 3) == {
            "a": 1,
            "b": 2,
            "c": 3,
            "d": 3,
        }

    def test_an_unweighted_file_counts_the_default(self) -> None:
        """A new file is dealt as DEFAULT_WEIGHT seconds, not zero."""
        weights = {"a": shard.DEFAULT_WEIGHT * 1.5}
        assert shard.assign(["a", "new", "newer"], weights, 2) == {
            "a": 1,
            "new": 2,
            "newer": 2,
        }

    def test_the_split_does_not_depend_on_listing_order(self) -> None:
        """Every runner computes the same split."""
        files = ["c", "a", "b", "e", "d"]
        weights = {"a": 2.0, "b": 2.0, "c": 3.0}
        assert shard.assign(files, weights, 2) == shard.assign(
            sorted(files), weights, 2
        )

    def test_a_shard_outside_the_total_is_refused(self, root: Path) -> None:
        """Shard 0, or 4 of 3, is a mistake in the workflow, not an empty run."""
        with pytest.raises(ValueError, match="not between 1 and 3"):
            shard.files_for(4, 3, root)


class TestMigrationBundle:
    """The tests that drive migrations run together, in one shard."""

    @pytest.fixture
    def with_migrations(self, root: Path) -> Path:
        """Add two migration tests to the repository root."""
        for path in (
            "tests/app/migrations/test_0002_x.py",
            "tests/app/test_migrations.py",
        ):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("")
        return root

    def test_no_shard_runs_them_without_migrations(self, with_migrations: Path) -> None:
        """The --nomigrations run of every shard leaves them out."""
        plain = [p for n in (1, 2, 3) for p in shard.files_for(n, 3, with_migrations)]
        assert not any(shard.needs_migrations(path) for path in plain)
        assert len(plain) == 5

    def test_one_shard_draws_them_all(self, with_migrations: Path) -> None:
        """Exactly one shard prints the whole bundle with --migrations."""
        drawn = [
            shard.files_for(n, 3, with_migrations, migrations=True) for n in (1, 2, 3)
        ]
        assert sorted(map(len, drawn)) == [0, 0, 2]

    def test_the_bundle_weighs_its_own_migration_run(
        self, with_migrations: Path
    ) -> None:
        """The overhead counts: the shard holding the bundle gets fewer files."""
        holder = next(
            n for n in (1, 2) if shard.files_for(n, 2, with_migrations, migrations=True)
        )
        assert len(shard.files_for(holder, 2, with_migrations)) == 0

    def test_the_command_line_prints_nothing_for_a_shard_without_them(
        self, with_migrations: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An empty answer, so the workflow's ``[ -n ]`` skips the second run."""
        drawn = [
            n
            for n in (1, 2, 3)
            if shard.files_for(n, 3, with_migrations, migrations=True)
        ]
        other = next(n for n in (1, 2, 3) if n not in drawn)
        args = [str(other), "3", "--migrations", "--root", str(with_migrations)]
        assert shard.main(args) == 0
        assert capsys.readouterr().out == ""


class TestRecord:
    """``--record`` turns a JUnit report into the weights file."""

    def test_seconds_are_summed_per_file(self, root: Path) -> None:
        """Classes and parametrised cases add up under their module."""
        junit = root / "junit.xml"
        junit.write_text(
            "<testsuites><testsuite>"
            '<testcase classname="tests.app.test_b.TestX" name="t1" time="1.25"/>'
            '<testcase classname="tests.app.test_b.TestY" name="t2" time="0.5"/>'
            '<testcase classname="tests.test_a" name="t3" time="2"/>'
            '<testcase classname="conftest" name="odd" time="9"/>'
            "</testsuite></testsuites>"
        )
        assert shard.main(["--record", str(junit), "--root", str(root)]) == 0
        written = json.loads((root / "tests/shard-weights.json").read_text())
        assert written == {"tests/app/test_b.py": 1.8, "tests/test_a.py": 2.0}

    def test_several_reports_add_up(self, root: Path) -> None:
        """One report per CI shard: the same file in two adds its seconds."""
        paths = []
        for n, seconds in enumerate(("1", "2.5")):
            junit = root / f"junit-shard{n}.xml"
            junit.write_text(
                f'<testsuite><testcase classname="tests.test_a" name="t" time="{seconds}"/>'
                "</testsuite>"
            )
            paths.append(str(junit))
        assert shard.main(["--record", *paths, "--root", str(root)]) == 0
        written = json.loads((root / "tests/shard-weights.json").read_text())
        assert written == {"tests/test_a.py": 3.5}

    def test_the_command_line_prints_one_path_per_line(
        self, root: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """What ci.yml splices into the tox command."""
        assert shard.main(["1", "1", "--root", str(root)]) == 0
        assert capsys.readouterr().out.split() == shard.test_files(root)


def test_the_committed_weights_cover_the_suite() -> None:
    """Every weighted file exists, so the weights are not wildly stale."""
    weights = shard.load_weights(REPO_ROOT)
    files = set(shard.test_files(REPO_ROOT))
    assert weights, "tests/shard-weights.json is missing or empty"
    missing = sorted(set(weights) - files)
    assert len(missing) <= len(files) // 10, (
        f"{len(missing)} weighted files no longer exist; rerun bin/test-shard --record"
    )


def test_ci_runs_every_shard_it_splits_into() -> None:
    """The matrix, the split's total and the coverage combine agree."""
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())
    jobs = workflow["jobs"]
    shards = jobs["test-shard"]["strategy"]["matrix"]["shard"]
    runs = [
        step["run"]
        for step in jobs["test-shard"]["steps"]
        if "bin/test-shard" in step.get("run", "")
    ]
    totals = {
        int(found)
        for run in runs
        for found in re.findall(r"bin/test-shard \$\{\{ matrix\.shard \}\} (\d+)", run)
    }
    assert len(totals) == 1, f"the shard steps split into {sorted(totals)}"
    total = totals.pop()
    assert shards == list(range(1, total + 1))
    assert f"of {total})" in jobs["test-shard"]["name"]
    combine = next(
        step["run"]
        for step in jobs["test"]["steps"]
        if "combine" in step.get("run", "")
    )
    assert re.findall(r"\.coverage\.shard(\d)", combine) == [str(n) for n in shards]


def test_an_affected_run_is_dealt_into_the_shards() -> None:
    """testmon picks within each shard's share, never in one job of its own.

    A stale map can select most of the suite; run in one job, that took 21
    minutes on #1848.
    """
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())
    jobs = workflow["jobs"]
    sharded = [
        step
        for step in jobs["test-shard"]["steps"]
        if "--testmon" in step.get("run", "")
    ]
    assert len(sharded) == 1
    assert "bin/test-shard ${{ matrix.shard }}" in sharded[0]["run"]
    assert sharded[0]["env"]["COVERAGE_CORE"] == "ctrace"
    assert not [
        step for step in jobs["test"]["steps"] if "--testmon" in step.get("run", "")
    ]
