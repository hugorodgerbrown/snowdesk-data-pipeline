---
name: design-system
description: Design handover — editorial and interaction principles, icon vs ellipsis rule, design tokens, the component layer, field guidance
status: current
last-reviewed: 2026-12-23
---


# Snowdesk — Design Handover

This document is the design-specific reference for the bulletin page: the
editorial principles that govern it, the design tokens and component layer it
is built from, the field-guidance content drafts, and the open design
questions. For background on Snowdesk's mission, audience, competitive
positioning, and product shape, see `README.md`.

**The governing principle is fidelity.** Snowdesk renders the provider's
bulletin *whole* — every field the provider published, verifiable against the
source link — and adds what the provider cannot: detail at a finer grain than
the warning region, and field observations from the people who were there. We
add to the bulletin. We do not edit it, summarise it, or leave parts of it out.

This replaces the earlier replicate-then-subtract method, under which the
design's next step was a pass to remove "anything that doesn't earn its place".
That premise inverted: completeness *is* the product, and the subtraction pass
was retired rather than completed —
[`decisions/bulletin-fidelity-over-simplification.md`](decisions/bulletin-fidelity-over-simplification.md)
records why. The principle is enforced mechanically, not by convention:
`tests/sentinels/fidelity.py` holds one row per CAAML path across the nine
sentinels, each either rendered or excluded with a written reason, and
`bin/fidelity-lint` fails the build when a field reaches no rendered surface
([`tests/sentinels/README.md`](../tests/sentinels/README.md)).

---

## Design tokens


The canonical source of truth for all tokens is [`src/css/main.css`](../src/css/main.css), which declares them in a Tailwind v4 `@theme` block. When the CSS and this document disagree, the CSS wins.

The full system — every token, the fonts, the `/_components/` registry rendered as real partials, and the map's layers, marks and controls — is published as the [Snowdesk Design System](https://claude.ai/artifact/6n3bKzXkQfr5QsANFDjPUq), synced from `main@40a5bb7` on 25 September 2026. [`DESIGN.md`](../DESIGN.md) at the repo root condenses it into the DESIGN.md format (YAML tokens plus prose) for coding agents and design tools. Both are copies of `main.css`, not sources; the tables below cover the core tokens only.

### Typography

- **Sans (body, UI):** `DM Sans`, system-ui fallback. Weights 400 / 500 / 600.
- **Mono (metadata, codes):** `DM Mono`, ui-monospace fallback. Weights 400 / 500.
- **Serif (reserved):** not yet chosen. A future restyling pass may introduce a serif for page titles, section headers, and rating names. Until then, sans is the only family in use.
- **Scale:** matches Tailwind defaults; prefer utility classes (`text-sm`, `text-base`, `text-lg`, `text-xl`) in templates rather than hard-coded sizes.

### Colour — surfaces and text (light mode)

| Token | Value | Purpose |
|---|---|---|
| `--color-bg` | `#f2f0ec` | Warm off-white page background |
| `--color-card` | `#ffffff` | Card surface |
| `--color-card-subtle` | `#fafaf8` | Card footer, admin strip |
| `--color-tag` | `#f5f3ef` | Problem tag / inner chip background |
| `--color-text-1` | `#1a1916` | Headings, primary labels |
| `--color-text-2` | `#6b6860` | Body, descriptions |
| `--color-text-3` | `#6e6b65` | Tertiary: dates, eyebrows, meta (4.67:1 on `--color-bg`, WCAG AA boundary — do not dim further) |
| `--color-border` | `rgba(0,0,0,0.09)` | Default border |
| `--color-border-strong` | `rgba(0,0,0,0.16)` | Emphasised border |

### Colour — dark mode overrides

Applied when `.dark` is present on `<html>`. EAWS danger colours intentionally do **not** change — they are a regulated international standard.

| Token | Light | Dark |
|---|---|---|
| `--color-bg` | `#f2f0ec` | `#1c1b19` |
| `--color-card` | `#ffffff` | `#2a2825` |
| `--color-card-subtle` | `#fafaf8` | `#23211f` |
| `--color-tag` | `#f5f3ef` | `#302e2a` |
| `--color-text-1` | `#1a1916` | `#edece8` |
| `--color-text-2` | `#6b6860` | `#a8a49c` |
| `--color-text-3` | `#6e6b65` | `#9a968e` |
| `--color-border` | `rgba(0,0,0,0.09)` | `rgba(255,255,255,0.09)` |

**The map surface stays light in both themes (SNOW-1334).** Every basemap the map draws is light, so the things that float over it (search, sheets, menus, roundels, cards, toasts, the date row and the scrubber) stay light in dark mode too. Dark mode covers the site nav and footer and every page off the map. A map surface's root carries `.map-surface-light`: the map page's content wrapper, the trip map and the meeting picker. Under `.dark` it restates every token above at its light value. A new map surface takes the class. Nothing inside one needs a dark variant, and `static/css/map.css` holds no `.dark` rules. Why: [`decisions/the-map-surface-stays-light.md`](decisions/the-map-surface-stays-light.md).

### Colour — interactive accent

| Token | Light | Dark | Purpose |
|---|---|---|---|
| `--color-accent` | `#2563eb` | `#3b82f6` | Primary action / focus ring |
| `--color-accent-hover` | `#1d4ed8` | `#60a5fa` | Button hover |
| `--color-accent-text` | `#ffffff` | `#ffffff` | Text on accent backgrounds |
| `--color-ring-selected` | `#3b82f6` | `#60a5fa` | Calendar selected-date ring |

### Colour — EAWS danger scale (theme-invariant)

Exact EAWS specification colours. Do not adjust for brand reasons — these are a recognised international standard. Each level has three variants: the saturated indicator, a muted tint for band backgrounds, and readable text colours for each surface.

| Level | Indicator | Tint | Text on tint | FG on saturated |
|---|---|---|---|---|
| Low | `#ccff66` | `#e8ffb8` | `#3a5a00` | `#1a1916` |
| Moderate | `#ffff00` | `#fff7b8` | `#4d4500` | `#1a1916` |
| Considerable | `#ff9900` | `#ffe5c2` | `#5c3000` | `#1a1916` |
| High | `#ff0000` | `#ffd9d9` | `#6b0000` | `#ffffff` |
| Very high | `#820100` | `#1a0000` (inverted) | `#ffffff` | `#ffffff` |

