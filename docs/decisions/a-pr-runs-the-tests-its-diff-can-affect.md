---
name: a-pr-runs-the-tests-its-diff-can-affect
description: Why a PR runs pytest-testmon's selection from main's cached map (bin/select-tests, COVERAGE_CORE=ctrace) or the full suite
status: current
last-reviewed: 2026-12-03
---

# A PR runs the tests its diff can affect

**Decision.** Pushes to `main` and `release` run the whole Python suite, with
coverage, exactly as before (SNOW-1221). Once a night, `test-map.yml` runs
the suite on `main` with `--testmon`, which records for every test the
project lines that ran during it, and saves that map (`.testmondata`) to the
Actions cache as `testmon-main-<sha>`. A
pull request restores the newest map and asks `bin/select-tests` whether
testmon can be trusted with the diff. If it can, the job runs
`tox -e test -- --testmon --no-cov`, which reruns only the tests whose
recorded lines changed. If it cannot, or no map was restored, the job runs
the full suite. The job is still named `Run tests`, so the required context
reports exactly as before.

`e2e.yml` used to skip Playwright on a PR whose only changes were icons
redrawn in place. SNOW-1556 removed that gate with the other one-job skip
gates, because the gate job cost a billed minute on every run
([why](ci-jobs-are-billed-by-the-whole-minute.md)).

**Why.** A docstring fix ran all ~10,000 Python tests. Measured locally, the
same docstring change under testmon selected 46 tests and took 18 seconds
against 150 for the suite. Most of a PR's
pushes change a handful of functions, and testmon knows which tests run
them.

testmon only sees Python that runs *inside a test*, so `bin/select-tests`
sends a diff to the full suite when it touches anything else:

* any non-Python file, other than Markdown, `.claude/` and frontend files
  (below): fixtures, data (including data under `docs/`), icons and other
  static assets, `pyproject.toml`, `uv.lock`, `tox.ini`, workflows;
* `config/`, `manage.py`, any `conftest.py`, any migration;
* a new or deleted module;
* a changed line of Python outside a function body, other than a docstring,
  an import, a comment or a blank line. This covers class attributes (model,
  form and admin fields), decorators, signatures, URL patterns and module
  constants. Django runs all of these once, at import, so testmon credits
  them to whichever test imported the module first, or to no test at all.
* a changed line inside a function that runs at import: one called, or used
  as a decorator, at module or class level anywhere in the repository (say
  `SLUG_TO_CODE = _build_slug_to_code()`), anything it calls by name in its
  own module, and `AppConfig.ready`. Matching is by bare name, so it
  over-matches. The one gap is a chain that crosses modules below the first
  call, and main's full run is the backstop for it.

Test modules (`test_*.py`) are safe anywhere, because testmon fingerprints a
test's own file as a whole.

**Frontend files trust main (SNOW-1465).** Templates, `static/js/`,
`static/css/`, `src/css/`, `tests/js/` and `locale/*.po` do not force the
full suite. testmon cannot see them, so a PR that changes only a template
runs only testmon's pick for the rest of its diff, and a test that renders
that template is not rerun on the PR. That is a deliberate 80:20 trade:
sending every frontend change to the full suite meant nearly every PR ran
all ~12,500 tests, and the full run on `main` catches what a PR run
misses. Mapping each file to the tests that read it (template-render
signals, an `open` audit hook) was scoped and dropped as too much
machinery for the gain.

**A stale map is safe.** testmon compares the files it recorded with the
files in the checkout, so Python that landed on `main` after the map was
recorded still reruns every test that ran it: an old map only selects
*more* tests. `bin/select-tests` judges only the PR's own changes
(`--base HEAD^1`, the base branch tip of the PR's merge commit), not
everything since the map. Whatever `main` changed between the map and the
PR's base is `main`'s own, and `main`'s full run has tested it. Until
3 December 2026 the selector judged the whole `<map>..<head>` diff, and
since nearly every day's release edits `DEPLOY_STEPS` after the 03:00 map,
all but one of the last 30 PRs ran the full suite for a file they never
touched. Four cases fall back to the full suite: a missing map (first run,
or an evicted cache), a map commit or base the clone cannot resolve, and
any error inside the selector. A PR never saves a map, so one PR's run can
never become another PR's map. The affected run is dealt into the full
suite's three shards, so a stale map that selects most of the suite costs
the time of a full run, not 21 minutes in one job
([the shards](the-full-python-suite-runs-in-shards.md)).

**Three traps, all guarded.**

1. On Python 3.12 and later, coverage defaults to the `sys.monitoring` core,
   which reports a line once and then stops. testmon switches context per
   test, so every test after the first to run a line is recorded as not
   depending on it. Measured here: a change to `upsert_weather` selected 3 of
   the 39 tests that call it. A map built that way silently skips tests.
   Every `--testmon` run therefore sets `COVERAGE_CORE=ctrace`, and
   `tests/conftest.py` refuses to start a testmon run without it.
2. testmon 2.2 raises `IndexError` on a traced file with no extension, which
   is every `bin/` script that `tests/bin/` imports. `tests/conftest.py`
   gives testmon a filename it reads as `.py`. Remove the shim when testmon
   handles extensionless files itself.
3. testmon and pytest-cov in the same process under-count coverage: the
   full suite measured 32% that way against 96% on its own. That would fail
   main's 90% floor, so the map is recorded by its own run with `--no-cov`,
   and main's `Run tests` is left exactly as it was. That run was first a
   job on every push to `main`, which ran all ~10,000 tests twice per merge;
   SNOW-1225 moved it to a nightly schedule. A map up to a day old only
   widens selection (see above), and a night with no merge finds its map
   already saved and skips. Dispatch the workflow by hand to refresh the map
   sooner. It is not a required check: if it fails, PRs use the previous
   map.

**Consequences.**

* A selective PR run reports no coverage, because a subset cannot meet the
  90% floor. Every full run still enforces it: `main`, `release`, and every
  PR the selector sends to the full suite. A PR that drops coverage under
  90% while passing selection is caught on `main`.
* The selector sees the whole PR against its base, not the latest push. A PR
  that edits a template runs the full suite on every push, including a
  later docstring-only push.
* If a test has an effect testmon cannot trace (a subprocess, a file read at
  import), a selective run can miss it, and the full run on `main` catches
  it after merge. When that happens, add the input to the selector's
  full-suite rules rather than working around it in the test.
* Until 2026-11-07 no PR ever ran the selection. The checkout's
  `fetch-depth: ${{ … && 0 || 1 }}` is always 1, because a bare 0 is falsy
  in an Actions expression, so the clone held one commit, the selector
  logged `cannot resolve <sha>` and fell back to the full suite. The 0 is
  now quoted, and `tests/bin/test_select_tests.py` pins it.
* Test the selector and the shims with `tests/bin/test_select_tests.py` and
  `tests/test_testmon_support.py`. Run it locally with
  `uv run python bin/select-tests --since origin/main`.
