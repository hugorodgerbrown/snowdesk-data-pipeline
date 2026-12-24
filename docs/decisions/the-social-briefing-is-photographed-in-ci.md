---
name: the-social-briefing-is-photographed-in-ci
description: Social briefing posting — SocialPost, Hold, claim, publish_social_briefing, render-social-briefing in CI, R2, Meta Graph API
status: current
last-reviewed: 2026-12-24
---

# The social briefing is photographed in CI and posted by Django

SNOW-1631. Builds on
[the social briefing is templated](the-social-briefing-is-templated.md)
(SNOW-1630), which made the slides and the caption. SNOW-1637 added a fifth,
the snow this week, as slide 2.

## Decision

The daily briefing is posted without a person, in three steps a day, each
idempotent for that day:

1. **Prepare** — `prepare_social_briefing --commit`, scheduled at 07:05
   Europe/Zurich. It picks the day's resort from `ROTATION`
   (`apps/social/rotation.py`, by the day's ordinal), passing any resort whose
   region has no `RegionDayRating` with a `source_bulletin` that day, and
   writes a `SocialPost` `PENDING` with the caption, or `SKIPPED`.
2. **Render** — `.github/workflows/social-briefing.yml`, started by Snowdesk
   the moment prepare writes a `PENDING` row, and again when staff press
   Re-render (`briefing_post.dispatch_render`, SNOW-1647). Its crons at
   05:20, 06:20 and 07:20 UTC stay as the back-up. `bin/render-social-briefing`
   reads `GET /api/social/briefing/<date>/`, screenshots the five public slide
   pages with Playwright at 1080 × 1350 as JPEG, uploads them with `aws s3 cp`
   to the R2 bucket `snowdesk-social` behind its public domain
   (`SOCIAL_IMAGE_BASE_URL`), and reports `POST …/<id>/ready/` (`READY`) or
   `…/<id>/failed/`. A failed render records the error at `RENDER` and
   leaves the row `PENDING`, so the next run renders it again.
3. **Publish** — `publish_social_briefing --commit` at 08:15, 08:35 and 08:55
   Europe/Zurich (the last with `--final`). Instagram first, as a five-slide
   carousel; then the Facebook Page, as a five-photo post; both through
   `apps/social/services/meta.py` on the Graph API.

`/_social/` shows staff the last fourteen days and four actions — Hold,
Release, Publish now, Retry Facebook and Retry — as htmx posts. Retry is
Publish now on a `FAILED` row whose Instagram or Facebook step failed and
whose images exist; it resumes from the saved Meta ids. A row that failed at
render or at the deadline cannot be retried.

Rules that hold throughout:

- **Holding is a flag, not a status.** A held row keeps its place in the
  pipeline (it still renders); Release restores it exactly; the scheduler
  never posts a held row, but Publish now does.
- **One claimant posts.** Publishing claims the row in one transaction:
  `select_for_update`, check the status, then a conditional update to
  `PUBLISHING`. The scheduler and the button can never both post. A claim
  left by a run that died (no write for ten minutes) may be taken again.
- **Every Meta id is saved the moment it exists**, and a retry skips each
  step whose id is saved, so a run cut off after Meta answered never posts
  Instagram twice. Meta can publish the carousel and still answer
  `media_publish` with an error, or not at all: on 24 Dec 2026 "Application
  request limit reached" came back for a post that was live. So a failed
  `media_publish` looks for the carousel among the account's latest media
  (same caption, posted since the row) before the row fails; if it is there,
  the run saves it and goes on to Facebook. A later retry whose container
  reads `PUBLISHED` finds it the same way. Neither publishes again.
- **Meta's error numbers are kept with its message.** "Application request
  limit reached" is code 4 whatever its subcode; the code, subcode and trace
  id in `error` say which problem it was.
- **Instagram failing posts nothing**; Facebook failing after Instagram went
  live leaves `PARTIAL` ("Posted to Instagram only") with Retry Facebook.
- **Every failure reaches Hugo once per row**: `logger.error` (Sentry) and
  `mail_admins`, guarded by `admins_notified_at`. A failed scheduled render
  also opens one GitHub issue. With `ADMINS` empty nobody is mailed: a
  warning is logged and `admins_notified_at` stays empty.
- **Facebook can post twice; Instagram cannot.** A crash between Meta
  accepting the Facebook `/feed` post and its id being saved leaves no id, so
  a retry posts to the Page again. Instagram is protected: Meta refuses to
  publish the same container twice.
- **Nothing posts by default.** The three scheduler switches deploy off, and
  with the Meta settings empty every command exits non-zero naming them.

## Why

Production has no image renderer, and adding a browser to the web service or
the worker for five pictures a day would bring a large dependency and its
updates onto the hosts that serve the site. GitHub Actions already runs
Playwright (the e2e suite), and the render needs only the public slide pages,
so the slides it photographs are the same pages staff preview. Django keeps the state and the
posting because the schedule, the claim, the staff page and the Meta token
all live there; CI only makes files and reports.

Snowdesk starts the render itself (SNOW-1647) because GitHub's cron is best
effort: on 7 and 8 Dec 2026 the 05:20, 06:20 and 07:20 UTC runs landed
between 16:54 and 20:51 UTC, hours after the 08:55 deadline, so no day could
post. `dispatch_render` calls the workflow's `workflow_dispatch` endpoint
with a fine-grained token (`SOCIAL_RENDER_DISPATCH_TOKEN`, Actions read and
write on this repository only), from production only. A failure to start it
is mailed to admins once and leaves the row `PENDING`. The three UTC crons
stay as the back-up; GitHub's cron has no time zone, so they aim at 07:20
Zurich time in either season and a retry an hour later. A run that finds no
`PENDING` row (not prepared yet, already rendered) exits cleanly, and the
workflow's concurrency group runs one render at a time.

R2 rather than Django's media storage because Meta fetches the images from a
public URL at publish time, and the bucket's own domain keeps that traffic
off the site.

## Consequences

- A post needs the GitHub secrets (`SOCIAL_RENDER_TOKEN`, `R2_*`,
  `SOCIAL_IMAGE_BASE_URL`) and the Render environment (`META_*`,
  `SOCIAL_RENDER_TOKEN`, `SOCIAL_RENDER_DISPATCH_TOKEN`,
  `SOCIAL_IMAGE_BASE_URL`, `ADMINS`); the switches go
  on last. Setup: [`docs/deployment.md`](../deployment.md#social-briefing-publishing).
- A row still `PENDING` at 08:55 fails the day (`DEADLINE`), whatever the
  render runs reported; there is no later catch-up. A held day can still go out by hand.
- The Meta Page token is checked daily (`check_social_token`); a token that
  expires needs minting by hand.
- Adding a resort to the rotation is a slug in `ROTATION` and its cover
  photograph.
- Stories and ads stay manual.