### Colour — status feedback

| Token | Light BG / text | Dark BG / text | Purpose |
|---|---|---|---|
| `--color-status-error-*` | `#fee2e2` / `#991b1b` | `#451a1a` / `#fca5a5` | Error flash / badge |
| `--color-status-warning-*` | `#fef3c7` / `#92400e` | `#452a0a` / `#fcd34d` | Warning flash / badge |
| `--color-status-success-*` | `#d1fae5` / `#065f46` | `#14332a` / `#6ee7b7` | Success flash / badge |
| `--color-status-info-*` | `#dbeafe` / `#1e40af` | `#1e2a4a` / `#93c5fd` | Info flash / badge |

The info-callout ramp (`--color-callout-info-bg` / `-border` / `-text`) backs `includes/_callout.html`; there is no warning ramp — a warning callout uses the `status-warning` pair. See `src/css/main.css` for the full set.

### Radii

| Token | Value | Purpose |
|---|---|---|
| `--radius-card` | `12px` | Outer card shell |
| `--radius-tag` | `8px` | Problem tag, inner chips |
| `--radius-sm` | `6px` | Small tag badge, callout icon |
| `--radius-pill` | `4px` | Timing badge, period pill |

### Layout

| Token | Value | Purpose |
|---|---|---|
| `--breakpoint-tablet` | `600px` | Single-column → two-column |
| `--breakpoint-desktop` | `960px` | Two-column → grid |
| `--container-card-mobile` | `390px` | Single-column mobile max-width |
| `--container-narrow` | `640px` | Bulletin column, nav inner, sheet (`max-w-narrow`) |
| `--container-wide` | `720px` | Legal / info pages (terms, privacy) |
| `--container-grid-max` | `1200px` | Multi-column grid max-width |

Content column inside `<nav>` and primary body copy: **640px max-width** (`max-w-narrow`), centred (see `templates/includes/nav.html`).

### Token rules

- Never hard-code hex values in templates or new CSS. Reference the token.
- Use Tailwind utility classes (`text-text-1`, `bg-card`, `rounded-card`, etc.) in templates; custom CSS lives in `src/css/main.css` only when a utility can't express it (generated content, data-attribute selectors, HTML resets).
- When contrast matters, use `text-text-1`, `text-text-2`, or the `--color-eaws-*-text` tokens. `text-text-3` sits on the WCAG AA boundary — never dim it further with `opacity-*`.
- EAWS tokens are theme-invariant by design: their saturated backgrounds don't change in dark mode, so their foreground text mustn't either (`--color-eaws-*-fg`).

## Design direction

A condensed brief of the editorial character. Expanded reasoning is in "What Snowdesk's design has to do" and "Editorial principles for the page" below.

- **Character:** calm, confident, quietly expert. Closer to a well-edited publication than a software dashboard. Treat the reader as a thoughtful adult making real decisions.
- **Voice:** direct, unpatronising, no extreme-sports energy, no emojis, no cheerful disclaimers hiding uncertainty. Content should survive being pasted into a WhatsApp group without feeling out of place.
- **Mission lens:** Snowdesk shows the provider's bulletin **in full**, and adds the context the provider cannot. Completeness is the product; the visual language must carry a long, uneven document without making it feel heavy.
- **Hierarchy:** provider content is primary; Snowdesk-added content (day-character labels, field observations, field guidance) is visually distinguishable and deferential.
- **Restraint as a rule:** new features arrive in the same restrained idiom — small, quiet, deferential to the existing hierarchy. Do not add visual weight or accent colours to make additions feel "important".
- **Asymmetry is honest:** uneven CAAML data should produce visibly uneven blocks. Do not fabricate structure for symmetry.
- **Never recommend behaviour:** characterise, explain, do not tell users to go or stay.
- **Conservatism:** when in doubt on characterising a borderline day, be cautious. The cost of the opposite error is not comparable.

The editorial test for any addition: look at the page and ask whether it still feels like editorial content or whether it's drifted toward dashboard. If the latter, rework.

---

## What Snowdesk's design has to do

Before diving into specifics, the design exists to support a particular product framing that should shape every visual decision:

Snowdesk shows the **real bulletin**, not a simplified reading of one. A user can follow the source link and check: nothing the provider published is missing, softened, or paraphrased away. That claim is the product's foundation — it is what makes Snowdesk safe to rely on for a decision, and it is what a competitor shipping a prettier summary cannot copy without doing the same work. On top of it, Snowdesk adds what the provider does not offer: community field observations and cross-provider coverage in one place.

This framing has a load-bearing implication for design: the page has to carry a long, structurally uneven document without becoming exhausting. The work is hierarchy, pacing and restraint — deciding what is loud, what is quiet, and what is behind a disclosure — never deciding what to drop. Where a section is genuinely secondary, the answer is a collapsible panel, not a deletion.

It also means the product treats users as thoughtful adults making real decisions, not as students of avalanche science and not as casual consumers who need to be alarmed. The visual language needs to express respect for the reader's intelligence and time. Calm, confident, quietly expert. Closer to a well-edited publication than a software dashboard.

The cleanest test as features get added: look at the page and ask whether it still feels like editorial content or whether it's drifted toward dashboard. If the latter, the addition needs to be reworked, not because it's wrong as a feature but because the visual character of the page *is* part of the product, not separate from it.

## Why the page renders the bulletin whole

The page follows the structure the provider authors the bulletin in — the same information architecture WhiteRisk renders, because neither of us invented it. That is the canonical SLF/EAWS layout, and following it is fidelity rather than imitation: a reader who goes on to open the source bulletin directly meets a document they already know how to read.

Two consequences follow, and they are the ones that matter in review:

1. **A field the provider published gets a surface.** If a CAAML path has no home on the page, that is a bug, not an editorial choice — and `bin/fidelity-lint` will say so. The legitimate way to decide a field is not worth showing is to write the exclusion reason into `tests/sentinels/fidelity.py`, where a reviewer can audit it with `bin/fidelity-lint --show-exclusions`.

