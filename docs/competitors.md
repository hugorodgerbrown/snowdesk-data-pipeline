---
name: competitors
description: Competitor list — Skida (main), WhiteRisk, SnowSafe, Whympr, OpenSnow, Outmap, PeakVisor — profiles and feature ideas
status: current
last-reviewed: 2026-12-27
---

# Competitor list

**Last updated: 2026-12-27 (automated competitor scan complete).
Last automated competitor scan: 2026-12-27** — headline: **Skida now
publishes the full bulletin on the open web**, one indexable page per
region, in one layout, for all three of our providers
(`skida.app/en/avalanche-forecast/`). That is Snowdesk's own core job on
Snowdesk's own channel, and it ends the "their edge is the app, ours is
the web" reading. Its site also answers most of this doc's open questions
about it: it reads every service into **CAAML**, Premium is **€40/year**,
Skida PRO is **€99 per guide per year**, and its route suggestions **do not
react to the day's forecast**. **PeakVisor** shows, along a ski tour,
**every region's bulletin and where each avalanche problem applies**, and is
promoted to a full profile. **WhiteRisk** documents how **RiskCheck** works
(a probability range per crux; it does not know the avalanche problem) and
shipped 9.2. **topo^alpin** went from 6.6 to **8.0** in a week (accounts,
saved tours, bulletin sharing). New on the list: **BEYOND**, **First
Chair** and **AvaRisk**. **TOPR**, the Polish rescue service, warned against
third-party apps that reinterpret its bulletin. SnowSafe, Whympr, OpenSnow,
Outmap and AvalancheClarity show no new release. No acquisition or exit
news for any named competitor.
Findings from this pass are marked inline as "2026-12-27 scan"; the full
source list is in the PR description and commit message for that change.
Findings from the prior 2026-12-20, 2026-12-13, 2026-12-06, 2026-11-29, 2026-11-22,
2026-11-15, 2026-11-08, 2026-11-01, 2026-10-25, 2026-10-18, 2026-10-11, 2026-10-04, 2026-09-27, 2026-09-20, 2026-09-13, 2026-09-06, 2026-08-30,
2026-08-23 and 2026-08-19 passes remain marked as such below.

Apps and sites that overlap Snowdesk's job — *"tell me what the avalanche
bulletin says for where I'm going today, and let me act on it"*. Each
profile records what the product actually does (checked against its own
documentation and store listing on the date given), not what we assume it
does.

