---
name: ci-jobs-are-billed-by-the-whole-minute
description: Why CI runs few jobs: Actions minutes, per-job rounding, one-job lint guards and static analysis, no skip gates, no CodeQL
status: current
last-reviewed: 2026-11-25
---

# CI jobs are billed by the whole minute

**Decision.** A CI workflow runs as few jobs as it can. Checks that each take
under a minute run as steps or tox envs inside one job, not as matrix legs:
`Run lint guards` runs all eight guards, `Static analysis` runs `fmt`,
`lint`, `mypy` and `django-checks`, and the JS workflow runs Vitest and the
type check together. A separate "Detect skippable diff" job is kept only
where it gates minutes of work on most runs that skip (`ci.yml`'s Python
suite) (SNOW-1556). `offline-assurance.yml` needs none: it runs only on
release PRs, which a job-level `if` decides without a runner. CodeQL does not run: code
scanning on a private repository needs the paid GitHub Code Security add-on,
which has been off since 19 November 2026, so a CodeQL workflow could only
fail and bill minutes (SNOW-1557). Turning Code Security on is the moment to
add a CodeQL workflow back, on pushes to `main` and weekly, not on PRs.

**Why.** The repository is private, so Actions minutes are billed, and GitHub
rounds every job up to a whole minute. On 23 November 2026 the account ran
out of minutes. November had used about 41,000 billed minutes for about
24,000 minutes of real work: one CI round ran about 25 jobs and was billed
about 45 minutes. The eight-leg lint matrix alone billed 8 minutes for about
2. Each ten-second gate job cost a minute on every run to skip a few minutes
on the rare docs-only or release PR.

**Trade-off.** One job reports one check, so a failing guard shows as a red
`Run lint guards` and the log names which env failed. tox runs every env in
the list even after one fails, so a single run still reports every failure.
Docs-only PRs now run e2e, JS, semgrep and Lighthouse. Release PRs skip
e2e, JS and Lighthouse with a job-level `if` on the `release-v` branch name,
which costs no runner ([how](../deployment.md#why-the-release-pr-skips-the-test-suites)).

**How to apply.** Before adding a job or a matrix leg, add a step or a tox env
to an existing job instead, unless the work needs its own runner or takes
several minutes. A required context renamed by such a change is updated in
the "Main branch rules" and "Release branch" rulesets in the same change.
