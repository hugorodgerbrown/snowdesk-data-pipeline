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

**A schedule, not an event.** Every hour, at minute 17,
`bin/auto-release check` looks at `main`'s tip. If staging runs it,
production does not, it is not a release's own merge, no release PR is open
and it has not failed before, it is smoke tested once and the result is
recorded on the commit as the status `Staging smoke test`. A failure emails
once per commit, not once per run. Nothing tells GitHub when Render has
finished a deploy. A job that waited for one would hold a check on the very
commit Render waits to see go green (`autoDeployTrigger: checksPass`), and
each would wait for the other: Codex caught this on the PR. A run with
nothing to do ends in seconds, so it never holds up a deploy. **Cost:** a
release follows a staging deploy by up to an hour plus GitHub's schedule lag,
for about 24 billed minutes a day
([ci-jobs-are-billed-by-the-whole-minute](ci-jobs-are-billed-by-the-whole-minute.md)).
Hugo chose hourly (12 December 2026), with **Run workflow** on the Actions
tab as "deploy now".

**Newest commit only.** Only the tip is ever looked at, so merges close
together make one release. Once the release PR is open, the tip is read on
every poll and again right before the merge, which passes the PR's head sha.
If `main` moves on, the run closes the PR and deletes its branch, so the next
run can release the newer commit. **Cost:** a merge that lands in the round
trip between that last read and the merge call ships with the release
without its own staging check. The window is about a second, and the commit
has still passed CI.

**No Codex review on the release PR.** AGENTS.md waits for Codex's review
before any merge. The automatic release PR is exempt: its diff is `VERSION`
and `DEPLOY_STEPS`, written by a script, and waiting would turn an unattended
release into one that waits on a reviewer with nothing to review. Its
required checks still gate it.

**A GitHub App, not `GITHUB_TOKEN`.** A PR opened or merged with the
workflow's own token starts no workflows, so the release PR's required checks
would never report and `release-sync.yml` would never see the bump. An App
token, unlike a personal token, does not expire and is not attributed to a
person. Setup: [deployment.md](../deployment.md#the-release-app-one-time-setup).

**Unknown until the first run.** The Main ruleset carries
`require_extra_approval_for_unattributed_changes`, which GitHub does not
document. If it refuses an App-made merge, the run goes red with the PR left
open for a person to merge, and the ruleset setting is the thing to change.