The list exists to answer two questions: **where a user would go instead
of Snowdesk**, and **which of their features are worth considering**. The
feature ideas are collected in [Feature inspiration](#feature-inspiration)
at the end rather than scattered through the profiles, so that section
reads as a candidate backlog.

Positioning and the reasoning behind Snowdesk's own product shape live in
[`design-system.md`](design-system.md) and
[`user-journeys.md`](user-journeys.md); this document is only the outside
view.

### Automated scan process

Every routine scan (whoever or whatever runs it) must, in the PR it opens:

1. **Recommend promotions.** Check every row in
   [Not yet profiled](#not-yet-profiled) against the promotion bar the
   section itself states — checked "the way the four profiled products
   were checked", i.e. against the product's own site/store listing, not
   only search-result corroboration. A row that has been re-confirmed
   across **three or more scan passes** with no material change, or that
   the doc has already flagged as "escalate" twice, has earned a decision
   either way — promote it to a full profile (see the AvalancheClarity and
   Skitourenguru & Yéti profiles for the shape and depth expected) or say
   explicitly in the PR description why it's staying a one-liner. Don't
   let a row accumulate scan passes indefinitely without that call being
   made.
2. **Record blocked domains in the allow-list doc.** Any domain a direct
   fetch was attempted against and returned `EGRESS_BLOCKED` (not a
   site's own bot-protection 403 — the two look similar but only the
   former is fixable by a policy change; see
   [`environment-network-allowlist.md`](environment-network-allowlist.md#diagnosing-a-block))
   belongs in that doc's "Requested" table, not just this pass's PR
   description — check it first so an already-listed domain isn't
   re-requested, add any new ones under a dated heading, and mention the
   update in the PR description. That file is the durable record the
   environment owner works from; don't let blocked domains live only in
   scan output that gets buried by the next pass.

| Product | Built by | Scope | Our overlap |
|---|---|---|---|
| [Skida (Alpine Adventures)](#skida-alpine-adventures) | Skida AS (NO) | Ski-touring app: cross-provider bulletins, 3D terrain, route suggestions across the Alps | **Main competitor (Hugo, 2026-11-15)** — touches SLF and Météo-France directly, ALBINA-adjacent via Austria, and now suggests routes in every alpine touring area |
| [WhiteRisk](#whiterisk) | SLF (CH) | Canonical Swiss avalanche platform | Highest — same bulletin, same author |
| [SnowSafe](#snowsafe) | First Line Solutions (AT) | Focused bulletin app | Direct — same job, adjacent regions |
| [Whympr](#whympr) | Whympr (FR) | All-in-one trip planner | Partial — bulletin is one tab |
| [OpenSnow](#opensnow) | Cloudnine Weather (US) | Snow-forecast platform | Adjacent — forecast-led, US-centric |
| [AvalancheClarity](#avalancheclarity) | Simon Perry (FR) | AI-translated bulletins + push alerts, pan-European | Direct — cross-provider consolidation across all three of our providers |
| [Skitourenguru & Yéti](#skitourenguru--yéti) | Schmudlach (CH) / Petzl Foundation (FR) | Daily per-tour avalanche risk rating | Direct — route↔bulletin coupling, our own backlog item, shipped |
| [Outmap](#outmap) | Outmap Technologies Inc. (CA/US) | 3D mountain map app, positioned as the FATMAP successor | Partial — bulletins are one map layer, no interpretation; as much a possible channel as a rival |
| [topo^alpin](#topoalpin) | Timo Braun (indie, DE) | Free Alps-wide ski-tour planner: bulletins of every Alpine service, route rated against the day's bulletin | Direct — route↔bulletin coupling across all three of our providers, free, shipping weekly |
| [PeakVisor](#peakvisor) | Routes Software S.R.L. (IT) | 3D peak, hiking and ski-touring maps with a bulletin layer | Partial, growing — bulletin and problems shown along a ski tour; sources unnamed |

---

## Skida (Alpine Adventures)

**Main competitor as of 2026-11-15** (Hugo's call). It leads this list.
WhiteRisk is still the structural reference, but Skida is the product
whose plans most directly overlap ours, so read its profile first and check
its features first when sizing a [Feature inspiration](#feature-inspiration)
item.

**Promoted from "Not yet profiled" 2026-09-13** — three consecutive scan
passes (2026-08-30, 2026-09-06, 2026-09-13) corroborated a picture that
kept growing rather than shrinking back to a one-liner, meeting the doc's
own promotion bar; `skida.app` and `www.skida.app` have been blocked to
direct fetch on all three passes, so this profile is search-corroborated
only, not primary-verified — the same caveat AvalancheClarity carried at
its own promotion.

- **What it is:** a Norwegian ski-touring app, built by Skida AS (founder
  Bjarte Olsen, HQ Lillesand, Norway) — a very small team, not an
  institution: ~4 employees, $429K raised (ESA Business Incubation Centre
  Norway, TheFactory, K2 Gründerlab) plus a NOK 3M equity-crowdfunding round
  with private Norwegian investors. Started life as a Kickstarter project.
- **Checked:** 2026-08-30, 2026-09-06, 2026-09-13, 2026-09-20 — via web search
  (skida.app's own page descriptions via search snippets, the App Store and
  Google Play listings, Pitchbook, Nordic9, Kickstarter, LinkedIn,
  Folkeinvest). Direct fetch of `skida.app` and `www.skida.app` blocked
  (`EGRESS_BLOCKED`) on all four passes — see
  [`environment-network-allowlist.md`](environment-network-allowlist.md).
  **2026-09-20 scan finding:** Mountainsnow AS (the company behind Skida)
  is running an active equity-crowdfunding round on Folkeinvest — "Invester
  i Mountainsnow" — raising further capital beyond the NOK 3M round already
  recorded below, alongside existing investors Fyrin and The Factory
  Sportstech Fund. Amount and close date are not disclosed in what's
  reachable via search; worth a primary-source check once the campaign
  closes or `skida.app` clears.
  **Re-scanned again 2026-09-27** (routine competitor scan) — `skida.app` and
  `www.skida.app` remain blocked (`EGRESS_BLOCKED`) on a fifth consecutive
  pass; no material change found via web search either, and no update on the
  Folkeinvest round's amount or close date.
  **Re-scanned again 2026-10-04** (routine competitor scan) — a direct fetch of
  `www.skida.app` **succeeded for the first time**, clearing the block. The
  homepage claims "more than 50,000 skiers" (store listings: 25K+ downloads,
  4.4/5), lists 3D maps with runout zones, avalanche bulletins and maps,
  weather, rated slopes and a tour catalogue, a **Skida PRO** tier (price not
  published), and a Garmin tour-import integration. A user testimonial says it
  "fills the void after Fatmap". The homepage names no bulletin sources, so the
  provider list above is still search-corroborated.
  **Re-scanned again 2026-10-11** (routine competitor scan) — `www.skida.app`
  fetched again: no dated news, Skida PRO price still unpublished, no
  bulletin sources named. Search surfaced a store listing at **v2.1.16
  (29 Aug 2026)** — minor point release after v2.0 (8 May); nothing on the
  Folkeinvest round.
  **Re-scanned again 2026-10-25** (routine competitor scan) — `www.skida.app`
  fetched again: no dated news, Skida PRO still unpriced, no bulletin
  sources named. PitchBook lists a seed round as "upcoming" with no amount or
  date. No material change.
  **Re-scanned again 2026-11-01** (routine competitor scan) — `www.skida.app`
  fetched again: no dated news, no new feature labelled as new, Skida PRO
  still unpriced, no bulletin sources named. No material change.
  **Re-scanned again 2026-11-08** (routine competitor scan) — `www.skida.app`
  fetched again: still "more than 50.000 skiers", now also mentions "safe
  route suggestions and planning"; no dated news, no pricing, no bulletin
  sources named. Latest store version found is still v2.1.16 (29 Aug).
  No material change.
  **Re-scanned again 2026-11-15** (routine competitor scan) — `www.skida.app`
  fetched again: avalanche bulletins and avalanche maps listed as features,
  no dated news, partners or winter 2026/27 announcement, no bulletin sources
  named. Store version still v2.1.16 (29 Aug, apkcombo). No material change.
  **2026-11-15 — Skida webinar email** (forwarded by Hugo; primary source,
  Skida's own marketing). Skida is running a free 45-minute Google Meet
  session "with the people who build Skida" to **show "the new app" live**
  and say what is coming this winter. The email itself says less than the
  session will (the date and time are cut off in the screenshot; it starts
  at some hour, New York time). The agenda:
  - a live demo of **high-resolution 3D terrain and offline maps**;
  - how **route suggestions** work, "**now in every alpine area where
    people ski tour**". This is the big change: route suggestions were a
    one-line mention on 2026-11-08, and now Skida says they cover the whole
    Alps, which puts them on all three of our providers' territory;
  - how to get involved: **observations, the community and sharing**, a
    user-contribution loop like Whympr's activity wall;
  - what's ahead this winter, including a **separate Skida PRO webinar for
    guides**. So Skida PRO is now a guide-facing professional tier, not
    just a paid feature unlock;
  - an open Q&A.
  The email adds no prices or bulletin sources. **Hugo is attending
  on Thursday 19 November 2026.** It is the first chance to get first-hand
  answers to what this profile can't yet settle: which providers feed the
  bulletin, and whether they are passed through or normalised; whether
  route suggestions react to the day's danger; where the route data comes
  from; how observations are moderated and expire; whether there are
  danger-change or new-bulletin alerts; what Skida PRO and Premium cost;
  whether there is a web version; and any team, funding or partner news.
  Add the answers here after the session.
  **Re-scanned again 2026-11-22** (routine competitor scan) — **correction
  and product news.** The App Store listing (primary source) shows
  **Skida 3.0** shipped on **25 Oct 2026** (3.0.8; 3.0.9 on 28 Oct):
  high-resolution 3D terrain, **shared collections** and **global
  forecasts**. **3.0.12 (4 Nov)** added local maps for the USA, Japan and
  Finland and a **Skida PRO briefing integration**; **3.0.13 (~18 Nov)**
  fixes a start-up crash on iOS 17 and earlier, where Premium cannot be
  bought in-app for now. So the "v2.1.16 is the latest" readings on
  11-08 and 11-15 came from stale aggregators (apkcombo), not the store.
  The full history also dates features this profile had undated:
  **observations on the map** since 2.0.8 (5 Feb 2026), **Skida PRO route
  sharing** since 2.0.12 (5 Mar), an elevation-profile route view (2.1.2,
  27 Mar), worldwide route drawing (2.1.4, 22 Apr), Swedish runout zones and
  GPX import/export (2.1.9, 7 May). **First published prices** (US store
  in-app purchases, periods not shown): **Premium $39.99** (with $29.99 and
  $19.99 discount variants), **Global access $29.99 / $22.99 / $14.99** and
  **Single area $9.99** — so access is sold per area or globally, a
  geography-priced model none of our other competitors uses. A search
  snippet also describes a map icon showing **the avalanche danger at the
  centre of the view**. `www.skida.app` fetched again: same feature list,
  still no prices, sources, dated news or named partners. Rating 2.7 from 3
  ratings. **Nothing from Hugo's 19 November webinar is recorded here yet**;
  the open questions above still stand until it is.
  **Re-scanned again 2026-11-29** (routine competitor scan) — **the
  biggest Skida change since 3.0, and it is aimed at our core.** The App
  Store listing (US, primary source) shows three releases in a week:
  - **3.0.16 (~24 Nov):** a **new forecast layout ordered by the EAWS
    information pyramid** (danger level first, then problems, then
    snowpack and weather), with **treeline elevations** and links to the
    official forecast;
  - **3.0.17 (~25 Nov):** opening the full forecast from a route or
    position card now shows the same bulletin and time as the card; the
    summary **names the issuing service**; Varsom's danger assessment gets
    its own heading;
  - **3.0.20 (~28 Nov):** **"Forecasts from 60 services in 16 countries,
    now in one layout"**, adding the USA, Poland, Czechia, Andorra and
    more of the Spanish Pyrenees. Where a forecast cannot be displayed,
    the app links to the official one.
  The listing's description now also names **partner platforms
  Camptocamp and SnowPilot** as sources of observations and discussions,
  claims a **library of 20,000+ routes**, route suggestions worldwide, an
  elevation profile marking sections **steeper than 30°**, **nearby
  observations on route details**, and 3D terrain from 0.5 m (Switzerland)
  to 30 m. Prices unchanged ($39.99 Premium; $29.99 / $22.99 / $14.99
  Global access; $9.99 Single area); still 2.7 from 3 ratings.
  `www.skida.app` fetched again: same feature list, "over 50,000 skiers",
  still no dated news, prices, partners or bulletin sources. No team or
  funding news. What this changes: Skida is no longer just wrapping each
  provider's own output — one layout across 60 services means it is
  normalising bulletins into a common shape, which was the line this
  profile drew between it and us. How deep that goes (aspects, elevations
  per problem, the full text) is not visible from the listing; the
  webinar notes, or a hands-on look at 3.0.20, would settle it.
  **Re-scanned again 2026-12-06** (routine competitor scan) — the US App
  Store listing (primary source) shows **3.0.23 (~5 Dec, "1d ago")**:
  - **Premium "avalanche problems on the map"**, shown by aspect and
    elevation "as a planning aid" — each problem's aspect/elevation
    envelope drawn onto terrain rather than only in a diagram;
  - a **winter satellite map** of snowy mountains, with terrain
    **highlighted by steepness, elevation and aspect**;
  - higher-resolution Swedish topo maps, faster start-up, re-downloading
    an offline map or a single layer, and a drawing fix.
  3.0.16–3.0.20 dates now read 24, 25 and 27 Nov (the 11-29 pass had
  ~28 Nov for 3.0.20). Prices unchanged; still 2.7 from 3 ratings. Google
  Play now titles the app "Skida: Ski Touring & 3D Maps". No team,
  funding or partnership news. What it changes: Skida is turning the
  bulletin's per-problem aspect and elevation into a map layer — the map
  form of what our aspect rose shows on a card
  ([Feature inspiration](#feature-inspiration) item 8) — and gating it
  behind Premium.
  **Re-scanned again 2026-12-13** (routine competitor scan) — the App
  Store listing (primary source) still ends at **3.0.23 (4 Dec)**; prices
  unchanged (Premium $39.99, Global access $29.99, Single area $9.99);
  still 2.7 from 3 ratings. `www.skida.app` fetched again: same feature
  list, "more than 50.000 skiers", no dated news, prices, partners or
  bulletin sources. **Team (unconfirmed):** a search snippet of Trond
  Marius Gabrielsen's LinkedIn profile (Arendal, NO) says he "has taken
  the job as CEO of Skida" and repeats the 50,000+ users figure; the post
  is undated and `no.linkedin.com` fails DNS from a cloud session, so the
  date and whether Bjarte Olsen stays on are not confirmed. The snippets
  also mention a Skida product "for guides and guide operations",
  consistent with the Skida PRO briefing integration in 3.0.12. PitchBook
  still shows the seed round as "upcoming". No partnership or exit news.
  **Re-scanned again 2026-12-20** (routine competitor scan) — the App
  Store listing (primary source) still ends at **3.0.23 (4 Dec)**.
  `www.skida.app` unchanged (no dated news, prices or bulletin sources).
  **Team:** a search snippet of a Skida team LinkedIn post names
  **Trond Marius Gabrielsen – CEO, "coming from iTeam"**, and his own posts
  mention "a start in the new job", so the appointment is now corroborated
  by two snippets. It is still not primary-verified: `skida.app/team`
  (fetched directly) lists Bjarte Olsen as Founder, Trond Svandal as
  co-founder, Johan Näslund as CTO and Trond Are Gjone as chairman, but no
  CEO. `skida.app/partners` (fetched directly, first time) lists 22
  partners with no dates, among them **Skitourenguru, the Petzl
  Foundation, swisstopo, Varsom/NVE, Lavinprognoser and Avalanche Canada**,
  and discounts with Smart Elevation and Wemountain. No funding or exit
  news.
  **2026-12-27 scan** (primary sources: `skida.app/en/…` pages and the App
  Store listing). The biggest update to this profile so far; the earlier
  passes read the homepage, team and partner pages only.
  - **Public bulletin pages.** `/en/avalanche-forecast/` lists 16
    countries, then a page per region, for example Albulatal (SLF), Bauges
    (Météo-France) and Brandenberger Alpen (LWD Tirol). Each carries the
    danger level, validity and issue times, problems with aspects and
    elevations, size, stability and frequency where the service gives
    them, the forecaster's text, the snowpack and trend, a source and licence line, and the region's ski
    tours. The site is in seven languages, and each page checked has a
    canonical URL and no `noindex`; `robots.txt` also invites AI search
    crawlers. First seen this pass; launch date
    unknown. In the English pages checked, the Météo-France text stayed in
    French.
  - **It normalises to CAAML.** Its 30 November post says it reads every
    source into the EAWS CAAML format, follows the information pyramid,
    leaves out what a service does not publish, and keeps an archive from
    the start of 2025/26, including SLF's morning and evening issues. It
    lists 925 regions from 60 services: CH 149, AT 144, IT 144, FR 35.
    This settles the "depth unverified" question below.
  - **Problems on the map** (21 December post; Premium). "Highlight in
    map" sits under the problems in the forecast. The reader turns on
    single problems, each in its own colour, on slopes of **27° and over**
    inside the region, with the rest dimmed, in 2D and 3D. With no problem
    listed it shades the danger level's own aspects and elevations. The
    post says plainly that unshaded slopes can still be avalanche terrain.
  - **Route suggestions ignore the forecast.** The App Store listing says
    they are "based on the terrain model, not on the day's avalanche
    forecast", which answers the 15 November question.
  - **Prices.** Premium **€40/year** on the web with a 7-day trial; maps,
    3D, slope steepness, bulletins and collections are free. **Skida PRO
    €99 per guide per year** excluding VAT: private route database, tour
    assignment, briefing and debrief templates, a who-is-out dashboard,
    guest access that ends 7 days after the tour, and a **briefing that
    keeps a copy of the forecast it was made on**.
  - **3.0.27 (25 Dec):** an **aspect layer**, shorter onboarding, and
    forecasts shown in every language they are published in.
  - **Partnership:** Mountain Safety Collective (Australia) reports have
    been in the app since 20 May 2026, with 20% off Premium for its members
    (search snippet of MSC's post). PowderGuide and Gipfelbuch are now named
    as observation sources.
  - **Team:** the team page lists Lara D'Agostino as Brand Marketing
    Manager (previously General Manager Italy at Farmable) and Ketil
    Sundelin on the board; neither was noted here before, and no start
    dates are given. The CEO question stays open: the search index holds a
    `skida.app/team/trond-marius-gabrielsen` page giving the title CEO, but
    that address now serves the general team page, which names no CEO.
  - **Funding:** an "Invest in Skida" page invites contact by email, with
    no round, amount or date.
- **Shape:** like [AvalancheClarity](#avalancheclarity), it **pulls
  together official bulletins from multiple national providers in one app
  without altering their content** — Varsom (Norway), WhiteRisk
  (Switzerland) and Météo-France are named sources, with steepness-map
  coverage also confirmed across Austria, so it touches our SLF and
  Météo-France territory directly and is ALBINA-adjacent. Local map-layer
  coverage spans Norway, Svalbard, Sweden, Switzerland, France and Finland.
  *(2026-11-29)* Now "60 services in 16 countries" in one EAWS-pyramid
  layout, so it covers ALBINA's countries too.
- **Where it is stronger:**
  - **Aspect/elevation "pizza" diagram** — compass slices for aspect, a
    mountain-icon axis for elevation, rendering each avalanche problem in
    one dial. A live, shipped example of
    [Feature inspiration](#feature-inspiration) item 8, independent of
    SnowSafe's own aspect compass — the second unrelated competitor to
    converge on this shape.
  - **Garmin integration** — a hardware tie-in matching Whympr's
    watch/GPS integrations, gated behind Premium.
  - **v2.0 (last update 8 May 2026)** added advanced route drawing and
    high-resolution terrain analysis — a thin but real version of
    [Feature inspiration](#feature-inspiration) item 2 (route↔bulletin
    coupling), on top of the bulletin pass-through.
- **Where it is weaker:** funding is grant-plus-crowdfunding rather than
  institutional or subscription revenue at scale, a different risk profile
  from WhiteRisk's or SnowSafe's; no evidence of a normalised CAAML-depth
  render — it reads as a wrapper over each provider's own map/tile output,
  not our render-model approach *(2026-11-29: weaker claim now — 3.0.16
  puts every service in one EAWS-pyramid layout; depth unverified.
    2026-12-27: no longer true — it reads every service into CAAML)*; Italy is not mentioned in any source
  found; and three straight blocked scan passes mean nothing here is
  primary-verified.
- **Business model:** free core app; a Premium tier (US$39.99 in-app,
  first seen 2026-11-22, plus per-area and global-access purchases) unlocks full terrain analysis, advanced map layers, route
  planning tools, Garmin sync and offline maps.
- **Read:** *(2026-11-15)* now our main competitor. With route suggestions
  across the Alps, 3D terrain, offline maps, community observations and a
  PRO tier for guides, Skida is building the planning half of our product
  on top of the same cross-provider bulletins. Our edge is still the render
  model, which shows the whole bulletin normalised across providers rather
  than passing each one through; their route suggestions have no such
  depth behind them. *(2026-11-29)* Skida 3.0.16–3.0.20 has started on
  that ground too, with one EAWS-pyramid layout for 60 services, so the edge
  is now depth and fidelity rather than the idea of a common layout; check
  it against a real 3.0.20 screen. *(2026-12-27)* That check is done from
  its web pages, and the fidelity gap is small: same structure, same
  fields, on indexable pages. What Skida's pages lack, on the evidence
  seen, is a translated Météo-France text, and a route read against the
  day. Earlier read, still true: a third independent proof
  point (after AvalancheClarity and Skitourenguru/Yéti) that cross-provider
  bulletin consolidation is replicable by a small team, and the second (after SnowSafe) to ship the
  aspect/elevation rose our own [Feature inspiration](#feature-inspiration)
  item 8 already flags as the cheapest item on the list.

---

## WhiteRisk

**The canonical avalanche app.** Built by the WSL Institute for Snow and
Avalanche Research SLF — the same institute that writes the Swiss
bulletin we ingest. It is not a third party interpreting an official
product; it *is* the official product, and it sets the standard every
other app in this list is measured against, including ours.

- **Checked:** 2026-08-19 — <https://www.slf.ch/en/services-and-products/white-risk-app/>,
  <https://www.slf.ch/en/services-and-products/white-risk-portal/>,
  <https://www.whiterisk.ch/>. **Re-scanned 2026-08-19** (routine competitor
  scan) via web search — <https://www.slf.ch/en/news/white-risk-the-new-look-slf-app/>,
  <https://www.bergundsteigen.com/en/artikel/reporting-avalanches-made-easy-with-the-new-white-risk-design/>
  (direct fetch of both blocked by this session's network policy; findings
  below are corroborated across both independent sources, not primary-verified
  — re-verify by direct fetch next pass). **Re-scanned again 2026-08-23**
  (routine competitor scan) via web search — no material change since
  2026-08-19: the 20th-anniversary/Best-Swiss-App-2025 coverage and the 2026
  redesign (Météo-France bulletin, crowd-sourced observations, crux display)
  are the same findings already recorded below; no new feature or
  business-model news surfaced this pass. Direct fetch of slf.ch and
  whiterisk.ch is still blocked by this session's network policy.
  **Re-scanned again 2026-08-30** (routine competitor scan) via web search —
  no material change since 2026-08-23; the 2026 redesign details recorded
  below remain current, and no funding, team or partnership news surfaced.
  Direct fetch of slf.ch and whiterisk.ch is still blocked by this session's
  network policy. **Re-scanned again 2026-09-06** (routine competitor scan)
  via web search — no material change since 2026-08-30; the 20th-anniversary/
  Best-Swiss-App-2025 recognition and the 2026 redesign details recorded
  below remain current, and no funding, team or partnership news surfaced
  this pass either. Direct fetch of slf.ch and whiterisk.ch is still blocked
  by this session's network policy. **Re-scanned again 2026-09-13** (routine
  competitor scan) — no material change since 2026-09-06; the latest App
  Store build (v8.4.3, 12 Jan 2026) adds the France bulletin, updated maps
  and a new avalanche-report input interface, consistent with the 2026
  redesign already recorded below, not a further change. **Partial clearance
  this pass:** a direct fetch of `whiterisk.ch/en/conditions` (bare domain,
  no `www.`) succeeded for the first time — no `EGRESS_BLOCKED` — but the
  page is a client-rendered SPA shell with no server-side content to read,
  so this is a network-policy clearance, not a primary-verification win.
  `www.slf.ch` remains blocked. **Re-scanned again 2026-09-20** (routine
  competitor scan) via web search — no material change since 2026-09-13; a
  December 2025 SLF article restates the same France-bulletin/crowd-sourced
  observation/crux-display redesign already recorded below, not new
  information. No funding, team or partnership news surfaced this pass.
  **Re-scanned again 2026-09-27** (routine competitor scan) — a direct fetch
  of `www.slf.ch` succeeded for the first time, clearing a block that held as
  of the 2026-09-13 pass (two pages read: the White Risk redesign news
  article and the avalanche-bulletin overview page); both restate the same
  2025/26 redesign and Best-Swiss-App-2025 recognition already recorded
  above, not new information. One item worth a watch rather than a
  WhiteRisk-feature entry: SLF's own research arm, working with ETH Zürich's
  EcoVision and Autonomous Systems labs, is developing real-time seismic and
  satellite/ML models for automated avalanche detection (>90% detection
  claimed for the seismic model) — research-stage, nothing productised into
  WhiteRisk itself, but worth revisiting if it ever surfaces as an
  EXPLORE/TOUR data layer. No funding, team or partnership news surfaced this
  pass.
  **Re-scanned again 2026-10-25** (routine competitor scan) — web search
  only: no October 2026 WhiteRisk news; the SLF "New to White Risk:
  avalanche reporting made easy" item (reporting interface, French bulletins)
  is the same redesign already recorded. The SLF news index fetch returned
  404. No funding, team or partnership news.
  **Re-scanned again 2026-11-01** (routine competitor scan) — web search only:
  no new release or business news. One detail worth noting from the
  December 2025 SLF release as surfaced this pass: users in **France and
  Austria can now also open the CAT and ATH terrain maps** (the avalanche-
  terrain layers previously Swiss-only), i.e. WhiteRisk's terrain layer is
  spreading beyond CH alongside the French bulletin.
  **Re-scanned again 2026-11-08** (routine competitor scan) — web search only:
  no new feature or business news. A third-party aggregator lists the iOS app
  at v8.7.3 (updated 23 Aug 2026; no changelog, so not primary-verified). SLF
  Q&A coverage (Netzwoche, Dec 2025) states two stated goals: automatic
  detection and georeferencing of avalanches in user photos, and attention to
  offline availability. No funding, team or partnership news.
  **Re-scanned again 2026-11-15** (routine competitor scan) — the App Store
  listing (`apps.apple.com`, CH store) now primary-verifies **v8.7.3,
  23 Aug**, release notes "Bugfixes", 4.3 stars from 3 ratings; no newer
  build. The same Netzwoche Q&A, surfaced again in a German-language search,
  states that WhiteRisk's functions are **to be extended to the whole Alpine
  arc** — no date given, but it is SLF saying in public what the "Watch
  this" note below fears (ALBINA territory next). No funding, team or
  partnership news.
  **Re-scanned again 2026-11-22** (routine competitor scan) — **the
  biggest news this pass. SLF has launched a new avalanche bulletin**
  (press release 19 Nov 2026 via idw, seen in search snippets; `idw-online.de`
  is blocked to direct fetch) and **WhiteRisk 9.0** (CH App Store, primary
  source, released ~21 Nov), release notes "Neues Lawinenbulletin". What
  changes, from both sources:
  - **each of the 149 Swiss warning regions gets its own daily
    information** on danger, snowpack and weather, where the snowpack and
    weather text was one national section before;
  - the overview map **zooms close to a region** and draws SLF's
    **sub-levels** (the "+/-" Zwischenstufen introduced in 2022) as
    **hatching**, with a thicker black line round regions that share the
    same properties;
  - a **forecast for the day after tomorrow** ("Prognose für übermorgen");
  - **snow and weather data per warning region**;
  - a **calendar of how the danger developed over the winter**;
  - **favourites synced between the website and the app** when signed in.
  This is SLF taking several of our own pitches into the source product:
  per-region reading, a season calendar ([Feature inspiration](#feature-inspiration)
  item 9, and our own `calendar.md`), station-style snow data (item 7)
  and synced favourites. **It may also change the SLF data we ingest**: a
  per-region snowpack/weather text and a day-after-tomorrow outlook are new
  content, so `apps/bulletins/services/slf_fetcher.py` and the fidelity
  sentinels need checking against this week's CAAML. Not yet checked.
  **Re-scanned again 2026-11-29** (routine competitor scan) — the CH App
  Store listing (primary source) dates **WhiteRisk 9.0 to 20 Nov 2026**
  and confirms the release notes: the new bulletin with a **forecast for
  the day after tomorrow** "so tours can be planned earlier", snowpack and
  weather (including wind and new snow) per warning region, the season
  danger calendar and synced favourites. Rating 4.5 from 4 ratings. No
  build after 9.0. Search coverage (Bytes Europe, Teton Gravity Research
  headline "Switzerland's avalanche bulletin just went hyperlocal: 149
  regions every day"; `www.tetongravity.com` fails DNS) adds nothing
  beyond that. No team, funding or partnership news. The CAAML check
  against `slf_fetcher.py` is still not done — it is an ingest question,
  not a scan one, and belongs on a ticket.
  **Re-scanned again 2026-12-06** (routine competitor scan) — the CH App
  Store listing (primary source; app id 339374432) shows **9.0.1 (~6
  Dec)**, a fix release carrying 9.0's notes unchanged. Rating 4.5 from 4
  ratings. Search found only coverage of the 19 Nov bulletin launch
  already recorded. No team, funding or partnership news.
  **Re-scanned again 2026-12-13** (routine competitor scan) — the App
  Store listing (primary source) still ends at **9.0.1 (6 Dec)**; the
  rating now shows as "recently reset". German- and English-language
  searches found no new coverage. No team, funding or partnership news.
  **2026-12-20 scan:** the App Store listing (primary source) shows
  **9.1 (~16 Dec)**: the automatic cruxes gain a **RiskCheck mode that
  factors in the current avalanche situation to estimate roughly how high
  the avalanche risk is**. `whiterisk.ch/en/` (fetched directly) does not
  mention RiskCheck yet; it lists automatic crux detection for Switzerland
  in Standard (CHF 29/yr) and Pro, not the free tier, so RiskCheck is
  presumably paid too. This is the bulletin's own author rating a route
  against its bulletin — the Skitourenguru/topo^alpin idea, now inside the
  canonical Swiss app. No coverage found in search; no team or funding
  news.
  **2026-12-27 scan:** the App Store listing (primary source) shows **9.2
  (21 Dec)**: the **interactive terrain layer**, until now web-only, reaches
  the app. The user picks aspects, a slope range and an elevation range and
  the matching ground is marked; the help page's own example enters a
  bulletin's aspects and elevation by hand. The help centre now also
  documents the **automatic RiskCheck** (primary source): danger comes from
  the bulletin, consequences from the terrain around the crux, combined in
  a **Bayesian** estimate the user can refine with alarm signs or terrain
  traps. The result is one of five classes, shown as a **probability range
  rather than one value**. SLF states that it is not a decision tool and
  **does not know the avalanche problem**, the snowpack or local features.
  No team, funding or partnership news.
- **Shape:** a web portal plus a companion iOS/Android app, four
  languages, organised into four modules:
  - **EXPLORE** — the avalanche knowledge base: text, images and
    animations covering the whole domain. Free.
  - **LEARN** — structured e-learning with per-lesson objectives,
    exercises and an end-of-lesson quiz, cross-linked into EXPLORE. One
    lesson ("Avalanche danger ratings and warning signs") is free.
  - **TOUR** — planning. Draw a route along paths, marked ski routes or
    freely across terrain; **WhiteRisk analyses the drawn route and marks
    critical cruxes with the relevant avalanche and terrain
    information**. Plans sync between web and app, forming a personal
    tour library.
  - **PRO** — instructor and professional tooling: a Desktop Presenter,
    a Media Explorer of visuals for teaching, and discounted student
    licences.
- **In the field:** GPS position on the tour map, an **Analyser** for
  assessing a slope on site, offline downloads of user-defined map areas,
  and free access to snow and temperature readings from the automated
  measuring-station network.
- **Maps:** topographic coverage for Switzerland, France and Austria with
  layers including **slope angle** and **avalanche terrain**; the free
  tier drops to OpenStreetMap.
- **2026 update (new app design):** a redesign shipped for the 2025/26
  season adds (a) **the Météo-France bulletin** — WhiteRisk now publishes
  the French Alps/Pyrenees/Corsica avalanche bulletin alongside the Swiss
  one, not just French topo maps as before; (b) a **crowd-sourced avalanche
  observation form** — any user can mark an avalanche's starting point on
  the map and log its size and type from the field; and (c) clearer **crux
  display** on planned tours (automatically-flagged critical passages, with
  an improved interpretation aid) plus an **elevation profile and estimated
  duration for alternative routes**. WhiteRisk was also named Best Swiss
  App 2025.
- **Business model:** free tier (EXPLORE, one LEARN lesson, TOUR on OSM
  maps); **Standard CHF 29/yr** for full EXPLORE + LEARN + TOUR including
  all topo maps and layers; **Pro CHF 58/yr** adding PRO.
- **Where it is stronger:** everywhere it chooses to compete. Authoritative
  by construction, terrain-aware route analysis, station data, teaching
  material, and a decade of institutional trust.
- **Where the gap is:** it is still **Switzerland-first**, and the gap
  narrowed this year — the 2026 redesign added the Météo-France bulletin
  outright (see above), so WhiteRisk is no longer single-provider. Austria
  and Italy still get map coverage but not a first-class ingested bulletin,
  and there is still no single normalised render across CH, FR, AT and IT
  side by side — WhiteRisk shows two bulletins in one app, not one model
  across three-plus providers the way our render model does. It is also
  still a *platform* with modules, licences and an account — the opposite
  of a URL you open on a phone in a lift queue. **Watch this**: adding
  ALBINA (AT/IT) next would close the gap our whole positioning rests on.
  Our answer to WhiteRisk is not "more features" but **cross-provider
  normalisation and zero friction**.
- **Note:** WhiteRisk is also our structural reference — see "Why the page
  renders the bulletin whole" in [`design-system.md`](design-system.md).
  Treating it as both benchmark and competitor is deliberate: we follow the
  same canonical SLF/EAWS layout, because neither of us invented it, and we
  render the provider's bulletin in full rather than a subset of it.

## SnowSafe

- **What it is:** a focused avalanche-bulletin app (iOS/Android) by First
  Line Solutions GmbH. Explicitly *not* a planner: "all avalanche
  information at your fingertips."
- **Checked:** 2026-08-19 — <https://snowsafe.at/>, App Store listing
  (v6.3.0810, released Aug 2026). **Re-scanned 2026-08-23** (routine
  competitor scan) via web search — Google Play/Uptodown changelogs surfaced
  are for v6.1.0122/v6.1.0108 (Jan 2026: refined clinometer, cleaner
  interface, smarter weather calculation), which predate the v6.3.0810
  release already recorded above. No material change found this pass.
  **Re-scanned again 2026-08-30** (routine competitor scan) via web search —
  v6.3.0810 remains the current release; no newer version or business news
  found. Direct fetch of snowsafe.at and the App/Play Store listings blocked
  by this session's network policy. **Re-scanned again 2026-09-06** (routine
  competitor scan) via web search — v6.3.0810 remains the latest version
  found; no v6.4/6.5 release or business/team news surfaced this pass.
  Direct fetch of snowsafe.at and the App/Play Store listings still blocked
  by this session's network policy. **Re-scanned again 2026-09-13** (routine
  competitor scan) — **`snowsafe.at` is now reachable by direct fetch**
  (first primary-source confirmation for this profile). The homepage
  confirms the coverage list first-hand: Austria's seven provinces, Bavaria,
  Northern Italy, Slovenia, Slovakia and Norway, with a note that "we are
  adding more regions as we go along" — consistent with, not a change from,
  the ~17-region count already recorded below. No Switzerland or France
  coverage, no pricing on the homepage, and nothing dated newer than
  v6.3.0810 found this pass. The App/Play Store listings remain blocked.
  **Re-scanned again 2026-09-20** (routine competitor scan) — a direct
  fetch of `snowsafe.at` succeeded again, reconfirming the free/
  ad-supported shape, the "as clean and simple as your transceiver" design
  language, and business API licensing for avalanche/weather data (a
  standing detail, not new). No newer app version, pricing page or business
  news found this pass; no material change since 2026-09-13.
  **Re-scanned again 2026-09-27** (routine competitor scan) — a direct fetch
  of `snowsafe.at` succeeded again, reconfirming the same free/ad-supported
  shape and business API licensing; no newer app version, pricing page or
  business news found this pass; no material change since 2026-09-20.
  **Re-scanned again 2026-10-11** (routine competitor scan) — a direct fetch of
  `snowsafe.at` succeeded and states first-hand, more fully than before:
  **25 warning services in 12 countries**, a map of **529 warning regions**
  with ~1,000 weather stations, an **OpenSlopeMap slope-angle overlay**, a
  built-in inclinometer and compass, 15 languages, and push alerts for
  favourite regions when the chosen danger level is reached or **a new
  bulletin is published** (the German homepage says "ein neuer Bericht
  erscheint", the English "a new bulletin is published" — a bulletin, not a
  field-observation report) — i.e. a user-chosen threshold plus a
  new-bulletin trigger, the exact design question in
  [Feature inspiration](#feature-inspiration) item 1. **The coverage
  conclusions below are superseded:** the homepage's own table lists
  **Switzerland (SLF, 149 regions)** and **France (Météo-France, 36
  regions)** alongside Austria (133), Italy (119), Germany (10), Norway (46),
  Slovenia (16), Slovakia (8), Czechia (2), Poland (3), Iceland (4) and Spain
  (Val d'Aran, 3). The earlier "no Switzerland or France" finding no longer
  holds (the homepage changed since, or the earlier pass misread it); not re-verified against the
  stores. No newer version or business news.
  **Re-scanned again 2026-10-25** (routine competitor scan) — direct fetch of
  `snowsafe.at` reconfirms the 25-services / 12-countries / 529-regions
  figures (Austria 133, Italy 119, Switzerland 149, France 36), headlines
  "Neu: SnowSafe 6" with no changelog or dates, and states that new warning
  services "can be added without an app update". An apkcombo listing shows
  the Android build last updated 25 Jun 2026; no newer version, pricing
  figure or business news. No material change.
  **Re-scanned again 2026-11-01** (routine competitor scan) — direct fetch of
  `snowsafe.at` reconfirms 12 countries / 25 services / 529 regions / 15
  languages, "SnowSafe 6" with no changelog, new services added without an app
  update, MetGIS Premium price shown only in the stores. No material change.
  **Re-scanned again 2026-11-08** (routine competitor scan) — direct fetch of
  `snowsafe.at` reconfirms 12 countries / 25 services / 529 regions / 15
  languages and "Neu: SnowSafe 6" with no changelog; the page now itemises a
  clinometer with camera mode and live aspect rose, age indicators on cached
  data, and ~1,000 stations. The Android build is still the 25 Jun 2026
  listing. No newer version, pricing or business news. No material change.
  **Re-scanned again 2026-11-15** (routine competitor scan) — **genuine
  product news.** `snowsafe.at` now headlines "Neu: SnowSafe 6 & HUAWEI
  WATCH App", listed under "Neu im Winter 2026/27": a **HUAWEI WATCH app**,
  with the phone app now also on Huawei AppGallery. The App Store listing
  (primary source) shows **v6.5.1103 (4 Nov 2026)** and **v6.5.1109 (~10
  Nov)**; the 6.5.1109 notes fix watch pairing through AppGallery, stop
  weather-station data being mixed up between providers, keep the chosen
  home location on pull-to-refresh, improve place names and the clinometer
  camera, and make subscriptions more reliable. The US store's in-app
  purchases for "Professional Weather Forecast" now read **$1.99 and
  $17.99** (the listing does not say which is monthly), down from the
  $3.99/month / $29.99/year recorded below — a price cut, or a regional
  price; unconfirmed which. The store says the **overall rating was
  recently reset**. Coverage unchanged (12 countries / 25 services / 529
  regions / 15 languages / ~1,000 stations). No team or funding news.
  **Re-scanned again 2026-11-22** (routine competitor scan) — direct fetch
  of `snowsafe.at`: the station count is now **over 1,600 measuring
  stations** from Austria, Switzerland, Italy, Germany and Slovenia (up
  from ~1,000 on 11-08), shown next to the bulletin. Push warnings for
  favourite regions on a chosen danger level or a new bulletin are still
  listed as "Neu". Coverage otherwise unchanged; MetGIS Premium prices are
  still only in the store. No team or funding news.
  **Re-scanned again 2026-11-29** (routine competitor scan) — direct fetch
  of `snowsafe.at/en/`: unchanged — 1,600+ stations, push on a chosen
  danger level or a new bulletin (still "New"), HUAWEI WATCH features for
  winter 2026/27 (danger level, problems, aspect compass, inclinometer,
  emergency screen, an alert before elevation limits). Coverage still 12
  countries / 25 services / 529 regions / 15 languages. No team or funding
  news.
  **Re-scanned again 2026-12-06** (routine competitor scan) —
  `snowsafe.at/en/` unchanged (same coverage figures, same "New" items).
  The US App Store listing (primary source) still ends at **6.5.1109 (9
  Nov)**; its rating was "recently reset". Search snippets of Land Tirol's
  season-start release for the Euregio report (26 Nov; `www.tirol.gv.at`
  fails DNS, already requested) say **SnowSafe got a new design** for
  2026/27 with broad access to weather-station data — the provider's own
  season press release announces it alongside the report, so SnowSafe
  moves with the Euregio services.
  Not primary-verified. No team or funding news.
  **Re-scanned again 2026-12-13** (routine competitor scan) —
  `snowsafe.at/en/` unchanged (12 countries, 25 services, 529 regions, 15
  languages; the same "New for winter 2026/27" HUAWEI WATCH, 1,600+
  stations and push-alert items). The US App Store listing (primary
  source) still ends at **6.5.1109 (9 Nov)**. No team or funding news.
  **Re-scanned again 2026-12-20** — no change on `snowsafe.at/en/` or the
  App Store (still 6.5.1109). New downstream use: the **nivia** companion
  app's bulletins come from SnowSafe, per French trade-press snippets (see
  [Not yet profiled](#not-yet-profiled)) — SnowSafe is licensing its
  aggregation to a hardware maker.
  **Re-scanned again 2026-12-27** — no change: the App Store still ends at
  6.5.1109 (9 Nov) and `snowsafe.at/en/` lists the same 12 countries, 25
  services, 529 regions and 1,600+ stations. It names nivia among its data
  partners, which confirms the 2026-12-20 finding from a primary source.
- **Overlap with Snowdesk:** the closest in scope of anything here. Same
  job, same editorial instinct, overlapping regions — its Austrian, South
  Tyrolean, Trentino and Veneto coverage is the same EAWS/ALBINA family
  we ingest, and *(2026-10-11)* it now also lists SLF (Switzerland) and
  Météo-France, so it overlaps **all three** of our providers.
- **Coverage:** *(updated 2026-10-11)* 12 countries, 25 warning services,
  529 regions per the homepage: Austria (133), Italy (119), **Switzerland
  (SLF, 149)**, Germany/Bavaria (10), **France (Météo-France, 36)**, Norway
  (46), Slovenia (16), Slovakia (8), Czechia (2), Poland (3), Iceland (4),
  Spain/Val d'Aran (3). Earlier passes recorded ~17 regions and **no
  Switzerland or France** — the two providers where we are strongest; that
  is no longer true. The earlier list — the Austrian LWDs (Vorarlberg, Tirol,
  Salzburg, Steiermark, Kärnten, Ober-/Niederösterreich), Bavaria,
  Alto Adige/Südtirol, ARPA Veneto, Trentino, Slovenia, Slovakia, Czechia,
  Poland, Iceland, Norway (Varsom) — is kept for history.
- **Where it is stronger:**
  - **Push alerts** — notifications on high danger and on a new bulletin
    being issued mid-day. *(2026-09-05, SNOW-836 — read from the v6.3.0810
    release notes on the App Store listing, primary source)* the v6.3 push
    work covers **"danger levels & daily updates"**, not danger levels
    alone. That is a wider promise than this profile previously recorded,
    and closer to AvalancheClarity's new-bulletin alert. Relevant to
    SNOW-838, where the choice of trigger is the open design question.
  - **Weather-station map layer** (v6.3) — station data with interactive
    charts and filters, plus dynamic region borders.
  - **Field instruments** — a clinometer for slope measurement, and an
    aspect compass pairing slope aspect with the day's danger patterns.
  - **Weather** — MetGIS V2 mountain forecasts, with a "Professional"
    forecast tier as the paid upgrade.
  - **Offline** — bulletins sync when there is signal and are fully
    readable without it.
- **Where it is weaker:** no map-first entry point of the kind we lead
  with, no bulletin history or season view, no route handling, and no web
  surface at all. Ratings are thin enough that the App Store shows no
  aggregate.
- **Business model:** free app; "Professional Weather Forecast" at
  $3.99/month or $29.99/year. The bulletin itself is never paywalled.
  *(2026-09-05, SNOW-836)* **It also carries advertising** — the Google
  Play listing (`com.roomfour0four.android.avalanche`) is marked "Contains
  ads", which no pass had recorded. So the free tier is ad-supported, not
  purely a loss-leader for the weather upgrade.
- **Reception:** *(2026-09-05)* no aggregate rating on either store
  despite 100K+ Play downloads — the thinness this profile already
  suspected, now confirmed on both. Play shows no rating at all; the
  Austrian App Store shows 8 ratings at 4.1.
- **Read:** the product to watch. Its design principle — *as simple and
  reliable to operate as a transceiver* — is the same instinct behind our own
  restraint, though we reach it differently: simplicity of *operation*, over a
  bulletin we still render in full.

## Whympr

- **What it is:** an all-in-one mountain trip-planning app (iOS/Android +
  web), born in Chamonix. Hiking, ski touring, mountaineering, climbing,
  trail running, snowshoeing.
- **Checked:** 2026-08-19 — <https://get.whympr.com/en>, App Store listing
  (v2.38.1, 4.4★). **Re-scanned 2026-08-19** (routine competitor scan) via
  web search — <https://get.whympr.com/en/blog-articles/trail-difficulty-ratings-for-every-hiking-path-all-on-one-map>
  (direct fetch blocked by this session's network policy). **Re-scanned
  2026-08-23** (routine competitor scan) via web search (Tracxn, PitchBook,
  Crunchbase, Dealroom) — total raised remains $443K (BigBooster, HUB612,
  SKEMA Entrepreneurs, Sowefund), ~18 employees; no new funding round, team
  move, or product feature surfaced this pass. **Re-scanned again
  2026-08-30** (routine competitor scan) via web search — no new funding
  round or major feature found (still ~18 employees, $443K total raised).
  Surfaced two pre-existing details not previously recorded here: a free,
  no-login community field-reporting feature (reports auto-expire after 90
  days unless corroborated by another user) and confirmation that
  geolocated bulletin coverage already spans FR/CH/IT/AT/ES/AD/US/CA/
  Scotland (folded into the community bullet below). Direct fetch of
  get.whympr.com and Tracxn still blocked by this session's network policy.
  **Re-scanned again 2026-09-06** (routine competitor scan) via web search —
  no new funding round, employee-count change or feature news found; total
  raised ($443K) and headcount (~18) are unchanged from the 08-23/08-30
  figures. Direct fetch of get.whympr.com and Tracxn still blocked by this
  session's network policy. **Re-scanned again 2026-09-13** (routine
  competitor scan) — **`get.whympr.com` is now reachable by direct fetch**
  (first primary-source confirmation for this profile), surfacing one
  genuine product update: a new **Web App** — "the new tool to prepare your
  routes from your computer," a desktop planning surface with 70 map
  layers, route drawing, waypoint marking and GPX export, distinct from the
  mobile app. The homepage also now states **15 topographic map layers**
  (IGN, SwissTopo, USGS named), up from the 11 recorded below — both added
  to "Where it is stronger". Tracxn remains blocked; no funding or
  employee-count change found this pass. **Re-scanned again 2026-09-20**
  (routine competitor scan) — a direct fetch of `get.whympr.com/en/blog`
  surfaced two September 2026 posts: a **single bundled subscription for
  Italian Alps maps** (15 Sep, a business-model move — pay once for the
  whole Italian topo set rather than à la carte) and an editorial piece on
  whether to trust AI for outdoor trip planning (8 Sep — commentary, not a
  shipped feature). The same blog listing also surfaced several previously
  unrecorded but apparently standing features: a hazard-reporting tool (log
  and check hazards/obstacles before an outing), an activity-feed filter by
  activity type, and a GPS-tracking lock-screen widget — added to "Where it
  is stronger" below. No funding or employee-count change found this pass;
  Tracxn remains blocked.
  **Re-scanned again 2026-09-27** (routine competitor scan) — a direct fetch
  of `get.whympr.com/en/blog` succeeded again; the only September post
  remains the 8 Sep AI-trust editorial already recorded, no further posts
  this pass. No new funding round or employee-count change found; total
  raised ($443K) and headcount (~18) unchanged. No material change since
  2026-09-20.
  **Re-scanned again 2026-10-04** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog` surfaced two late-September posts: **Digital
  Topos** (29 Sep, professionally-written "Topo Pro" tips for touring,
  climbing, mountaineering and hiking) and a **real-time, collaborative
  hunting-zone layer** (28 Sep, French) — plus a drinking-water-sources
  layer and 100+ UK hiking routes across 10 regions. Search results also
  surfaced funding detail that conflicts with the $443K recorded above:
  Dealroom lists €500K (Sowefund, Jan 2020) and €2.2M (Dec 2022), and
  PitchBook/Tracxn record an acquisition of Vamos Guide (31 May 2023);
  headcount is 18 as of 31 Mar 2026. The $443K figure is probably stale
  (treat Tracxn's total as unreliable until a primary source is read).
  **Re-scanned again 2026-10-11** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog` surfaced a genuine product update: **"Whympr 3.0 :
  a brand new design"** (9 Oct 2026), a full app redesign billed as easier to
  use, easier to read and smoother (no feature detail published). The 28/29
  Sep posts already recorded are unchanged. No funding or headcount news.
  **Re-scanned again 2026-10-18** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog`: one new post since 3.0, 12 Oct "Jotunheimen"
  (a Norway hiking trip report, editorial, not a feature). No team or funding
  announcements; search again returned only the stale funding figures
  (€440K crowdfunding 2019–20; €2.2M seed Dec 2022 per Bouncewatch).
  **Re-scanned again 2026-10-25** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog`: no post newer than 12 Oct, so 3.0 (9 Oct) remains
  the latest product news; the earlier 15 Sep Italian-Alps bundle, 28/29 Sep
  hunting-zone and Topo Pro posts and 21 Jul "100+ UK routes" post are
  unchanged. No team or partnership news. Funding sources still disagree
  (VCBacked $2.3M total, BounceWatch $2.64M, Caplight $6.02M incl. Bpifrance
  debt; none dated 2026) — no new round found; treat totals as unreliable.
  **Re-scanned again 2026-11-01** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog`: one new post, 27 Oct "FAT NEWS : The FATMAP app
  has shut down" — editorial/marketing aimed at ex-FATMAP users (FATMAP shut
  1 Oct 2024), not a Whympr feature; 3.0 (9 Oct) remains the latest product
  news. No team, funding or partnership news; Caplight/VCBacked/CB Insights
  figures still disagree and none is dated 2026.
  **Re-scanned again 2026-11-08** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog`: no post newer than 27 Oct (FATMAP shutdown
  editorial); search returned only the stale funding aggregators. No product,
  team or partnership news.
  **Re-scanned again 2026-11-15** (routine competitor scan) — direct fetch of
  `get.whympr.com/en/blog`: still no post newer than 27 Oct; 3.0 (9 Oct)
  remains the latest product news. A news search returned nothing about
  Whympr. No product, team, funding or partnership news.
  **Re-scanned again 2026-11-22** (routine competitor scan) — direct fetch
  of `get.whympr.com/en/blog`: still no post newer than 27 Oct. No product,
  team, funding or partnership news.
  **Re-scanned again 2026-11-29** (routine competitor scan) — direct fetch
  of `get.whympr.com/en/blog`: still no post newer than 27 Oct; a news
  search found nothing. No product, team, funding or partnership news.
  **Re-scanned again 2026-12-06** (routine competitor scan) — first new
  blog post since 27 Oct: **"From the Alps to the Rockies: the HD winter
  satellite map is now available for 30 destinations"** (3 Dec). Winter
  imagery (up to 15 cm/pixel, ~5,500 km², six countries) now runs
  continuously from Les Contamines to Saas-Fee (Mont Blanc, Courmayeur,
  Verbier, Arolla, Zermatt) plus Belledonne, the Écrins, Barèges/Gavarnie,
  Tromsø, Colorado and Whistler; more ranges promised this winter. It is
  in Premium (€29.99/year) with the LiDAR 3D view, and the post frames the
  slope and aspect layers as a complement to the bulletin, "never" a
  substitute. The US App Store listing (primary source) shows **3.2 (~3
  Dec)**: 18 HD winter-satellite areas, **LiDAR 3D coverage expanded from
  6 to 32 countries**, and a list to jump to HD areas; 3.1.1 (6 Nov) was
  the Glass UI redesign. 4.4 from 34 ratings. No team, funding or
  partnership news.
  **Re-scanned again 2026-12-13** (routine competitor scan) —
  `get.whympr.com/en/blog` still heads with the 3 Dec winter-satellite
  post; the US App Store listing (primary source) still ends at **3.2 (2
  Dec)**, 4.4 from 34 ratings. A news search found nothing. No team,
  funding or partnership news.
  **Re-scanned again 2026-12-20** — the App Store shows **3.2.1 (~15
  Dec)** with 3.2's notes unchanged (HD winter satellite, LiDAR 3D in 32
  countries). The blog adds an explainer on winter satellite imagery (18
  Dec). Nothing avalanche-related; no team or funding news.
  **Re-scanned again 2026-12-27** — no change: still 3.2.1 (14 Dec), no new
  blog post since 18 Dec, no team or funding news.
- **Overlap with Snowdesk:** the avalanche bulletin is *one tab* of a
  planning app. Geolocated bulletins for FR, CH, IT, AT, AD, ES, US, CA
  and Scotland — broader country coverage than our three providers, but
  presented as a pass-through of the official product rather than a
  normalised, re-rendered one.
- **Where it is stronger:**
  - **Route corpus** — 100,000+ routes and POIs from Skitour, Camptocamp
    and tourism offices, filterable by activity, difficulty and ascent,
    with paid "Pro Topo" guidebook routes on top.
  - **Terrain layers** — slope-gradient shading across European regions,
    plus nature-conservation zones and livestock-guardian-dog (*patou*)
    locations. (June 2026) two new **hiking trail-difficulty layers**
    ("Hiking – trails"), colour-coding every mapped trail worldwide by
    difficulty, with an explicit caveat that a rating can shift a full
    grade with season or weather — the same "don't let the layer replace
    judgement" framing our own disclaimer takes.
  - **Maps** — national topo maps (IGN France, SwissTopo, Fraternali; now
    **15** per the site's own count, up from the 11 first recorded here —
    2026-09-13 scan), 3D/LiDAR terrain, 30 cm winter satellite imagery of
    the Mont Blanc massif, and (v2.38.1, Aug 2026) offline area downloads
    with a chosen map and layer set.
  - **Web App** *(2026-09-13 scan)* — a desktop companion to the mobile app
    for preparing routes from a computer: 70 map layers, route drawing,
    waypoint marking and GPX export. A second distribution surface we have
    no equivalent of — our own routes app is upload-only, with no in-browser
    route-drawing tool.
  - **Weather** — Meteoblue partnership; freezing level, sunshine hours,
    past conditions. 23,000+ webcams.
  - **Community** — trip reports carrying current conditions, an activity
    wall of the last ten days of outings, GPS tracking and a logbook.
    *(2026-08-30 scan update)* field reports are free to post without a
    login or subscription, and auto-expire after 90 days unless
    corroborated by another user — a lightweight staleness/trust mechanic
    [Feature inspiration](#feature-inspiration) item 4 doesn't have yet.
    *(2026-09-20 scan update)* an activity-feed filter narrows that wall to
    the activities a user cares about, and a hazard-reporting tool lets
    someone log or check hazards/obstacles before heading out — a smaller,
    trail-condition cousin of our own `FieldObservation`.
  - **Hardware** — Apple Watch, Garmin and Suunto integrations.
    *(2026-09-20 scan update)* a GPS-tracking lock-screen widget surfaces
    key stats without opening the app.
  - **AR peak viewer.**
- **Where it is weaker:** the bulletin itself is a thin surface. No
  evidence of cross-provider normalisation, of bulletin history, or of
  anything that reads the bulletin *for* you. It is a planning app that
  displays a bulletin, not a bulletin product.
- **Business model:** Premium ($29.99/yr, $14.99/3 months) plus
  à-la-carte content — Pro Topos $1.99–$29.99, Italian maps $24.99, an
  "Outdoor Pack" $34.99. The free tier is real, but map downloads and the
  richer filters sit behind Premium.
- **Read:** the closest thing to a "do everything" incumbent in our
  geography. Not competing on bulletin quality — competing on being the
  only app you open before a tour.

## OpenSnow

- **What it is:** a snow-and-weather forecast platform (iOS/Android +
  web) by Cloudnine Weather, Inc. Forecast-led rather than bulletin-led:
  the question it answers is *where will it snow*, not *is it safe*.
- **Checked:** 2026-08-19 — search results and a third-party review;
  opensnow.com blocks automated fetches, so pricing below is second-hand
  and worth re-checking before it is quoted anywhere externally.
  **Re-scanned 2026-08-19** (routine competitor scan): OpenSnow published
  a 2026/27 El Niño winter preview forecast (per POWDER and Adventure
  Sports Network coverage) — a named-meteorologist seasonal outlook piece,
  consistent with the Daily Snow editorial thesis already recorded below;
  no funding, team or acquisition news found this pass. **Re-scanned
  2026-08-23** (routine competitor scan) via web search — found one genuine
  product update the 08-19 pass missed: OpenSnow shipped **PEAKS**, a new
  in-house forecast model, for the 2025/26 winter season, claimed (per
  OpenSnow's own marketing and app-store copy) to be up to 50% more accurate
  than prior sources in mountain terrain, and now powering every
  precipitation/temperature/wind forecast in the app — added to "Where it is
  stronger" below. App version 7.4.0 (30 Apr 2026) gates 11–15 day
  forecasts, the global storm map, super-res radar and severe-weather
  alerts behind Premium. No funding, team or acquisition news found this
  pass either. **Re-scanned again 2026-08-30** (routine competitor scan) via
  web search — app version remains 7.4.0, no newer release found. The only
  new item in the window is an annual **2026-27 winter forecast preview**
  (published 14 Aug 2026, El Niño outlook), routine Daily Snow seasonal
  editorial content rather than a product or business change, so not
  recorded as a separate finding. No funding, team or acquisition news this
  pass. **Re-scanned again 2026-09-06** (routine competitor scan) via web
  search — only routine Daily Snow weather content surfaced (an
  early-September Pacific Northwest storm, monsoon moisture over CO/NM);
  app version remains 7.4.0 and no product, funding or team news was found.
  opensnow.com still blocks automated fetches. **Re-scanned again 2026-09-13**
  (routine competitor scan) via web search — only the same 2026-27 winter
  forecast preview (published mid-August, El Niño outlook) surfaced; app
  version remains 7.4.0 and no product, funding or team news found this
  pass. opensnow.com still blocks automated fetches. **Re-scanned again
  2026-09-20** (routine competitor scan) via web search — only routine
  Daily Snow seasonal content surfaced (a fall weather outlook, early-
  September temperature patterns); no product, funding or team news found
  this pass. opensnow.com still blocks automated fetches.
  **Re-scanned again 2026-09-27** (routine competitor scan) — a direct fetch
  of `opensnow.com` succeeded for the first time across eight scan passes
  (blocked since 2026-08-19), reconfirming the Base ($49.99/yr, $89.99/yr
  family) and Premium ($99.99/yr, $179.99/yr family) tiers and the PEAKS
  model's "up to 50% more accurate in mountain terrain" claim, both already
  recorded below; beyond that, only routine fall-outlook editorial content.
  No product, funding or team news found this pass.
  **Re-scanned again 2026-10-25** (routine competitor scan) — web search
  only: nothing dated October; the latest items are the 13 Aug 2026-27 season
  forecast and summer monsoon/outlook editorial. No product, funding or team
  news.
  **Re-scanned again 2026-11-01** (routine competitor scan) — web search
  only. OpenSnow's own 14 Apr 2026 "2025-2026 new feature recap" lists
  forecast precipitation maps, current-location severe-weather alerts,
  **StormNet** (high-resolution lightning/hail/wind/tornado forecasts),
  **individual model views** (GFS, ECMWF, HRRR, ICON plus the OpenSnow blend)
  and **historical weather** on the My Location screen — a model-transparency
  and history move relevant to [Feature inspiration](#feature-inspiration)
  item 9. App version remains 7.4.0; no funding, team or acquisition news.
  **Re-scanned again 2026-11-08** (routine competitor scan) — **genuine
  product news.** OpenSnow's "2026-2027 winter release" post (dated 30 Oct
  2026; a search snippet showed 27 Oct) announces: **PEAKS 2.0** (the
  in-house forecast engine, now driving all forecasts for the next 15 days,
  Base + Premium); a **Webcam Map with live YouTube streams**; **shareable
  custom favourite lists**; a free **Slope Angle + Aspect** map overlay
  (terrain steepness and facing, pitched at avalanche and sun-exposure
  planning); a **Powder Finder map** comparing forecast, report or history
  snow totals across ski areas (Base + Premium); and **starred, reorderable
  favourite map overlays** (41 overlays). iOS and web only for now; Android
  "in development". No price change. The post's author is listed as COO, with
  features "created in-house by a small team". Feeds
  [Feature inspiration](#feature-inspiration) items 5, 6 and 14.
  **Re-scanned again 2026-11-15** (routine competitor scan) — direct fetch of
  the 2026-2027 winter release post confirms its date as **30 Oct 2026** and
  that the six features are still **iOS and web only**, Android "in
  development … available soon". No new company announcement since. One
  **team change** in our geography: the **Chamonix Daily Snow** — OpenSnow's
  Alps column — is now written by **Sergei Poljak**, a forecaster described
  as based in the French Alps (post of 11 Nov 2026), where search results
  for posts up to Mar 2026 carried Luke Stone's byline. The column itself
  is long-standing, not new; the change is a locally based author for the
  2026-27 season. Neither post mentions the Météo-France bulletin. No
  funding or acquisition news.
  **Re-scanned again 2026-11-22** (routine competitor scan) — direct fetch
  of `opensnow.com/news`: only editorial posts since the winter release
  ("The Art of Finding Best Snow Conditions" 8 Nov, "Snow Levels, Explained"
  ~12 Nov, "Perfect Powder, Explained" ~17 Nov). No Android release of the
  winter features announced yet. Sergei Poljak is still writing the Chamonix
  Daily Snow (13 and 16 Nov). No funding, team or acquisition news.
  **Re-scanned again 2026-11-29** (routine competitor scan) — direct fetch
  of `opensnow.com/news`: the winter-release feature posts (PEAKS 2.0,
  Webcam Map, shareable favourite lists, Slope Angle + Aspect, Powder
  Finder, favourite map overlays) are re-listed at the top as "2 days ago",
  but they are the 27 Oct release already recorded above, not new
  features. Daily Snow posts continue (Chamonix by Sergei Poljak, 13 and
  16 Nov). No funding, team or acquisition news.
  **Re-scanned again 2026-12-06** (routine competitor scan) — direct fetch
  of `opensnow.com/news`: the same 27 Oct winter-release posts still head
  the page; nothing newer. No funding, team or acquisition news.
  **Re-scanned again 2026-12-13** (routine competitor scan) — direct fetch
  of `opensnow.com/news`: the winter-release feature posts (PEAKS 2.0,
  Webcam Map, shareable lists, Slope Angle + Aspect, Powder Finder,
  Favourite Map Overlays) now show "3 days ago" — a re-dating by the
  listing, not new features; the newest editorial post is a Kalispell
  guide. No funding, team or acquisition news.
  **Re-scanned again 2026-12-20** — `opensnow.com/news` unchanged (same
  winter-release posts, Kalispell guide newest); search found no December
  feature. No funding, team or acquisition news.
  **Re-scanned again 2026-12-27** — no change on `opensnow.com/news`; no
  funding, team or acquisition news found.
- **Overlap with Snowdesk:** adjacent rather than direct. Its avalanche
  forecasts cover the US and Canada only, so it does not compete in the
  Alps today — but its *shape* is the most commercially proven in this
  list, and the parts worth copying are editorial, not geographic.
- **Where it is stronger:**
  - **PEAKS forecast model** *(new, 2026-08-23 scan)* — an in-house
    mountain-terrain forecast model, claimed up to 50% more accurate than
    prior sources, now powering every precipitation/temperature/wind
    forecast in the app. A reminder that forecast accuracy itself is a
    competable surface, not just presentation — relevant to our own
    Open-Meteo dependency in `apps/weather/`.
  - **Daily Snow** — a human-written daily forecast narrative per region,
    authored by named local meteorologists, for the US, Canada, Europe,
    Australia and New Zealand. This is the product's spine: people
    subscribe to a *writer*, not to a data feed.
  - **Threshold alerts** — "tell me when this resort is forecast to get
    more than N cm", rather than a fixed notification.
  - **Comparison UI** — side-by-side snow and weather across several
    mountains at once.
  - **History** — up to 10 days of past snowfall, snow line and weather
    per mountain.
  - **Layers** — 3D maps for snow depth, avalanche risk, air quality,
    wildfire smoke and fire perimeters; radar; 15-day hourly forecasts;
    offline resort trail maps.
  - **Year-round utility** — precipitation, wind and smoke forecasts keep
    the app installed through the summer.
- **Where it is weaker:** it is a weather product, and the avalanche layer
  is a bolt-on. No bulletin normalisation, no EAWS problem model, no
  European avalanche coverage. Reviewers note accuracy falls away beyond a
  short horizon and that the app is of limited use to anyone not chasing
  fresh snow.
- **Business model:** the aggressive one. A free tier including avalanche
  forecasts, then (2026) **Base $49.99/yr** (family $89.99) and
  **Premium $99.99/yr** (family $179.99) — a rise from the older
  All-Access tier at ~$29.99/yr, and evidence that a subscription in this
  category can carry a much higher price than the CHF 29 / $29.99
  benchmark the European products sit at.
- **Read:** proof that editorial voice and alerting, not raw data, are
  what people pay for.

## AvalancheClarity

**Promoted from "Not yet profiled" 2026-08-30** — after three consecutive
scans (2026-08-19, 2026-08-23, 2026-08-30) all corroborating the same
picture, and none able to shrink it back to a one-liner, this is a real
competitor, not a watch item.

- **What it is:** a free, AI-translation-first bulletin app plus an
  embeddable web widget, built by Simon Perry, a Tignes-based mountain
  guidebook author — a single-person or very small team, not an
  institution.
- **Checked:** 2026-08-19, 2026-08-23, 2026-08-30 — via web search
  (PlanetSKI, SnowBrains, snowheads.com, stylealtitude.com, the Google
  Play listing). **avalancheclarity.com and its Play Store listing have
  been blocked to direct fetch on all three passes** — this profile is
  search-corroborated across independent sources, not primary-verified.
  Treat coverage and pricing details below as provisional until a manual
  (non-automated) verification pass confirms them. **Re-scanned 2026-09-06**
  (routine competitor scan) — direct fetch of avalancheclarity.com (the
  homepage and `/en/about/`) succeeded for the first time in four passes.
  It confirms the free, no-paywall shape, the AI-translation disclaimer
  ("translations and explanations are generated by AI and may contain
  inaccuracies"), the author's own account of starting the project after
  an injury stopped him skiing, and names Météo-France and SLF as the two
  bulletins translated directly, with others as pass-through links — all
  consistent with the picture below. It did not reach the per-country
  breakdown (all 36 French massifs, all 134 SLF micro-regions) PlanetSKI
  reported, because that wasn't the page fetched — so this profile is now
  **partially** primary-verified: the top-level shape is confirmed
  first-hand, the detailed coverage table below is still PlanetSKI-sourced.
  The Play Store listing remains blocked. **Re-scanned again 2026-09-13**
  (routine competitor scan) — a direct fetch of `avalancheclarity.com/en/about/`
  succeeded again, confirming (in the site's own words) coverage of
  "France, Switzerland, Italy, Austria, Norway, or anywhere else in the
  Alps," the single-person team (Simon, a Tignes/Val d'Isère guidebook
  author), and the injury-prompted origin story — all consistent with, not
  a change from, the picture already recorded. No pricing, roadmap or
  business-model detail found on the page. The Play Store listing remains
  blocked.
- **Shape:** an app plus an embeddable widget (launched 30 March 2026 —
  one line of code, accepts GPS coordinates, region codes, or a
  multi-point touring route) that AI-translates and plain-language
  explains the *official* bulletin for a region, and pushes a
  notification the moment a new bulletin or revision is published for a
  subscribed region ([Feature inspiration](#feature-inspiration) item 1 —
  already shipped, here).
- **Coverage:** as of PlanetSKI's 5 Apr 2026 report, every avalanche
  bulletin area in Europe, 14 countries. Translation depth is uneven:
  **France** gets full AI translation across all 36 massifs (12 fully
  translated, the rest shown in original French with interactive weather
  charts); **Switzerland** gets the same full-depth treatment — all 134
  SLF micro-regions, in eight languages — i.e. it already covers our SLF
  provider end-to-end. Austria, Italy, Germany, Norway, Sweden, Spain,
  Andorra, Slovenia, Slovakia, Czechia, Finland and Scotland get
  tap-through map links to the official bulletin only (pass-through, not
  translated) — which includes our ALBINA (AT/IT) territory, so our
  Météo-France and SLF coverage is where it actually threatens us; our
  ALBINA coverage is not yet matched.
- **Also ships:** a searchable index of **1,100 European ski resorts**,
  and a per-user "watchlist" spanning France/Switzerland/Italy bulletins
  in one place.
- **Overlap with Snowdesk:** direct, and the widest of anything in this
  list — it is the first competitor found doing cross-provider
  normalisation across all three of our providers' geographies, the idea
  this document called our "unclaimed differentiator"
  ([Feature inspiration](#feature-inspiration) item 2). The gap that
  remains is depth, not breadth: it consolidates *access* to bulletins
  rather than rendering them in one normalised model the way our
  CAAML-based render model does, and its non-SLF/non-Météo-France
  coverage is pass-through links, not a rendered page.
- **Where it is stronger:** push alerts on new/revised bulletins (nobody
  else profiled here ships this), an embeddable widget as a distribution
  channel we have no answer to, and AI translation depth for CH and FR
  specifically.
- **Where it is weaker:** thin outside CH/FR (link-only for our ALBINA
  territory), no terrain/route tooling, no evidence of institutional
  backing or a sustainable business model, and — three scans running —
  still not primary-verified against its own site.
- **Business model:** free in every source found; no paywall or pricing
  page has turned up in three passes. *(2026-09-05, SNOW-836 — CONFIRMED
  from both store listings, the first primary source on this product)*
  free with **no in-app purchases on either store**, which makes it the
  only profiled competitor here without them. Every other app in this list
  is free to install and monetises inside.
- **Coverage — qualify this by platform.** *(2026-09-05)* the two store
  listings do not agree, and the difference matters. **iOS** describes
  bulletins "from across Europe... in 8 languages" and names Switzerland,
  supporting the picture above. **Android** (updated 17 Jul 2026)
  describes only "AI-translated avalanche bulletins for French Alpine
  massifs", in English and French, with **100+ downloads**. The
  pan-European product appears to be iOS-first; the Android app is a
  France-only subset. The 14-country / 134-micro-region claim above still
  rests on the April 2026 press coverage, not on anything either listing
  says. Hold the download count next to this profile's "a real competitor,
  not a watch item" read — that judgement came from press, not usage.
  **Re-scanned again 2026-09-20** (routine competitor scan) — a direct
  fetch of `avalancheclarity.com/en/about/` succeeded again, reconfirming
  (in the site's own words) the France/Switzerland/Italy/Austria/Norway
  coverage, the single-person team, the AI-translation disclaimer, and that
  Simon invites "requests for new bulletin languages" through direct
  contact rather than a published roadmap. No pricing, funding or business
  news surfaced this pass; no material change since 2026-09-13.
  **Re-scanned again 2026-09-27** (routine competitor scan) — a direct fetch
  of `avalancheclarity.com/en/about/` succeeded again, reconfirming the same
  coverage, team and disclaimer. A separate search surfaced the widget's
  intended audience in the operator's own words for the first time — "ski
  resorts, mountain guide services, chalet companies" can embed it with two
  lines of HTML — sharpening, not changing, the distribution-channel point
  already made below. No pricing, funding or business news surfaced this
  pass; no material change since 2026-09-20.
  **Re-scanned again 2026-10-04** (routine competitor scan) — search results
  add two details: translation languages are English, German, Dutch, Italian,
  Swedish, Danish and Polish, and the app advertises **no tracking, analytics,
  ads or account** — a privacy posture worth weighing against our own
  PostHog/account flows. No pricing, funding or coverage change.
  **Re-scanned again 2026-10-11** (routine competitor scan) — search only: an
  app-store aggregator lists iOS v1.2.6 (first release 23 Mar 2026) and
  14 countries / 8 languages; no new release, pricing or funding news.
  **Re-scanned again 2026-10-25** (routine competitor scan) — search only:
  appshunter.io lists **v1.2.6 released 21 Jul 2026** ("support for French
  bulletins without a reading guide; rendering fixes to the Swiss
  bulletins"); no newer release, pricing, funding or team news. Still a
  one-person, free, pass-through-outside-CH/FR product.
  **Re-scanned again 2026-11-01** (routine competitor scan) — direct fetch of
  `avalancheclarity.com/en/about/`: coverage (FR, CH, IT, AT, NO, "anywhere
  else in the Alps"), Météo-France and SLF named as translated sources,
  eight languages, push and revision alerts and embeddable widgets all
  unchanged; no pricing, roadmap or new-source announcement. No material
  change.
  **Re-scanned again 2026-11-08** (routine competitor scan) — search only:
  the App Store listing, appshunter.io and PlanetSKI/SnowBrains coverage are
  unchanged (v1.2.6, 14 countries, push on new bulletins, offline caching,
  no ads or account). No new release, pricing or team news.
  **Re-scanned again 2026-11-15** (routine competitor scan) — **product
  news.** The App Store listing (primary source) shows **v1.2.12**, released
  about 12 Nov 2026: if an area's bulletin is not in the reader's language,
  they can **request it**; a request "usually takes about 30 minutes", and
  the app **notifies them when the translated bulletin is ready**.
  Translation on demand, not up front. The listing now itemises coverage as
  all 36 Météo-France massifs (12 fully AI-translated, 24 in the original
  French with interactive charts), all 134 SLF micro-regions in the four
  official languages plus AI-translated Dutch, Swedish, Danish and Polish,
  and links to bulletins in 12 more countries. Still free, no in-app
  purchases, too few ratings to show. `avalancheclarity.com/en/` reconfirms
  map, place-name and GPS search, resort lookup, an embeddable widget and a
  glossary. No team or funding news.
  **Re-scanned again 2026-11-22** (routine competitor scan) — the App Store
  listing still shows **v1.2.12 (11 Nov)** as the latest; still free, no
  in-app purchases. `avalancheclarity.com` only redirected to `/en/`. No
  product, team or funding news.
  **Re-scanned again 2026-11-29** (routine competitor scan) — the App Store
  listing still shows **v1.2.12 (11 Nov)**; free, no in-app purchases,
  coverage unchanged. No product, team or funding news.
  **Re-scanned again 2026-12-06** (routine competitor scan) — the App Store
  listing (primary source) shows two releases this week:
  - **1.2.17 (~2 Dec):** **"Ask for your language"** — the user requests a
    translation of a bulletin and is **notified when it is ready**; Swiss
    danger and problem names in the user's language; **elevation limits**;
    offline icons; corrected Polish and Swedish danger labels;
  - **1.2.18 (~4 Dec):** map search shows **avalanche areas and resorts as
    you type**; OpenStreetMap credit.
  Coverage now stated as all 36 Météo-France massifs (12 fully
  AI-translated, 24 in French with interactive charts), all SLF
  micro-regions (listed as 134) and in-app access to 14 countries. Still
  free, no in-app purchases. No team or funding news.
  **Re-scanned again 2026-12-13** (routine competitor scan) — the App
  Store listing (primary source) still ends at **1.2.18 (3 Dec)**; the
  listing gives 1.2.17 as 1 Dec and says a requested translation usually
  takes **about 30 minutes**. No team or funding news.
  **Re-scanned again 2026-12-20** — the App Store shows **1.2.19 (~18
  Dec)**: bulletin text can now be selected and copied. Minor; no team or
  funding news.
  **Re-scanned again 2026-12-27** — no change: still 1.2.19 (18 Dec); no
  team or funding news. See also **AvaRisk** under
  [Not yet profiled](#not-yet-profiled), whose description is close to this
  product's; no link between the two is established.
- **Read:** the clearest evidence yet that cross-provider consolidation is
  a race, not a moat — a single guidebook author shipped a rough version
  of our core differentiator before we did. Our answer has to be depth (a
  real render model, not a translated pass-through) and the ALBINA gap it
  hasn't closed, not breadth.

## Skitourenguru & Yéti

**Promoted from "Not yet profiled" 2026-08-30** — the doc's own plan was
to profile Skitourenguru first and note Yéti alongside it once checked
the way the four originally-profiled products were; three scans
(2026-08-19, 2026-08-23, 2026-08-30) have now done that.

- **What it is:** two funded-together sibling products rating individual
  ski tours by avalanche risk **daily**, by combining the official
  bulletin with terrain analysis over a route database —
  **Skitourenguru** (Günter Schmudlach, Switzerland) covers the Alps
  generally; **Yéti** (Petzl Foundation-backed) is the newer,
  France-only sibling pairing the Météo-France bulletin with DTM terrain
  analysis. This is [Feature inspiration](#feature-inspiration) item 2
  (route ↔ bulletin coupling) as a shipped product — the most directly
  threatening idea in this whole list, because it is not hypothetical.
- **Checked:** 2026-08-19, 2026-08-23, 2026-08-30, 2026-09-06 — via web
  search (theuiaa.org and its tutorial PDF, fondation.petzl.com,
  outdooractive.com, info.skitourenguru.ch, corporate.outdooractive.com,
  github.com/skitourenguru). destinet.de blocked to direct fetch on prior
  passes; other sources reached directly on those passes. **2026-09-06
  re-scan** (routine competitor scan, web search only — no direct fetch
  attempted this pass): no change to the core picture beyond the licensing
  item below; the Petzl tutorial series and Outdooractive licensing already
  recorded remain current. **2026-09-13 re-scan** (routine competitor scan,
  web search only) — no material change: the 13,000-tour database (4,600 in
  the French Alps), the Pyrenees expansion, the Petzl tutorial series and
  the pending CC BY-ND 4.0 licence switch all remain as already recorded
  below; no new funding, team or product news found this pass.
  **Re-scanned again 2026-09-20** (routine competitor scan, web search
  only) — no material change: the 13,000-tour database, the Pyrenees
  expansion, the Outdooractive ATHM licensing and the pending CC BY-ND 4.0
  switch all remain as already recorded below; no new funding, team or
  product news found this pass.
  **Re-scanned again 2026-09-27** (routine competitor scan, web search only)
  — no material change: the 13,000-tour database, the Pyrenees expansion and
  the pending 15 Oct 2026 CC BY-ND 4.0 licence switch all remain as already
  recorded below; no new funding, team or product news found this pass.
  **Re-scanned again 2026-10-18** (routine competitor scan) — the licence
  switch date (15 Oct 2026) has now passed, but **it could not be confirmed**:
  searches found no source stating CC BY-ND 4.0 for the route database (only
  an EnviDat/opendata.swiss subset of Skitourenguru GPS-track points marked
  "open use, cite source"), and `info.skitourenguru.ch` did not resolve (DNS
  `ENOTFOUND`, not a policy block). Treat the flip as unverified; check
  skitourenguru.com's licence footer by hand. Press/workshop figures for
  the route count vary (about 10,000 in Jan 2026, 12,000 in a June 2026 CAS
  workshop document vs. the 13,000 recorded here).
  **Re-scanned again 2026-10-25** (routine competitor scan) — search only:
  the CC BY-ND 4.0 flip is **still unconfirmed** (no source states a licence
  change). New corroboration of credibility: a DAV (German Alpine Club)
  field study, supported by the BFU, found Skitourenguru reliable for choosing
  a safe tour while stressing on-site assessment still matters; the DAV names
  the **SLABS** algorithm and says users can plan, upload or draw their own
  routes and have them rated. SAC cooperates on Swiss route updates. A UIAA
  "2026 Skitourenguru tutorials" PDF is also listed. No funding or team news.
  **Re-scanned again 2026-11-01** (routine competitor scan) — search only:
  nothing newer than the 2020 Petzl announcement surfaced; the CC BY-ND 4.0
  flip is still unconfirmed. No funding, team or product news.
  **Re-scanned again 2026-11-08** (routine competitor scan) — search only:
  only the Petzl/UIAA tutorial and 2020 launch items surfaced (13,000 tours,
  4,600 French Alps, 500 Pyrenees planned); the licence flip remains
  unconfirmed. No funding, team or product news.
  **Re-scanned again 2026-11-15** (routine competitor scan) — a direct fetch
  of `www.skitourenguru.ch` failed DNS (`ENOTFOUND`, outside the allowed
  domains; now requested in
  [environment-network-allowlist.md](environment-network-allowlist.md)).
  English and German searches surfaced only the 2026 UIAA tutorial PDF
  already known. The licence flip remains unconfirmed. No funding, team or
  product news.
  **Re-scanned again 2026-11-22** (routine competitor scan) —
  `www.skitourenguru.ch` still fails DNS (already requested 2026-11-15). A
  funding search surfaced only the 2026 UIAA tutorial PDF again. No
  product, team or funding news. Note the new
  [topo^alpin](#topoalpin) entrant, which rates a GPX route against
  the bulletin across the Alps, the same job as Skitourenguru.
  **Re-scanned again 2026-11-29** (routine competitor scan) —
  `www.skitourenguru.ch` not retried (DNS-blocked, already requested). A
  German-language search surfaced only standing material (DAV "reality
  check" article, BFU study confirming the tool's benefit, Canton Fribourg
  page). No product, team or funding news.
  **Re-scanned again 2026-12-06** (routine competitor scan) — search only
  (`skitourenguru.ch` still DNS-blocked, already requested): the same DAV
  and Canton Fribourg pages and the Feb 2026 study coverage. No product,
  team or funding news.
  **Re-scanned again 2026-12-13** (routine competitor scan) — search only
  (`skitourenguru.ch` still DNS-blocked, already requested): a
  German-language search for the 2026/27 season and an English search
  surfaced only the Petzl Foundation page (€336,000 for 2016–2026, already
  recorded in substance). No product, team or funding news.
  **Re-scanned again 2026-12-20** — search only: a German search for
  December 2026 found only a Feb 2026 save.ch piece on the study comparing
  its ratings with mountain guides'. It appears on Skida's partners page
  (see [Skida](#skida-alpine-adventures)). No product, team or funding
  news.
  **Re-scanned again 2026-12-27** — search only (`info.skitourenguru.ch`
  is blocked). A December 2026 buycycle.com comparison says a **mobile app is
  announced for winter 2026/27**; no primary source found, so unconfirmed.
  Its ATHM terrain method keeps spreading: [PeakVisor](#peakvisor) now ships
  an ATHM layer.
- **2026-08-19 finding:** Petzl Foundation funding made both **free to
  all users** (previously gated). The combined route database is now
  ~13,000 tours across the Alps (~4,600 in the French Alps alone), with
  ~500 more planned for the Pyrenees during 2026, and a Petzl-produced
  tutorial video series is rolling out explaining how bulletin + terrain
  data combine.
- **2026-08-30 finding:** Skitourenguru's own terrain-hazard methodology
  (**ATHM**) is licensed into **Outdooractive** as a map layer — the
  scoring is no longer confined to a standalone app; it is becoming an
  ingredient other tour portals license, which is a stronger signal than
  a single app succeeding on its own.
- **2026-09-06 finding:** Skitourenguru's own route database — currently
  privately licensed — is scheduled to switch to **CC BY-ND 4.0 on 15
  October 2026** (per info.skitourenguru.ch), across the Alpine regions it
  holds data for. An openly-licensed route corpus lowers the barrier for
  anyone — including us — building [Feature inspiration](#feature-inspiration)
  item 2 without digitising 13,000 tours from scratch; worth revisiting
  once the licence actually flips.
- **Overlap with Snowdesk:** direct — this *is* our own
  [Feature inspiration](#feature-inspiration) item 2, already shipped,
  now shipped twice, and now also licensed into a third product
  (Outdooractive). The gap that remains is the same one AvalancheClarity
  leaves open: neither Skitourenguru nor Yéti unifies CH + FR + AT + IT
  in one render model — Skitourenguru is Alps-general but CH-rooted,
  Yéti is France-only. Nobody has combined route-vs-bulletin scoring
  *across* all three of our providers yet.
- **Where it is stronger:** the core idea itself, live and free, with a
  13,000-tour database and now third-party licensing (Outdooractive) as
  proof the methodology travels.
- **Where it is weaker:** no single product covers our whole geography;
  sustainability rests on foundation funding rather than a subscription
  or institutional backing, which is a different risk profile than
  WhiteRisk's or SnowSafe's; UI/UX polish is unverified from search
  sources alone.
- **Business model:** free to all users since Petzl Foundation funding
  (previously gated) — no consumer paywall found.
- **Read:** proof that "rate this specific tour today" is a provably
  wanted feature, not a speculative one — and that if we ever build our
  own version, cross-provider coverage is the only differentiation left
  on the table.

---

## Outmap

**Added 2026-11-17** (Hugo's call, from a manual review, not a routine
scan). Profiled straight away rather than parked in
[Not yet profiled](#not-yet-profiled), because it is the product most
plainly aimed at the users [FATMAP](#not-yet-profiled) left behind, and
it carries avalanche bulletins as a map layer.

- **What it is:** a mountain mapping app for backcountry skiing and
  hiking ("the ultimate mountain toolkit"), by Outmap Technologies Inc.
  No founders or headquarters are named on the site. The footer says
  "Made with love" in Canada, the US, the EU, Japan and Australia, with
  copyright from 2021. It is a 1% for the Planet member.
- **Checked:** 2026-11-17, by direct fetch of `outmap.pro` and
  `outmap.pro/compare/alternative-to-fatmap` (primary-verified, both
  reachable). Store listings were not checked.
- **Platforms:** iOS, Android and web (`outmap.pro/maps`). Routes,
  plans and waypoints sync between the web planner and the phone.
- **Features:** 3D terrain with a winter mode, several high-resolution
  satellite sources, adaptive terrain (topo ↔ satellite), custom terrain
  layers, offline maps, GPX import and export, and shareable lists,
  plans, routes and itineraries. Overlays for sun and shade, active
  fires, backroad status, land ownership and heatmaps.
- **Avalanche:** the FATMAP comparison page claims "Avalanche bulletins
  and local area closures, with avalanche specific terrain overlays",
  alongside slope and aspect terrain analysis. It names **no bulletin
  providers or regions**, so whether it covers SLF, ALBINA or
  Météo-France is unknown. The homepage does not mention avalanche
  data at all. The site frames maps as "planning aids" to use with
  avalanche education and judgement.
- **Pricing:** free Basic tier (basemap, waypoints, key navigation
  layers, 3D). **Pro** is US$4.99/month billed annually or $7.99
  monthly, with a 7-day trial. Pro adds offline maps, GPX, multi-source
  satellite imagery and custom terrain layers.
- **Positioning:** markets itself directly as the FATMAP successor. It
  cites FATMAP's shutdown on 1 October 2024, and says FATMAP features
  never reached Strava. Skida's homepage makes the same pitch
  ("fills the void after Fatmap"), so two products are now competing
  for that audience.
- **Overlap with Snowdesk:** partial. The bulletin is a layer on a
  terrain map, with no danger trend, problem breakdown or plain-language
  reading, which is the part Snowdesk does. It is closer to a **partner
  or channel** than a rival: a map app with a bulletin layer and no
  interpretation is a natural place to link to or embed a Snowdesk
  reading.
- **Watch for:** which bulletin providers it names, a European push (its
  overlays such as fires, backroads and land ownership are
  North-America-shaped), and any danger-level or trend feature, which
  would make it a direct competitor.
- **2026-11-22 scan — the European push has started.** The App Store
  listing (primary source) shows **v5.18.0 (31 Oct 2026)**, headed
  "Expanded avalanche forecasts": new regions in **Switzerland, France,
  Austria, Italy and Germany** (plus Norway, Sweden, Spain, the UK and New
  Zealand), each with **danger ratings and avalanche-problem
  information** and weather details. v5.17.0 (27 Oct) puts "weather and
  available avalanche bulletins directly" in its Explore view and adds
  route flyovers and GeoJSON import; 5.18.0 adds KML/KMZ import and
  deep-link sharing. That is two of the three "watch for" triggers:
  coverage of all three of our providers' countries, and problem-level
  content rather than a bare layer. Providers are still not named and
  there is still no trend feature. `outmap.pro` now fails DNS from a cloud
  session (it was fetched on 11-17 from elsewhere); requested in
  [environment-network-allowlist.md](environment-network-allowlist.md).
- **2026-11-29 scan:** no change. The US App Store listing (primary
  source) still ends at **v5.18.0 (31 Oct)**; Pro subscriptions listed at
  $7.99, $47.99 and $59.99 (periods not shown), 4.3 from 48 ratings.
  Providers still unnamed, still no trend feature. No team or funding news.
- **2026-12-06 scan:** no change. The US App Store listing (primary
  source) still ends at **v5.18.0 (31 Oct)**; 4.3 from 48 ratings. No
  team or funding news.
- **2026-12-13 scan:** first releases since 31 Oct. The US App Store
  listing (primary source) shows **v5.19.0 (~8 Dec)** and **v5.19.2 (~10
  Dec)**, with the same notes:
  - **community routes and conditions** — users post routes, photos and
    conditions reports to a community map, discuss them and update their
    own reports;
  - **guidebooks on the map**, previewable before unlocking, with
    chapters, route lists and author details;
  - an **Accumulated Precipitation layer** comparing recent and forecast
    rain and snow, with the freezing level at the cursor;
  - **nearby places** with weather and avalanche shortcuts for the map
    centre.
  Still 4.3 from 48 ratings; providers still unnamed; still no trend
  feature. No team or funding news. What it changes: Outmap now pairs its
  avalanche layer with user conditions reports and recent snowfall — the
  same "is the forecast still true on the ground" loop as
  [Feature inspiration](#feature-inspiration) items 4 and 7.
- **2026-12-20 scan:** no change. The App Store listing (primary source)
  still ends at **5.19.2 (9 Dec)**; no news found. *(Filed under topo^alpin
  by mistake; moved here 2026-12-27.)*
- **2026-12-27 scan:** no new release (still 5.19.2). The listing's name is
  now "Outmap: Backcountry Ski Maps". No team or funding news.

## topo^alpin

**Promoted from "Not yet profiled" 2026-11-29.** The 2026-11-22 pass
recommended promotion; this pass re-checked it against its own App Store
listing (primary source), the way the other profiles were checked, and it
has kept shipping. It is the most complete free version of the
route↔bulletin job in our territory, so a one-liner undersold it.

- **What it is:** "topo^alpin: Weather & Ski Tour", a free iPhone app
  (iOS/iPadOS 17.4+, 13 MB) for planning alpine tours, by one developer,
  **Timo Braun**. Account optional (since 8.0), no ads, no in-app purchases. Languages:
  English, French, German and Italian. Not enough ratings to show a score.
- **Checked:** 2026-11-22 and 2026-11-29, against the App Store listing
  (`apps.apple.com/app/id6760226028`). The only link on the listing is
  `topoalpin.app/en/privacy`; `topoalpin.app` fails DNS from a cloud
  session (requested in
  [environment-network-allowlist.md](environment-network-allowlist.md)),
  so the published method papers have not been read.
- **Avalanche:** the danger levels of **every warning service in the Alps
  on one map**, each with its region's bulletin (services not named).
  **Push notifications when a new bulletin is issued, around 5 pm and in
  the morning.** *New in v5.11.0 (~28 Nov):* bulletins not published in
  the user's language are **translated by the app and marked as
  translations**.
- **Tour-Check:** overlays a route (the app's own tours, an imported GPX
  or one drawn in the app) on terrain and the current bulletin, and
  colours the map line and the elevation profile by risk, rated with the
  published **SLABS** model, marking key sections. The profile can
  instead be coloured by slope angle or terrain class. A fallback danger
  level can be set when no bulletin is out.
- **Terrain:** **ATES** exposure rating from the published **AutoATES v2**
  method as one dataset for the whole Alps; an experimental **"ATM" AI
  avalanche model** showing release areas and runout on a 5 m grid
  ("developed with generative AI"; terrain only, conditions come from the
  bulletin); 5 m slope angle; wildlife and herd-protection zones.
- **Tours and maps:** 13,000+ ski tours across CH, FR, AT with South Tyrol
  and Bavaria, plus SAC snowshoe routes; official topo maps of CH, AT,
  Bavaria, FR and SI joined across borders, an own Alps-wide basemap,
  aerial imagery and 3D relief; 5,400+ huts; offline areas including
  terrain layers; live navigation, slope meter, compass and an offline
  emergency-location screen.
- **Weather:** a weighted ensemble of six models (48 h detail, 10 days
  overview), corrected to the user's elevation; thunderstorm risk, summit
  wind, cloud layers, sun times, official warnings; 1,400+ stations in six
  countries.
- **Cadence:** v1.3.2 (19 Mar 2026) to v5.9.2 (13 Nov) and **v5.11.0
  (~28 Nov)** — 25+ releases this year, roughly weekly.
- **2026-12-06 scan:** two more releases on the App Store listing
  (primary source). **v5.12.0 (~30 Nov): "Tour-Check 4.0", a complete
  redesign** of the route rating (no detail in the notes). **v5.17.2 (~6
  Dec):** ski tours **mark the sections that must be walked**, a separate
  **fresh-snow layer for the last 72 hours**, and a compass on the 3D
  relief. Still free with no ratings shown. `topoalpin.app` still fails
  DNS, so the Tour-Check 4.0 method change is unread.
- **2026-12-13 scan:** a major version. The App Store listing (primary
  source) shows **v6.0.0 (~8 Dec)**, **v6.1.4 (~10 Dec)** and **v6.2.4
  (~11 Dec)**: a new **Conditions tab** showing **avalanche danger, fresh
  snow and snow depth** together, then summit temperature, snowfall level
  and avalanche-map improvements, and an in-app rating prompt. Still free,
  still too few ratings to show a score. The listing now dates v5.17.2 to
  5 Dec. What it changes: the bulletin and the observed snowpack are now
  one screen in the free app nearest our job — the combination
  [Feature inspiration](#feature-inspiration) items 7 and 9 argue for.
- **2026-12-20 scan:** four more releases on the App Store listing
  (primary source). **v6.4.0 (~15 Dec)** adds fresh snow for the last 24,
  48 and 72 hours; **v6.4.1 (~17 Dec)** opens the map straight from an
  avalanche push and defaults fresh snow to 24 h; **v6.5.1 (~19 Dec)**
  adds a **three-day fresh-snow outlook** (next 24/48/72 h); **v6.6.0 (~20
  Dec)** **stripes a region in two colours when its danger changes during
  the day**. The last is a map answer to split (morning/afternoon) danger
  days, which our model holds as an all-day/earlier and a later period;
  see [Feature inspiration](#feature-inspiration) item 8.
- **2026-12-27 scan:** two more versions (App Store, primary source).
  **7.1.2 (22 Dec)**: an Alps-wide weather **Outlook** map, fresh snow and
  snow depth joined in one layer, and a Tour-Check that "rates more
  precisely" (no detail). **8.0.2 (24 Dec)**: **saved tours on all devices**
  through an optional account, own tours with a name, type and grade, and
  **sharing the avalanche bulletin**. The "no account" note below is out of
  date. Still free, still iPhone only.
- **Framing:** "topo^alpin is a decision aid, not a clearance"; method
  papers for terrain, the AI model, Tour-Check and the weather maths are
  published — the same "show your working" stance a route colouring of
  ours would need.
- **Overlap with Snowdesk:** direct. It covers all three of our providers'
  territory, rates routes against the day's bulletin, pushes new
  bulletins and now translates them — four things on our own list, free.
- **Where it is weaker:** iPhone only, no web or Android; no named
  providers; the bulletin is reduced to a risk colour on the route rather
  than read in full; a one-person project with no stated business model.
- **Read:** the strongest evidence yet that route↔bulletin coupling
  ([Feature inspiration](#feature-inspiration) item 2) is table stakes,
  not a differentiator. Our opening is the web, and the full normalised
  bulletin beside the route rather than only a colour on it.

## PeakVisor

**Promoted from "Not yet profiled" 2026-12-27.** It was held back because
it never says which bulletins it uses. That is still true, but its December
releases put the bulletin's problems on the route itself, which matters
more than the missing source list.

- **What it is:** a 3D mountain-map app (peak identification, hiking, ski
  touring, resorts) by Routes Software S.R.L., Lomazzo, Italy; founder Denis
  Bulichenko; about ten years old, no funding found. iPhone, Android and web.
- **Checked:** 2026-09-20 to 2026-12-27 against `peakvisor.com/en/news.html`
  and the App Store listing (id 1187259191), both fetched directly.
- **Avalanche features:** a bulletin map layer with EAWS colours and
  problem icons (Feb 2026), 7-day **Danger History**, a bulletin widget
  (9 Dec), and in December:
  - **5.134 (22 Dec): ski-tour pages show the bulletin of every region the
    tour passes through, and "On this route" shows where each avalanche
    problem applies along the way**; "At the treeline" becomes its own
    elevation band;
  - **5.133 (18 Dec):** the problem layer now shades slopes that face the
    bulletin's aspects (a fix), and the **ATHM** terrain layer extends to
    the Pyrenees, Tatras, Norway and parts of North America;
  - **5.132 (16 Dec):** ATHM for the whole Alps (experimental, terrain
    only) and **wildlife rest zones** in CH, LI, AT, Bavaria and FR, with
    today's restrictions and each zone's rules on tap.
- **Other:** heatmap of recorded tours (28 Oct), Snow Report with
  one-minute audio briefings (19 Nov), community observations translated to
  the reader's language, and the **Mountain Intelligence** connector for
  ChatGPT and Claude (9 Dec; MCP at `peakvisor.com/topo/mcp`, PRO only),
  which plans ski tours but gives no bulletin or danger level.
- **Where it is weaker:** no named bulletin providers, so coverage of our
  three is unconfirmed; the bulletin is a summary beside a map, not a full
  read; ski touring is one of many activities.
- **Business model:** subscription; the US store lists $9.99 a month and
  $39.99 a year.
- **Cadence:** five releases from 16 to 26 December.
- **Read:** it does what [Feature inspiration](#feature-inspiration) item 2
  called unclaimed: the day's problems placed along a tour, for each region
  crossed. The remaining gap is the full bulletin beside it, with the
  source named.

---

## Not yet profiled

Names worth a profile when someone has an hour, kept here so the list
grows deliberately rather than by whoever last read a blog post. **These
lines are recall notes, not research** — each is an unverified one-liner
saying why the product might matter. Promote one to a full profile above
only after checking it the way the four profiled products were checked,
and delete its row here when you do.

Ordered by how much a profile would probably change our thinking.

| Product | Who | Why it might matter |
|---|---|---|
| **onX Backcountry** | onX Maps (US) — new find, 2026-08-23 scan | Not a bulletin competitor (US/Canada only, no Alps coverage) but relevant to [Feature inspiration](#feature-inspiration) item 6 (slope-angle overlay): it ships an **Avalanche Terrain Exposure Scale (ATES)** map layer — colour-coded terrain classification plus a distinct "safe zone" rating marking areas with no avalanche exposure regardless of conditions — alongside slope-angle, slope-aspect and an "avalanche simulator" tool, and has a formal partnership with the American Avalanche Association feeding forecasts from local avalanche centres into the app. Worth a look as prior art for how a terrain-hazard layer earns its safety framing, given our own disclaimer concerns about a slope-angle layer inviting "the map said it was fine" misreadings. **2026-08-30 scan:** no material change — the ATES/safe-zone expansion traces to a 12 Nov 2025 announcement, already reflected above; onxmaps.com remains blocked to direct fetch. **2026-09-06 scan (decision made):** a promising-looking "Expands Winter Tools and Content Coverage" release turned out, on checking its publication date, to be a January 2025 article resurfacing in search — not new news, and no material product change found this pass. Three scan passes (08-23, 08-30, 09-06) now show the same picture: real prior art for item 6, but zero Alps coverage and no bulletin ingestion of any kind, so per the doc's own promotion bar this **stays a one-liner permanently** rather than a full profile — it's a feature reference, not a competitor in our market. **2026-09-27 scan update (permanent one-liner, but a real feature move):** onX Backcountry has tripled its ATES coverage to 23 million acres across ten US states and formalised a **Level 0** classification — "non-avalanche terrain" drawn as its own named tier rather than an inferred safe zone — sharpening the "rules terrain in as safe, not everything else as dangerous" framing [Feature inspiration](#feature-inspiration) item 6 already points to. Still zero Alps coverage and no bulletin ingestion, so the permanent-one-liner call doesn't change, but the safe-zone reference is worth re-reading before finalising our own slope-angle-layer caveats. |
| **avalanche.report** | EUREGIO / ALBINA | The provider's own web front end — one of our three upstreams. Sets the expectation for how an ALBINA bulletin "should" look, and its region map is the thing our AT/IT users already know. 2026-08-19 scan found no material product changes since last review — only a backend admin-GUI fix, not user-facing. 2026-08-30 scan found nothing further — only the standing project infrastructure (GitHub repos, EAWS governance). **2026-09-06 scan (decision made):** GitLab/GitHub activity is still backend-only (branch and release history, no user-facing changelog entry). Three passes (08-19, 08-30, 09-06) with no material change earns the call: this **stays a one-liner** — it isn't an independent rival competing for the same users, it's the ALBINA provider's own front end for data we already ingest, and a full profile would only restate what [`apps/bulletins/CLAUDE.md`](../apps/bulletins/CLAUDE.md) already says about that provider. **2026-09-13 scan:** reconfirmed — GitHub/GitLab activity remains backend-only; no user-facing change found. Decision above stands. **2026-09-27 scan:** no material change — GitHub/GitLab activity remains backend-only. **2026-12-06 scan (user-facing change):** per search snippets of Land Tirol's release and Tiroler Tageszeitung (`www.tirol.gv.at` and `www.tt.com` fail DNS), the Euregio report started its season on **26 Nov 2026 with a new, clearer design**, more weather-station data and weather maps, a **new snow-profile program** and a **new avalanche-event database**, and the CAIROS software went to all 346 Euregio avalanche commissions. Our ALBINA users' reference for how a bulletin should look has just changed; worth a side-by-side with our render before the season peaks. Not primary-verified. The one-liner decision stands (it is our provider's front end). |
| **Regobs / Varsom** | NVE (NO) | State-run observation-plus-forecast platform at national scale — still the reference design for `FieldObservation` if that surface ever grows past a stream. **2026-08-30 scan update:** Regobs and Varsom have been consolidated into a single **Varsom** app (an Ionic 6 rewrite) combining observations, warnings and map layers in one place; its most recent update (28 May 2026) added **slope-angle and slope-angle-with-runout map layers** for Norway and Svalbard — a fourth independent example feeding [Feature inspiration](#feature-inspiration) item 6. **2026-09-06 scan:** minor confirmation only — in-app image resolution rose from 1800px to 2500px and more detailed maps were added for Longyearbyen/Ny-Ålesund (per the App Store changelog, app updated 14 Apr 2026); no change to the slope-angle-layer finding above. **2026-09-13 scan:** no material change — same slope-angle/runout layers and app-listing detail found; no newer update. |
| **LAWIS** | AT | Open database of snow profiles, avalanche events and observations across the Alps. Potentially a *source* as much as a competitor. **2026-09-06 scan:** no material change found via web search — nothing surfaced beyond the standing seven-Austrian-LWD-partner structure. First scan pass recorded for this row. **2026-09-13 scan:** no material change. **2026-09-20 scan (decision made):** no material change found this pass either — three straight passes (09-06, 09-13, 09-20) with the same picture earns the call: this **stays a one-liner** — it's a data source (per its own EAWS-partner structure) more than a rival product, and a full profile would only restate that framing. **2026-09-27 scan:** no material change found. **2026-12-20 scan:** a German search surfaced an alpin.de article (undated in snippet; `www.alpin.de` fails DNS) saying **LAWIS's central functions are replaced for 2026/27 by new applications of the warning services**, with profiles, station data and avalanche events staying on the services' own sites and observations going through **SNOBS**. Consistent with the Euregio's new profile programme and event database (26 Nov) and Bavaria's SNOBS-visible profiles. Unconfirmed from a primary source; if true, this row should be retired next pass. |
| **Bergfex** | AT | The default DACH tour-and-weather portal, with enormous reach and avalanche info attached. The incumbent our Austrian users likely already have installed. **2026-09-06 scan:** confirms an avalanche map and slope-steepness layer sit behind Bergfex PRO, alongside official LWD warnings; no dated update or feature-change news found. First scan pass recorded for this row. **2026-09-13 scan:** no material change. **2026-09-20 scan (decision made):** v4.9.0 shipped 29 May 2026 and a broader app redesign (navigation, appearance) landed in August 2026, but neither touches the avalanche/slope-steepness layer itself — general app polish, not a competitive move. Three passes (09-06, 09-13, 09-20) with no change to the avalanche surface earns the call: this **stays a one-liner** — the avalanche layer is a PRO add-on inside a much larger tour-and-weather portal, not a bulletin-first competitor. **2026-09-27 scan:** no material change — the same August 2026 redesign already recorded also added iOS Live Activities for the lock screen, a detail not previously noted, but the avalanche/slope-steepness layer itself is still unchanged and still PRO-only. |
| **Outdooractive / alpenvereinaktiv** | DE / AT | Tour portals with alpine-club backing; alpenvereinaktiv carries institutional trust in AT/DE comparable to SLF's in CH. Licenses [Skitourenguru's](#skitourenguru--yéti) ATHM terrain-hazard methodology as a map layer. **2026-09-06 scan:** no material change beyond confirming the ATHM licensing already recorded — Outdooractive's own knowledge page describes it as showing how terrain near a point facilitates avalanche triggering, derived from slope shape, size, angle and vegetation. **2026-09-13 scan:** no material change — alpenvereinaktiv's latest release (v3.21.14, 25 Feb 2026) and the avalanche-layer description already recorded remain current. **2026-09-20 scan (decision made):** no material change found this pass — the only new detail is a slightly different date for the same DAV/ÖAV route-data licence switch already recorded under [Skitourenguru & Yéti](#skitourenguru--yéti) (14 vs. 15 October 2026, evidently a rounding/timezone difference in different sources, not two separate changes). Three passes (09-06, 09-13, 09-20) with no material change to the ATHM feature itself earns the call: this **stays a one-liner** — it's a licensee of Skitourenguru's methodology, not an independent product innovating on it, and a full profile would mostly restate the Skitourenguru & Yéti profile. **2026-09-27 scan:** no material change — v3.21.14 and the ATHM description already recorded remain current. |
| **Camptocamp / Skitour.fr** | FR (community) | The French route corpora Whympr sources from. Relevant as data sources and as where French tourers actually plan. **2026-09-06 scan:** no material change — both sites remain active (a July 2026 third-party index still lists both), and forum chatter notes only a technical hiccup in the Camptocamp-to-Skitour feed sync, not a feature or business change. First scan pass recorded for this row. **2026-09-13 scan:** no material change. **2026-09-20 scan (decision made):** no material change found this pass either — three straight passes with the same picture earns the call: this **stays a one-liner** — both are route-corpus data sources Whympr (and potentially we) draw from, not products competing for the same user attention. **2026-09-27 scan:** no material change to either site's function — Skitour's own 2026 technology round-up piece names 3D LiDAR and "SnowAI" as promising trends for touring apps generally, editorial commentary rather than a feature either site has shipped. |
| **FATMAP** | Strava | 3D terrain mapping, since folded into Strava. Worth a look mainly as a post-mortem: what happened to the standalone product, and what Strava kept. Confirmed shut down for good — retired 1 Oct 2024, no 2026 development. **2026-09-06 scan:** reconfirmed — still shut down; Strava's own community forum still shows users in 2026 asking why FATMAP's 3D winter map and guidebook functionality were never fully folded into Strava Premium. No change to the post-mortem above. **2026-11-17:** [Outmap](#outmap), now profiled, markets itself as FATMAP's successor. |
| **Avalanche Canada / avalanche.org** | CA / US | North American equivalents of our providers, both with their own apps. Not competitors in our geography, but the clearest available answer to "how does someone else present a normalised multi-centre bulletin?" **2026-08-30 scan:** Avalanche Canada's rebuilt mobile app is in beta, full release expected fall 2026, adding place-based search and simplified photo-first trip reports — worth a look as a peer forecast agency's own app modernisation. **2026-09-06 scan:** no material change — the beta is still targeting a fall 2026 full release with the same place-based search and photo-first trip-report features already recorded; no new date or scope announced this pass. **2026-09-13 scan:** no material change — beta still targets a fall 2026 full release (last beta update 26 Mar 2026); no new date or scope found. **2026-09-20 scan (decision made):** no material change found this pass — beta still targets fall 2026. This is the fourth pass (08-30, 09-06, 09-13, 09-20) on a settled picture, and the doc's own framing already answers the promotion question: it's kept here as a *reference*, not a candidate profile, because it isn't a competitor in our geography — that framing **stays as-is** rather than escalating to a full profile. **2026-09-27 scan:** no material change — the rebuilt app (place-based search, photo-first trip reports) is still in beta on Play/TestFlight, still targeting a fall 2026 full release. **2026-11-15 scan:** still no production release found — `avalanche.ca/news/avcan-beta-app` still describes the beta, and AppBrain lists the Android beta on Play since March 2026. A mid-November miss of "fall 2026" is worth one more look next pass. **2026-11-22 scan:** `avalanche.ca` now fails DNS from a cloud session (requested in [environment-network-allowlist.md](environment-network-allowlist.md)); search still surfaces only the beta page, so no production release found. **2026-12-06 scan (resolved):** the rebuilt app is out of beta. The App Store listing (primary source, id 1440069335) shows **3.0.0 (22 Oct)** — "updated layout, maps, and a new trip report form" — and 3.0.1 (27 Nov). Search coverage (Vail Daily, Snoriders West, Revelstoke Current; `snoriderswest.com` and `powdercanada.com` fail DNS) says it was **built with the Colorado Avalanche Information Center**, which ships the same app: forecasts, observations and weather-station readings, search by town, pass, peak or riding area, and offline observation reports. Two provider agencies sharing one app is the same cost-splitting model logged under **Avy**. The reference framing stands. |
| **Météo-France app** | Météo-France | The official front end for our third provider — the BRA as its author presents it. **2026-09-06 scan:** no material change found via web search — nothing surfaced beyond the standing BERA/BRA bulletin format and AvalancheClarity's translation of it (see [AvalancheClarity](#avalancheclarity)). First scan pass recorded for this row. **2026-09-13 scan:** no material change. **2026-09-20 scan (decision made):** no material change found this pass either — three straight passes with the same picture earns the call: this **stays a one-liner**, the same reasoning already applied to [avalanche.report](#not-yet-profiled) above — it's our own third provider's own front end for data we already ingest, not an independent rival. **2026-09-27 scan:** no material change found. |
| **Windy / Meteoblue / snow-forecast.com** | various | Weather-only, no avalanche layer. They matter as the thing users check *alongside* us, which makes them integration candidates more than rivals. **2026-09-06 scan:** no material change found — no avalanche-specific layer or feature surfaced for any of the three this pass. First scan pass recorded for this row. **2026-09-13 scan:** no material change. **2026-09-20 scan (decision made):** no material change found this pass either — three straight passes with the same picture earns the call: this **stays a one-liner** — none of the three has grown an avalanche layer, so the "integration candidate, not a rival" framing holds. |
| **Brand safety apps** (Ortovox, Mammut) | manufacturers | Marketing-led companions to hardware. Low threat, occasionally good ideas — check whether any are still maintained before spending time. **2026-09-06 scan:** both actively maintained, but only on the hardware side — Ortovox shipped a beacon firmware bugfix (v2.2, June 2026) and Mammut's Barryvox S2 remains its flagship beacon; neither has grown bulletin or route features that would compete with us. First scan pass recorded for this row. **2026-09-13 scan:** no material change. **2026-09-20 scan (decision made):** the Barryvox S2's Bluetooth companion app (settings/firmware management, plus a compass, altimeter and offline bulletin downloads for both brands' apps) is a standing feature, not new, and neither app has grown bulletin or route tooling. Three passes with no material change earns the call: this **stays a one-liner** — these remain hardware-companion apps, not bulletin or planning competitors. **2026-09-27 scan:** no material change — Ortovox shipped beacon software updates 2.1/2.2 this year (usability improvements and a "next service" date fix, not safety-relevant) and Mammut's Barryvox S2 remains the flagship with its existing Bluetooth companion app; neither has grown bulletin or route tooling. |
| **Aerostacks** | Slovak student startup — new find, 2026-08-30 scan | Not a bulletin app — early-stage AI/satellite/drone snowpack-stability prediction tech ("Snowdrift") aimed at institutions and ski centres, using GPR/LiDAR/multispectral sensors to model avalanche risk without manual pit tests. Upstream of the providers we ingest rather than a competitor to us; noted as a watch item only. **2026-09-06 scan:** one new detail, not a status change — Aerostacks won the pitch competition at Forbes Fest Slovakia 2025 (against ~20 other startups), predating this doc's first sighting of it; no 2026 funding round or institutional partnership found. **2026-09-13 scan:** one new detail — the team's GPR/LiDAR/multispectral drone methodology was presented at EGU26 (the European Geosciences Union's 2026 General Assembly), an academic rather than commercial or funding milestone; still no funding round or institutional partnership found. **2026-09-20 scan (decision made):** no new detail found this pass. Four passes since the 08-30 find (08-30, 09-06, 09-13, 09-20) with nothing beyond academic/competition milestones earns the call: this **stays a watch item, not a profile** — it's upstream research tech aimed at institutions, not a consumer competitor, and nothing found so far changes that. **2026-09-27 scan:** no material change found — still research/academic-stage, no funding round or institutional partnership surfaced this pass. |
| **Granite** | Canada (Esteban Sanchez, Gabrielle Toupin, Daniel Leung) — new find, 2026-09-20 scan | Not an Alps competitor (BC/Alberta only, launched Oct 2025) and, on the evidence found so far, terrain-layer prior art rather than [Feature inspiration](#feature-inspiration) item 2 (route↔bulletin coupling) — nothing found ties it to a live Avalanche Canada forecast; what's confirmed is 3D satellite imagery, elevation contours, slope angles and static ATES terrain ratings on mapped routes, plus guide-vetted route descriptions and photo-first trip reports (100+ by Mar 2026, ~4,000 users). Notable for using local mountain guides (ACMG-certified, paid a share of user fees) to vet routes rather than a pure terrain algorithm — a trust mechanic neither Skitourenguru/Yéti nor PeakVisor uses, and relevant to item 4 (field observations/trip reports) as much as any terrain layer. Found via regional Canadian press coverage (Trail Times and syndicates, 1 Jun 2026); a comparison piece on `granitealpinelab.com` — an independent gear-review blog (unrelated in ownership to the Granite app, despite the name overlap), which tests Granite alongside ten other backcountry apps — returned `EGRESS_BLOCKED`. Not yet checked against Granite's own site, and whether it ingests a current bulletin at all is the open question a full profile would need to settle — first scan pass. **2026-09-27 scan:** no material change — the same 4,000-user, 100+-trip-report figures and Oct 2025 launch date are all that surfaced this pass; `granitealpinelab.com` remains `EGRESS_BLOCKED`. Second scan pass; the bulletin-ingestion question is still open. |
| **Avy** | Northwest Avalanche Center (US), now 8 avalanche centres — new find, 2026-09-27 scan | Not an Alps competitor (US-only, launched Dec 2025) but a different consolidation shape worth logging: NWAC built one app — forecasts, weather-station data, offline caching, photo-first field-observation submission — and seven other US avalanche centres (including Crested Butte) have since joined it, splitting the running cost rather than each building their own. That's a provider-side shared-infrastructure model, distinct from AvalancheClarity's or Skida's consumer-side, single-team cross-provider consolidation, and closer in spirit to how our own three-provider ingest already works from the consuming end. Found via Gunnison Country Times coverage and the `us.nwac.forecast` App Store listing; not yet checked against the app's own site — first scan pass. |
| **Global Avy** | Tim Zander (indie) — new find, 2026-10-18 scan | Not an Alps competitor (US via avalanche.org, Avalanche Canada, Varsom Norway; no EAWS Alps provider) and free with no ads or account. Interesting as the cleanest published model of a new-forecast push: per-location settings, alert ~15 min after publication carrying danger level + summary, no duplicate alerts for unchanged content, opt-in permission prompt, offline caching, coarse-grid location for delivery. v1.10.0 (22 May; renamed from an earlier name, region browser). Source: App Store listing (fetched directly); developer invites provider requests on GitHub. First scan pass; feeds [Feature inspiration](#feature-inspiration) item 1. |
| **Avycast** | Independent developer — new find, 2026-10-25 scan | iPhone-only aggregator of official bulletins from **21 countries on four continents** (EAWS members, SAIS, Avalanche Canada, US centres, Japan, NZ, Argentina, Georgia), text translated into 11 languages. Free with in-app purchases; Premium unlocks unlimited region switching and saved favourite zones. Two points of interest: a **Slope Risk Evaluator** combining the danger rating with terrain exposure into a caution level, and a stated principle of being "faithful to the source — we never rewrite or improve danger ratings" (the same fidelity stance as ours). Tiny Product Hunt launch (4 upvotes). Found via search; Product Hunt, App Store listing and mergeek surfaced, `hunted.space` failed DNS (not a policy block); not primary-verified. Another cross-provider consolidator alongside AvalancheClarity and Skida, but breadth-first and pass-through. First scan pass. **2026-11-01 scan:** a PeerPush listing now describes it as 30+ regional avalanche centres worldwide, on iOS, Android **and a public website** (the iOS listing still says 21 countries) — the coverage figures disagree across sources and it is no longer iPhone-only; still not primary-verified. Second scan pass. **2026-11-15 scan:** search snippets of the App Store listing and an iPhoneAddict mirror report a new **yearly subscription with a 7-day free trial** alongside the monthly one; no version or date shown, and still too few ratings to display. Third scan pass; stays a one-liner (pass-through aggregator with no render model, the same shape [AvalancheClarity](#avalancheclarity) already profiles). **2026-11-22 scan:** the App Store listing (primary source) names the developer as **Mikhail Konkov**, says "around 30 warning services" in **12 languages**, shows danger by elevation band per region, and prices Premium at **$2.99/month or $14.99/year** (7-day trial; free users get one region change a day). **v1.0.5 (6 Nov)** added German throughout and **reworded the danger-scale descriptions**. Fourth pass; the one-liner decision stands for the same reason. |
| **Diedamskopf geofenced avalanche alerts** | Diedamskopf ski area (Vorarlberg, AT) — new find, 2026-11-01 scan | Not a competitor product but a distribution idea: per Unofficial Networks (2 Oct 2026, as surfaced in search; the page itself failed DNS — `unofficialnetworks.com`, see [environment-network-allowlist.md](environment-network-allowlist.md)), the resort sends location-based avalanche warnings to phones inside high-risk zones **without an app**, via online ad placements rather than a native push; an opt-in version with earlier alerts is in development. Relevant to [Feature inspiration](#feature-inspiration) item 1 (alerts on the web, no install) and a signal that resorts, not only app makers, are entering the alerting space. First scan pass; not primary-verified. |
| **Utah Avalanche Center app** | UAC (US) — new find, 2026-11-01 scan | US-only provider app (daily forecasts for all Utah regions, real-time observation submission). Not an Alps competitor; another example of the provider-side app trend already logged under **Avy**. First scan pass; found via KSL coverage in search. |
| **Tirol LWD digital tools (Lawine Tirol / Land Tirol app)** | Land Tirol (AT) — new find, 2026-11-08 scan | Provider-side tooling on our ALBINA territory: the Land Tirol app sends a **push on large or very large danger** when enabled; the **SNOBS** form takes snow and avalanche observations straight to the LWD; and a **WhatsApp broadcast** channel (WhatsBroadcast) notifies subscribers of hazards. Another instance of [Feature inspiration](#feature-inspiration) item 1 (alerts) and item 4 (observations) coming from a provider rather than an app maker. Found via search (tirol.gv.at press pages, mobiflip; the WhatsApp piece is undated); not primary-verified. First scan pass. |
| **DWD WarnWetter** | Deutscher Wetterdienst (DE) — new find, 2026-11-08 scan | German national weather-warning app now reported to carry avalanche warnings from the Bavarian service alongside its other hazard warnings (mobiflip, undated, so timing unconfirmed). A mass-market channel for the Bavarian slice of ALBINA-adjacent data. First scan pass; not primary-verified. |
| **Euregio CAIROS → Risiko.report / Pro.Lawinen.Report** | Euregio Tirol–Südtirol–Trentino (Interreg, 2024–Jan 2026) — new find, 2026-11-15 scan | Not a consumer competitor: the EU-funded CAIROS project (closed 28 Jan 2026, now in regular operation) built shared training, **avalanche scenario maps** and a new software platform with app for **avalanche commissions** across the Euregio, available from the 2026/27 season. The scenario maps are **generated daily from the avalanche.report bulletin** and show which avalanches are possible for the day's danger situation and their damage potential. That is our own ALBINA upstream turned into a terrain map by the provider itself — prior art for [Feature inspiration](#feature-inspiration) item 2 from inside EAWS. The platform's name differs between releases (Risiko.report in a Tirol press release, Pro.Lawinen.Report in a Euregio one). Found via search (tirol.gv.at, europaregion.info, stol.it, provincia.tn.it); all four direct fetches failed DNS, so not primary-verified. First scan pass. |
| **SNOPRO** | Dutch developer — new find, 2026-11-15 scan | iPhone app that projects the day's official bulletin onto topography for FR, CH, IT and AT, from location, altitude, aspect and slope: a **"Bird's Eye"** map coloured by that day's danger level, and an **"Aim & Go"** camera mode that gives the danger level about a kilometre in the direction the phone points. Season 15 Dec–29 Apr; it must be synced each morning. Coverage is launch-era (App Store id 1052083502, roughly 2015), so it may be dormant — check that it is still maintained before spending time. A camera-direction take on [Feature inspiration](#feature-inspiration) item 8 (aspect/elevation rose). First scan pass; found via search (appadvice, traveldailynews, Product Hunt). |
| **Slopes (Slopes Explore)** | Breakwater Labs (US) — new find, 2026-11-22 scan | The ski-tracking app's 10 Nov 2026 press release (GlobeNewswire, seen in search snippets only; `www.globenewswire.com` and `snowbrains.com` failed DNS) announces **Slopes Explore**: a mobile route editor, offline maps and **avalanche forecasts from 73 forecast centres in 20 countries shown on planned routes**. Which centres, and whether Alps providers are among them, is not confirmed. A mass-market resort app moving into backcountry planning with bulletins on the route; another instance of item 2. Not primary-verified. First scan pass. **2026-12-06 scan:** the release is now found on Slopes' own news site (`news.getslopes.com`, via search; Yahoo Finance syndication): Explore rolls out on iOS from 10 Nov, Android later in the season, and costs **$79.99/year**, while the avalanche forecasts are **free**. Which centres are among the 73 is still not stated. Second scan pass. |
| **AlpiCheck** | Sebastian Lemens (DE, indie) — new find, 2026-12-06 scan | iPhone ski-day planner over **165 ski areas in AT, CH, IT and Bavaria** with official bulletins (SLF and Météo-France named; danger level, problems and the service's text, saved for offline). Three ideas worth noting: a **day planner comparing up to five open areas** by new snow, sun, estimated crowds, drive time and danger level, with a **voting link friends open in a browser without an account**; **"Avalanche conditions unknown"** shown when no valid bulletin exists rather than an estimated level; and **evening-before, new-snow and danger-rise alerts** on favourites (Pro). Pro: $6.99 season pass 2026/27, $2.99 two weeks, $8.99/year or $2.99/month. Shipping fast — 1.2 (20 Oct, winter prep) to 1.9 (~3 Dec). Resort-goer rather than tourer, but on our territory and on our item 5 (resort comparison). Source: App Store listing (primary, id 6760110817); `alpicheck.de` not tried. First scan pass. **2026-12-27 scan (decision made):** 1.10 to 1.12.1 (16–24 Dec): a resort's danger level takes its **elevation range** into account, **Today says when the bulletin for a later ski day will appear**, levels 3 and 4 say what applies without avalanche training, and the widget and Siri name the service, issue time and validity. **Stays a one-liner** — a resort-day planner, not a bulletin reader, though a source of good small ideas. |
| **SoGnar Snow** | SoGnar Technologies LLC (US) — new find, 2026-12-06 scan | iPhone/iPad/Mac app (1.0 on 5 Sep; 1.4.3 on 19 Nov; 5.0 from 16 ratings) mixing **arcade-style avalanche-training games**, a field book (plans, debriefs, snow pits, observations), lift-aware tracking and crews, with forecasts: avalanche.org and Avalanche Canada, and **"37 warning services across 705 micro-regions" in Europe** (services not named) with two seasons of forecast history. Free; Pro $1.99/month or $19.99/year. US-led, but it claims our three providers' regions among the 37. Interesting for [Feature inspiration](#feature-inspiration) item 11 (structured explainer content) — training as games rather than lessons. Source: App Store listing (primary, id 6787466757) and Rocky Mountain PBS coverage via search. First scan pass. |
| **Hanglage: Ski Touring Maps** | Bernhard Hering (indie; country not stated, German-language name) — new find, 2026-12-13 scan | iPhone/iPad/Apple Watch app (iOS 26+) to "find ski tours in the Alps and check official avalanche bulletins": bulletins from **DE, AT, CH and IT warning services, readable offline**; **avalanche problems drawn on the 2D and 3D map** (5.0.16, 4 Dec) and tappable (5.0.20, ~11 Dec); a **region overview showing the highest danger level**; **danger widgets** per chosen region with validity; **SNOWGRID modelled snow depth along routes in Austria**, labelled as a model and not a danger assessment; inclinometer and altimeter. Free tier keeps tours, bulletins and tools; Pro $3.99 / $17.99 subscriptions or **$50 lifetime** (added 5.0.17). Five releases 3–11 Dec. The second app after [Skida](#skida-alpine-adventures) to map each problem — relevant to [Feature inspiration](#feature-inspiration) item 8. Source: App Store listing (id 344104114, fetched directly). First scan pass. **2026-12-20 scan:** App Store (primary source) adds only **5.0.21 (~16 Dec)**, an automatic map-cache clean-up. Second pass; no promotion call yet. **2026-12-27 scan (decision made):** 5.0.22 (26 Dec) only changes how Pro is offered after the trial; tours and bulletins stay free. Third pass: **stays a one-liner** — its one distinctive idea, problems on the map, is now covered by the Skida and PeakVisor profiles. |
| **ARVA: Avalanche Safety** | NIC IMPEX SA (Annecy, FR) — new find, 2026-12-13 scan | Transceiver maker's free app (no in-app purchases; 4.5 from 11 ratings): NEO BT PRO set-up, search training, group check, and a **bulletin map** for the US, Canada, France, Switzerland, Austria, Italy and "many other European countries" (unnamed), with followed areas and widgets. **2.0.0 (4 Nov)** added the map and redesign; **2.1.0 (~8 Dec)** lets a user **share any bulletin with a group as an image with a link** and shows **fuller Météo-France bulletins with amended ones flagged**. Two small ideas for us: a share image per bulletin (our page metadata already makes share cards) and a visible "amended" marker when a provider re-issues. A counter-example to the "Brand safety apps" row, which found Ortovox and Mammut had grown no bulletin features. Source: App Store listing (id 1552365121, fetched directly). First scan pass. **2026-12-20 scan:** no change; App Store still ends at 2.1.0 (8 Dec). Second pass. **2026-12-27 scan (decision made):** still 2.1.0 (8 Dec). Third pass: **stays a one-liner** — a transceiver companion. |
| **nivia** | nivia GmbH (DE) — new find, 2026-12-20 scan | Maker of the **3D finder**, billed as the first GPS-guided avalanche transceiver ($649 device / $749 set; commercial launch in 15 countries per iloveski.org, 19 Nov 2026). Its **free iOS/Android companion app** (launched Nov 2026) is for planning rather than rescue: high-resolution maps, **meteoblue** weather, emergency numbers and **avalanche bulletins sourced from [SnowSafe](#snowsafe)** (not direct from Météo-France), across the Alps, the US and Canada. Interesting as a second hardware maker (after ARVA) putting bulletins in its app, and as SnowSafe's aggregation being resold. First pass; found via search (metaobs.media, sportsmarketing.fr, GearJunkie snippets); `www.sportsmarketing.fr` fails DNS. **2026-12-27 scan:** a retailer listing gives the parent as Rosenberger Hochfrequenztechnik, a German radio-frequency engineering firm, and SnowSafe's own site names nivia as a data partner. No funding or partnership news. |
| **BEYOND** | beyondmaps.app, maker not found — new find, 2026-12-27 scan | Free **browser-based 3D map** for ski touring and off-piste in the Alps and Pyrenees, with no native app: the closest thing to our own channel after Skida. It shows bulletins from **SLF, avalanche.report (Tyrol) and Météo-France** — our three providers — draws the day's danger on the slopes, and rates a drawn line with **SLABS**, "our own implementation of the published method", as ours is. It publishes comparison guides against WhiteRisk, Skitourenguru, realitymaps and FATMAP alternatives. Its index page showed a last SLF bulletin of 20 Oct 2026 in the search result, so currency is unproven. Search snippets only; `www.beyondmaps.app` is blocked. First scan pass; **check this one first next time**. |
| **First Chair** | Solo developer — new find, 2026-12-27 scan | iPhone app that compares the user's **GPS position, elevation and aspect with the day's bulletin** and flags slopes over a reference angle on the lock screen, with a push for a new bulletin. Alps coverage is Tyrol, South Tyrol and Trentino (avalanche.report), plus the US and Canada. Free; Pro €5.99 to €40; Android announced. It says it cannot declare a slope safe. Known only from a December 2026 buycycle.com comparison, seen in search. First scan pass. |
| **AvaRisk** | New York (per PitchBook) — new find, 2026-12-27 scan | PitchBook describes translated avalanche bulletins, daily insights, maps and visual risk analysis for the French Alps, with an early-stage deal dated 1 Feb 2026 (investor listed as Hale Capital Partners; no amount seen). No product page found, and `pitchbook.com` is blocked, so nothing is primary-verified. If real, the only venture-backed entrant on Météo-France's bulletin. First scan pass. |
| **AspectAvy** | Colorado (US) — new find, 2026-10-25 scan | US-only backcountry avalanche-avoidance app raising on Wefunder ($4M valuation cap; page undated, URL references 2025). No Alps coverage; logged only as a funding signal in the category. First scan pass; found via search snippet. |
| **Trail Connect (Trace de Trail) / Visorando** | FR | New finds, 2026-10-11 scan. French route-planning apps that surface the Météo-France BERA, in two different presentations. **Trail Connect (map overlay):** Trace de Trail announced on 2 Feb 2026 an "Avalanche Risks – France" overlay (daily-updated bulletin per massif across Alps, Pyrenees and Corsica; tap an area for the smartphone-formatted bulletin, also as PDF; sits alongside slope-angle and IGN winter-route layers). **Visorando (route detail, not a map layer):** per its support page (as surfaced in search; the page itself did not fetch), the BERA is a Premium item in a French route's details. Pass-through of one provider, France only, no normalisation — another instance of [Feature inspiration](#feature-inspiration) item 2's "bulletin where the route is", and a sign the Météo-France bulletin is being embedded by French route apps generally. First scan pass; found via search (`tracedetrail.fr` fetch failed with a DNS error, not a policy block). |

---

## Feature inspiration

Candidates raised by scanning the four products above, ranked by fit
rather than by how impressive they are.

**"Have today" is measured against the code in this repo as of 2026-08-19,
and it has gone stale twice.** Items 6 and 10 both said we lacked something
we shipped, and SNOW-836 found them while writing the public /compare/
page — which takes its input from this section, so the stale claim was one
edit away from being published as "Snowdesk does not do this". Before
relying on any "we have neither" in this section, check the code. Mark an
item SHIPPED here the moment it lands rather than leaving the correction to
whoever next reads the section for another purpose.

### Strong fit — the infrastructure is already here

**1. Danger-change and new-bulletin push alerts** *(SnowSafe, OpenSnow)*
SnowSafe's most recent release put push notifications on danger levels,
and OpenSnow's whole retention model is threshold alerts — it is the one
feature a focused bulletin app and a commercial forecast platform
independently agree is essential. We have the entire stack idle: VAPID
keys wired through Render, a `PushSubscription` model, a service worker,
and `favourites` to say *which* regions a user cares about — but no
product-facing alert; `/_push-demo/` is still the only sender. The
interesting design question is the trigger, not the transport. "Danger
rose to 4" and "a new bulletin was issued for a region you saved" are
different promises, and the second is the one that survives a quiet week.
OpenSnow's lesson is to let the user set the threshold rather than
guessing it. See [`push-notifications.md`](push-notifications.md) and
[`accounts.md`](accounts.md).
**2026-08-19 scan update — this has now shipped, from a new entrant:**
[AvalancheClarity](#avalancheclarity) already sends a push notification
the instant a new bulletin or revision publishes for a subscribed region,
on top of a free translate-and-explain layer over the Météo-France
bulletin. This was our best-argued idle-infrastructure advantage; it no
longer differentiates us from every competitor, only from the three
profiled above. Worth re-scoping soon rather than treating this as a
someday item. **2026-08-23 scan update:** and per the fuller
AvalancheClarity picture found this pass, that alerting layer now sits on
top of coverage spanning all three of our providers (CH, FR, AT/IT — see
[AvalancheClarity](#avalancheclarity)), not just Météo-France. The
idle-infrastructure advantage was already gone; the coverage gap it sat
inside is now narrowing too. **2026-08-30 scan update:** AvalancheClarity
was promoted to a full profile this pass (see
[AvalancheClarity](#avalancheclarity)) — three scans running with the
same finding, this is no longer a someday item.
**2026-10-18 scan update:** a further instance of the per-location,
new-forecast trigger: **Global Avy** (see [Not yet profiled](#not-yet-profiled))
pushes ~15 minutes after a forecast is published, with per-location settings,
the danger level and a summary in the alert, de-duplication of unchanged
content, and notification permission requested only after an in-settings
opt-in — a useful checklist for SNOW-838's alert design.
**2026-10-11 scan update:** SnowSafe's own homepage now spells out its
trigger design — alerts for favourite regions "when a chosen danger level is
reached **or** a new bulletin is published". That is both promises from the
paragraph above in one setting, with the threshold left to the user,
exactly OpenSnow's lesson. Worth copying as the default shape of SNOW-838:
per-saved-region threshold plus a new-bulletin toggle.
**2026-11-01 scan update:** Diedamskopf (see [Not yet profiled](#not-yet-profiled))
now delivers location-based avalanche warnings with no app installed, via ad
placements, with an opt-in earlier-alert version in development — a reminder
that a web-only product can reach users at the point of risk, and that the
opt-in path is where the reliable alert lives.
**2026-11-08 scan update:** the Land Tirol app pushes on large or very large
danger and offers a WhatsApp broadcast channel (see
[Not yet profiled](#not-yet-profiled)) — the "danger-threshold" half of the
design question, run by a provider, and WhatsApp as a no-install delivery
route to weigh against web push.
**2026-11-29 scan update:** [topo^alpin](#topoalpin) pushes each new
bulletin at the two times bulletins appear (around 5 pm and in the
morning), rather than on a threshold — a free app now does the
"new bulletin for a region you saved" half by default.
**2026-12-06 scan update:** [AvalancheClarity](#avalancheclarity) 1.2.17
notifies the user when a translation they asked for is ready, and
AlpiCheck (see [Not yet profiled](#not-yet-profiled)) sends an
**evening-before** alert for favourites — a third trigger beside "new
bulletin" and "danger threshold": the time a user actually plans
tomorrow.
**2026-12-13 scan update:** ARVA 2.1.0 (see
[Not yet profiled](#not-yet-profiled)) **flags amended Météo-France
bulletins** in the app. Our alerts already treat a re-issued bulletin as
an update; whether the bulletin page itself marks a re-issue as amended is
worth checking, because a user who read the morning version needs to know
the text changed.
**2026-12-27 scan update:** AlpiCheck 1.12 tells a user looking at a later
day **when that day's bulletin will appear**. Issue times are predictable
per provider, so an empty future day on our pages could say the same and
offer the alert.

**2. Route ↔ bulletin coupling** *(WhiteRisk's crux analysis; Whympr, inverted)*
WhiteRisk already analyses a drawn route and flags its critical cruxes
against terrain and avalanche information — so this is a proven pattern,
not a speculative one, and we would not be first. What we would be is
**first across providers**: WhiteRisk does it inside Switzerland, and
Whympr has the route corpus but only a pass-through bulletin. We hold the
piece neither combination has — a normalised CAAML render model that
knows each problem's aspects and elevation band for CH, FR, AT and IT
alike — and, since SNOW-685/686, a `Route` model holding an uploaded GPX.
"Your route crosses N–NE between 2200 m and 2800 m, which is exactly
where today's persistent weak layer sits" is a sentence only a
bulletin-first product can write, in a geography where nobody writes it
yet. Note the corollary: don't try to build Whympr's 100,000-route
library, and do read WhiteRisk's crux presentation carefully before
designing ours. **2026-11 correction (SNOW-948):** Snowdesk built this
reading — a route joined to the day's bulletin, stating where the line
enters the ground each problem names (SNOW-839) — and then withdrew it
(SNOW-1062) in favour of the daily problem-terrain map layer (SNOW-979),
which is painted region-wide and reads nothing off a route. It keeps no
route crux either (SNOW-911 built one, SNOW-1066 removed it). So
WhiteRisk's flagged cruxes have no counterpart on our side, and the
compare page's "Rates a specific tour" row says NO for Snowdesk, with the
note "Shows SAC's grade, not today's risk": an SAC tour carries SAC's own
grade, which is fixed and never a reading of the day.
**2026-08-19 scan update:** the France-only piece of this idea is now live
twice over — [Yéti](#skitourenguru--yéti) (Petzl Foundation-backed) does
route-vs-bulletin risk colour-coding using the Météo-France bulletin
today, and WhiteRisk's 2026 redesign both ingested the Météo-France
bulletin *and* sharpened its own crux display with route elevation
profiles. The cross-provider angle (CH + FR + AT + IT in one render
model) is still unclaimed by anyone we've found, but the France-only
version of this feature is no longer a gap — it's a contested feature
with two live implementations. **2026-08-30 scan update:**
[Skitourenguru & Yéti](#skitourenguru--yéti) was promoted to a full
profile this pass — its ATHM methodology is now also licensed into
Outdooractive as a map layer, a third product carrying the same idea.
**2026-09-06 scan update:** two more data points, from opposite ends of
the spectrum. First, Skitourenguru's own route database — currently
privately licensed — is scheduled to switch to **CC BY-ND 4.0 on 15
October 2026**, which lowers the barrier for anyone building this feature
without digitising a route corpus from scratch. Second, **PeakVisor** (see
[PeakVisor](#peakvisor)) shipped a lighter version of the
same idea in 2026 — an avalanche-bulletin layer with problem-type icons
tied into its route planner — independent of WhiteRisk, Yéti and
Skitourenguru. Four unrelated products now converge on "show the bulletin
where the route is"; the cross-provider version remains the only one
nobody has built.
**2026-11-15 scan update:** two more data points. The Euregio's CAIROS
platform (see [Not yet profiled](#not-yet-profiled)) now draws daily
**avalanche scenario maps** from the avalanche.report bulletin for avalanche
commissions: one of our own upstream providers turning its bulletin into
terrain, for professionals. And PeakVisor shipped a **heatmap of recorded
ski-touring lines** (28 Oct), a way to show where routes run without
curating a corpus. If we couple routes to the bulletin, a heatmap of our
own uploaded tracks is the cheap first version.
**2026-11-15 Skida update:** Skida, now our main competitor, says its
**route suggestions** cover "every alpine area where people ski tour". That
makes route suggestions a feature our nearest competitor offers across the
Alps today, not a future idea. The question to settle from its webinar:
do the suggestions react to the day's bulletin? If they don't, the
cross-provider coupled version is still unbuilt.
**2026-11-22 scan update — no longer unbuilt.** [topo^alpin](#topoalpin)
(free, one developer) rates a drawn or imported route against the current
bulletin across CH, FR, AT, South Tyrol and Bavaria, colouring the line and
its elevation profile with the published SLABS model, and
[Slopes Explore](#not-yet-profiled) puts forecasts from 73 centres on
planned routes. [Outmap](#outmap) now carries danger ratings and problems
for our countries next to its routes. What nobody shows yet is the *full*
normalised bulletin on the route (problems, aspects, elevations and the
text), which is still our opening. Worth reading the SLABS paper before
designing a route colouring of our own, so ours is defensible in the same way.
**2026-11-29 scan update:** [Skida](#skida-alpine-adventures) 3.0.17 makes a
route card and the full forecast it opens show the same bulletin and issue
time, and names the issuing service — a small consistency rule worth
copying wherever we show a bulletin beside a route. Skida's route detail
also marks sections **steeper than 30°** on the elevation profile and lists
**nearby observations** (from Skida users, Camptocamp and SnowPilot).
**2026-12-06 scan update:** [topo^alpin](#topoalpin) shipped **Tour-Check
4.0**, a redesign of its route rating, and now marks the sections of a tour
that are walked. AlpiCheck shows **"Avalanche conditions unknown"** when no
valid bulletin covers an area instead of an estimate — the right default for
any route colouring of ours on a day or region with no bulletin.
**2026-12-20 scan update:** [WhiteRisk](#whiterisk) 9.1 adds **RiskCheck**:
its automatic cruxes now factor in the day's avalanche situation to give a
rough risk level for the drawn route. SLF itself now does route↔bulletin
coupling for Switzerland, so our remaining edge is the same route rated
against ALBINA and Météo-France too. Separately,
[PeakVisor](#peakvisor) launched an **MCP connector** for ChatGPT
and Claude that plans ski tours with ATES classes but tells users to fetch
the bulletin themselves. Our MCP server's trip tools
([`mcp-server.md`](mcp-server.md)) already put a planned trip next to the
bulletin, which no other connector found does; worth saying so on the
`/claude/` page.
**2026-12-27 scan update — the last unclaimed part has a first claimant.**
[PeakVisor](#peakvisor) 5.134 shows the bulletin of **every region a tour
crosses** and marks **where each avalanche problem applies along the
route**. We store a route's crossed regions and show each one's level;
the problem-by-stretch reading is what SNOW-839 built and SNOW-1062
withdrew, so PeakVisor's version is evidence for looking at that again.
[WhiteRisk](#whiterisk)'s RiskCheck gives a **range, not a single value**,
and says it does not know the avalanche problem. Both are worth copying
into any route rating of ours: show the uncertainty, and say what the
rating leaves out. [Skida](#skida-alpine-adventures)'s route suggestions
ignore the day's forecast, so this stays our clearest opening against our
main competitor.

**3. A written daily read** *(OpenSnow's Daily Snow)*
OpenSnow's spine is a named meteorologist writing a regional narrative
every morning; people subscribe to the voice. We already generate
summary fields and headlines (`apps/public/headlines.py`,
[`site-structure.md`](site-structure.md)) but they are per-bulletin
furniture, not a thing anyone would come back for. A short daily
per-country read — what changed since yesterday, which problem is driving
it, where the interesting swing is — sits directly on data we already
hold, in the one place we have an advantage over every app here: we can
see all three providers at once and say what is happening *across* the
Alps. It is also the natural body for an email that isn't a
notification.
**2026-11-15 scan update:** OpenSnow's Chamonix Daily Snow has a new,
French-Alps-based author for the 2026-27 season (see [OpenSnow](#opensnow)).
OpenSnow's one Alps column is now written locally. It is still
weather-only and does not cite the Météo-France bulletin, so a daily read
that pairs the weather with the bulletin remains open.

**4. Recent field observations on the bulletin page** *(Whympr's activity wall)*
Whympr surfaces the last ten days of community outings with conditions;
it is what makes a static forecast feel live. We already collect
`FieldObservation` and show it on the map's community-reports layer and
sheet, but the bulletin page for a region only counts the observations
filed *in* that region today. Same data, one join, much better place for
it.
**2026-08-30 scan update:** Whympr's field reports are free to post
without login or subscription and auto-expire after 90 days unless
corroborated by another user — a concrete staleness/trust mechanic worth
copying alongside the join, so an unconfirmed report doesn't sit on a
bulletin page indefinitely.
**2026-09-13 scan update:** [PeakVisor](#peakvisor) (v5.84, Feb 2026)
auto-translates community observations to the viewer's language before
showing them — worth folding into the join above so a French- or
German-language report doesn't need a reader fluent in it.
**2026-11-15 Skida update:** Skida's winter webinar pitches "observations,
the community and sharing" as how users get involved, so our main
competitor is building the user-contribution loop this item describes.
**2026-12-13 scan update:** [Outmap](#outmap) 5.19 ships **community
conditions reports on the map** that their authors can update, beside its
avalanche layer — a fourth app with this loop. Our community-reports layer
already exists; the join onto the bulletin page is still the open part.

**5. Resort comparison view** *(OpenSnow)*
**2026-11-08 scan update:** OpenSnow's 2026-27 release adds a **Powder Finder
map** (snow totals compared across areas, colour-banded) and **shareable
favourite lists** — the comparison now has a map form and a social form, both
over the same favourites data we already hold.
OpenSnow lets a user compare several mountains side by side; it is one of
the most-praised parts of the product. We have `Resort`, `Favourite` and
per-region danger ratings already — a compact "your saved places today"
table with danger, trend and weather is a rendering job over existing
querysets, and it gives the favourites feature a reason to exist beyond
navigation.
**2026-12-06 scan update:** AlpiCheck (see
[Not yet profiled](#not-yet-profiled)) ships this as a **day planner**:
up to five open ski areas side by side by new snow, sun, crowds, drive time
and danger level, plus a **voting link friends open in a browser with no
account**. The no-account share is the piece that fits a web product best.

### Worth scoping — real gaps, real cost

**6. Slope-angle overlay** *(WhiteRisk, Whympr)* — **SHIPPED. This item is
closed; the text below is kept for the editorial reasoning only.**
*(2026-09-05, SNOW-836)* We ship a slope-angle layer on the SLF band
classification (30–35 / 35–40 / 40–45 / 45–50 / 50+), documented at
`apps/public/templates/public/help/_topic_slope.html` and open to every
visitor. *(2026-10-16, SNOW-1073)* It is now the terrain filter's "Colour by
slope" mode, painted from our own terrain-class tiles (swisstopo's
swissALTI3D, resampled to 5 m) rather than swisstopo's "Slope classes over
30°" raster behind the retired `SLOPE_TILE_URL`, so it can be narrowed by
aspect and elevation and agrees with the route line. The careful editorial
line this item argued for was written — the caveats live in that help panel,
and the legend links to it. Coverage is Switzerland only and starts at z12
([why](decisions/slope-layer-is-painted-from-our-class-tiles.md)); coverage
beyond Switzerland is the part of this item still open.
The single most-cited terrain layer in ski touring; WhiteRisk ships both
slope angle *and* an avalanche-terrain layer, Whympr ships slope gradient
across Europe. It was the most conspicuous absence on our map. The cost is a tile source rather than app code — a slope raster
derived from a DEM, served from the existing self-hosted origin (see
[`runbooks/self-hosted-tiles.md`](runbooks/self-hosted-tiles.md)) — plus
a careful editorial line, because a 30°+ shading layer invites exactly
the "the map said it was fine" misreading our disclaimer exists to
prevent.
**2026-08-23 scan update:** onX Backcountry (US, no Alps coverage — see
[Not yet profiled](#not-yet-profiled)) is a third independent example of
this pattern, and its **safe-zone rating** — a distinct classification for
terrain with no avalanche exposure regardless of conditions, layered on
top of its ATES terrain-exposure scale — is a more careful answer to our
own "map said it was fine" worry than a bare slope-angle wash: it frames
the layer as *ruling terrain in as safe*, not as rating everything else
dangerous. Worth reading before designing our editorial line.
**2026-09-27 scan update:** onX Backcountry followed through on that framing
— ATES coverage has tripled to 23 million acres across ten US states, and
"no exposure regardless of conditions" is now a named **Level 0** tier
rather than an implied safe zone. If we ever add a formal terrain-hazard
tier on top of the slope-angle wash, naming the safe end explicitly — not
just shading the dangerous end — is the part worth carrying over.
**2026-11-08 scan update:** OpenSnow now gives **Slope Angle + Aspect** overlays
to free users, pitched explicitly at avalanche planning — a fifth example of
the layer, and a sign it is becoming table stakes even for forecast-led apps.
Aspect as a map overlay, not only a slope band, is the part we do not have
outside the terrain filter.

**7. Weather-station observations** *(WhiteRisk, SnowSafe)*
We render *forecast* weather from Open-Meteo; neither our map nor our
bulletin page carries an *observed* snowpack signal — new snow in 24 h,
snow depth, wind at ridge height — which is what a user actually checks
before committing. WhiteRisk gives station readings away free, and
SnowSafe made a station layer its headline v6.3 feature, which tells you
how load-bearing it is. SLF's IMIS network and the Austrian LWD stations
both publish. A new provider integration in `apps/weather/`, so not
small, but it fits an app we already own.
**2026-11-22 scan update:** SnowSafe now shows **1,600+ stations** beside
the bulletin (from ~1,000 a fortnight ago), and SLF's new bulletin
gives **snow and weather data per warning region**. Both of the
institutions nearest us are making observed data part of the bulletin
itself, which raises the cost of leaving it out.

**8. Aspect/elevation rose on the bulletin page** *(SnowSafe's aspect compass)* — **SHIPPED.**
*(Found 2026-12-06 scan.)* Every problem card draws an aspect rose beside its
aspect words and an elevation icon beside its band —
`templates/includes/_aspect_elevation.html`, the `aspect_rose` filter in
`apps/public/templatetags/card_tags.py` — on the Today card, region sheet,
Saved, place sheet and bulletin page. What is still open is the **map form**
(below). The original text is kept for the reasoning.
SnowSafe pairs aspect with the day's danger patterns in one dial. We
already resolve `danger_patterns` (DP1–DP10) for ALBINA in the render
model and render them as cards, and every provider gives aspect and
elevation per problem — so this is a presentation change over data we
hold, not an ingest change. The cheapest item on this list.
**2026-08-30 scan update:** [Skida](#skida-alpine-adventures)
ships the same idea as a "pizza diagram" — aspect as compass slices,
elevation on a mountain-icon axis — a second live implementation
independent of SnowSafe (promoted to a full profile 2026-09-13). Worth a
look alongside SnowSafe's dial before
designing ours; two competitors converging on the same shape is a signal,
not just an option.
**2026-12-06 scan update:** [Skida](#skida-alpine-adventures) 3.0.23 goes
a step further and draws **each avalanche problem on the map by aspect and
elevation** (Premium) — the same data as the diagram, projected onto
terrain. With SnowSafe's dial, Skida's pizza diagram and our own rose,
the diagram is now standard; the open idea is the **map layer** — shading
the slopes that fall inside a problem's aspect and elevation envelope, over
our slope-angle overlay (item 6), with the same "planning aid, not
clearance" framing Skida uses.
**2026-12-13 scan update:** Hanglage (see
[Not yet profiled](#not-yet-profiled)) draws **avalanche problems on its
2D and 3D map** too (the listing does not say whether this needs Pro), and makes them tappable — a
second implementation of the map layer within a fortnight of Skida's.
**2026-12-20 scan update:** [topo^alpin](#topoalpin) 6.6.0 **stripes a
map region in two colours when its danger changes during the day**. We
hold split days as an all-day/earlier and a later rating; worth checking
that our map shows a split day as clearly as the bulletin page does.
**2026-12-27 scan update:** [Skida](#skida-alpine-adventures) explains its
map layer in full, and three details are worth weighing for our
problem-terrain layer: a **"Highlight in map" action under the problems**
in the bulletin; **one problem at a time**, so a reader can ask "where is
the wind slab?"; and, when a bulletin lists no problems, shading the
**danger level's own aspects and elevations**, labelled as that. Ours is
free where theirs is Premium, and rates Swiss ground with SLABS.

**9. Snow and danger history** *(OpenSnow's 10-day lookback)*
OpenSnow sells 10 days of past snowfall and snow line per mountain. We
have the danger half of this already — `RegionDayRating` and the season
calendar ([`calendar.md`](calendar.md)) — but not the weather half, and
the two are far more useful together: a danger rating means something
different after 40 cm than after a dry fortnight. Cheap once (7) lands.
**2026-09-13 scan update:** [PeakVisor](#peakvisor) shipped a
7-day **Danger History** view in v5.84 (Feb 2026) — a shorter lookback than
OpenSnow's 10 days, but a second independent proof that a rolling danger
timeline is a wanted feature, not a speculative one.
**2026-11-01 scan update:** OpenSnow's 2025/26 recap adds historical weather
on its My Location screen and individual model views (GFS, ECMWF, HRRR, ICON)
— a third example of past conditions shown beside the forecast.
**2026-11-22 scan update:** SLF's new bulletin (19 Nov) adds a **calendar
of how the danger developed over the winter**. The source of our SLF data
now has the same season view as our own calendar, so ours has to earn its
place by working across providers and by pairing danger with snowfall.
**2026-12-13 scan update:** [topo^alpin](#topoalpin) 6.0 puts **danger,
fresh snow and snow depth on one Conditions tab**, and
[Outmap](#outmap) 5.19 adds **accumulated precipitation, recent against
forecast**. Two more apps pair the danger with the snow behind it, which
is the pairing this item proposes.
**2026-12-20 scan update:** topo^alpin 6.4–6.5 adds fresh snow for the
last **and next** 24/48/72 hours, pairing the danger with snow both behind
and ahead of it.

**10. National topo basemaps** *(WhiteRisk, Whympr)* — **SHIPPED. This item
is closed; the text below is kept for the editorial reasoning only.**
*(2026-09-05, SNOW-836)* `BASEMAP_STYLES` in `config/settings/base.py`
carries swisstopo winter, swisstopo light, IGN "Plan IGN" (France) and
basemap.at (Austria) alongside OpenFreeMap (retired as a map choice in
SNOW-1615; its tiles now draw the Winter map past the border). All four are
free and token-less, so the licensing blocker this item named did not arise. Italy
publishes only raster WMTS and is still absent.
IGN and SwissTopo alongside our current basemaps — WhiteRisk licenses CH,
FR and AT topo maps, Whympr eleven of them. The payoff was credibility with
exactly the French and Swiss users our strongest providers serve.
**2026-12-06 scan update:** two competitors added **winter satellite
imagery** as a basemap the same week — [Skida](#skida-alpine-adventures)
3.0.23 and [Whympr](#whympr) 3.2 (30 destinations, up to 15 cm/pixel,
Premium). Both sell it with slope and aspect highlighting. A winter
imagery basemap is a new candidate for this item if a free source exists;
swisstopo's SWISSIMAGE is, as far as we know, mostly summer imagery.

**11. Structured explainer content** *(WhiteRisk EXPLORE/LEARN)*
WhiteRisk's knowledge base and lesson-plus-quiz format is the deepest
educational content in the category, and it is a large part of why the
platform is trusted. We have `/how-to-read-a-bulletin/` and `/help/` —
good, but flat. The realistic version is not an e-learning module; it is
contextual: link the specific problem type or danger pattern on a
bulletin page through to a short explainer of *that* thing, so the
teaching happens where the question arises.

**2026-10-04 scan update — EAWS is reviewing how the danger scale is
worded.** The EAWS network has opened a public survey on new wording and
descriptions for the five levels (the scale itself is unchanged; the aim is
quicker comprehension by non-experts, especially for Level 3 "Considerable",
where most accidents happen — per the-ski-guru.com, March 2026; no
implementation date published). Relevant to item 11: if the wording changes,
our rendered danger-level copy and `/how-to-read-a-bulletin/` need to follow,
and it is an opening for plain-language explainers of Level 3 on the page.

**16. Search-facing region pages** *(Skida)*
*(New, 2026-12-27 scan.)* Skida now has a public page per warning region
with the full bulletin, the region's ski tours and links to neighbouring
regions, on a site in seven languages. "Avalanche forecast Bauges" is a
search we should win, and Skida is now competing for it. Compare our
region pages with theirs on title, description, language versions and
internal links, and check how each ranks. Linking a region's tours from its
bulletin page is the part to consider copying.

**17. Say what we change and what we don't** *(TOPR's warning)*
*(New, 2026-12-27 scan.)* ExplorersWeb reported in December that TOPR, the
Polish mountain rescue service, warned against sites and apps that restyle
or reinterpret its bulletin. It named none, and the article found no
accident caused by one. Skida answers this on its page: the forecaster's
assessment is unchanged, with the source, licence and original linked. We
do more interpretation than that (SLABS terrain, headlines), so a short
plain statement of which words are the provider's and which are ours is
worth having beside them. Seen in search only.

### Not for us

**12. Clinometer / on-site analyser / AR peak viewer** *(WhiteRisk, SnowSafe, Whympr)*
Device-sensor tools needing native APIs that calibrate badly in a
browser. WhiteRisk's Analyser is the serious version of this and it is
backed by the institute that authors the bulletin — a decision-support
tool carries a duty of care we are not positioned to take on, and our
liability disclaimer says so. Wrong product for us.

**13. GPS tracking, logbook, activity feed** *(Whympr)*
Strava's and Whympr's ground, defended by network effects and years of
recorded history. Nothing about a bulletin product gets better by adding
it.

**14. Webcams** *(Whympr)*
Genuinely useful, genuinely cheap to embed, and genuinely a distraction:
it makes us a worse version of a planning app rather than a better
bulletin. Revisit only if it turns out users open the map to check
conditions rather than to read the forecast.
**2026-11-08 scan update:** OpenSnow shipped a webcam map with live YouTube
streams in its 2026-27 release, so webcams are now a stated bet of the
category's strongest commercial player; the verdict above stands, but it is
the signal to watch for the "revisit" condition.

**15. Professional / instructor tooling** *(WhiteRisk PRO)*
Presentation decks and student licences serve avalanche educators, a
market SLF already owns with material it authored. No route in for us.
**2026-11-15 Skida update:** Skida is holding a separate Skida PRO webinar
for guides, so a small team is now going after the guide market from the
planning side rather than the teaching side. The verdict above stands. Our
main competitor moving there is worth knowing, but it is not a reason to
follow.
**2026-12-27 scan update:** Skida PRO is priced at €99 per guide per year.
One of its ideas works without a guide product: the **forecast is saved
with the briefing**, so a party can see later what it decided and on what
basis. A trip page that keeps the bulletin it was planned on would be the
consumer version.
