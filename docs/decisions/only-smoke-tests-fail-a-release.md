---
name: only-smoke-tests-fail-a-release
description: What may fail a release — Playwright smoke tests only; Offline maps assurance removed 23 Dec 2026, Security audit skips VERSION
status: current
last-reviewed: 2026-12-23
---

# Only the smoke tests fail a release

**Decision** (Hugo, 2 December 2026). Of the suites that run on a release,
only the Playwright smoke tests may fail it. Every other suite belongs on the
feature PR that could break it, or on a schedule that reports without
blocking.

- **`Offline maps assurance`** (`tox -e offline`) no longer runs on release
  PRs. It ran every Monday on `main` until Hugo dropped it on 3 December
  2026, and it was removed from the repository on 23 December (see the
  amendment below).
- **`Security audit`** (the runtime pip-audit,
  [`dependency-audit.yml`](../../.github/workflows/dependency-audit.yml)) no
  longer counts a `VERSION` diff as a reason to audit, so a release PR and its
  merge push skip it. The daily run still finds a new advisory and reports it
  through the `dependency-audit` issue.
- **The "Release branch" ruleset** should require `Playwright smoke tests`
  alone. That is a repository setting, not a file, and is changed by hand
  (Settings → Rules → Release branch).

**Why.** Release v86 sat for more than two hours on a red
`Offline maps assurance` run. The failure was a test that #1812 had broken on
1 December: it read the shell caches before the reap that #1812 moved after
the activation. Nobody saw it until the release, because the suite ran only
there, and each attempt to diagnose it cost another 25 minutes. A suite that
runs only at release turns every late failure into a blocked release, and
the code it catches was merged days before. The smoke tests are the one
check of the shipped build itself.

**Cost.** A download-path regression can now reach production. While the
suite existed, the next Monday run found it; since 23 December nothing
automated does.

**Amended 12 December 2026** (SNOW-1639): a release is now also gated by
the staging smoke test, which runs before the release PR is even opened
([a-smoke-tested-staging-deploy-ships-itself](a-smoke-tested-staging-deploy-ships-itself.md)).
It checks the deployed build, so this record's reason holds for it too. No
other suite joins the release gates.

**Amended 23 December 2026.** Hugo dropped the offline suite on 3 December
as "not fit for purpose": five runs that day each failed a different set of
tests, a run cost up to 45 minutes of Actions time, and every CI suite must
now finish in under 5 minutes
([the shards](the-full-python-suite-runs-in-shards.md)). The workflow was
disabled that day; `tests/offline/`, `tox -e offline`, the `offline`
dependency group and `docs/offline-assurance.md` were removed on 23
December. The Vitest suites over the service worker and the download path,
and the Playwright smoke tests, still run on every PR. What only the suite
checked, a real download rendered from real tiles, has no automated test
now.

**Supersedes** [a-real-download-gates-release-prs](a-real-download-gates-release-prs.md)
(24 November 2026), which made the offline suite a release gate.