2. **Length is managed, not avoided.** A bulletin on a complex day is long because the day is complex. Collapsible panels, quiet metadata strips and clear section boundaries are how the page absorbs that. `templates/includes/_collapsible_panel.html` is the workhorse.

What Snowdesk does *not* replicate is the parts of WhiteRisk that belong to WhiteRisk's own app, rather than to the bulletin: the Close button (an artefact of their modal-over-map architecture) and the Explanation modal (educational scaffolding for their course business). Dropping those was never in tension with fidelity — they are not the provider's content.

## Canonical layout


The single-day page is the canonical product surface. It renders one bulletin for one micro-region for one validity period. The structure, top to bottom:

**1. Page chrome.** Region name, date and validity window, prev/next day navigation. WhiteRisk has a "Close" button here because their bulletin opens as a modal over a map; Snowdesk's bulletin is the page itself, so there is no Close button.

**2. Bulletin headline band.** A coloured strip showing the bulletin's danger rating(s). On a simple day this shows one rating (e.g. `3- Considerable`). On a variable day this shows two ratings with a transition arrow (e.g. `2+ Moderate → 3 Considerable`) and a one-line note that hazard changes through the day. **Always present** — not a variable-day affordance.

**3. Rating block(s).** One block per `dangerRating` in the CAAML data. Each block is a self-contained container with:
   - A coloured header strip naming the rating and a one-line scope (e.g. `Considerable (3)  Wet snow, as the day progresses`).
   - An aspect/elevation row immediately below the header. The aspect rosette and elevation pictogram come from the structured CAAML fields. **Asymmetry is honest:** dry-side problems usually carry these structured fields; wet-side problems often don't, and the row is sparser or absent. Don't fabricate data to make blocks look uniform.
   - One row per avalanche problem in the block: the EAWS problem icon, the problem name, and the SLF prose comment in full. No truncation, no expand-to-read-more.

   On a simple day there is one block. On a variable day there are two stacked vertically. The block container is the unit of layout — not the page, not the problem.

**4. Bulletin metadata.** Issue time, valid-until, next-update. Three small fields in a thin strip.

**5. Snowpack and weather section.** A section heading followed by four sub-blocks rendered from SLF prose:
   - **Snowpack** (`snowpackStructure.comment`)
   - **Weather review** for yesterday (`weatherReview.comment`) — includes structured Fresh snow, Temperature, Wind subheadings
   - **Weather forecast** for tomorrow (`weatherForecast.comment`) — same structured subheadings
   - **Outlook** (`tendency[].comment`) — multi-day forward outlook, prose only

   These fields ship from SLF as **HTML strings** with `<h1>`, `<h2>`, `<p>`, `<ul>`, `<li>` tags. The structured Fresh snow / Temperature / Wind subheadings WhiteRisk shows are literal `<h2>` tags in the source HTML. No parsing required — sanitise (allow only the tags listed; bleach is the right tool) and render.

**6. Footer.** Provider attribution. The page-specific footer was removed in SNOW-80: the global `_site_footer.html` carries the attribution requirement, and adjacent regions are reachable from the masthead deep-link (SNOW-81).

## Editorial principles for the page

These are the principles that should govern any addition or change to the page design. They're derived from longer conversations about Snowdesk's positioning and should be treated as constraints, not suggestions.

**Never recommend behaviour.** Snowdesk characterises the day and explains the bulletin. It does not tell users to go or to stay. The line between "information" and "judgement" exists for good reasons in Swiss avalanche culture, and crossing it has real consequences. Even features that introduce Snowdesk's own interpretation (the day-character labels) are deliberately descriptive rather than prescriptive.

**The provider is the authoritative source, and the page should make this visible.** The bulletin prose comes from SLF, ALBINA or Météo-France; Snowdesk renders it faithfully. Anywhere Snowdesk adds its own content alongside the source — plain-language sentences, day-character labels, field observations, field guidance — the visual treatment must distinguish the Snowdesk layer from the provider layer so users can tell which content comes from where.

**Render everything; add alongside, never instead.** Snowdesk-derived content sits next to the provider's, and never displaces it. When a surface feels crowded, the move is to change the hierarchy — quieten, group, collapse — not to remove what the provider published. "This section is long" is not a reason to drop it; it is a reason to give it a disclosure.

**Asymmetry is honest.** The CAAML data is uneven: dry-side problems carry structured aspect/elevation fields; wet-side problems often don't. Rating blocks for the two sides will visibly differ. Don't fabricate or NLP-extract structured data from prose to make blocks look uniform. The visible difference is a faithful reflection of how the provider authors the bulletin.

**The templating table is the highest-leverage editorial work in the project.** A bad sentence in a problem block fails the user directly. Hand-write every template. Review with an experienced tourer or guide. Test against real bulletins across a variety of conditions. Faithfulness beats cleverness; clarity beats polish.

**When in doubt, be conservative.** The cost of characterising a borderline day cautiously is a mild user complaint. The cost of the opposite error is not comparable.

**The voice is calm, confident, quietly expert.** Direct and unpatronising. No extreme-sports energy. No emojis. No cheerful disclaimers hiding uncertainty. The tone should survive being pasted verbatim into a WhatsApp group without feeling out of place.

**Restraint is part of the brand.** When adding new content (field guidance, day-character labels, change indicators), the temptation is to add visual weight or accent colours to make additions feel "important." Resist. New features should be added in the same restrained idiom — small, quiet, deferential to the existing hierarchy.

## Interaction principles

The editorial principles above govern what a surface *says*. These govern
how it *behaves* — where a control goes and what shape it takes. They are
constraints in the same way, and for the same reason: a user who has
learned one surface should not have to relearn the next.

Unlike the three numbered rules in AGENTS.md's design-system section, these
have **no linter behind them**. `ds-lint` cannot count a row's calls to
action or judge whether a menu is in the expected order. They hold because
a reviewer holds them.

**Consistency: put things where the user expects them.** A new menu adopts
the order an existing one established and drops the items that do not
apply, rather than inventing its own. The route row's menu is Plan a trip,
Share, Rename, Delete; a saved pin has no route to plan a trip off, so its
menu is Share, Rename, Remove — the same order with one item gone, not a
new order. Destructive is last on every list in the product, so the control
that cannot be undone is always in the same place. The test is whether
somebody who has used one menu can use the other without reading it.

