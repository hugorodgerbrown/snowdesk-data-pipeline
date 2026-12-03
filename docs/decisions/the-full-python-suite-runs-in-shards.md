---
name: the-full-python-suite-runs-in-shards
description: Why the full Python suite and testmon-affected PR runs use three CI shards (bin/test-shard, shard-weights.json, --nomigrations)
status: current
last-reviewed: 2026-12-03
---

# The full Python suite runs in shards

**Decision.** Hugo's rule since 3 December 2026: every CI suite finishes in
under 5 minutes. When `bin/select-tests` sends a run to the full Python suite
(every push to `main` and `release`, and any PR it cannot trust testmon
with), `ci.yml` runs it as three parallel jobs, `Python tests (1 of 3)` to
`(3 of 3)`. `bin/test-shard` deals the test files out by their measured
seconds in `tests/shard-weights.json`, heaviest first, each to the lightest
shard so far. Each shard measures coverage with no floor and uploads its data
file; the single `Run tests` job after them combines the three and holds the
90% floor. The selection runs in the `changes` job, and each shard runs the
same steps itself (YAML anchors in `ci.yml`) instead of waiting for that job:
GitHub's hand-over between two chained jobs cost about a minute before any
shard started. A shard whose mode is not "full" skips its own steps, so a run
that tests nothing or only the affected tests pays three one-minute jobs.

**Why.** On one 2-core runner the full suite took 10 to 14 minutes, and with
the selector judging everything since the nightly map, 29 of the last 30 PRs
ran it. Seeding fixes alone saved little: the time is spread over 16,000
tests. Three shards bring the run to about 4 minutes for about the billed
minutes one long job used, since each job pays its own setup (about a
minute: checkout, Python, the env, collection) but the test time
divides.

**Why weights, not a hash.** Hashing each path to a shard needs no file to
keep, but measured on 3 December 2026 it left one shard 2.6 times the length
of another. The weights only steer balance: every test file lands in exactly
one shard whatever the file says, and a new file counts as one second.
Refresh it when the shard times drift apart, with the two commands in
`bin/test-shard`'s header.

**Why the shards skip the migrations.** Each xdist worker built its test
database by running all ~190 migrations: 17 s locally, about 30 s on CI,
before its first test. The shards pass `--nomigrations`, so the schema comes
straight from the models in a third of a second. Two other checks still hold
the migrations: `makemigrations --check` in `django-checks` (models and
migrations agree), and the tests that drive migrations themselves, which live
under `tests/<app>/migrations/` or in a `test_migrations.py`. `bin/test-shard`
deals those out as one bundle, weighed with its own migration run, and the
shard that draws it runs them after its main run with migrations on, adding to
the same coverage data. A local `tox -e test` still migrates as before. The
Playwright suite passes `--nomigrations` too.

**Why each `xdist_group` needed a fix.** pytest-xdist 3.8 marks a grouped
test in `item._nodeid`, which pytest 9.2 no longer reads, so every group was
dealt across workers and each worker built the group's "once" seed itself.
A `trylast` hook in `tests/conftest.py` copies the id across.

**Why `Run tests` runs after the shards.** It is the required context. A
matrix job's contexts carry a suffix, so the shards cannot be required
themselves (the SNOW-435 trap, in `ci.yml`'s header). `Run tests` runs with
`!cancelled()` and fails when the shards did not all pass. Without it, a
failed shard would skip `Run tests`, and the ruleset reads a skipped check as
passing.

**An affected run is dealt into the shards too.** Until 3 December 2026 a
PR that `bin/select-tests` let testmon pick for ran in `Run tests`, one job.
The map is recorded nightly, and testmon reruns every test whose recorded
Python differs from the checkout, so after a day whose merges touched code
most tests run (#1846 edited `tests/conftest.py`), the "affected" run was
the whole suite in one job: 16,389 tests in 21 minutes on #1848. Now each
shard restores the map and runs `--testmon` over its own share of the
files, so a wide selection takes no longer than a full run. A narrow one
costs about two billed minutes more than in one job, since three jobs
install the env. `Run tests` only checks that the shards passed.

**Vitest runs on `vmThreads`.** The same rule sped up the JS suite: starting
jsdom in a fresh process for each of 365 files was 57% of its 7 minutes on
CI. `vitest.config.mjs` runs every file on the `vmThreads` pool except the
six in `NEEDS_FORKS`, which reach state a VM context does not reset and stay
on `forks`. Locally the suite went from 114 s to 64 s.

**Consequences.**

* A full run costs about one billed minute more than before (the coverage
  combine), and much less wall-clock time. Billing rules:
  [ci-jobs-are-billed-by-the-whole-minute.md](ci-jobs-are-billed-by-the-whole-minute.md).
* A file with a class- or module-scoped fixture never splits across shards.
* The recorded testmon map is still made by `test-map.yml` in one job:
  testmon's data cannot be merged across shards
  ([why the map is separate](a-pr-runs-the-tests-its-diff-can-affect.md)).
* `tests/bin/test_test_shard.py` holds the matrix, the split's total and the
  coverage combine to the same shard count.
