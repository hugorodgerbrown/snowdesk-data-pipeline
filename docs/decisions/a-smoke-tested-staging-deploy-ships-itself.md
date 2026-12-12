---
name: a-smoke-tested-staging-deploy-ships-itself
description: Auto-release — a staging deploy that passes bin/staging-smoke merges its own release PR; release App, newest commit only
status: current
last-reviewed: 2026-12-12
---

# A smoke-tested staging deploy ships itself

**Decision** (Hugo, 8 and 12 December 2026, SNOW-1639). After each staging
deploy, [`bin/staging-smoke`](../../bin/staging-smoke) checks that staging runs
the commit and that `/healthz`, `/`, `/map/` and a dated bulletin page answer
200. On a pass, [`bin/auto-release`](../../bin/auto-release) opens the release
PR and merges it, with no person in the loop. Hugo chose to go all the way to
production rather than stop at an open PR.

**Why.** Every merge already reached staging on its own. Production waited for
someone to check staging by hand, cut the release and merge it, so fixes sat
on staging for up to a day. The check an agent ran by hand is now a script,
and passing it is enough to ship.

**A second release gate.**
[only-smoke-tests-fail-a-release](only-smoke-tests-fail-a-release.md) keeps the
Playwright smoke tests as the one suite that may fail a release, because they
check the shipped build itself. The staging smoke test is the same kind of
check, against the real deploy and the real database, so it joins them rather
than contradicting them. Every other suite still belongs on the feature PR or a
schedule.

**Newest commit only.** A run that sees `main` move past its commit steps
aside, closing its release PR and deleting its branch if it opened one. Merges
close together make one release. The tip is read on every poll and again
right before the merge, which passes the PR's head sha. **Cost:** a merge that
lands in the round trip between that last read and the merge call ships with
the release without its own staging check. The window is about a second, and
the commit has still passed CI.

**A GitHub App, not `GITHUB_TOKEN`.** A PR opened or merged with the
workflow's own token starts no workflows, so the release PR's required checks
would never report and `release-sync.yml` would never see the bump. An App
token, unlike a personal token, does not expire and is not attributed to a
person. Setup: [deployment.md](../deployment.md#the-release-app-one-time-setup).

**Started by CI finishing, not by the push.** The workflow runs on
`workflow_run` of `Python / Django`, main's slowest check. A runner that waited
on CI from the push would bill about five minutes on every merge for nothing
([ci-jobs-are-billed-by-the-whole-minute](ci-jobs-are-billed-by-the-whole-minute.md)).

**Unknown until the first run.** The Main ruleset carries
`require_extra_approval_for_unattributed_changes`, which GitHub does not
document. If it refuses an App-made merge, the run goes red with the PR left
open for a person to merge, and the ruleset setting is the thing to change.