**In a restricted area, one CTA is a bare icon and two or more collapse
into a "…" menu.** A restricted area is any surface where horizontal space
is contested — a map overlay, a sheet, a panel row. The threshold is
**two**, not three: a row with exactly Rename and Remove gets a menu.

This reversed an earlier ruling, and the reversal is worth knowing about
because the old reasoning was good. SNOW-658 required a visible destructive
control on every row — one tap rather than two, in the same place every
time. SNOW-830 narrowed that for the routes row alone, when four inline
controls squeezed the route's own name down to "Mont Fort – Ba…"; the name
is the thing a user scans a list by, and one trigger buys it back. The rule
above generalises that: past one control, the row's own identity loses to
its actions, and identity matters more. It was first written down in
`templates/includes/_map_downloads_row_actions.html`.

The consequence worth stating plainly: **a row that gains a second action
changes shape.** That is not scope creep in the ticket that adds the
action — it is the rule being applied at the moment it starts to bite.

**One exception: the observation row's one-item menu (SNOW-1479).** An
observation row's only action is Delete, which by the rule above would be a
bare trash icon. It sits behind a "…" menu holding Delete alone, so that
every Saved list (Places, Routes, Trips, Observations, Downloads) carries its actions
behind the same trigger in the same place, and a destructive control is
never the one bare icon in a list whose siblings all hide theirs. A row
with no action at all (a trip the reader only joined) has no menu.

**Another exception: a toast that asks something.** A toast is a single line
of text, not a row: it has no name for its actions to crowd out, which is
the reason the rule exists. So when a toast asks the reader to choose, the
choices sit on its line as text buttons, as many as the question has (two
at most so far), rather than behind a "…" menu that would hide the
question's own answers. The map's slow prompt, "3D is running slowly here ·
Switch to 2D · Keep 3D" (SNOW-1463, Hugo's wording), is the first; the
"Test this device" link on the `why-slow` line is the one-action case of
the same shape.

**A third exception: the place review's sheet (SNOW-1616).** On
`/map/?edit=places` a place candidate's object sheet carries Approve, Rename
and Drop as three buttons, not a bare icon and a "…" menu. Hugo chose this
on 2 Dec 2026: the sheet is a superuser tool for some 3,000 reviews, where
speed matters and each decision should be one click. The order is the Routes
row's (rule 4): Approve first, as the primary action, and Drop, the
destructive one, last.

### Map panels: what opened it decides its shape

Map panels are built on `templates/includes/_overlay_sheet.html`, with
one exception: the route's object sheet is its own partial,
`templates/includes/_route_rail.html`, which carries the same detent marks
and handle. Either way a panel comes in one of three named kinds, and **the kind is decided by what the reader did to open it**, not
by what the panel holds. On a phone they differ in shape; on a desktop they
differ in side (below).

| Kind | Opened by | On a phone | Detents | Closed by | Today |
|---|---|---|---|---|---|
| **Object sheet** | Tapping a thing on the map | Full width, slides up from the foot, covers the map controls at half and full | `peek,half,full`, narrowed by content | Its ×, a drag below peek | Region, route, place (resort, saved pin), weather |
| **Roundel panel** | A map-control roundel | The phone card at the foot, over the roundel column (SNOW-1486, SNOW-1517) | None; Saved `half,full` as a card | On a phone its × (Escape and a tap outside also work where the panel has them); on a desktop also a second tap on the roundel that opened it; Saved also a drag down from half | Saved (Places, Routes, Trips, Observations, Downloads; the frame roundel opens Saved › Downloads since SNOW-1518), Layers, Map key, Help, terrain filter |
| **Form panel** | An action that starts a task | Docked at the foot; in a Saved sheet, the card as tall as the form (`data-sheet-fit`) | None; a Saved card's handle is inert | Submit, cancel, or the shared dismissals (×, Escape, a tap outside, another overlay opening); never a drag | Report, New pin, rename favourite, sign in |
| **Tab panel** | A tab of the installed phone app's bar (SNOW-1476) | The phone card, above the bar (SNOW-1486) | Saved `half,full` | Its tab (a toggle), the Map tab, another tab, its × | Saved (Places, Routes, Trips, Observations, Downloads); Help opens the "?" menu, the same card |

**Object sheet.** The reader asked "what is this?" about a place on the
ground, so the sheet answers in stages and gives the ground back: peek is a
one-line summary with the map clear, half adds the detail, full holds the
rest. It covers the roundels because the reader's attention is on the
object, not the controls. The sheet is the only kind with a drag handle.

**Roundel panel.** The reader asked a control to show a list or a setting,
and that control stays in charge: tapping the same roundel closes the
panel, tapping another switches to it. On a desktop the panel therefore
sits beside the roundel column and never covers it, and a second tap on
its roundel closes it. On a phone every roundel panel (Saved, Layers, Map
key, Help, downloads) is the same bottom card
([`one-sheet-design-on-a-phone.md`](decisions/one-sheet-design-on-a-phone.md)),
and at half and full height it covers the column, the opening roundel
included, so × is the way out: the reader closes it with its × before
reaching another roundel (SNOW-1517). Escape and a tap outside still
close a panel that had them; at Saved's peek the roundels stay tappable.
**Every roundel panel opens on one header** (SNOW-1523):
`includes/_sheet_header.html` with the glyph of the roundel that opened it
(`icon_template`), the panel's name and ×, at every width and in one icon
size, title size and × position: Help, Layers, Map key, Today and the
new-observation form; Saved draws its tabs there instead. (Layers'
Conditions | Terrain tabs sat on the row under it until SNOW-1586.) Today keeps its re-tap, because its sun sits in the date row, not the
column. That is a choice, not a gap (Hugo, 17 Oct 2026,
SNOW-1106): a panel stopped short of the column was built and shown, and
the full-width list was judged worth the extra tap; revisit only if
readers complain. A list has no one-line summary to peek with either. This
is why SNOW-1102 (lists as slide-up sheets) was cancelled on 17 Oct 2026:
built, it hid the very roundel that opened it, and the list stopped being
something the reader could toggle.

