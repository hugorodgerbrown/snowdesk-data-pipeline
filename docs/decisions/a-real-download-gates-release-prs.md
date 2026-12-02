---
name: a-real-download-gates-release-prs
description: Why tests/offline (tox -e offline, Offline maps assurance) runs only on release PRs (release-vNN), no cron; service-worker race
status: historical
last-reviewed: 2026-11-24
---

# A real download gates every release PR

> Superseded on 2 December 2026 by
> [only-smoke-tests-fail-a-release](only-smoke-tests-fail-a-release.md): the
> suite now runs weekly on `main` and blocks nothing.

**Decision.** `.github/workflows/offline-assurance.yml` runs `tox -e offline`
only on a release PR (head branch `release-vNN`, opened by `bin/cut-release`)
and on a manual dispatch. Its `Offline maps assurance` check stays required
in the "Main branch rules" ruleset, which every release PR targets, so a red
run blocks the release. Every other PR skips the job through a job-level
`if`, which reports a skipped check, satisfies the ruleset and uses no
runner. The Monday cron and the download-path filter job are gone.

`tests/offline/test_martigny_verbier_downloads.py` still runs on a fixed
subject with every map flag on, so a release PR still catches a break like
the 12 November Martigny-Verbier one before it reaches production.

**Why.** Hugo's rule (24 November 2026): if fewer than 5% of the check's
failures come from a code change, run it on releases only. From 12 to
24 November it ran 128 times. 13 runs ended red and 20 more passed only on a
rerun. Nearly all of them were the same race, the service worker not yet
reporting `installed`, on PRs that could not have caused it: a lockfile-only
PR and `main`'s cron among them. At most 2 of the 128 runs (about 1.6%)
could have failed because of the code under test. A check that is mostly
noise trains people to rerun it, costs about ten billed minutes on a quarter
of PRs, and spends real tiles from swisstopo and OpenFreeMap every time.
PR #1712 targets the race itself.

**Cost.** A download break merged to `main` now reaches staging and is
caught at the next release PR, not at its own PR. Release PRs are frequent
enough that the gap is a day or two, and production is still protected. To
check a risky download-path change before then, dispatch the workflow on
its branch.

**Supersedes** [a-real-download-gates-download-prs](a-real-download-gates-download-prs.md)
(12 November 2026), which ran the suite on every PR touching the download
path and weekly on `main`.
