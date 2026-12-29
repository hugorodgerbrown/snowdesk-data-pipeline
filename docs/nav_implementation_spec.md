---
name: nav_implementation_spec
description: templates/includes/nav.html — wordmark_href, account and staff dropdowns, network menu, sync badge; no back link or calendar
status: current
last-reviewed: 2026-12-28
---

# Navigation implementation spec

Single Django template partial at
[`templates/includes/nav.html`](../templates/includes/nav.html), included on
every public page via `public/base.html`.

**The partial's own `{% comment %}` docstring is the source of truth for its
parameters and usage.** This page carries only what the docstring can't: the
layout rationale, and the decisions about what deliberately isn't in the nav.
Earlier revisions of this doc embedded a copy of the markup, which silently
drifted from the template — don't reintroduce one.

## What it renders

Left to right:

1. The Snowdesk wordmark at `text-lg`: the logo mark and the word, the mark
   alone in the installed app. It links to the map, or to `wordmark_href`
   where a page passes one (the bulletin page: the map on its region and day).
2. The right-side cluster: sync badge, then the connectivity symbol (which
   opens the network menu), then account auth, then staff admin.

### Right-side cluster

- **Sync badge** (SNOW-376) — a `[data-sync-badge]` pill, hidden at rest.
  `static/js/mutation_queue.js` reveals it with the live non-`failed`
  `queue:mutations` depth and swaps it to the `status-error` tokens once a
  queued mutation has permanently failed. It carries only `hidden` at rest;
  `inline-flex` is added by the script, so a count-zero badge never leaks a
  stray pill (SNOW-445). See [`docs/mutation-queue.md`](mutation-queue.md).
- **Connectivity symbol and network menu** (SNOW-748, SNOW-921) — a
  `[data-network-indicator]` `<summary>` rendered for every viewer, never
  hidden, whose glyph, colour and accessible name `static/js/pwa_offline.js`
  swaps between "using the network" and "not using the network" (the
  SNOW-921 traffic arrows beside it were retired on 3 Dec 2026). Pressing it opens the network menu —
  `includes/_connection_panel.html`, anchored beneath it — which holds the
  **Offline mode** switch (`[data-network-toggle]`, built on
  `includes/_switch.html`). It is a disclosure, so it carries
  `aria-expanded` / `aria-controls`, not `aria-pressed`.
- **Authenticated account** — an avatar button (first letter of the email)
  opens a dropdown holding "Trips" (SNOW-823, first, because a trip is
  indexed by when and the map has no index for that), "Settings" and "Sign
  out". Since SNOW-802/803 that is the whole menu: the region links and
  the list entries it once carried are map sheets now, and the
  `nav_subscriptions` context processor that fed the region links is gone
  ([`account-area-navigation-lives-in-the-nav-menu`](decisions/account-area-navigation-lives-in-the-nav-menu.md)).
  The offline-mode switch sat at the top of this menu until SNOW-921 moved
  it into the network menu above.
- **Not authenticated** — a single "Sign in" button to `/account/sign-in/`,
  which itself carries the "Create an account" link.
- **Staff overlay** — a cog button opens an admin dropdown (Component library,
  Push demo, Edit resorts, Edit locations — one item per editable estate
  since SNOW-755 — and Django admin). It is rendered *in addition to* the
  account avatar, so a staff user with an account sees both.

All three disclosures — the network menu and the two dropdowns — are native
`<details>` elements (SNOW-616), not scripted
ones. Opening, closing, Enter/Space and focus all work with JavaScript
disabled — which is what makes **Sign out** reachable without it, the one
control a user must be able to reach on a shared or borrowed device. The
inline script adds only click-outside and Escape-to-close; neither is
load-bearing.

## Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `wordmark_href` | str | Optional (SNOW-1772). Where the wordmark links instead of the bare map. |

## Usage per page

```html
{# Most pages (via public/base.html) — wordmark only #}
{% include "includes/nav.html" %}

{# Bulletin page — the map's header, the logo back to this day on the map #}
{% include "includes/nav.html" with wordmark_href=map_url %}
```

## Layout rationale (SNOW-445)

The `<nav>` spans the full page width so its `border-bottom` forms an
edge-to-edge rule, **and so does the inner row** — constrained only by its
`px-4` gutter. This deliberately no longer matches the 640px bulletin column:
capping the row at `max-w-narrow` left the wordmark floating at the left edge
of a centred column on wide screens, which read as a drift bug. The wordmark
now pins to the left viewport gutter and the auth cluster to the right.

## Deliberately absent

- **No hamburger menu and no secondary link list.** Everything in the bar is
  either wayfinding (the wordmark) or account state.
- **No Help link.** Help lives in the footer
  (`apps/public/templates/public/_site_footer.html`) only — it was removed
  from the header to declutter the bar (SNOW-445).
- **No back link and no calendar button** (SNOW-1772). The bulletin page,
  the only caller of either, now wears the map's header: "‹ Map" duplicated
  the wordmark's link, and the danger calendar it opened was removed. See
  [`docs/calendar.md`](calendar.md).
