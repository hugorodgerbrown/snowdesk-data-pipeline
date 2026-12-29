# Page audits

Most recent audit: [2026-12-27](2026-12-27.html)

## Purpose

Longitudinal record of the **product** state of every public page: what each
page says, what it does, what it promises that the code doesn't deliver, and
how the pages link to one another.

This is deliberately not a code review. `docs/code-reviews/` tracks drift,
dead code and pattern consistency — implementation quality. A page audit asks
a different question: *is this page finished, is it reachable, and is it
telling the truth?* The two have found disjoint sets of problems. The first
page audit (2026-08-11) surfaced a subscription flow promising a daily email
that nothing sent, three routed pages with zero inbound links, and legal pages
covering one of three data providers — none of which a code review would flag,
because every line of it was well-written.

## Format

Each audit is a **self-contained HTML file** (`YYYY-MM-DD.html`), not
markdown. The format earns its keep: page inventories are tables, the link
graph is a diagram, and finding severity reads better as a visual register
than as prose. The file is written to be published as an Artifact — so it
carries no `<!doctype>`, `<html>`, `<head>` or `<body>` tags of its own — and
still renders correctly opened straight from disk.

Fonts are linked from Google Fonts rather than inlined. The site itself
self-hosts DM Sans and DM Mono (`src/css/main.css`) so no visitor depends on a
third party; that reasoning doesn't apply to an internal artefact, and
inlining them as base64 added 87 KB of undiffable noise to every weekly
commit.

`bin/docs-lint` only scans `*.md`, so the HTML files carry no frontmatter
requirement. This directory is in the linter's `EXCLUDED_DIRS` so that this
README doesn't need frontmatter or a routing-table entry either — matching
`code-reviews`, `qa`, `research` and `screenshots`.

## Cadence

Weekly, via the **"Weekly Snowdesk page audit"** Routine (Mondays, 07:00 UK).
Monday morning rather than the crowded Sunday-evening slot that already holds
the code review, both dependency updates and the competitor scan.

- **Unattended:** the Routine calls `/audit-pages routine`, which runs
  end-to-end with no approval gate — branch → audit → dated doc → README
  pointer → PR.
- **On-demand:** run `/audit-pages` interactively for a fresh read at any
  time.

## What each audit must do

The value of this format is the **delta**, not the restatement. An audit that
re-describes the site from scratch each week is noise; an audit that says what
changed, what closed, and what has now been open for six weeks is a signal.

So every audit after the first:

1. Reads the previous dated file in this directory.
2. Re-verifies each open finding **against the code**, never against ticket
   state. Tickets say what someone intended; only the code says what shipped.
3. Reports closures with evidence, unchanged findings with a re-verification
   note, and anything new.
4. Draws out consequences the tickets can't see from inside themselves —
   a decision that unblocks a parked ticket, or obsoletes one before it is
   built.

## Layout of each audit

Sections in order, omitting any that would be empty:

- **Masthead** — date, baseline commit → current commit, commit/file counts
- **The short version** — what a reader needs if they read nothing else
- **Closed** — findings fixed since the last audit, each with the evidence
  that proves it, and the ticket that did it
- **Unchanged** — a table: finding, re-verified state, ticket
- **New** — work or architecture the previous audit didn't anticipate
- **Consequences** — connections between recent decisions and older tickets
- **Recommendation** — what to do next, ranked, with reasons

## History