**Form panel.** The reader is part-way through a task. A swipe that might
have been meant as a scroll must never throw away what they typed, so it
has no detents and no drag-to-close. It still closes on the dismissals
every map overlay shares (its ×, Escape, a tap outside, another overlay
opening), and those discard what was typed; guarding a half-written form
against them would be its own ticket.

**Where it opens: beside what opened it (21 Oct 2026).** On a desktop an
object sheet is a **selection**, so it docks in the left column under the
search pill it was picked from; roundel and form panels inset on the right,
beside the roundel column that opened them. The left side is what you have
selected; the right is the map's controls. Four rules
come with it: a surface opens beside its trigger; one object sheet at a
time, at every width (the route panel shares the column); on a desktop a
side panel covers the roundels under it and moves nothing (8 Nov 2026); and a sheet takes focus without drawing a ring round itself.

**One exception to the first rule: Saved docks left (SNOW-1481).** The star
roundel is on the right, but Saved, the reader's own lists, opens in the
left column under search, where the installed app's Saved sits on a phone
(Hugo's call). On a phone it is the one sheet card (below).
Why: [`docs/decisions/saved-is-one-panel-on-every-screen.md`](decisions/saved-is-one-panel-on-every-screen.md).

**One sheet design on a phone (SNOW-1486).** Below 640px, in the app and a
phone browser, every map sheet is one card (every sheet since
15 Nov 2026: Saved, Today, Help, New pin and the object sheets): the same
12px inset each side, the card's corners and the glass shadow; a grab
handle, then the title and × on one row. **One mechanic sets every
sheet's height**: peek is one height for all, the title row only (`--map-sheet-peek`, 92px),
half fits the content up to half the screen and is offered only when the
content is taller, and full fits the content up to just under the date
row (`--map-sheet-room`), so any two sheets whose content overflows stand
exactly as tall at full. A switch from one sheet to another swaps in
place: the new sheet starts at the old one's height and moves once to its
own. Saved opens at half; a drag down from its lowest detent closes it. It hides no
roundel and moves no camera, so at half it may sit over part of the
right-hand roundels; × closes it. A task (`data-sheet-fit`: New pin, the
report form, a saved confirmation) and the "?" menu are as tall as their
content, never past the date row; a task's handle does not drag. Why:
[`docs/decisions/one-sheet-design-on-a-phone.md`](decisions/one-sheet-design-on-a-phone.md).
Why, and the option declined:
[`docs/decisions/a-panel-opens-beside-what-opened-it.md`](decisions/a-panel-opens-beside-what-opened-it.md).

**Tab panel.** Only in the installed app on a phone, where the bar
replaces the roundels that would otherwise open these lists; elsewhere the
Saved rail's roundels open the same Saved panel as a roundel panel
(SNOW-1481; one roundel per tab since SNOW-1520). The tab stays
in charge, as a roundel does: its tab closes it and another tab swaps it.
A Saved tab switch keeps the card where it is, at the same height, and
replaces only its content (Hugo, 8 Nov 2026; the height since SNOW-1486).
Object sheets still open over the map above the bar.

A Saved panel's header is the star and **Saved** with the ×, at the icon
and title size every panel header uses, then five icon tabs
(`includes/_saved_tabs.html` — Places, Routes, Trips, Observations,
Downloads; only the selected one shows its name) and a + roundel
(`includes/_saved_add_roundel.html`) right beside them on the row below
(SNOW-1479; one layout on every screen since SNOW-1518, which retired the
phone's **Saved items** and the desktop's untitled row). Every reader sees
all five tabs; a list a visitor cannot have asks them to sign in. The
sheet's subtitle and section label are hidden, as is the foot's add button
the + replaces (Downloads keeps its foot: the budget meter since 19 Nov
2026, when Sync all left it); the × shows on every screen. Each tab's + does that list's add:
Places drops a pin, Routes opens the Find / Create / Upload menu, Trips
opens a menu of the reader's routes to plan a trip from, Observations
starts a report, and Downloads frames a custom area, with a "…" (Copy
report) beside it.

**The Saved rail (SNOW-1520).** Off the app, each Saved tab has its own
roundel in a column down the map's left (`public/partials/_map_saved_rail.html`,
component library `map-saved-rail`): Places, Routes, Trips, Observations,
Downloads, top to bottom in the tabs' order, from the one `saved_choices`
list the tabs loop over, each wearing its tab's glyph. The five are one
glass capsule, the right-hand column's own size, hairlines and tokens, and
the roundel for the tab on show inverts. On a desktop the rail hangs under
search and the Saved card docks beside it; on a phone it hangs under the
date and the card covers it. On a viewport 600px high or less the five fold
behind one star (the **Saved flyout**), which opens them as a horizontal
row in the same order, beside search from 640px wide; a choice, the star
or a tap outside folds it
([why](decisions/a-short-viewport-folds-saved-into-a-flyout.md)).
Why:
[`docs/decisions/the-installed-phone-app-has-a-tab-bar.md`](decisions/the-installed-phone-app-has-a-tab-bar.md).

