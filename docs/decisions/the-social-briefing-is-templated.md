---
name: the-social-briefing-is-templated
description: Social briefing (Instagram) — build_briefing, build_caption, sky_word, SnowLead, bluebird; /social/briefing/ slides; gettext, quoted prose
status: current
last-reviewed: 2026-12-08
---

# The social briefing is templated from the site's own data

SNOW-1630. Hugo approved the design on 6 Dec 2026 (the "Panorama" cover and
slides S2–S4 of the Verbier prototype).

## Decision

Snowdesk's daily Instagram carousel for one resort — a cover, the snow this
week, the avalanche problems, the weather by height and the snowpack, plus
the caption — is
**built from data the site already holds and written only in templates**:

- `apps/public/social_briefing.py` assembles one frozen `Briefing` for a
  resort and day (`build_briefing`), from the region's bulletin
  (`select_bulletin_for_date`), its render model's traits and prose, the
  region's `RegionDayRating` and its streak (`current_streak` in
  `apps/bulletins/services/day_rating.py`) and the resort's Base / Mid / Top
  forecast points (`_resort_forecast_points`). `build_caption` writes the
  caption from the same object.
- **Every sentence is a `gettext` template filled from fields.** Nothing is
  composed freely, by a person or a model. A field the data lacks drops its
  sentence or shows "–" in place of the value; it is never guessed.
- **Provider prose is quoted, never paraphrased**: the snowpack is
  `prose.snowpack_structure` and each problem's note its `comment_html`,
  both as visible text (`plain_text`, headings dropped). A field the
  bulletin lacks leaves its quote out. A quote too long for the artboard is
  clipped, not reworded. Both sit in quotation marks on the slides, so a
  forecaster's words never read as Snowdesk's.
- **An unreadable bulletin is no briefing.** A failed or stale render model
  (the version-0 error sentinel `get_render_model` returns) gives `None`,
  as no bulletin does; it is never read as "the bulletin names no avalanche
  problem".
- **The level is the region's, named beside it** — "Moderate" over
  "Martigny-Verbier region", "Avalanche danger in the Martigny-Verbier
  region: Moderate (2)" — as
  [a resort has no avalanche danger](a-resort-has-no-avalanche-danger.md)
  requires.
- The sky is one of three words from the sunshine share of the daylight
  (`sky_word`): 0.75 and over "Sunny", 0.4 and over "Sunny spells",
  otherwise "Cloudy". Precipitation does not change the word; with no sun
  data there is no word.
- Times are Europe/Zurich wall-clock time ("issued Sun 6 Dec 17:00").
- **The cover carries nothing only an app user can read** (Hugo, 8 Dec
  2026: "Instagram is everyone"). There is no problem chip: its aspect rose
  and elevation icon meant nothing there. The problem is named in words in
  the bold sentence, and drawn in full on slide 3.
- **Snow can lead the cover** (SNOW-1637; Hugo, 8 Dec 2026). The week is
  the resort page's (`_resort_snow_week`, the same `SnowWeek` the "Snow this
  week" card draws), and its 48-hour figures are the lead point's, by the
  snow strip's and the powder outlook's rules. `SNOW_LEAD_MIN_CM` (10 cm)
  or more fallen in the last 48 hours leads first, as **bluebird** ("A
  bluebird day after 24 cm of new snow on Mont Fort.") when the Base's sky
  is Sunny and as **fallen** otherwise; else as much due in the next 48
  hours leads as **due**. A lead replaces the main problem's sentence on the
  cover and puts its chip first; without one, a week of 1 cm or more is the
  cover's last chip ("Snow by Sun"). The caption carries the same line after the danger, or
  "Snow forecast this week: …", or nothing for a dry week. The danger level
  never leaves the cover: snow leads the sentence, not the level.

The slides are server-rendered pages: `/social/briefing/<slug>/<date>/<n>/`
draws one slide at exactly 1080 × 1350 on a bare shell (no site chrome,
`noindex`, no share card), public so a screenshot job can reach it without a
session; `/_briefing/<slug>/<date>/` shows staff the five slides and the
caption. Slide 2 is the snow this week: the resort page card's figures
(`includes/_snow_week_chart.html`) drawn at twice their size, so the page and
the slide cannot disagree. Publishing is a later ticket.

## Why

A daily post that names a danger level is a safety statement made in
Snowdesk's voice every day, unattended. Templates keep what it can say to
what the bulletin and the forecast say, in words a reviewer has read once,
and make a wrong post a data or template defect that can be found and
tested rather than a phrasing nobody saw. Quoting the provider keeps the
forecaster's words theirs. Rendering the slides as pages of the site keeps
them on the design tokens and the shared partials (the danger tile, the
aspect-and-elevation row), so they cannot drift from the app.

## Consequences

- A new kind of sentence needs a template, a test and a translation; there
  is no free-text field to fill in instead.
- The cover photograph is a static file per resort
  (`static/social/briefing/<slug>.jpg`) with a shared fallback; adding one is
  adding a file (`static/social/README.md`).
- Slide 3 shows at most three problems; a fourth would not fit the artboard.
- The "unchanged for N days" streak reads `RegionDayRating` with no fixed
  window and stops at a change of peak, a missing day or the start of the
  series; the MCP server's `get_danger_trend` shares the rule
  (`trailing_streak`).