| Date | Baseline | Headline |
|------|----------|----------|
| [2026-12-27](2026-12-27.html) | `b741f90` → `15811a5` | One closure (a first visit now gets an intro, N35): Swiss slopes and routes are now rated by a rebuilt avalanche-risk model that Help explains, while the homepage still says "No score and no verdict" and the Terms and colophon never mention it; permanent line links shipped with their Privacy and Help copy, but a link sent for a planned trip starts showing the recording once one is added; Cloudflare is 27 days live with no line in Privacy |
| [2026-12-20](2026-12-20.html) | `7ec61b6` → `b741f90` | No closures: ALBINA now covers all of Austria and northern Italy and its copy reached Privacy, the Terms, Help and the homepage in the same PR (the map's share description and the bulletin guide were missed), but that edit left Cloudflare, §2g and the Terms' date untouched; the weather page now sits at snowdesk.info/weather/ one admin toggle from readers, with no way back to the site, no Open-Meteo credit and no Help |
| [2026-12-13](2026-12-13.html) | `b5174b2` → `7ec61b6` | No closures: Privacy and the Terms had no commits, so Cloudflare has been live for 13 days with no line in Privacy, and N32–N34 now share one Backlog ticket; Suunto (send a route to a watch, import workouts as trips) is built behind superuser flags while Privacy, Help and its launch checklist say nothing about it; Your pace shipped with its own Help topic, linked from the Explorer |
| [2026-12-06](2026-12-06.html) | `18a59f7` → `b5174b2` | Four of last week's findings closed within a day (Privacy §2h, snow alerts in Help and Settings, Stop sharing for a track, trips on the new `/claude/` page); Cloudflare went live on 30 November while Privacy still names two cookies and no edge provider, reader-written place suggestions have no line in Privacy, Help or the Terms, and §2g still says feedback keeps the page it came from |
| [2026-11-29](2026-11-29.html) | `9500dfa` → `18a59f7` | snowdesk.info now links to the GPX Explorer from the footer, homepage and Help (closing N23); Share track publishes a trip's timed GPS line at a link with no expiry and, since SNOW-1584, no off switch, which Help and Privacy never mention; snow alerts push for saved places and dropped pins while Help and Settings describe bulletin alerts only; Privacy §2h and the Version 1.2 Terms are unchanged |
| [2026-11-22](2026-11-22.html) | `a83fc1d` → `9500dfa` | The Claude connector is finally named on the homepage and in Help, and slope help now covers the Alps (two closures); the new GPX Explorer at gpx.snowdesk.info is unlinked from snowdesk.info by design, and its Privacy section says nothing is stored while "Open this route in Snowdesk" keeps the parsed route in the session. The Terms are still Version 1.2 and now miss alerts, assistant-made trips and the Explorer |
| [2026-11-15](2026-11-15.html) | `ababe1f` → `a83fc1d` | Launch week: every rollout flag opened to every reader, and Help now describes alerts (closing N13); the new `/feedback/` and `/today/` pages are both linked, but Feedback filled the footer's fifth and last slot, the Terms of Service still predate alerts and feedback, and 3D has no Help topic now that it is open to everyone |
| [2026-11-08](2026-11-08.html) | `0b9ed87` → `ababe1f` | A week of map and phone-app work with no change to any tracked page finding; the new finding is that Help still says Snowdesk sends no bulletin alerts while the privacy policy already describes them, and the explainers, connector and `/compare/` stay unlinked |
| [2026-11-01](2026-11-01.html) | `b09d298` → `0b9ed87` | The bulletin guide finally covers all three providers (SNOW-679, closed after ten audits) and bulletin alerts landed as a superuser-only dark launch while the privacy policy already describes them; the homepage lost its Help/Compare/blog panels, so `/compare/` is now unlinked everywhere and the explainers and Claude connector still have no inbound link |
| [2026-10-25](2026-10-25.html) | `4ce4425` → `b09d298` | The Trip page now draws routes with the map's legs modules (closing that finding), and `/resorts/` plus a flagged example-route onboarding arrived; the footer is at its five-link ceiling, and the bulletin guide is still SLF-only for the tenth audit |
| [2026-10-18](2026-10-18.html) | `c721895` → `4ce4425` | The rewritten homepage now names all three bulletin providers (closing the scope finding in part) but still omits the Claude connector and explainers, which makes the SLF-only reading guide (SNOW-679) the loudest gap between promise and page; the footer comment about `/compare/` and the Trip page's slope-class drawing remain unfixed and untracked |
| [2026-10-11](2026-10-11.html) | `bbc1577` → `c721895` | The site gained a static homepage at `/` that quietly re-links `/compare/` (closing that finding in part) but names neither the Claude connector nor the explainers; the bulletin guide's review date was bumped without adding ALBINA or Météo-France, and every other tracked finding is unchanged. Covers two weeks — no audit was filed for 4 October |
| [2026-09-27](2026-09-27.html) | `a7d3f99` → `bbc1577` | A hand-written OAuth 2.1 server and a Claude-rendered danger map shipped whole, named to visitors nowhere but a privacy-policy disclosure; the terrain-coloured route line praised last week as this series' cleanest feature lost its colour on the map four days later, and the Trip page never followed — the same route now renders two different ways depending on which page shows it. Every previously tracked finding (B3, SNOW-674/678, `/compare/`, SNOW-937) is unchanged, and SNOW-977's open reachability question was closed as a duplicate without ever being answered |
| [2026-09-20](2026-09-20.html) | `49eec709` → `a7d3f99` | Terrain-aware routes shipped whole — coloured, honest about what it doesn't know, reachable — while SNOW-937's alerting rebuild, scoped into twelve child tickets a week earlier, had zero commits or comments all week; `/compare/`'s missing link turned out to be a permanent, test-enforced policy with no ticket anywhere |
| [2026-09-13](2026-09-13.html) | `8dfafb96` → `49eec709` | The four-audit-running unsent-email lie is fixed on all 22 surfaces it turned out to occupy — but two other tracked findings (SNOW-674, SNOW-678) were silently cancelled with no comment while their pages are unchanged |
| [2026-09-07](2026-09-07.html) | `52c57eae` → `8dfafb96` | A single PR deleted five pages the map already covered and shipped a new Trips app whole — but the unsent-email claim survived into two more surfaces than it had last week. Merged retroactively on 2026-09-14, a week late |
| [2026-08-31](2026-08-31.html) | `4fdb414e` → `52c57eae` | Eight findings closed, including both top recommendations — but the Resend email claim survives a legal-pages rewrite built to fix lines around it |
| [2026-08-24](2026-08-24.html) | `407e552` → `4fdb414` | Location-is-the-primitive shipped whole; two new account pages have no nav entry |
| [2026-08-23](2026-08-23.html) | `e43b68e` → `407e552` | Legal and account-split shipped; the unsent email now has a competitor |
| 2026-08-11 | — | First audit. Not committed — it predates this directory and lives only as the Artifact it was published as |