A new map panel picks its kind from the "Opened by" column before anything
else. When a row in a roundel panel leads to one thing on the map, that
thing is shown in its **object sheet**; a roundel panel never grows detents
to become one (the Saved card's half and full are a list's heights, not an
object's). Mechanics, and why phones
only: [`docs/decisions/sheet-detents-are-phone-only.md`](decisions/sheet-detents-are-phone-only.md).

### A phone panel's two sides

A phone subject panel (Avalanche, Weather, Terrain, Routes, Saved) has a front
and a back, and the "?" beside its × turns it over (SNOW-1757, SNOW-1766).

1. **The front says what I can do. The back says what it means:** what changes
   on the map, when there is data, and where its limits are.
2. **Both sides have the same title.** The lit "?" says which side is up.
3. **The "?" does not move.** The back stands at the front's height and
   scrolls, so a second tap in the same place turns it back.
4. **A layer's name is a noun**, the same on both sides, in Layers and in Help:
   "Steep terrain", not "Display steep terrain".
5. **A warning that matters to a decision is on the front or the map too**,
   never only on the back. Exceptions are in
   [the decision record](decisions/phones-get-one-bar-by-subject.md).

### A selected map object

Hugo stated this rule on 4 Dec 2026, when it reached the wildlife rest
zones: *when an object is selected and an info sheet opens relating to it,
all others of the same type should dim, and a leader should connect the
sheet to the object.* A reader should never have to work out which of a
dozen lines or shapes the sheet is talking about.

While an object's sheet is open:

1. **The object is lit.** It shows at full strength. One drawn muted at
   rest is lit as if it were not: a wildlife rest zone out of its protected
   period is lit as one in force, and the sheet says whether it is
   protected that day.
2. **Every other object of its kind dims** to `SELECTION_FADE` (0.3) of its
   own opacity, the GPX Explorer's fade. `route_drawing_core.js`
   `selectionPaint` applies it to any fill, line, circle or symbol layer; a
   layer's `lit` names the opacities the selected object takes instead of
   its own.
3. **A leader joins the sheet to the object**: dashed, with a notch on the
   sheet's edge (`route_leader_core.js` draws the path). `sheet_leader.js`
   serves the object sheets, `route_leader.js` the route panel. An area's
   leader ends where it was tapped, or on its outline nearest there when the
   sheet covers the tap. No line is drawn to an object the sheet covers.
4. **Other kinds are left alone**, unless a decision groups them: saved
   routes and SAC tours count as one kind and dim each other. A wildlife
   rest zone is legally binding, so no other selection ever dims the zones,
   and a zone's selection dims no route.
5. **It clears with the sheet.** Its ×, Escape, a tap on empty map or
   another object sheet opening puts every object back; a tap on another
   object of the kind moves the selection to it. The camera stays where the
   reader put it; a "…" menu's Zoom to is the way in.

Where lines overlap, "a tap on another object of the kind" means a tap
clearly nearer it. The selected line keeps a tap unless another line is
more than 4px nearer, so a tap on it where others run alongside places its
point rather than moving the selection; with nothing selected the nearest
line takes the tap, and the one drawn on top breaks a tie
(`map_lines_core.js` `pickLine`, SNOW-1735;
[every-line-is-on-the-map](decisions/every-line-is-on-the-map.md)).

Where it holds: saved routes and SAC tours, wildlife rest zones, map pins
and weather symbols. Pins are one kind (resort dots, saved pins and saved
places), so a resort's sheet dims the saved pins too; which pin layer gets
what is `map_point_selection_core.js`'s. The place sheet on the reader's
own position dims nothing: it is not a pin.

## The component layer

Tokens are only half the system. The other half is the set of partials and
template tags that own a *shape*, so the same card, button or page title is not
re-typed as a utility string in the next template. The rules and the guards
that enforce them live in `AGENTS.md` ("Design system"); this section records
what the layer is for and where its edges are.

**Reuse first, extract second, inline never.** The registry in
[`apps/design_system/design_tokens.py`](../apps/design_system/design_tokens.py) is the
canonical inventory, rendered for browsing at the staff-only `/_components/`.
A new partial is not finished until it has a registry entry and a variant
fixture in [`apps/design_system/_component_fixtures.py`](../apps/design_system/_component_fixtures.py).

**All icons are in the library** (Hugo, 5 Nov 2026). The static SVG assets
(favicons, EAWS pictograms, weather icons) are the "Icons" foundation; the
house stroke glyphs — every `_icon_*.html` partial
([why they are partials](decisions/ui-icons-are-house-stroke-partials.md)) —
are the "UI icons" foundation at `/_components/?slug=ui-icons`, one card per
glyph drawn at its default size, at the 24px grid size and at the sizes and
states its header documents, with its include line and parameters. A new
glyph adds one line to `ICON_PARTIALS` in
[`design_tokens.py`](../apps/design_system/design_tokens.py), alphabetically;
[`tests/design_system/test_design_tokens.py`](../tests/design_system/test_design_tokens.py)
fails on an `_icon_*.html` in any template directory that is not listed, and
on a default size or parameter list that has drifted from the partial's
header.

**Ordinary pages are in the system too.** This was the layer's blind spot for
most of the project's life: the bulletin and map surfaces were thoroughly
componentised while the legal pages, the help and observation pages and the
accounts forms stayed as inline utility strings, and drifted into near-miss
variants of each other — nine page shells differing by one class, three page
titles differing by two. SNOW-672 brought them in. A page is a page; if it
renders a title, a shell or a form field, it uses the component.

**Four kinds of component, and when to reach for each:**

| Kind | Use when | Example |
|---|---|---|
| Include partial | The shape has content slots and variants | `_button.html`, `_page_title.html`, `_form_field.html` |
| Block tag | The shape *wraps* arbitrary page content and owns the wrapper element | `{% card %}` in [`apps/public/templatetags/components.py`](../apps/public/templatetags/components.py) |
| Class-string tag | The element stays in the template — it carries its own attributes — and only the classes are shared | `{% page_shell_classes %}`, `{% input_classes %}`, `{% select_classes %}`, `button_classes` |
| CSS component class | The shape styles *descendants* it does not author | `.slf-prose`, `.legal-prose`, `.text-link` in [`src/css/main.css`](../src/css/main.css) |

Two of these are worth stating plainly.

A **class-string tag** rather than a block tag whenever call sites need their
own attributes on the element. The page shell is the case that settled it: two
of its nine pages carry `data-testid` and `data-resort-id`, so a
`{% page_shell %}` block tag would have needed an attribute escape hatch on
day one. Sharing the class string alone shares exactly the part that drifted.

A **CSS component class** is the exception to "no custom CSS", and it is
narrow: when the markup inside a block is not written in the template —
provider HTML, a long legal document — a wrapper class with descendant rules
is the only treatment that reaches it.

**Where the line is.** Not every repeated string is a component. Twenty-two
places draw a `border-t border-border` rule with some top spacing, in twelve
distinct class strings — a menu separator, a card footer, a settings group, a
panel foot. That is not drift, it is four different spacings doing four
different jobs, and the shared part is already two token-based utilities that
no abstraction would shorten. The test is whether the sites are trying to be
the same thing. Nine page shells were; twenty-two rules are not.

**Class strings built in JavaScript are template class strings.** A string
assembled in `static/js/` reaches the page exactly as one written in a
template does, which is why `bin/ds-lint` scans both. When two modules need the
same string, it belongs in one shared helper, not copied into each.

## What the replica delivered

The replication pass is complete and shipped. It built the canonical layout above against the existing data pipeline: the single-day route and view, the rating-block partial, the always-present headline band driven by `customData.CH.aggregation`, safe rendering of provider prose HTML through the `snowdesk_html` filter, and the metadata strip.

Two of its eight original tasks did not survive contact:

- **The list view move was dropped.** It proposed relocating a ten-bulletin scrolling list to `/<region-id>/history/`. That route was never built and the list view no longer exists in that form — `/random/` is now a permanent redirect to `/examples/random/`, which renders a single bulletin inline. There is no phantom work here to pick up.
- **The side-by-side screenshot test against WhiteRisk was superseded** by `tests/sentinels/test_fidelity.py`, which asks a stricter question: not "does this look like WhiteRisk" but "did every field the provider published arrive on the page".

## Additions on top of the provider's bulletin

These add Snowdesk's own layer alongside the provider content. They are no longer gated behind a phase plan — each is independently shippable, and the fidelity principle already settles the question the old plan was waiting to answer.

- **Day-character label and day summary.** *Shipped.* Sits between the bulletin headline band and the first rating block. The label comes from the cascade below; the one-line summary beside it is selected per bulletin from an 80-cell matrix keyed on how the day moves, what level it reaches, and whether its problems leave surface evidence — [`docs/day-summary.md`](day-summary.md). Derived by `compute_day_character` in [`apps/bulletins/services/render_model.py`](../apps/bulletins/services/render_model.py) and rendered via `templates/includes/day_character_callout.html`.
- **Field guidance beneath each problem's provider prose.** *Shipped — SNOW-673.* Rendered at the foot of every problem card in `public/_rating_block.html`, below a rule, in a collapsible "Field notes" panel that is **closed by default**, and credited to the SLF interpretation guide rather than to Snowdesk — we're paraphrasing SLF, not authoring novel guidance. The credit reads "Source: SLF Avalanche Bulletin Interpretation Guide" and links the guide's [landing page](https://www.slf.ch/en/avalanche-bulletin-and-snow-situation/about-the-avalanche-bulletin/interpretation-guide/), not the PDF — SLF treats only the current online version as binding, so a PDF URL would pin an edition and go stale. The rule sits outside the panel so the provenance boundary is drawn whether the panel is open or shut. The panel is `includes/_collapsible_panel.html` in its `bare` form — no card chrome, since it is nested inside a card that already has some. Collapsing is a deliberate trade: a busy level-3 day grew ~31% longer with every note expanded, and the notes are reference material a reader consults rather than reads through. Absent entirely when the problem type has no entry. See "Field guidance" below.
- **EAWS glossary terms inside the prose.** *Shipped — SNOW-853.* When provider prose uses a term from the [EAWS glossary](https://www.avalanches.org/glossary/) — *avalanche prone location*, *weak layer*, *melt-freeze crust* — the word itself becomes the affordance: a dotted underline in `--color-text-3`, and a tap opens the standard's **verbatim** definition in a native `[popover]`. There is no JavaScript and no glossary page; the teaching happens where the question arises. The definition text is EAWS's, not Snowdesk's, and the popover links its own anchor on the source page to say so — the same provenance rule as the field-guidance credit above, one notch stricter, because a definition is quoted rather than paraphrased. The markup is spliced into the sanitised prose by `snowdesk_html`, not written in a template, so `.glossary-term` / `.glossary-def` / `.glossary-src` live in `main.css` as CSS component classes (the same exception `.slf-prose` takes) and `bin/ds-lint` cannot see them — token compliance there is a review-time check. `/_components/` documents the shape under **Glossary term in prose**. See [`docs/decisions/glossary-terms-injected-after-sanitisation.md`](decisions/glossary-terms-injected-after-sanitisation.md).
- **Bulletin diffing logic and change strip.** *Open.* Backend-first: produce a structured diff between consecutive bulletins for the same region using CAAML fields (not prose). Then add a quiet visual strip at the top of the page when material changes have occurred. *Absent* when nothing material has changed — the absence is part of the design.
- **Serif-headline restyling pass.** *Open.* Whether to introduce a serif treatment for `h1`/`h2` elements (page titles, section headers, rating names). Restyling after the structure settled is safer than restyling speculatively.

## Field guidance

The shipped text lives in [`apps/public/field_guidance.yaml`](../apps/public/field_guidance.yaml) — one entry per EAWS problem type, loaded by `apps/public/guidance.py` and attached to every problem card by `_build_problem_card`. It is **not** restated here: this document used to carry its own drafts alongside the YAML, and two copies of a safety text with no owner is precisely the drift the component work of SNOW-672 spent a PR removing. Read the YAML.

What the entries are, and the constraints on editing them:

Each is one paragraph, paraphrased from the SLF Avalanche Bulletin Interpretation Guide (November 2025 edition) — specifically its "Identification of the problem in the field" and "Travel advice" sections — and written in the Snowdesk voice: calm, direct, faithful to the source but rewritten for accessibility. They are sized to sit beneath the provider's prose in a problem card.

- **They paraphrase; they do not author.** The credit line on the page says so. A note that adds advice SLF does not give is a defect, however sensible the advice.
- **They never recommend behaviour.** Same rule as the rest of the page: characterise and explain, don't tell the reader to go or stay.
- **Markup is limited to what `snowdesk_html` allows** (`strong`, `em`, and the structural tags) — everything else is escaped, so a `<b>` reaches the reader as literal characters. That was a real bug in `wet_snow` until SNOW-673.
- **A type with no entry renders nothing.** Adding a problem type does not oblige you to write a note for it; leaving it out is a supported state, not a gap.
- **All entries want review by an experienced tourer or guide**, and checking against the SLF source to be sure no nuance was lost in compression.

## The day-character model

> **Hidden for now (2026-10-23).** The callout is off on every bulletin page
> and map sheet: the copy was not good enough and it distracted from the
> bulletin. The label and summary are still computed onto the panel context;
> `SHOW_DAY_CHARACTER` in `apps/public/bulletin_panels.py` turns the callout back on.

The interpretation layer Snowdesk adds on top of the provider's bulletin. It's documented in the README but worth restating here because the design implications are specific.

Every bulletin gets one of five labels, derived from a deterministic rule cascade over the structured CAAML fields:

- **Stable day.** Conditions are broadly favourable. Main hazards are user error and very steep terrain.
- **Manageable day.** The snowpack has identifiable issues, but they're readable in the field.
- **Hard-to-read day.** The snowpack contains a problem (typically a persistent weak layer) that doesn't announce itself in the field. Field skills don't save you; terrain choices do.
- **Widespread danger.** Dangerous conditions cover most of the typical touring envelope.
- **Dangerous conditions.** Level 4 or 5 territory.

Each label carries a one-line summary beside it. That summary is **not** a fixed gloss on the label — a fixed gloss was what shipped first, and it put "Persistent or gliding-snow problems can mask the real risk" on every hard-to-read page whatever the bulletin actually said. It is now selected per bulletin from the matrix in [`docs/day-summary.md`](day-summary.md), so it names the day's own problems and says whether the danger moves. The labels become a shared vocabulary between Snowdesk and its readers over time; the summary is what makes each one specific.

The cascade rules (provisional, need calibration before the label is rendered):

| Order | Conditions | Label |
|---|---|---|
| 1 | Danger rating 4 or 5 | Dangerous conditions |
| 2 | Danger rating 2+ AND any problem is `persistent_weak_layers` or `gliding_snow` | Hard-to-read day |
| 3 | Danger rating 3 AND (6+ aspects OR lower bound ≤2000m OR 2+ problems) | Widespread danger |
| 3b | Danger rating 3+ subdivision | Widespread danger |
| 4 | Danger rating 2 or 3, no earlier match | Manageable day |
| 5 | Danger rating 1, OR rating 2 with no distinct problem | Stable day |

A spring-pattern rule (e.g. "Race the sun day" for the morning-low/afternoon-considerable wet hazard pattern) was proposed as a sixth **label**. The day-summary matrix now covers the pattern in copy without adding a label: a rising day is stated as deterioration with both levels named, and wet snow is the arriving problem on 254 of the archive's 312 split days. Whether the pattern also deserves its own label is open, but it is no longer unsaid.

Visual treatment when added: distinct zone between the bulletin headline band and the first rating block. Must be clearly attributed to Snowdesk's interpretation rather than to SLF — perhaps a thin coloured left border, a different background tint, or a small distinctive icon. The label needs its own one-line explainer underneath that teaches the concept.

## Open design questions

Two of these arrived from the retired subtraction pass. They survive because they were always *styling* questions wearing a subtraction question's clothes — how loud a thing should be, not whether it should exist.

**Should the rating-block header be that loud?** The filled orange/yellow strips are the loudest visual element on the page. Snowdesk's editorial character would suggest a thinner left-border treatment in the same colour, with the rating name in body-weight type. Worth trying both side by side.

**Is the aspect rosette readable at this size, or does it need a larger treatment?** Worth checking on a real phone.

The other three subtraction questions are **closed** by the fidelity principle, and are recorded here so they are not reopened as if undecided:

- *Does the headline band earn its place on a simple day?* It stays. Consistency of structure across days is worth more than the line it saves, and a reader comparing two days should not meet two different page shapes.
- *Does the snowpack and weather section pad the page?* It renders in full. All four prose fields are `Rendered` in the fidelity ledger, inside collapsible panels — the length is managed by disclosure, not by omission.
- *What happens to the bulletin-level comment?* It is rendered. `avalancheActivity.comment` has a surface today; the question was only ever whether to find it one.

## Archived: the side-by-side variable-day split


An earlier design iteration rendered variable days as two side-by-side period columns (dry on the left, wet on the right, with a `→` between them). This approach is **deprecated** in favour of the WR-canonical vertical-stacked rating blocks for two reasons:

1. It doesn't scale past two periods. Real bulletins occasionally have three (e.g. dry / wet morning / wet afternoon).
2. It doesn't match the mental model of the source bulletin. Stacked rating blocks do.

Only the *rationale* is preserved here, so the approach isn't re-proposed without the two objections above being answered. The implementation is gone: the `bulletin_cards.html` template and its `.split-wrapper` / `.period-col` classes no longer exist anywhere in the tree. A future surface that genuinely wants a horizontal side-by-side layout (e.g. a comparison view between two adjacent regions) starts from the design-system partials, not from a revival of that markup.

## Archived: the replicate-then-subtract phase plan

From April 2026 until SNOW-672, this document described a three-phase method: replicate WhiteRisk's page structure exactly, subtract what didn't earn its place, then add Snowdesk's own layer. Phase 1 shipped. Phase 2 was retired rather than completed, and Phase 3's gate went with it.

Only the *rationale* is preserved, in [`decisions/bulletin-fidelity-over-simplification.md`](decisions/bulletin-fidelity-over-simplification.md), so the method isn't re-proposed without the objection being answered: a pass whose stated principle is "remove anything that doesn't earn its place" cannot coexist with a product claim of completeness, or with a lint guard that fails the build when a provider field reaches no surface.

## Archived: the previous 17-task list


The previous task list (April 2026, pre-replication-decision) is retired. Most of its items either fall out of replication automatically (truncation removal, elevation promotion, problem icon improvements, timing badge softening) or move to Phase 3 (field guidance, day-character label, diff strip, SLF logo). A few small items survive into Phase 1 (alt text fix, region context line restructure, removing the dev-only "Open in admin" link). They're folded into the replication tasks above where relevant.

## How to use this document

This is the input to a design-focused conversation about the bulletin page. Reference it directly: "See `docs/design-system.md` for the fidelity-first principles, the tokens and component layer, the field guidance drafts, and the open questions."

Two companions carry the parts that aren't here. The staff-only component library at `/_components/` is the canonical rendered inventory — read it before adding any visual surface. [`decisions/`](decisions/) holds the *why* behind choices this document treats as settled; if a strategic question surfaces that a decision doc already answers, refer to it rather than re-litigating it here.
