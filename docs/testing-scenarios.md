---
name: testing-scenarios
description: Manual test scenarios — bulletin, map, search, accounts, PWA install/update/kill-switch, offline downloads, coverage, end-user offline run
status: current
last-reviewed: 2026-12-28
---

# User Testing Scenarios -- Snowdesk

> **Prerequisites**
>
> 1. Django dev server running: `uv run python manage.py runserver` at http://localhost:8000
> 2. Mailpit running on localhost:1025 (web UI at http://localhost:8025)
> 3. Tailwind CSS watcher running: `npx @tailwindcss/cli -i ./src/css/main.css -o ./static/css/output.css --watch`
> 4. Database migrated: `uv run python manage.py migrate`
> 5. Dataset seeded: `uv run python manage.py loaddata eaws_CH eaws_AT eaws_FR eaws_IT && uv run python manage.py import_resorts --commit && uv run python manage.py seed_test_data --all --commit`
>    These commands load the region/resort reference data and seed all the
>    bulletin and day-rating data needed to navigate every
>    scenario below. The
>    canonical preview URL is `/ch-4115/martigny-verbier/2026-04-08/`.

> **Reading this as a page**
>
> `bin/render-testing-scenarios` renders this file as one navigable HTML
> page — an index of every section and scenario, an anchor on every heading,
> and every `http://localhost:8000` URL turned into a link you can click
> while the dev server is running. This markdown stays the source of truth;
> the page is a projection of it, so re-render after editing.
>
> ```bash
> uv run python bin/render-testing-scenarios --output /tmp/scenarios.html
> ```

---

## Public Bulletin Site

### Scenario 1: View the homepage, then open the map

**Goal**: Verify `/` is the static homepage and `/map/` is the interactive
map, with nothing over it on load. The map was the homepage from
SNOW-314 until the marketing page took the root — see
[`decisions/the-homepage-is-not-the-map.md`](decisions/the-homepage-is-not-the-map.md).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/ signed out, in a window 768 px wide or wider | A static page loads: the "Stay avi-savvy" eyebrow and the "Know your line before you leave." heading, the daily read on a rated day ("Across the Alps today"), four cards (current conditions, route planning, weather, trips), each with a still of the app, then the offline line, the authority caveat and an "Open the map" primary button. No 3D card, no MapLibre canvas, no map JavaScript |
| 1a | SNOW-1454: sign in as `admin@snowdesk.dev` (in `map_3d`) and reload | A full-width card sits between the daily read and the feature cards: a picture of the 3D map, "New · 3D", "3D visualisations (Switzerland only)", one line, "3D covers Switzerland for now" and an "Open the map in 3D" button. Pressing it opens /map/ tilted up the Mattertal, looking past Zermatt to the Matterhorn, with `view=3d` in the address bar |
| 1b | SNOW-1730: narrow the window below 768 px (or open / on a phone) | The page is the intro and nothing else: the Snowdesk mark with a "Sign in" pill at the top right, "Know your line before you leave.", the swiping cards with their dots and "Get started". No nav, no footer, no other section. "Get started" opens /map/; Avalanche bulletins' "Show me" opens Martigny-Verbier on the map |
| 2 | Look at the page chrome (768 px or wider) | A thin top nav bar with a "Snowdesk" wordmark (no back link) sits above the page |
| 3 | Clear `localStorage` for the site, then click "Open the map" | http://localhost:8000/map/ loads: the full-frame map, with no card or panel over it |
| 4 | Wait for the danger colours to paint, then a moment more | Nothing opens over the map in a browser; the intro is under "?" → "Where to start" (Scenario MS7) |
| 5 | Note the pre-selected region | CH-4115 (Martigny/Verbier) is already selected, so the readout chip and breadcrumb are populated on first paint (SNOW-342) |
| 6 | Navigate to http://localhost:8000/?d=2026-04-08 | A 301 to `http://localhost:8000/map/?d=2026-04-08` — map state on `/` is forwarded with its query string |

### Scenario 2: View a random sample bulletin

**Goal**: Verify `/examples/random/` serves a random bulletin inline.

> Reach this URL directly — no template links to it.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/examples/random/ | A bulletin page loads (URL stays the same, no redirect) |
| 3 | Verify the bulletin page content | Page shows a region name as heading, a date label ("Today" or a formatted date), and an "issued HH:MM UTC" timestamp |
| 4 | Check for danger level | A danger level indicator is visible (e.g. "Level 2 -- Moderate") with a coloured badge |
| 5 | Refresh the page (F5 / Cmd+R) | A different region's bulletin loads (URL remains `http://localhost:8000/examples/random/`) |

### Scenario 3: Navigate between bulletin dates using prev/next links

**Goal**: Verify day-based navigation works on the bulletin detail page.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/CH-1221/grindelwald/2026-04-10/ | Bulletin page loads for Grindelwald on 10 Apr 2026 |
| 2 | Verify the date in the header | Header shows "Fri 10 Apr 2026" (not "Today") |
| 3 | Click the next-day navigation link (right arrow) | Browser navigates to the next available date (e.g. `/CH-1221/grindelwald/2026-04-11/`); header date updates accordingly |
| 4 | Click the previous-day navigation link (left arrow) | Browser navigates back to `/CH-1221/grindelwald/2026-04-10/`; header shows "Fri 10 Apr 2026" again |

### Scenario 4: View today's bulletin via the region shortcut URL

**Goal**: Verify that visiting a region ID without a slug redirects to the canonical bulletin URL.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/CH-4222/ | Browser redirects to `http://localhost:8000/CH-4222/zermatt/` (or similar slug derived from the region name) |
| 2 | Verify the bulletin page | Page shows the region name (Zermatt area) and today's date label shows "Today" |

### Scenario 5: View a random bulletin filtered by danger level

**Goal**: Verify the examples/category route finds a matching bulletin.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/examples/category/considerable/ | Browser redirects to a bulletin detail page for a region where the danger level is "Level 3 -- Considerable" |
| 2 | Verify the danger level on the page | The displayed danger level shows "Considerable" with an orange colour badge |
| 3 | Navigate to http://localhost:8000/examples/category/low/ | Browser redirects to a bulletin with danger level "Level 1 -- Low" |

### Scenario 6: View the season archive for a region

**Goal**: Verify the full-season bulletin grid loads for a region.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/CH-7114/season/ | Season page loads with heading showing the region name |
| 2 | Verify the panel count | A subtitle shows the number of bulletins (e.g. "12 bulletins this season") |
| 3 | Verify the grid layout | Bulletin panels are displayed in a responsive grid (single column on mobile, up to three columns on wide screens) |
| 4 | Verify each panel card | Each card shows a date, danger level indicator, and avalanche problem tags |

### Scenario 7: Access a bulletin for a non-existent region

**Goal**: Verify the application returns a 404 for an unknown region ID.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/CH-9999/ | Browser shows a 404 Not Found page |

### Scenario 8: View a bulletin when no data exists for the requested date

**Goal**: Verify graceful handling when no bulletin data is available.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/CH-1221/grindelwald/2020-01-01/ | Bulletin page loads but shows no bulletin content (no danger level, no hazards); the region name heading is still visible |

### Scenario 9: Access an invalid danger level category

**Goal**: Verify a 404 is returned for an unrecognised danger level slug.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/examples/category/extreme/ | Browser shows a 404 Not Found page |

---

## Top Navigation

### Scenario N1: Persistent nav bar appears on every public page

**Goal**: Verify `templates/includes/nav.html` is rendered consistently and
the wordmark always links to the map.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/ (the homepage) | Nav bar visible at the top with a "Snowdesk" wordmark (18px); no back link |
| 2 | Navigate to http://localhost:8000/map/ | Same nav bar visible above the map frame; no back link |
| 3 | Navigate to http://localhost:8000/CH-4115/verbier/ | Nav bar shows a left-chevron + "Map" link, a thin vertical divider, and the "Snowdesk" wordmark at a smaller size (15px) |
| 4 | Navigate to http://localhost:8000/CH-4115/season/ | Nav bar again shows "← Map" and the wordmark |
| 5 | Navigate to http://localhost:8000/CH-4115/ (random/recent bulletins) | Nav bar again shows "← Map" and the wordmark |
| 6 | Click the "Snowdesk" wordmark from any of the pages above | Browser navigates to http://localhost:8000/map/ |
| 7 | From a bulletin page, click the "← Map" back link | Browser navigates to http://localhost:8000/map/ with that region and date selected |

### Scenario N2: Nav border spans the full viewport

**Goal**: Verify the nav's bottom border stretches edge-to-edge while the
inner content stays aligned with the body copy.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/CH-4115/verbier/ on a wide desktop window | The `<nav>` bottom border runs across the full browser width; the "← Map" link and wordmark sit within a 640px-wide inner column that matches the bulletin body copy |
| 2 | Resize the window down to ~390px (phone width) | The nav keeps the chevron, label, divider, and wordmark on a single row with no wrap |

---

## Map Page

### Scenario M1: Load the map and see today's choropleth

**Goal**: Verify the map page renders all regions, colours them by today's
danger rating, and shows the legend.

**Preconditions**: Bulletins for today have been fetched
(`uv run python manage.py fetch_bulletins --source slf --date $(date +%Y-%m-%d) --commit`)
and regions/resorts fixtures are loaded.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/map/ | MapLibre basemap of Switzerland renders centred on the Alps; Swiss region polygons are overlaid and filled in danger-level colours |
| 2 | Locate the legend | A "Today" legend is visible with four swatch rows: "Low (1)" green-yellow, "Moderate (2)" yellow, "Considerable (3)" orange, "High (4)" red |
| 3 | Locate the hint text | Footer hint reads "Pinch to zoom · tap a region" |
| 4 | Check regions without today's bulletin | Rendered in grey (no_rating colour) — not missing |
| 5 | Zoom in past zoom level ~8.5 | Region labels appear (region names rendered in the polygon centres); zoom back out and they disappear |

### Scenario M2: Tap a region to open the bottom sheet

**Goal**: Verify clicking a region opens a sheet that is the bulletin page
for the map's day, with the region's resorts under it (SNOW-1164).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On http://localhost:8000/map/, click a region with a bulletin (e.g. Verbier / CH-4115) | A bottom sheet slides up from the page bottom |
| 2 | Read the sheet title | Shows the region name (e.g. "Verbier") |
| 3 | Drag the sheet to full | Shows the bulletin page's own body for the day — day summary, risk profile, problems, snowpack and weather, source line — then the region's resorts (SNOW-1164) |
| 4 | Compare with the bulletin page | The same sections as `/CH-4115/martigny-verbier/` for that day, without the page's title card or "See on the map" |
| 5 | Tap a resort under "Resorts in this region" | The resort's sheet opens in place, headed "Ski resort", with a "‹ <region>" back pill above its name; it shows the resort's forecast and facts and no danger level |
| 5a | Tap the resort's "Avalanche bulletin" row, then the back pill | The region's sheet opens with a "‹ <resort>" pill; the pill returns to the resort's sheet, and × closes it with no pill left behind |
| 6 | Return to /map/ and click a different region | Sheet content updates; the newly selected region's outline thickens and darkens |
| 7 | Click the × close button on the sheet | Sheet dismisses; the region's selection outline is removed |

### Scenario M3: Regions with no bulletin render as no_rating

**Goal**: Verify regions absent from `/api/ratings/` show as grey
and the sheet reflects that.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the Django shell, delete today's bulletins for one region (e.g. `RegionBulletin.objects.filter(region__region_id='CH-4115', ...)`) | Bulletins removed |
| 2 | Reload http://localhost:8000/map/ | That region renders in grey |
| 3 | Click the region | Sheet opens; danger rating shows as "no rating" / unavailable |

### Scenario M4: Debug mode reveals region IDs

**Goal**: Verify `?debug=1` or pressing `d` on the page reveals the debug pill
and region IDs in the sheet.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/map/?debug=1 | Map loads; a small "debug · press d" pill visible top-right |
| 2 | Click a region | Sheet shows the SLF region identifier (e.g. "CH-4115") in a monospace debug line beneath the region name |
| 3 | Navigate to http://localhost:8000/map/ (without the debug flag) | Debug pill is hidden |
| 4 | Press `d` on the keyboard | Debug pill appears and the sheet's region-id line becomes visible |

---

### Scenario M5: Switch on the Weather overlay

**Goal**: Verify the map's Weather overlay draws a condition icon and a
temperature/altitude label at each public location, and that the symbols
follow the scrubbed date.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/map/ and open the layers menu | The "Conditions" section is open (the one section that is, on a first visit) and holds a "Weather" row, unchecked |
| 2 | Click the Weather row | Row becomes checked; condition icons appear across the map, each labelled with the day's max temperature and the station's altitude on the line below |
| 3 | Zoom out below zoom 7 | The symbols disappear entirely — a condition icon per station across a whole country is a texture, not information |
| 4 | Zoom back in to a valley with a village and a peak close together | At low zoom only one symbol shows per cluster, and it is the LOWER station's; both appear once zoomed past ~11 |
| 5 | Scrub the timeline forward a day | The icons and temperatures change without a page reload and without a new network request |
| 6 | Scrub back to a date before today | The symbols disappear — the feed is forecast-only, and there is nothing to draw for a past day |
| 7 | Reload the page | The Weather row is still checked and the symbols come back |

---

## Map Search

### Scenario MS1: Search for a region by name

**Goal**: Verify the autocomplete finds a Swiss avalanche region by name.

**Preconditions**: the map page has fully loaded (regions + resorts + summaries).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On http://localhost:8000/map/, click into the search input placeholder "Find a region or resort" | Input receives focus |
| 2 | Type `Graubünden` | A dropdown appears below the input with up to eight results; a row for "Graubünden" is visible under the "Regions" heading, led by its danger tile and carrying its flag and region code |
| 3 | Click the "Graubünden" row | Dropdown closes; the map pans/zooms to the region and its bottom sheet opens with today's rating |

### Scenario MS2: Search for a resort and land on it

**Goal**: Verify resort hits are listed apart from regions and open the resort (SNOW-1161, SNOW-1173).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the map search box, type `verb` | The dropdown leads with a "Resorts" heading — Verbier, Nendaz, Thyon, Veysonnaz, each with a round pin tile and "in Martigny-Verbier", and no region code — then a "Regions" heading over Martigny-Verbier with its danger tile, flag and CH-4115 |
| 2 | Click the "Verbier" row | Dropdown closes; the map flies to Verbier's pin and its resort sheet opens |

### Scenario MS3: Diacritic-insensitive matching

**Goal**: Verify the search matches regardless of accented characters.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the map search box, type `evolene` (no accent) | Results include "Évolène" with its diacritics intact |
| 2 | Clear and type `graubunden` (no umlaut) | Results include "Graubünden" |

### Scenario MS4: The better match decides which group leads

**Goal**: Verify the Resorts and Regions groups are ordered by their best match (SNOW-1173), and that a resort named like its region is not listed twice.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the map search box, type `verb` | "Resorts" leads: a resort name starts with the query, the region's name only contains it |
| 2 | Clear and type `bagn` | "Regions" leads, with one "Haut Val de Bagnes" row: the touring resort of the same name is not emitted as a second row |

### Scenario MS5: Keyboard navigation of results

**Goal**: Verify the dropdown is operable without a mouse.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Focus the search input and type `Zermatt` | Results dropdown opens with the first row highlighted as the user moves down |
| 2 | Press the Down arrow key | First result becomes active (visually highlighted) |
| 3 | Press Down again | Active row moves to the next result |
| 4 | Press Enter | Dropdown closes; the map selects the active result's region and opens the sheet |
| 5 | Re-focus the input, type a query, then press Escape | Dropdown closes without any selection |

### Scenario MS6: Empty state and no matches

**Goal**: Verify the dropdown handles empty / unmatched queries gracefully.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Click into the search input and clear any existing text | Dropdown is hidden |
| 2 | Type `xyznonexistent` | Dropdown does not open (no results, no error message shown) |

### Scenario MS7: The first-launch intro, and "Where to start" in Help

**Goal**: Verify the intro that says what Snowdesk does (SNOW-1729): it
opens by itself once on the installed app's first launch on a phone or
tablet, never in a browser or over a deep link; `?intro` and the "?" menu's
"Where to start" open it anywhere; its cards swipe, and each Show me hands
off to its guide ([why](decisions/a-first-launch-shows-what-snowdesk-does.md)).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Clear `localStorage`, navigate to http://localhost:8000/map/ in a desktop browser and wait well past the colours painting | The map loads with nothing over it, and nothing opens by itself |
| 2 | Navigate to http://localhost:8000/map/?intro | The intro covers the screen: the Snowdesk mark, "Know your line before you leave." on a greyscale mountain, darker at the top, the first card, dots and "Get started". The address bar loses `?intro` |
| 3 | Swipe (or scroll) the cards to the end | Eight cards in order — Avalanche bulletins, 7-day forecasts, Weather map (only with the `weather_page` flag on, or as staff; its picture moves, a still under reduced motion), Terrain, Routes, Alerts, Offline maps, Snowdesk & AI — and the dot follows the card in view |
| 4 | Click "Get started", then reload the page | The intro closes on the map; after the reload it does not come back |
| 5 | Click the "?" roundel in the bottom-left stack | A small "Help" menu opens: "Where to start", "Map tour", "Help pages". On a phone it is the inset card, a handle, "Help" and × (Scenario P14) |
| 6 | Click "Where to start", then Avalanche bulletins' "Show me" (once a popular resort is pinned) | The intro opens on its first card; Show me turns help mode on and opens Martigny-Verbier's sheet with its parts numbered |
| 7 | Click "Done", then "?", "Where to start", swipe to 7-day forecasts, "Show me" | The "Find a resort" walkthrough starts: search opens with its lead and the popular resorts (Scenario MS7b) |
| 8 | Exit it, then "?", "Where to start", swipe to Routes, "Show me" (only once `set_example_route --commit` has run) | The example route opens with its walkthrough (Scenario MS7a) |
| 9 | On a phone, install the app, clear its storage and open it | The intro opens by itself; after Get started it does not open again. Opened from a shared route link (`?route_share=…`) it does not open at all |
| 10 | Click "?", then "Map tour", then "Walkthrough" on the bar | Help mode names the controls; "Walkthrough" opens the coachmark tour on step 1 (Scenarios MS8, MS9) |

### Scenario MS7a: Explore the example route

**Goal**: Verify the example walkthrough (SNOW-1230): the date jump is
said before anything else, each step moves on when the visitor has done it,
nothing is locked, and leaving always puts the map back on today.
Prerequisite: `uv run python manage.py set_example_route --commit`.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open http://localhost:8000/map/, click "?", "Where to start", then "See an example route" | The map reloads on 10 April 2026 with Mont Fort – Col de la Chaux open and framed. The date row carries an "Example day" badge ("Example" on a phone). A dark bar under the route panel (on top of the sheet on a phone) reads "Example route · 1 of 4" and says the map was moved to 10 April 2026 and nothing is today's conditions |
| 2 | Click "Got it", then drag along the profile across about a fifth of it | Step 2 names the route and asks for the drag; the dot follows on the map, and after a beat the bar moves to step 3 |
| 3 | Zoom in on the route | The bar's meter fills; at zoom 14 the line changes to slope colours and the bar moves to step 4, a swatch key from "<30°" to "45°+" |
| 4 | Close the route panel, then click Resume on the pill | Closing folds the bar into a pill under search, "Example route · paused", with Resume and Exit. Resume reopens the route and the bar comes back on step 4, the camera kept |
| 5 | Pick another day in the calendar, then click "Back to 10 Apr" on the pill | The pill reads "You've left the example day" and the badge comes off; the button returns the map to 10 April and the bar comes back |
| 6 | Click "Finish" | The route closes, the map returns to today, a toast says "Back to today · <date>", and a card offers "Upload your own GPX" (or "Sign in to upload your own GPX"), "Find a resort" and "Done" |
| 7 | Open the routes panel | The example is no longer listed. With no routes of your own, the empty state links "Explore an example route" |
| 8 | Repeat from step 1 and click "Exit" on step 2 | The same return to today and toast, with no finish card |

### Scenario MS7c: Draw a route on the map

**Goal**: Verify drawing a route (SNOW-1256, behind the `route_drawing`
flag, superusers only): points join with straight lines, the profile and
the estimate follow each point, and Save lands an ordinary route.
Prerequisite: sign in as `admin@snowdesk.dev`.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open http://localhost:8000/map/, open the routes panel | The foot has three rows: "Find a route" (emphasised), "Create a route" and "Upload a GPX" |
| 2 | Click "Create a route" and zoom to Verbier (z12+) | The routes panel closes and "Draw a route" opens; the danger colours and pins step aside; swisstopo's ski-touring routes are drawn in blue; the panel's foot credits swisstopo. On a phone a cross sits above the panel |
| 3 | Add three points (click the map; on a phone, move the map and tap "Add point") | A dot per point and a dashed line between them; within a second the line is drawn as legs, the profile appears and the figures read "km · ↑ m · ↓ m · ≈ h" |
| 4 | Click "Undo" | The last point goes, and the profile and figures follow |
| 5 | Close the panel with ×, reopen the routes panel and click "Create a route" | The same points come back |
| 6 | Draw a line in Chamonix (France) | The line is drawn; the panel says there is no terrain data there, with no profile, climb or time |
| 7 | Type a name and click "Save" | The panel closes, a toast says "Route saved.", the routes layer comes on and the map frames the new route; it is listed in the routes panel, whose row menu has "Download GPX" |
| 8 | Turn the flag on for everyone (`/admin/waffle/flag/`), sign out, repeat steps 1–3 and click "Save" | The route is saved on this device: Scenario 12e |

### Scenario MS7d: Find an SAC route

**Goal**: Verify "Find a route" (SNOW-1278, behind the `route_drawing`
flag): the tours are chosen by their summit, a tap never picks one of
several, and Save copies a tour into an ordinary route.
Prerequisite: sign in as `admin@snowdesk.dev`, with the ski tours synced
(`pull_reference_data --commit` or `import_ski_tours --commit`).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the routes panel and click "Find a route" | The panel closes; a dark hint says "Zoom in, then tap a summit or a route" (or "Tap a summit or a route" from z9) |
| 1a | Zoom to z9–z11 over the Silvretta | SAC's tours as thin blue lines and a dot per summit (named from z10); tapping either works as below. No other ski-touring lines are drawn |
| 2 | Zoom to the Silvretta (z12+) | SAC's tours in bold blue, a labelled dot per summit and a ring per hut |
| 2a | Open the layers menu, then "SAC ski touring" | Two switches, SAC ski tours and Summits and huts, both on; switching one off hides only it; the master switch turns both off and back on |
| 3 | Tap the Signalhorn's dot | A sheet "Signalhorn (GR) · 3207 m", "4 SAC routes · 2 up, 2 down", the ways up and the ways down apart; the four lines light up as a saved route's legs do — the ways up dashed grey, the ways down solid fuchsia — each with a green dot at its far end, and every other route dims; each row's swatch matches |
| 4 | Tap a line just outside the Silvrettahütte, where several meet | A sheet "N routes pass here", each row titled by its summit |
| 5 | Tap a row | The route panel opens on the tour and the map does not move: the tour is lit and every other tour and saved route dims. The panel's "…" has **Zoom to route**, which frames the whole tour beside the panel, and, once a point is placed, **Zoom to point**. The panel shows the tour's title and one row of figures ending in SAC's guide time and grade, e.g. "2.3km · 351m ↑ · 49m ↓ · 3h30m SAC · PD+", with none of SAC's height figures; below the buttons only "SAC ski tours © swisstopo". Its line, profile and distance stop at the top, as SAC's does. The profile follows within seconds the first time any reader opens it |
| 5b | With the Routes layer off, tap the open tour's line | The point is placed where you tapped; the tour does not reopen |
| 5a | Tap the profile, then the point header's terrain slope line | The terrain data opens with the ground's slope and aspect under the point, as for a saved route |
| 6 | Click "SAC guide" | SAC's page for the tour opens in a new tab |
| 7 | Click "Save to my routes" | A toast says "Route saved."; the routes layer frames the new route, listed in the routes panel under the same title |

### Scenario MS7e: Edit a recording

**Goal**: Verify Edit recording (SNOW-1741): one panel lists a recorded
day's legs; Lift, Combine and Hide change the list and the map at once;
nothing is written until Save; Undo and Restore original give it back.
Prerequisite: sign in, upload a timed GPX of a resort day (one with a lift
the detector missed if you have one) and wait for its profile.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the route's panel, then "…" | "Edit recording" sits where "Edit route" was, above "Restore original"; there is no "Choose runs". A drawn route's "…" still has "Edit route" |
| 2 | Click "Edit recording" | The panel takes the route panel's place: each leg in order, ↑ for a climb, ↓ for a descent and a cabin for a lift, with its height, distance and start time; the foot reads "N runs · N legs" and the descent and distance, with Cancel and a disabled Save. Every leg is drawn on the map, with a handle at each end of the line |
| 3 | Tap a descent, then the climb after it (or tap their line on the map) | Both rows are ticked and lit on the map; every other leg fades. The foot becomes "2 selected ×" with Lift · Combine · Hide; Combine is greyed (two kinds) |
| 4 | Click "Lift" | The two rows become one "Lift" row with a cabin, tinted as new; the totals drop its climb; Save is enabled; nothing has been posted |
| 5 | Select the new lift | The bar's Lift reads "Run"; clicking it gives back the two rows |
| 6 | Select two descents in a row and click "Combine" | They become one descent row; the runs count drops by one |
| 7 | Select a leg and click "Hide" | The row stays in the list, faint, with an eye and the figures struck through — no "hidden" label; it leaves the map's bold line and the totals, and the count adds " · 1 hidden" |
| 8 | Select the faint row | The bar's Hide reads "Show"; clicking it brings the leg back |
| 9 | Drag the start handle along the line | It snaps to the start of a leg; the legs it passed turn faint, and dragging it back shows them again |
| 10 | Click "Save" | The panel closes; the line, profile and figures show the changes; a toast says "Recording saved" with Undo |
| 11 | Click "Undo", then reopen Edit recording | The day is as it was before Save |
| 12 | Go offline (devtools) with the panel open and a change made | Save is disabled; back online it is enabled again |
| 13 | Click "Cancel" after a change, then reopen | Nothing was saved |
| 14 | "…" → "Restore original" | The whole day as uploaded, with every lift as detected |
| 15 | On a recorded trip's page, open "…" | One "Edit recording" item, which opens the map with the panel open (`?trip=<uuid>&tool=edit`) |

### Scenario MS7b: Find a resort

**Goal**: Verify the "Find a resort" walkthrough (SNOW-1231): it teaches
that a resort has no danger level of its own and its region has, each step
moves on when the visitor does it, nothing is locked, and on a day with no
bulletin (no rated row today, SNOW-1431) it runs on the example's day and
comes back to today.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On a day with no bulletin, open http://localhost:8000/map/, click "?", "Where to start", then "Find my resort" | The map moves to 10 April 2026 with the "Example day" badge on the date. Search opens: a dark lead, "Find a resort · 1 of 3", says to type or pick, and that the map is on 10 April 2026; under it "Popular resorts" lists Verbier, Zermatt, Davos and St. Moritz, above any resorts and regions you have pinned |
| 2 | Pick Verbier (or type any resort and pick it) | The map flies to the resort and its sheet opens. On a desktop a dark bar beside the sheet reads "Find a resort · 2 of 3": Verbier has no danger level of its own, it sits in the Martigny-Verbier region, tap it. The "Martigny-Verbier" row under "Avalanche bulletin" is ringed and scrolled into view. On a phone the sheet rises to full and the bar lies over its top |
| 3 | Close the sheet, then click Resume on the pill | A pill reads "Find a resort · paused" with Resume and Exit; Resume reopens Verbier and the bar comes back on step 2 |
| 4 | Tap the ringed region row | The region's sheet opens: "3 of 3" says how to read it (the danger level first, then each problem) with a Finish button. On a phone the bar sits along the foot of the map |
| 5 | Pick another day in the calendar, then "Back to 10 Apr" on the pill | The pill reads "You've left the example day"; the button returns the map and the bar comes back |
| 6 | Click "Finish" | The region sheet closes, the map returns to today with the toast "Back to today · <date>", and a card reads "Keep Verbier one tap away" with "Save Verbier", which saves it and turns to "Verbier is saved" (signed out too, on this device: SNOW-1760), "Try the example route" (once one is set) and "Done" |
| 7 | On a day with a bulletin, repeat from step 1 | The map stays on today: no badge, no move, no toast at the end |

### Scenario MS8: The tour reads the map in eleven steps, in screen order

**Goal**: Verify the tour explains the map and not only its buttons: eleven
steps in four chapters (Read the map, Find, Move, Help), the second of
which shows a real region, each ringed to its target's shape, following
the screen rather than jumping across it, and every one pointing at
something on screen in a browser, on a short screen and in the installed
app (SNOW-1118, which replaced a walk of thirteen controls in DOM order;
SNOW-1525; screen order and fitted rings on 18 Nov 2026).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On a phone-sized window with no region selected, click the "?" roundel, then "Map tour", then "Walkthrough" | The tour opens with no ring, its card across the foot of the screen: "Colour is the day's danger", with the five danger levels as numbered tiles. The progress bar reads Read the map · Find · Move · Help, with the first segment filled |
| 2 | Click "Next" | A region near the middle of the map is selected and its sheet opens at mid height, ringed with the sheet's own rounded corners (no oval past its sides); the card ("Tap a region") sits above it, clear of it, and says Save, Download and Share are in the sheet's "…" menu. The tour stays open |
| 3 | Click "Next" | The region sheet closes and the selection is dropped (the address bar loses its `#` region). The date control is ringed: "Choose the day" |
| 4 | Click "Next" | "Search" rings the search control alone. The progress bar's current chapter is Find |
| 5 | Click "Next" | "Saved" rings the column of five Saved roundels and lists Places, Routes, Trips, Observations and Downloads, each with its roundel's icon. Signed out, the copy ends "Sign in to keep them." |
| 6 | Click "Next" | "Zoom and north" rings the zoom number and the compass, stacked together. The current chapter is Move |
| 7 | Click "Next" three times | "Locate me", "Layers" and "3D" ring the right-hand stack from the top down; "3D" says that when it is greyed out a tap says why |
| 7a | Click "Next" | SNOW-1597: "Full map" rings the full map roundel in the header |
| 7b | Click "Next" | "Help is always here" rings the "?" roundel; its copy says to open Help, and names no button. The button reads "Done" |
| 8 | Select a region yourself, then repeat steps 1–3 | Step 2 rings that region's sheet rather than choosing another, and on step 3 the region stays selected |
| 9 | At desktop width, repeat steps 1–3 | Step 2 rings the region's sheet docked on the left under the search pill, or the search pill itself when no sheet opens |
| 10 | In a window 600px high or less (a laptop with the browser shrunk, or a phone on its side), run the tour to "Saved" | The Saved column is folded behind its star, and the step unfolds the star's row of five and rings it. "Next" or "Back" folds the row again |
| 11 | In the installed app on a phone, run the tour to the end | "Saved" rings the Saved tab and "Help is always here" the Help tab; no step is skipped and none rings an empty space |

### Scenario MS9: Help mode names the controls and keys each sheet

**Goal**: Verify the "?" roundel puts the map into help mode — every
control named, a tap on one explaining it rather than using it — and that
a sheet opened in help mode is numbered and keyed (SNOW-1119 — until then
the "?" only replayed the tour).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On a phone-sized window, click the "?" roundel | The "?" turns dark. A bar reads "Tap anything to see what it does" with "Walkthrough" and "Done", and every control on screen carries its name in a dark pill beside it. Nothing else opens |
| 2 | Tap the layers roundel | The layers menu does **not** open. The roundel is ringed, the other names dim, and a card says what layers are for, with "More in Help" and "Open layers" |
| 3 | Click "More in Help" | `/help/` opens with the Layers topic already expanded and scrolled to |
| 4 | Go back, enter help mode again, tap the layers roundel's *name*, then "Open layers" | Help mode ends and the layers menu opens |
| 5 | Enter help mode and tap a region on the map | The tap goes through: the region sheet opens at half height, with numbered badges on its parts and a "What this shows" card keying each number. Badge 2 is on the "…" menu, and its row says Save, Download or Share. The bar steps aside |
| 6 | Click "Got it", drag the sheet down to its peek, close it and tap another region | The key and badges go and the bar comes back. The new region's sheet opens at half with its key back; a sheet left at peek is raised to half as its key shows |
| 7 | Repeat step 5 on a resort pin, a saved route, and a weather symbol | Each sheet gets its own key: the place sheet (no row about the week), the route rail (its last row starts "Zoom to route") and the weather sheet |
| 8 | Press Escape three times with a card open over a keyed sheet | The card closes, then the key, then help mode |
| 9 | Enter help mode and click "Walkthrough" | Help mode ends and the tour opens on step 1 |
| 10 | At desktop width, enter help mode | No two names overlap; each sits beside its control, above or below it where the side is taken. No name is for a control you cannot see (no "Region", "Pin region" or "Save offline") |
| 11 | At 1280×800, click the "?" roundel | The Help panel opens beside the "?", bottom-left, its "Help" title below the search pill. Shrink the window's height: the title stays below the pill and the rows scroll inside the panel |
| 12 | In the installed app on a phone, tap the Help tab, then "Map tour" | The four tabs (Map, Today, Saved, Help) are named. Tapping one opens its card instead of its panel; the card's button opens it |

### Scenario MS10: Tilt the map into 3D, in Terrain and in Conditions

**Goal**: Verify /map/'s 3D view (SNOW-1449, behind the `map_3d` flag; since
SNOW-1451 it no longer needs `map_modes`): the 3D | 2D switch lifts the map into relief on the
swisstopo winter map, the compass (always shown) turns with the map, a
sheet stays open in 3D, and 2D brings the reader's own basemap back. SNOW-1452:
Conditions in 3D, with the danger fill as a light wash, problem terrain on
the slopes and the timelapse playing in 3D. SNOW-1456: the 3D test, judged
on a real GPU by the watchdog's rule, and the staff probe on /map/.
SNOW-1463: the watchdog asks before it drops to 2D (steps 24–26).
Prerequisite for steps 1–9: sign in as `admin@snowdesk.dev` (a superuser,
so in both `map_3d` and `map_modes`); choose IGN (FR) in the layers menu.
Step 9a needs a second, non-superuser account with `map_3d` on for it and
`map_modes` off.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open http://localhost:8000/map/?mode=terrain and zoom to Zermatt (z11+) | Under the layers roundel a 3D / 2D switch with 2D raised |
| 2 | Zoom out to z8 and tap "3D" | Nothing tilts; a line reads "Zoom in to see 3D" |
| 3 | Zoom back to z11 and tap "3D" | The map changes to swisstopo winter, tilts into relief with shading from the north-west, and a line reads "3D uses the swisstopo winter map; yours comes back in 2D." The switch now has 3D raised; the address bar has `view=3d` |
| 4 | Turn the map with two fingers or a right-drag | The compass under the zoom roundel turns with the map, its needle pointing north; tapping it turns the map back to north and keeps the tilt |
| 5 | Open the layers menu's Basemap page | Its rows are dimmed and say 3D uses the swisstopo winter map |
| 6 | Tap a resort pin | Its sheet opens and stays open over the relief |
| 7 | Zoom out to z9 and keep scrolling out | The zoom stops, and one line reads "3D stops here. Switch to 2D to zoom out." |
| 8 | Tap "2D" | The relief and the tilt go, the bearing stays, IGN (FR) comes back and `view=3d` leaves the address bar |
| 9 | Tilt the flat map with two fingers (or ctrl-drag) | The map enters 3-D again |
| 9a | SNOW-1451: signed in as a non-superuser with `map_3d` on and `map_modes` off, open http://localhost:8000/map/?view=3d at Verbier | The map tilts into relief in Conditions; there is no Terrain toggle, and the 3D \| 2D switch shows under the layers roundel. The nav's wordmark is the plain text wordmark and opens the flat `/map/` |
| 10 | In 3D, switch to Conditions | The map stays in 3D with no line; the danger colour is a light wash with a stronger coloured edge, from z9, and the rock hachures show through it |
| 11 | Turn on "Highlight problem terrain" and zoom to Saas-Fee (z12.6) | Problem terrain is painted in two purples on the slopes of the relief, over the danger wash, near and far |
| 12 | Tap a region on the tilted map | Its sheet opens; weather symbols stand upright over the relief |
| 13 | Step a day forward | The colours change, the map stays in 3D and the address bar keeps `view=3d` |
| 14 | On a desktop, play the timelapse | It plays in 3D without stopping or going flat |
| 15 | SNOW-1463: pan and zoom for a minute close in (z13–14) on a phone that passed the test, and on an iPad, including while the relief is still sharpening | It stays in 3D with no line: frames while tiles load are not timed, and a steady 30 fps is under the bar |
| 16 | Reload a bare http://localhost:8000/map/ | It opens flat, in either stored mode |
| 17 | SNOW-1453: with a Zermatt region downloaded on **swisstopo winter** (D1; its label reads "…of terrain and 3D data") and DevTools → Network → **Offline**, zoom to Zermatt and tap "3D"; then pan to Verbier | Inside the downloaded area the map tilts into relief offline. Past its edge one line reads "Back in 2D: offline, 3D works only in a downloaded area."; tapping "3D" there says "3D needs a connection or a downloaded area" |
| 18 | SNOW-1453: a region downloaded on OpenFreeMap before SNOW-1615 and still on the device (its label reads "…of terrain data", with no 3D), offline, zoom into it | "3D" stays disabled with "3D needs a connection or a downloaded area": 3D draws on swisstopo winter, which that download does not hold. The Manage downloads sheet does not call the area Incomplete for it |
| 19 | SNOW-1456: online, open the Help menu and choose "Test 3D on this device"; keep the phone still | A panel opens (on the left on a desktop) and ticks through "Loading the map", "Close up, over Saas-Fee" and "Zoomed out, over Valais" with seconds left; the map turns by itself. It ends on one of "3D runs smoothly on this phone", "3D may stutter when zoomed out" or "3D is too slow on this phone", and the map comes back to where it was, flat if it was flat |
| 20 | Open Details, then tap "Send anonymously" | Details lists each pass's median, fps, p95, share over budget and slow windows, the GPU and the screen. Send shows "Sent to Snowdesk, anonymously."; the admin's 3D device tests list has the row, with no user |
| 21 | Open http://localhost:8000/map/3d/?probe=1 | It lands on `/map/?probe=1&view=3d`, the test starts by itself with Details open and Steep terrain and SAC tours on; after it ends they are off again if they were off before |
| 22 | SNOW-1450: open an old link, http://localhost:8000/map/3d/?share=abc&at=7.87,46.07,12.6,64,215&layers=steep | It lands on `/map/?view=3d` in 3D over Saas-Fee, tilted; `at` then leaves the address bar, which keeps `view=3d`. Signed out, the same link opens the flat map over Saas-Fee |
| 23 | SNOW-1450 / SNOW-1469: open a `/routes/s/<token>/3d/` link made before SNOW-1733 (Share line hands out `/l/<token>/` since, with no 3D link) | It opens `/map/` in 3D framed on the route. In a private window, signed out, it opens in 3D too, framed on the same route, and shows none of your other routes; with the app installed it does the same |
| 23a | SNOW-1469: in that private window, reload `/map/` and toggle 2D then 3D; then, signed in elsewhere, delete the route (or let its share expire) and reload the private window | The 3D switch stays for the visit while the share lives; once it is gone the private window's map is flat with no 3D switch. The example route's 3D link never brings the switch to a signed-out window |
| 24 | SNOW-1463: on a desktop, in 3D, open DevTools → Performance and set CPU to 20× slowdown; pan and turn the map continuously for about 15 s | The map stays in 3D and a line at the bottom reads "3D is running slowly here", with "Switch to 2D" and "Keep 3D"; it does not go away by itself |
| 25 | Tap "Keep 3D", then keep panning for another 15 s | The line goes; the map stays in 3D and is not asked again on this visit (reload to be asked again) |
| 26 | Reload, return to 3D and repeat step 24, then tap "Switch to 2D"; then tap "3D" | The map goes flat with "Back in 2D: 3D is too slow on this device."; tapping "3D" says "3D is too slow on this device" with "Test this device". Set CPU back to no throttling |
| 27 | SNOW-1470: reload `/map/?view=3d`; switch to 2D, then back to 3D; close the banner with its ×, then switch 2D and 3D again; reload | "3D is experimental" shows at the top in 3D and goes in 2D. Once closed it stays away for the visit, in either view; the reload brings it back |

### Scenario MS11: Full map hides every map control, and brings them back

**Goal**: Verify the full map roundel in the map's header (SNOW-1597): one
press leaves only the header and the map, the header keeps Locate me and,
while the map is turned, the compass, and the choice is remembered on this
device. Three matching roundels, 40px with a 20px glyph.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On a phone-sized window, signed out, open http://localhost:8000/map/ | At the right of the header, before the connection symbol, one roundel with two arrows pointing out, named "Full map". The map's own controls are all there |
| 2 | Tap it | Search, the Saved rail, both roundel stacks, the date row and the footer go; the map fills the screen below the header. The header shows Locate me and the roundel, now arrows in; it is still named "Full map" and reads as pressed. "Sign in" is hidden so the row fits. In the bottom-right corner a small (i) shows the map data credits beside it. Drag the map: the credits fold away, leaving the (i); tap it and they show again. Reload the page: full map is still on and the credits show again |
| 3 | Tap Locate me in the header | The map centres on you, as the map's own Locate me does |
| 4 | Turn the map with two fingers | A compass joins the header, left of Locate me, its needle pointing north; tap it and the map turns back to north and the compass goes |
| 5 | Reload the page | It opens in full map, with no flash of the controls |
| 6 | Tap the full map roundel again | Every control comes back, with "Sign in" and the footer |
| 7 | Signed in, at desktop width, repeat step 2 | The avatar menu and the connection symbol stay in the header; "Sign in" is not shown because you are signed in |
| 8 | In the installed app on a phone, repeat step 2 | The tab bar goes too, and the map runs to the bottom of the screen |

---

## Accounts and Pins

Since SNOW-795 a saved region is a **region pin**, not a subscription
(nothing ever sent a bulletin). Since SNOW-814 it is listed in the **region
+ date panel** the map's readout chip opens, not in the pins sheet: that
sheet lists places, and a region has no coordinate, no name of the user's
own and no forecast, so none of its affordances reached one. The pin
control and the list of what you pinned are now the same surface. The
account area is `/account/settings/` alone; `/account/` and the old list
pages redirect into the map's sheets.

### Scenario 10: Sign up and land on the map -- happy path

**Goal**: Complete the account-access flow from the sign-in page to the map with the pins sheet open.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/account/sign-in/ | The sign-in page loads with an email field |
| 2 | Type `tester@example.com` and submit | "Check your inbox" is shown |
| 3 | Open Mailpit at http://localhost:8025 | An email is listed for `tester@example.com` containing an account-access link of the form `http://localhost:8000/account/access/<token>/` |
| 4 | Open the email and click the account link | An "Access your account" confirm page loads (no auto sign-in on the GET); it shows a "Sign in to my account" button (SNOW-439) |
| 5 | Click "Sign in to my account" | Browser POSTs and redirects to the map (`/map/?panel=favourites`, which the map consumes to `/map/`) with the pins sheet open; the avatar menu shows Settings and Sign out |

### Scenario 11: Pin a region from the map

**Goal**: Verify the pin control creates a region pin and search lists it (SNOW-814; SNOW-1173 moved the list from the chip's retired panel into search).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | While signed in (Scenario 10), tap a region on the map | The region sheet opens (the inset panel docked left on a desktop, a bottom sheet at half on a phone). Its header has one "…" menu holding Save, Download and Share (SNOW-1524); Save reads "Save" — the region is not pinned |
| 2 | Open the "…" menu and choose Save | The region is saved (no page reload); opened again, the item reads "Remove from saved places" |
| 3 | Open search and leave the field empty | The region is listed under "Pinned regions" before anything is typed, as a region row with its danger tile, flag and code, and a bar at its left edge while it is the selected region |
| 4 | Open the pins sheet from its roundel | The region is NOT listed there — that sheet lists places (SNOW-814) |
| 5 | Sign out and reload | The sheet's menu still offers Save, which now saves on this device (Scenario 12d). An empty search lists nothing of the account's |

### Scenario 12: Switch region from the pinned list, and unpin

**Goal**: Verify the pinned list navigates, and that unpinning keeps the list and the star in agreement.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | While signed in with two pinned regions (Scenario 11 twice), open search with the field empty | Both regions are listed |
| 2 | Press one of them | The map frames that region beside the sheet, the URL hash becomes `#<region_id>`, the region sheet opens for it, and on a desktop the search pill names it with its danger swatch |
| 3 | Close the sheet with its ×, then pick the same region from search | The sheet opens again for the same region (SNOW-1173) |
| 4 | Press the filled star in the sheet's header | It hollows; open search with the field empty and the region is no longer listed — the two read the same list and must never disagree |

### Scenario 12a: Find a favourited resort from search

**Goal**: Verify a favourited resort is listed by search before anything is typed, and opens from there.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | While signed in, open a resort (e.g. Adelboden) and press the star in its sheet | It fills, and the resort's dot on the map turns blue. The Favourites panel does NOT list it — that panel lists dropped pins |
| 2 | Open search and leave the field empty | The resort is listed under "Pinned resorts", above "Pinned regions", as a resort row with the gondola tile and "in <region>" |
| 3 | Press it | The map flies to the resort and its sheet opens |
| 4 | Turn the Favourites panel's "Show on the map" off, reload, and open search with the field empty | The resort is still listed under "Pinned resorts", and its dot is not on the map. Starring another resort turns the switch on again |
| 5 | Unstar the resort and open search again | It is no longer listed, and its dot is black again |

### Scenario 12b: Find a dropped pin from search

**Goal**: Verify a dropped pin is a searchable place — listed before anything is typed, found by its name, and opened from there (SNOW-1264).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | While signed in, drop two pins from the Favourites roundel; rename one "Col de Mille" and leave the other unnamed | Both stars are on the map |
| 2 | Open search and leave the field empty | Both are listed under "Pinned places", above "Pinned resorts" and "Pinned regions": "Col de Mille" first, then "Unnamed pin", each with a blue star tile and "in <region>" |
| 3 | Type "mille" | "Col de Mille" is listed under "Pinned places"; typing "unnamed" lists no pin |
| 4 | Pan far away, turn the Favourites panel's "Show on the map" off, then pick "Col de Mille" from search | The stars come back on, the map flies to the pin and its sheet opens, as a tap on the star would |

### Scenario 12d: Save places without an account (SNOW-1760)

**Goal**: Verify a guest saves on their device, and signing in moves what they saved.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Signed out, open a resort on the map and press its star | It fills and the resort's dot turns blue. Once on this device, a line reads "Saved in this browser. Sign in to ensure data is retained and available on all devices." In the installed app it is "Saved on this device. Sign in to ensure data is retained and available on all devices." |
| 2 | Hold on the map, **Save pin**, name it and save; pin a region from its sheet | Both save, with no sign-in |
| 3 | Open Saved › Places | The region, the resort and the pin are listed as an account's are, the pin with its height, and the list ends with where they are kept and **Sign in** |
| 4 | Rename the pin, then delete the resort from its "…" | Both show at once |
| 5 | Turn the network off and reload the map | The pins are on the map; Saved › Places lists the names and says the rest needs a connection. Saving another pin still works |
| 6 | Turn it on and sign in | The places are in the account, once each, and one the account already had is not repeated |
| 7 | Sign out | None of them show, and Saved › Places is empty |

### Scenario 12e: Save routes without an account (SNOW-1761, SNOW-1762)

**Goal**: Verify a guest's SAC tours, drawn routes and GPX files are kept on their device, and signing in moves them. Needs `route_drawing` on for everyone.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Signed out, tap an SAC tour and press **Save to my routes** | It is saved, with no sign-in, and drawn as a saved route. The first save on this device says where it is kept, unless a place was saved first |
| 2 | Press **Save to my routes** on the same tour again, then draw a route and save it | The tour is listed once; the drawn route is saved too |
| 3 | Open Saved › Routes | Both are listed with length, climb and descent. The list ends with where they are kept and **Sign in** |
| 3a | Upload a GPX with no times, then the same file again | It is saved, drawn and framed, and listed once |
| 3b | Upload a GPX with times | It is saved as a route. The card says it becomes your trip on that day when you sign in |
| 3c | Open a file in the GPX Explorer, press **Open this route in Snowdesk**, then **Save route** | It is saved with no sign-in, and the Save is gone after a reload |
| 4 | Open one's "…" | Plan a trip, Share line, Rename and Delete; the first two go to sign-in |
| 5 | Rename one, then turn the network off and reload the map | Both are drawn and listed, and tapping one opens it with its profile and slope |
| 6 | Turn it on and sign in | All are in the account, once each, with the new name. The file with times is under Saved › Trips on its day, and not under Routes |
| 7 | Sign out | Neither shows, and Saved › Routes is empty |

### Scenario 12c: Hold on the map to add a pin or report there

**Goal**: Verify a hold on the map drops a pin under the finger, the map can fine-tune it, and the bar hands it to the new-pin or report form — or puts the map back (SNOW-1485).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On a phone, signed in, hold a finger still on the map for about half a second | A pin drops there; the map slides the spot under the placing pin and clears to the basemap; a bar at the foot reads "Move the map to fine-tune." with ×, **Save pin** and **Report** |
| 2 | Put a finger down and pan or pinch straight away | The map pans or zooms as normal; no bar |
| 3 | Hold again, pan the map a little, then press × | The bar closes and the map goes back to exactly where it was before the hold, with its layers |
| 4 | Hold, pan a little, press **Save pin**, name it and press Save | The new-pin form opens with the spot set; the pin is saved where the placing pin was |
| 5 | Hold, press **Report** | The report form opens straight on the tiles, with no Move pin row; Save and Cancel sit side by side at the foot, with "Observations are visible to other users." under them |
| 6 | Hold on a resort's dot, a saved pin or a report | The bar opens; the object's own sheet does NOT open. A plain tap on it still opens its sheet |
| 7 | On a desktop, right-click the map | The same bar opens at once |
| 8 | Signed out, hold and press either button | The same sign-in prompt as the star and the binoculars give |

### Scenario 12d: Place a report or a pin in two steps

**Goal**: Verify a report or a pin placed from a panel's + is dropped first and fine-tuned after, and never put at the device's position (Hugo, 25 Nov 2026).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Signed in and verified, open Saved › Observations and tap + | The map clears to the basemap with no pin on it; a small bar shows **Cancel** and **Place pin**; no location is asked for |
| 2 | Pan the map, then press **Cancel** | The bar closes and the map goes back to where it was, with its layers; no form opens |
| 3 | Tap + again, pan to a spot and press **Place pin** | The pin drops, visibly, in the middle of the map in view; no form opens; the bar becomes **Cancel** and **Add observation**, with no line of instructions |
| 4 | Pan the map, then press **Cancel** | The pin goes, the bar closes and the map goes back to where it was before step 3's +; no form opens |
| 5 | Tap +, press **Place pin**, pan a little, then press **Add observation** | The report form opens on the tiles, with no Move pin row, and the pin is still shown on the map above it (on a phone the form stops at half the screen) |
| 6 | With the form open, pan the map a little, tick a tile and press Save | The pin stays still while the map moves; the report is filed where the pin ended up |
| 7 | Open Saved › Places, tap +, press **Place pin**, pan, press **Save pin**, then Save | The same bar, its CTA **Save pin**; the new-pin form opens with the pin still shown, and the pin is saved where the map left it |
| 8 | From a trip's Trip notes sheet, press **+ Add observation** | The map frames the trip's line first, then shows the same bar; Place pin, then Add observation, opens the form with the pin shown |
| 8a | From a trip's panel (a plan or a tour, any day, organiser or participant), press **Add observation**, place the pin and Save, then close the confirmation | The panel closes and the map frames the trip's line, which stays drawn while everything else clears; after the report sheet closes (or the placing is cancelled) the trip's panel opens again and lists the new observation (Hugo, 2026-11-26) |
| 9 | Hold the map, then press **Report** (or **Save pin**) | The form opens with the pin still shown above it |

### Scenario 13: Delete the account from settings

**Goal**: Verify the "Delete account" control hard-deletes the account.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/account/settings/ and locate "Delete account" | The control is visible in its own group |
| 2 | Click it | A browser confirmation dialog appears |
| 3 | Click "OK" | Browser is redirected to http://localhost:8000/account/deleted/, which says the account and its data have been deleted; the account is hard-deleted and the session is cleared; the pins sheet on the map is anonymous again |

### Scenario 14: Removing the last pin keeps the account

**Goal**: Verify that unpinning the only region removes the pin and nothing else.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Pin exactly one region (Scenario 11) and open search with the field empty | One region is listed |
| 2 | Select it and press the filled star in its sheet | The star hollows; an empty search lists nothing; the user stays signed in |
| 3 | Navigate to http://localhost:8000/account/settings/ | The settings page renders — the account survives |

### Scenario 15: The old account URLs redirect into the map

**Goal**: Verify every retired account list page lands on the map with the matching sheet open.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/account/ | 301 to `/map/?panel=favourites`; the map opens with the pins sheet open |
| 2 | Navigate to http://localhost:8000/account/routes/ | 301 to `/map/?panel=routes`; the routes sheet opens |
| 3 | Navigate to http://localhost:8000/account/observations/ and http://localhost:8000/observations/ | Both 301 to `/map/?panel=reports`; the reports sheet opens |
| 4 | Navigate to http://localhost:8000/favourites/<uuid>/ for one of your pins | 301 to that pin's `/weather/<short_id>/` page |

### Scenario 16: The retired unsubscribe URLs are gone

**Goal**: Verify SNOW-875 left no reachable remnant of the email-subscription
flow. Nothing mints an unsubscribe token any more, so nothing redeems one.
The number is kept rather than reused so the later scenarios — which e2e
docstrings cite by number — do not shift.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In a private window, open `http://localhost:8000/account/unsubscribe/anything/` | 404 |
| 2 | Open `http://localhost:8000/account/unsubscribe-done/` | 404 |
| 3 | Open `http://localhost:8000/account/deleted/` | The account-deleted page renders, with a "Back to Snowdesk" button |

### Scenario 17: Submit the registration form with an invalid email address

**Goal**: Verify validation on the registration form.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In a fresh private window open http://localhost:8000/account/register/ | The registration form loads |
| 2 | Type `notanemail` into the email field and submit | Submission is blocked: either the browser's built-in email validation fires, or the form re-renders in place with a validation error; the page does NOT navigate |

### Scenario 18: Use an expired or invalid account link

**Goal**: Verify the link-expired error page is shown for bad tokens.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/account/access/expired.invalid.token/ | Page shows "This link has expired" (HTTP 400) with the text "Account links are only valid for 24 hours. This one has expired or is invalid." |
| 2 | Verify the recovery link | A "Request a new link" button is visible |
| 3 | Click "Request a new link" | Browser navigates to http://localhost:8000/account/sign-in/ |

### Scenario 19: Access the account URL with no token

**Goal**: Verify the account endpoint requires a token in the URL path.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/account/access/ | Browser shows a 404 Not Found page (the URL pattern requires a token segment) |

### Scenario 20: Access the settings page without authentication

**Goal**: Verify unauthenticated users are redirected to the sign-in page.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open a new private/incognito browser window | Fresh session with no cookies |
| 2 | Navigate to http://localhost:8000/account/settings/ | Browser redirects to http://localhost:8000/account/sign-in/ |
| 3 | Navigate to http://localhost:8000/account/manage/ | Browser 301s to the map (`/map/?panel=favourites`); the pins sheet opens on what is saved on this device, here nothing |

### Scenario 21: Returning user re-authenticates via the sign-in page

**Goal**: Verify a returning user sees their existing pins after re-authenticating.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Complete Scenarios 10 and 11 (sign up and pin at least one region, e.g. CH-4115) | The region pin is saved |
| 2 | Open a new private/incognito window (to clear the session) | Fresh session |
| 3 | Navigate to http://localhost:8000/account/sign-in/ | Page loads with a "Sign in" heading, the text "Enter your email address and we'll send you a sign-in link.", and (where WebAuthn is available) a "Sign in with a passkey" button |
| 4 | Enter `tester@example.com` and click "Send sign-in link" | A "Check your inbox" page loads (the same response is shown whether or not the email is registered) |
| 5 | Open Mailpit, find the new email, and click the account link, then the confirm button | Browser lands on the map with the pins sheet open |
| 6 | Verify existing pins | The previously pinned region row (e.g. CH-4115) is listed with its trash control |

### Scenario 22: Sign out via the nav account menu

**Goal**: Verify the authenticated account menu offers sign-out.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | While signed in, click the circular avatar button (first letter of your email) in the top nav | A dropdown menu opens with the offline-mode switch, a "Settings" link and a "Sign out" button — no region links |
| 2 | Click "Sign out" | The session is cleared and the browser is redirected to the sign-in page; navigating to http://localhost:8000/account/settings/ now redirects to http://localhost:8000/account/sign-in/ |

### Scenario 23: Deprecated /random/ URL redirects

**Goal**: Verify the old random URL still works via redirect.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/random/ | Browser permanently redirects (301) to http://localhost:8000/examples/random/ |
| 2 | Verify a bulletin loads | A random bulletin renders inline at the `/examples/random/` URL with a region name, date, and danger level |

---

## PWA Shell

End-to-end pass for the service worker + install prompt + update banner
+ offline UI. Runs against the local dev server on `http://localhost:8000`
(service workers are allowed on `localhost` without HTTPS). The related
architecture reference is [`offline-map.md`](offline-map.md); the
compliance index is [`offline-first.md`](offline-first.md).

> **Universal preconditions**
>
> Before every scenario, reset the browser state so results are
> deterministic:
>
> 1. DevTools → **Application → Storage → Clear site data** (ticks
>    "Service Workers", "Cookies and other site data", "Cache storage").
>    This unregisters any prior SW and empties Cache Storage +
>    IndexedDB.
> 2. Close and reopen the tab (or hard-reload with cache disabled) so
>    the next navigation starts from a clean slate.
>
> DevTools panels used throughout: **Application → Service workers**
> (install / waiting / activated state, `Update` and `Unregister`
> links), **Application → Cache storage** (inspect the `snowdesk-shell-*`
> cache), **Network → Offline** throttle (simulate no connection),
> **Application → Manifest**.

### Scenario P1: First visit installs and controls the second load

> Manual-only since SNOW-649 retired the Playwright lifecycle suite. The
> worker's own strategies are unit-tested in
> [tests/js/test_sw.js](../tests/js/test_sw.js) and the `/sw.js` response in
> [tests/public/test_offline_api.py](../tests/public/test_offline_api.py);
> register-and-cache as a journey is this scenario.

**Goal**: Verify the SW registers on first visit, caches the shell, and
serves the second load from cache.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Reset state, then navigate to http://localhost:8000/map/ | Page loads normally over the network |
| 2 | Open DevTools → Application → Service workers | An `activated and is running` entry appears for `http://localhost:8000/` with source `sw.js`; no waiting worker |
| 3 | Open Application → Cache storage → `snowdesk-shell-<hash>` | Entries include `http://localhost:8000/map/`, `/static/offline.html`, and the hashed CSS/JS bundles referenced by the page |
| 4 | Reload the page (Cmd+R / F5, with "Disable cache" **off**) | Network tab shows the shell entries served from `(ServiceWorker)`; Console has no SW errors |

### Scenario P2: Install prompt (Chromium desktop / Android)

> Manual-only: Chromium's install engagement heuristic (scroll/tap
> thresholds before `beforeinstallprompt` fires) is not drivable from
> Playwright. The install funnel's telemetry (`pwa.install.prompted` /
> `.accepted` / `.dismissed` / `.completed`) IS covered, along with the
> eligibility gate and the 30-day cool-off, in
> [tests/js/test_pwa_install.js](../tests/js/test_pwa_install.js).

**Goal**: Verify the "Install Snowdesk" card (`#pwa-install-card`) shows
its Install button once the browser has fired `beforeinstallprompt`, and
that clicking Install completes the flow.

**Preconditions**: Chrome / Edge / any Chromium browser. The install
prompt only fires when the site is not already installed — if the app
is installed, uninstall it first (Chrome ⋮ menu → "Uninstall Snowdesk"
from within the standalone window).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Reset state, open http://localhost:8000/map/ at phone width, interact until Chrome's install engagement threshold fires, then tap a region's Download | The `#pwa-install-card` rises at the bottom: "Install Snowdesk", three rows (Bulletin alerts, Works offline, On your Home Screen), an "Install" button and `×` dismiss. No download starts |
| 2 | Click "Install" | The browser's native install dialog opens with the manifest name, icon, and screenshots (Application → Manifest lists the same); accepting installs the app and closes the tab / opens a standalone window |
| 3 | Reopen the tab and reset state; interact again to re-fire the prompt; this time click `×` | The card disappears and does not re-appear during this session; a `pwa.install.dismissed` event is emitted (see Application → IndexedDB → `snowdesk-pwa` → `queue:events` if telemetry is on) |

### Scenario P3: iOS install guide

> Manual-only: requires real Safari-on-iOS chrome (Share sheet, Add to
> Home Screen), which Chromium/Playwright cannot exercise.

**Goal**: Verify Safari on iOS shows the static "Share → Add to Home
Screen" hint (iOS has no `beforeinstallprompt`).

**Preconditions**: iOS Safari on a real device or a Simulator, browsing
to `http://<your-lan-ip>:8000/` (the dev server must be reachable on
the LAN — `runserver 0.0.0.0:8000`).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Reset state, load the map page, and tap a region's Download | The "Install Snowdesk" card (`#pwa-install-card`) appears with its three rows and the foot "Tap [Share] then Add to Home Screen"; no download starts |
| 2 | Follow the foot: Share → Add to Home Screen → Add | The Snowdesk icon appears on the home screen using the Apple touch icon (not a screenshot of the page); tapping it opens the app in standalone mode without Safari chrome |

### Scenario P3b: The launch splash, per environment

> Manual-only: Android's generated splash and iOS's startup image are
> drawn by the OS, outside any browser Playwright can drive. The values
> the splash reads are pinned in
> [tests/public/test_pwa_launch_parity.py](../tests/public/test_pwa_launch_parity.py).
> Contract: [docs/pwa-launch.md](pwa-launch.md).

**Goal**: Verify the OS launch screen shows the right environment's icon,
uncropped, and hands over to the page on the same background and status
bar colour.

**Preconditions**: An Android 12+ phone with Chrome, and the environment
under test installed **from scratch** (Android caches the manifest at
install time, so uninstall first). Screen recording on.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Force-stop the app, then launch it from the home screen while recording | The splash shows the environment's icon in a circle, with no mark cut off: green on production, amber labelled "Staging" on staging |
| 2 | Step through the recording across the handoff | The splash gives way straight to the map page; the background and the status bar stay cream throughout |
| 3 | Repeat steps 1–2 on the other environment | No production artwork appears on staging, and no staging artwork on production |

### Scenario P4: A new sw.js is applied silently

> Automated in part:
> [tests/js/test_sw_register_silent_update.js](../tests/js/test_sw_register_silent_update.js)
> (applied on hidden, held back by a download, no reload),
> [tests/js/test_sw_register_matched_update.js](../tests/js/test_sw_register_matched_update.js)
> (a fresh tab's worker applied at once, SNOW-1027),
> [tests/js/test_pwa_sw_version_probe.js](../tests/js/test_pwa_sw_version_probe.js)
> (the `/_sw-version/` worker list) and
> [tests/js/test_sw_register_update_throttle.js](../tests/js/test_sw_register_update_throttle.js).
> The browser-level byte-diff test went with the Playwright lifecycle suite
> in SNOW-649, so the trigger itself is manual.

**Goal**: Verify a routine update asks nothing of the user (SNOW-1025). A
new worker installs and shows no banner. It takes over at once on a fresh
tab (SNOW-1027), or the next time the page is hidden on a tab that was
already open, and never reloads the page.

**Preconditions**: Complete Scenario P1 first so an SW is already
controlling the page. Touch any shell source (e.g. add a comment to
[static/js/sw.js](../static/js/sw.js)): the derived `CACHE_VERSION` changes
with it (SNOW-590), and that is what makes the browser see a new SW. Revert
after the scenario.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | With the tab open, DevTools → Application → Service workers → click **Update** | A second SW appears as `installed, waiting to activate` beside the still-`activated` prior worker |
| 2 | Look at the page | **No banner.** A waiting worker is a routine update |
| 3 | Switch to another tab for a moment, then come back | The new SW is now `activated and is running`, and the old one is gone. The page did **not** reload: map position, open panels and scroll are as you left them |
| 4 | Navigate (open a bulletin, or reload) | The page is served by the new shell. Application → Cache storage holds only the new `snowdesk-shell-*` entry |
| 5 | Repeat steps 1–3, but start a basemap download (Download → pick an area) before switching away | The new SW stays `waiting` while the download runs, and activates once it finishes, as long as the tab is still in the background |
| 6 | Revert the shell edit, restart the server with a different `APP_VERSION`, and click **Update** | No new SW installs: the worker's bytes do not depend on the build (SNOW-1025), only on the shell |
| 7 | Touch a shell source again, then open the site in a **new** tab and watch Application → Service workers | A second SW installs, and within a moment of the page loading it is `activated and is running` with nobody switching tabs: the page's `pwa-shell` meta matches the new worker (SNOW-1027). No banner, no reload |
| 8 | Open `/_sw-version/` (staff) at any point in steps 1–7 | The Live table lists every worker (Active, Waiting, Installing) with the `CACHE_VERSION` each reports; the one controlling the page and any that match Deployed are marked |

### Scenario P5: The banner appears only for a stuck worker

> Automated: the two gates in
> [tests/js/test_sw_register_update_gate.js](../tests/js/test_sw_register_update_gate.js);
> the drift-is-only-a-hint rule, the `/api/version` round trip and the
> shell wipe in [tests/js/test_pwa_version_check.js](../tests/js/test_pwa_version_check.js);
> the endpoint in [tests/public/test_pwa_version_api.py](../tests/public/test_pwa_version_api.py).

**Goal**: Verify the banner appears for a worker that cannot update itself,
and for nothing else.

**Preconditions**: Scenario P1 completed; the dev server running with the
production cache path (untick the dev bypass on `/_sw-version/`, see "Dev
shell-cache bypass" in [offline-map.md](offline-map.md)).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Restart the server with `APP_VERSION=test-newer-build uv run python manage.py runserver` (no shell change), then trigger any request (scroll the timeline, tap a region) | Network panel: one `no-store` request to `/api/version`, whose `shell` matches the controlling worker's. **No banner**: the build moved, but nothing this device holds did |
| 2 | Add a comment to [static/js/sw.js](../static/js/sw.js) (a healthy shell change) and trigger a request | **No banner.** A new SW installs and waits, to be applied as in P4 |
| 3 | Now break the install: add `'/does-not-exist.js'` to `PRECACHE_URLS` in [static/js/sw.js](../static/js/sw.js), restart the server with another `APP_VERSION`, and trigger a request | The new SW goes `redundant` (its atomic `cache.addAll` rejects). The banner appears: "Snowdesk needs a refresh / It couldn't update itself. Reload to finish.", with no build SHAs |
| 4 | Click "Reload" | The `snowdesk-shell-*` entries in Application → Cache storage are cleared and the page reloads once. Revert both edits afterwards |

A header mismatch the `/api/version` body does **not** back (e.g. a
response replayed from the browser HTTP cache right after a deploy)
reveals nothing (automated: the "does not re-verify a header the server has
already disowned" and "cannot confirm" cases in
[tests/js/test_pwa_version_check.js](../tests/js/test_pwa_version_check.js)).
This is the fix for the staging stuck-banner bug, where Reload could
never clear a banner triggered by stale cached headers.

### Scenario P6: Forced update via APP_BLOCKED_VERSIONS

> Automated: [tests/js/test_pwa_version_check.js](../tests/js/test_pwa_version_check.js)
> — the modal waits for the click, touches nothing until it, emits
> `pwa.forced_update.triggered` once, and spares the pinned buckets. The
> server-side verdict is
> [tests/public/test_pwa_version_api.py](../tests/public/test_pwa_version_api.py)
> (`test_update_required_true_for_a_blocked_client` and its fail-open cases).

**Goal**: Verify the blocking modal appears when the server names this
build as blocked, that it *waits* for the click, and that the click
refreshes the app without destroying downloaded data (SNOW-609).

**Preconditions**: Scenario P1 completed, plus one downloaded region
(Scenario P9's "Download area" flow) so there is something to lose.

`APP_BLOCKED_VERSIONS` is a comma-separated set of build identifiers,
matched against the `X-Client-Version` the page sends on every
same-origin request — which is the `APP_VERSION` the shell was delivered
on, i.e. `dev` locally. Since the check needs an `X-App-Version` drift
to schedule its `/api/version` round trip, restart with a *different*
current build than the loaded tab was served:

```bash
# Terminal: the tab is already open on a shell served with APP_VERSION=dev
APP_VERSION=test-newer-build APP_BLOCKED_VERSIONS=dev uv run python manage.py runserver
```

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the still-open tab, trigger any request (scroll the timeline, tap a region) | DevTools → Network: one `no-store` request to `/api/version` whose body reads `"update_required": true`; `#pwa-update-modal` opens as a full-viewport overlay reading "Update required" / "This version of Snowdesk is no longer supported. Reload to continue.", and a single "Reload now" CTA; no dismiss control; underlying page scroll is locked. The copy says nothing about local state — the click clears shell caches only, so there is nothing to disclose (SNOW-869) |
| 2 | Wait 30 seconds without touching anything | The modal is still open and the page has not reloaded. Application → Cache storage still shows every bucket, including `snowdesk-basemap-*` |
| 3 | Click "Reload now" | The `snowdesk-shell-*` / `map-shell-*` buckets are cleared and the page reloads once. The `snowdesk-basemap-*` buckets, IndexedDB (`snowdesk-pwa-v1`) and `localStorage` are all still there — the downloaded region is still available offline |
| 4 | Restart the server without `APP_BLOCKED_VERSIONS` and reload | `/api/version` reads `"update_required": false`; no modal; the app operates normally |

A client that sends no `X-Client-Version` at all is never blocked, by
design — there is no recovery path from a blocking modal on a build the
server cannot identify.

### Scenario P7: Offline reload of a cached page (incl. /map/?d=YYYY-MM-DD)

> Automated: [test_pwa_lifecycle_offline.py::test_offline_reload_of_visited_date_url](../tests/e2e/test_pwa_lifecycle_offline.py)
> covers step 3. Step 4 (the never-visited `?d=` value, the SNOW-347
> regression guard) is manual since SNOW-649 — the `?d=` URL is moved
> client-side via `history.replaceState`, the same mechanism `map.js`'s
> `commitDate()` uses when scrubbing, and MapLibre tiles don't load in
> headless Chromium, so driving the actual scrubber UI isn't reliable (see
> [tests/js/test_scrubber_core.js](../tests/js/test_scrubber_core.js) and
> [tests/js/test_map_scrubber_reveal.js](../tests/js/test_map_scrubber_reveal.js)
> for the scrubber's own coverage).

**Goal**: Verify a page that was successfully loaded online serves from
cache when offline, including `/map/?d=X` variants that only exist via
`history.replaceState` (fixed in [PR #347](https://github.com/hugorodgerbrown/snowdesk-data-pipeline/pull/347)).

**Preconditions**: Scenario P1 completed. The map page loaded at least
once online since `Clear site data`.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Load http://localhost:8000/map/ online; scrub the timeline so the URL becomes `/map/?d=2026-02-17` (any date the fixture covers) | Map renders and paints the choropleth for the selected date |
| 2 | DevTools → Network → set throttling to **Offline** | The header's connectivity symbol (`[data-network-indicator]`) switches to the struck-through mark and `data-network-state="offline"`; nothing else moves on the page (see P8) |
| 3 | Reload the page (Cmd+R) | The map shell renders from cache; the URL is preserved at `/map/?d=2026-02-17`; the choropleth paints from `/api/ratings/` (which is stale-while-revalidate cached — see the STATIC_PATHS list in `sw.js`); no "You're offline" page appears |
| 4 | Also try reloading with a `?d=` value you did **not** visit online (e.g. `/map/?d=2026-03-01`) | Same behaviour — the `ignoreSearch: true` cache-match fallback in `_networkFirst` finds the cached `/map/` shell; the JS reinitialises to 1 March |

### Scenario P8: Connectivity symbol + freshness toast + network-required controls

> Automated: [tests/js/test_pwa_offline.js](../tests/js/test_pwa_offline.js)
> — the symbol's two appearances, the panel's four states, the switch,
> and the `data-network-required` gating are all jsdom-observable, so
> they are covered in Vitest rather than in a browser (SNOW-649 removed
> the e2e test that used to sit here). What remains manual is the visual
> one: that the panel is legible and stays inside the viewport.
>
> Correction from implementation: `data-network-required` sits on the
> `<form>` element (`aria-disabled` lands there, not on the email
> `<input>` itself); `pwa_offline.js`'s `syncNetworkRequired()` also
> directly `disabled`s any `<button>` descendant, which is what actually
> stops the Subscribe click.

**Goal**: Verify the permanent connectivity symbol (SNOW-377 / SNOW-748)
tracks the connection state, that the panel behind it surfaces the last
sync timestamp and explains the state, and that any form or button
carrying `data-network-required` is disabled.

SNOW-748 removed the `#pwa-offline-banner` strip this scenario used to
describe. The symbol in the header is now permanent — it is on screen in
every state rather than only in the failure case — and the freshness
stamp and the explanation moved into `#pwa-connection-panel`, one press
away, anchored under the symbol rather than fixed to the bottom of the
viewport.

**Preconditions**: Scenario P1 completed. A bulletin URL such as
http://localhost:8000/ch-4115/martigny-verbier/2026-04-08/ visited
online at least once so the timestamp is primed.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Load the bulletin page online; press the connectivity symbol in the header | Symbol shows the plain arcs and `data-network-state="online"`; the panel opens directly beneath it, on the card surface (not a status colour), reading "Online — last synced <relative>" with the "using the network" explanation and no reconnect button. Press again to close, or press Escape, or click the map behind it |
| 2 | DevTools → Network → **Offline**, then trigger any request | The symbol switches to the struck-through mark; NO panel appears on its own. Press it: the panel reads "Offline — last synced <relative>" with the "lost contact" explanation |
| 3 | Scroll to the bulletin's "Get avalanche alerts" subscribe form | The Subscribe button is disabled (grey / no-hover); the enclosing `<form>` carries `aria-disabled="true"` and `pointer-events: none`, so the email input is unreachable too. This is `data-network-required` in action |
| 4 | Network → **No throttling** (back online), and trigger any request | The symbol returns to the plain arcs; an open panel repaints to the online copy live; subscribe form re-enables; no page reload needed |
| 5 | In the same menu, switch **Offline mode** on | The switch is the first control under the rule, below the explanations; the symbol goes struck-through while `navigator.onLine` is still true, and the menu now reads "Offline mode — last synced …" with "You asked the app to stay offline" and a **Use the network again** button |
| 6 | Sign out entirely and repeat step 5 | The switch is still there (SNOW-921 — it is a device preference, not an account feature), and still works. This is the step that would have been impossible before: a signed-out reader could only escape a mode the worker chose for them, never choose one |
| 7 | Sign out and reach step 5's state via the worker's own latch (three failed reads) | The menu offers **Try reconnecting** as well as the switch; both return to `auto` |
| 8 | With the menu open, click outside it, then reopen it and press Escape | Each closes the menu and returns focus to the symbol. The menu has no "×" (Hugo, 2 Dec 2026) |
| 9 | Watch the two small arrows beside the wifi mark while the page loads and while panning the map | The up arrow lights as requests go out and the down arrow as responses land, each for about half a second; a burst holds them lit. Leave the tab idle for a minute: they stay dark — the telemetry flush is excluded on purpose |
| 10 | As a GRP_DEBUG member, open the menu and switch **Debug log** on, then off | On: the trace drawer docks under the footer and the map shrinks to make room; nothing floats over the map and there is no handle. Off (or the drawer's ×): the drawer goes and the switch follows it. Signed out, the row is absent and **Offline report · View** opens /offline/ |

### Scenario P9: Offline navigation to a URL never visited

> Manual-only since SNOW-649 retired the Playwright lifecycle suite. The
> fallback page itself is asserted in
> [tests/public/test_offline_api.py](../tests/public/test_offline_api.py)
> and the worker's navigation strategy in
> [tests/js/test_sw.js](../tests/js/test_sw.js).

**Goal**: Verify the branded `/static/offline.html` fallback surfaces
when both the network and the cache miss.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Reset state, load `/map/` online once so the SW is controlling | SW `activated`; only `/map/` is in the navigation cache |
| 2 | DevTools → Network → **Offline** | The connectivity symbol goes struck-through |
| 3 | Navigate to http://localhost:8000/some-page-never-visited/ (address bar) | The branded "You're offline" page renders — Snowdesk wordmark, "Snowdesk needs a network connection to fetch the latest bulletin.", and a "Retry" button. No stack trace, no Chrome error page |
| 4 | Network → back online, click "Retry" | Navigation proceeds normally |

### Scenario P10: Kill switch A — /api/sw-config flip

> Automated in part: the endpoint's states are covered server-side in
> [tests/public/test_pwa_version_api.py](../tests/public/test_pwa_version_api.py)
> (`test_sw_config_default_shape`, `test_sw_config_kill_true_evicts_client`,
> `test_sw_config_can_swap_sw_url`). The browser half — a fresh tab
> unregistering rather than registering — went with the Playwright lifecycle
> suite in SNOW-649 and is the walkthrough below.

**Goal**: Verify setting `SW_KILL=true` causes new tabs to unregister
their SW without ever registering a new one (Mechanism A —
pre-register gate in `sw_register.js`).

**Preconditions**: Scenario P1 completed so an SW is currently
registered. Restart the server with:

```bash
SW_KILL=true uv run python manage.py runserver
```

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | `curl -s http://localhost:8000/api/sw-config` | Returns JSON `{"sw_url": "/sw.js", "kill": true}` |
| 2 | Open a new tab to http://localhost:8000/map/ (do not reuse a tab that has a controller from before the flip) | Page loads normally without a SW in control; DevTools → Application → Service workers reports no registration for this origin |
| 3 | Reload — every subsequent navigation is a plain fetch | No `snowdesk-shell-*` cache entries are populated; no offline behaviour applies |
| 4 | Restart the server without `SW_KILL`, reset state, reload | SW registers again as in Scenario P1 |

### Scenario P11: Kill switch B — swap sw.js for sw-kill.js

> Manual-only: a `test_kill_switch_b_wipes_and_unregisters` test was
> written and initially looked solid, but a wider SNOW-389 anti-flake
> pass surfaced a genuine, non-marginal "did not converge to zero
> registrations" failure in the install → skipWaiting → activate → wipe
> → unregister chain — raising the poll deadline did not fix it. Dropped
> per the scope's fallback ladder ("flaky > absent, but flaky < manual").
> The spike's `_spike_results.py` artefact was removed with the Playwright
> lifecycle suite in SNOW-649; its findings are the two paragraphs here.
>
> Correction from that implementation attempt, still useful for the
> manual walkthrough below: `registration.update()` (DevTools' "Update"
> button) only re-fetches the CURRENTLY registered script URL; it cannot
> pick up a changed `sw_url`. What actually re-reads `/api/sw-config` is
> `sw_register.js`'s top-level `fetchSwConfig()`, which runs on every
> fresh page load — step 1 below needs a reload, not an in-place DevTools
> update, to trigger Mechanism B.

**Goal**: Verify pointing `SW_URL` at `/sw-kill.js` swaps every
already-installed client onto the wipe-and-unregister worker
(Mechanism B — for clients that already have a controller and won't
run Mechanism A until next launch).

**Preconditions**: Scenario P1 completed. Restart with:

```bash
SW_URL=/sw-kill.js uv run python manage.py runserver
```

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the tab still open from P1, reload the page (not DevTools' "Update" button — see the correction above) | A new worker (source `sw-kill.js`) installs and activates |
| 2 | Observe the SW panel and Cache storage | The kill worker unregisters itself once it has cleared all caches; Cache storage becomes empty; the registration list becomes empty within a few seconds |
| 3 | Reload the tab | Page loads over the network; no SW controls it; `sw_register.js` re-registers `/sw.js` if `SW_URL` was reverted, or `/sw-kill.js` again if not |
| 4 | Restart the server with defaults (`SW_URL=/sw.js`, `SW_KILL=false`), reset state, reload | Back to Scenario P1's clean state |

### Scenario P12: Reset local data (settings page button)

> Automated: [tests/public/test_pwa_reset.py](../tests/public/test_pwa_reset.py)
> asserts the settings page carries the trigger and its copy;
> [tests/js/test_pwa_reset.js](../tests/js/test_pwa_reset.js) covers the
> clearing itself, including the `onblocked` IndexedDB delete that must not
> count as a success. The browser journey went with the Playwright lifecycle
> suite in SNOW-649.
>
> Two corrections from implementation. The control moved from
> `/account/manage/` to `/account/settings/` in SNOW-667 — `/account/manage/`
> is now a 301 to `/map/?panel=favourites` and has no button on it. And
> `[data-pwa-reset-trigger]` is bound by `pwa_reset.js`, which gates on a
> native `window.confirm()` dialog, not the `#pwa-reset-required` overlay:
> that overlay is a distinct, unrelated mechanism — `db.js`'s terminal Reset
> Required state after an IndexedDB migration failure — and is never shown by
> this button.

**Goal**: Verify the "Reset local data" control on the manage page
clears IndexedDB + Cache storage + unregisters the SW.

**Preconditions**: Signed in (Scenario 10 or 21). Scenario P1
completed so state exists to clear.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/account/settings/ and find the "Reset local data" row | The row's heading names what is reset and a short line explains it; the button beside it reads **Reset** (SNOW-746 moved the label onto the heading) |
| 2 | Click "Reset" | A native confirm dialog opens, summarising what will and won't be cleared |
| 3 | Accept the dialog | **Every** Cache Storage bucket goes — the shell and the pinned `snowdesk-basemap-*` downloads alike, since `pwa_reset.js` walks `caches.keys()` — along with every IndexedDB database and local/sessionStorage; the SW is unregistered and the page reloads onto a fresh one. This is not a downloads-only control: to clear one area, use the bin on its row in the downloads sheet (D7) |

### Scenario P12b: Reset local data (offline fallback page)

> Automated: [tests/js/test_offline_page_reset.js](../tests/js/test_offline_page_reset.js)
> asserts the control against the shipped `static/offline.html` rather than a
> fixture copy, so the page and `pwa_reset.js` cannot drift; the server-side
> half — that the page loads only that one script and carries the trigger —
> is in [tests/public/test_offline_api.py](../tests/public/test_offline_api.py).
> The browser journey went with the Playwright lifecycle suite in SNOW-649.
> See [`offline-first.md`](offline-first.md#reset-local-data-snow-378).

**Goal**: Verify the same "Reset local data" control on
`static/offline.html` — the surface that reaches a user who is stuck
*and* offline. The manage page carries its own copy, but that page is
cached per account (SNOW-607), so its copy is present only once that
account has loaded it online in this browser. The offline page is
pre-cached and carries no account identity, so it is always there.

**Preconditions**: Scenario P1 completed (a SW is registered and the
shell is cached), so there is state to clear.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Navigate to http://localhost:8000/static/offline.html | The branded fallback page renders; below Retry, a "Reset local data on this device" control with a short explanation |
| 2 | Click "Reset local data on this device" | The same native confirm dialog as P12 opens |
| 3 | Accept the dialog | IndexedDB, Cache storage and Service workers are cleared; the page reloads |
| 4 | Go offline (DevTools → Network → Offline), navigate to a URL never visited (e.g. http://localhost:8000/some-page-never-visited/) | The fallback page renders **with** the reset control visible and working — `/static/js/pwa_reset.js` is in `PRECACHE_URLS` (`static/js/sw.js`) alongside the page itself, so it loads with no network. The panel reveals itself only once that script has defined `window.pwaResetLocalData`, so a control bound to nothing is never shown |

### Scenario P13: A downloaded area that cannot render, and the repair

> Not automated in a browser, deliberately. Every assertion here is
> reachable from jsdom and lives in Vitest —
> [tests/js/test_map_multi_source_basemap.js](../tests/js/test_map_multi_source_basemap.js)
> (the probe, the roundel's `incomplete` state and the repair loop),
> [tests/js/test_map_downloads_manager.js](../tests/js/test_map_downloads_manager.js)
> (the sheet's row and its Sync now control) and
> [tests/js/test_basemap_download_runner.js](../tests/js/test_basemap_download_runner.js)
> (the repair never reaches the eviction sequence). A browser test could
> not run this journey anyway: a download's fetches are made by the
> service worker, which Playwright's route interception does not see (see
> `tests/e2e/conftest.py`), so the run would have to reach a real tile
> origin from CI — and with the basemap style unreachable there, MapLibre
> never fires `load` and the roundel never resolves a tile source at all.

**Goal**: Verify that an area whose bucket holds every tile but not the
documents MapLibre needs to draw them says so, and that one tap fixes it
(SNOW-844).

A pinned area renders offline only if its bucket also holds the basemap's
style document, the TileJSON each vector source is declared by, and the
sprite. An area downloaded before SNOW-843 never fetched its TileJSON at
all, so this is reproducible on a real device that has been using the app
for a while — not only by hand-editing a bucket.

**Preconditions**: one downloaded region, on the basemap currently
showing. Swisstopo is the sharpest case: its style declares two vector
sources, each by a TileJSON document.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Download a region, wait for the roundel to go solid | The roundel reads `done`; DevTools → Application → Cache storage → `snowdesk-basemap-pinned-region-<id>` holds the tiles, the style JSON, both `tiles.json` documents and the sprite |
| 2 | Delete ONE of the `tiles.json` entries from that bucket, then reload | The roundel reads `incomplete` — amber, with the exclamation glyph — and its tooltip says the basemap is missing part of itself. It is NOT `done` (the tiles are all still there, which is the whole bug) and NOT `idle` |
| 3 | Open "Manage downloads" | The area's row reads "Incomplete", dims like an orphan, and carries a **Repair** control the other rows do not |
| 4 | Tap the roundel | It goes busy briefly, then back to `done`. The Network panel shows ONE request — the deleted `tiles.json` — and no tiles: a repair fetches what is missing, not the area again |
| 5 | Repeat step 2, then go offline before tapping | The roundel reads `offline`, not `incomplete` — a repair is a fetch, and the same refusal applies. Back online, `incomplete` returns |
| 6 | Switch to a basemap this area was NOT downloaded under, and open the sheet | Its row is NOT marked incomplete. A record written before SNOW-844 names no dependencies, and a style that is not loaded cannot be asked what its sprite is, so an unanswerable row is left alone rather than accused |

---

### Scenario P14: The installed app's tab bar and Saved (SNOW-1476, SNOW-1479)

> Manual for the app: no browser here runs in standalone display mode, so
> the gate is asserted from the stylesheets in
> [tests/public/test_app_tabbar.py](../tests/public/test_app_tabbar.py) and
> the tabs' behaviour in
> [tests/js/test_app_tabbar.js](../tests/js/test_app_tabbar.js). The phone
> card (SNOW-1486) is the same in a phone browser, which
> [tests/e2e/test_favourites.py](../tests/e2e/test_favourites.py) walks at
> 390×844.

**Goal**: Verify the bar is Map · Today · Saved · Help, and that Saved's five tabs
and each tab's + do what they say.

**Preconditions**: A phone with the app installed to the home screen,
signed in, with a pinned region, a pinned resort, a dropped pin (one outside
every region), a recorded route, a trip you organise and one you only
joined, and one observation.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the app on the map | The bar shows **Map**, **Today**, **Saved** and **Help** |
| 1a | Tap **Today** | A card rises over the map, from under the date row to the bar, titled **Today** with a ×, showing the Today page's cards; the map does not reload and the date row moves to the alert's day (today, or tomorrow once a followed place has it). Tap **Saved** and then **Help**: each takes the card's place in place. Move the date row: the cards change to that day. Tap **Map**: the card closes and the date row stays where it was (SNOW-1507) |
| 2 | Tap **Saved** | Saved opens on **Places** at half the screen, an inset card with 12px either side. The header is a grab handle, then the star, **Saved** and ×, then the five icon tabs (Places, Routes, Trips, Observations, Downloads) with a + right beside them; no subtitle or section label. Only the selected tab shows its name |
| 2a | Drag the handle up, switch tab, then drag it down | It rises to just under the date row and the next tab opens there too; dragged down from half it closes |
| 3 | Read Places | Every region is listed by name with no danger tile; the saved resort sits under its region with no weather; the dropped pin shows its height; the pin outside every region sits under **Elsewhere**. A region listed only because of a resort has no "…" (SNOW-1508) |
| 3a | Scrub the map to tomorrow, then tap a region in Places | Its sheet opens and the map stays on tomorrow |
| 4 | Tap the + on Places | **New pin** opens, only as tall as its field and Save, so the map and the pin stay in view. There is no Cancel; × cancels. Its handle does not drag |
| 5 | Tap the **Routes** tab, then its + | The list is headed **Routes**, and the Find / Create / Upload menu opens. No route row shows a time; a route you shared says **Shared** |
| 5a | Choose Upload and pick a .gpx with times | Saved stays open on **Trip saved!**, with the trip's name in a field under it ("Verbier · Fri 13 Mar", not focused), **Open trip**, **Add to** for each trip you already have that day with no recorded line, and **Close**; no **Save to my routes**, since the trip's line is already under Recorded in the Routes list (SNOW-1568, SNOW-1738). Type a new name and press Enter: the Trips list shows it. Escape puts the old name back and Saved stays open; after Add to the field shows the joined trip's name (SNOW-1734) |
| 5b | Tap the **Routes** tab's + again, choose Upload and pick a .gpx without times | Saved stays open on **Route saved!**, with the route's name in a field under it and **Close**. Change the name and tap away: the Routes list and the map's line show the new name (SNOW-1734) |
| 6 | Tap the **Trips** tab | **Coming up**, soonest first, then **Earlier**; every row reads "Trip · <date>" (SNOW-1568). Every row's "…" leads with **View on the map** (SNOW-1570). Your own trip's row has a "…" with View on the map, Add observation, Add trip notes, Upload GPX, Share, Rename and Delete, a future one included; the joined plan's row a "…" of View on the map and Add observation, and a joined recorded trip's a "…" of View on the map, Add observation and Plan a trip (Hugo, 2026-11-26). Your recorded trip's "…" has neither **Save to my routes** nor **Route saved** (SNOW-1738) |
| 6a | Tap a trip's name, then come back to the map, reopen Trips and choose **View on the map** in the joined trip's "…", then in your own trip's | The name opens the trip's own page (SNOW-1570). Each View on the map closes Saved, the map draws that trip's line framed clear of the search pill and the panel, and the trip's panel opens; the page does not reload, the address stays on the map, and the second trip replaces the first. The date row moves to each trip's day, and closing the panel takes an unsaved trip's line off and puts the date row back on the day it showed before the first trip (SNOW-1579). The panel's "…" has **Open the trip** under Zoom to route, which opens the trip's page; every trip's panel has **Add observation**, and your own trip's has Add or Edit trip notes beside it, whatever its day. A middle-click or a long-press "open in new tab" on View on the map opens `/map/?trip=<uuid>`, an arrival that opens the same panel on the trip's day |
| 6b | Open the trip the .gpx with times made in step 5a, then a plan's page | SNOW-1571: the trip's page shows GPX Explorer's review of its line: the day header with lifts, climbs and descents, the map with its legs and the meeting point's pin, the leg strip, the profile and the timeline with **Play** and **Skip stops**. A tap on a leg on the map, the profile or the timeline selects it on all three. Under it sit **Download GPX** and **View on the map**; there is no Start again and no leg "…". A plan's page, and a trip whose line has no times, show the line and profile as before |
| 7 | Rename your trip from its "…", then Delete it and confirm | The new name shows at once; after Delete the row goes and the list re-reads |
| 8 | Tap the + on Trips | A menu headed **Plan a trip from** lists your routes; each opens the trip form for that route |
| 9 | Tap the **Observations** tab | The observation's row has a "…" holding Delete alone; the + starts a report |
| 10 | On Places, Routes and Observations, find **Show on the map** | The switch is there on each |
| 11 | Open the avatar menu | Settings and Sign out show; **Today** and **Trips** do not |
| 12 | Open `/map/?panel=today` (the Today tab's link from any other page) | The map opens with the Today card open, **Today** lit, and the URL loses `panel` |
| 13 | With a new alert waiting | The alert dot shows on the **Today** tab; opening the Today card clears it. With the app open on the map, tapping the alert's notification brings the app forward with the Today card open |
| 13a | Tap **Help** | The "?" menu is the same card, a handle, **Help** and ×, as tall as its rows and never past the date row. A drag down its handle closes it |
| 14 | Open the same pages in a phone browser (not installed), with `phone_tabs_browser` off for you | No bar: the roundels and the avatar menu's Today and Trips are as before, and the star opens Saved (P14b) |

### Scenario P14c: The bar by subject (SNOW-1754, behind `phone_tabs`)

> Manual for the app, as P14 is. The gate is asserted in
> [tests/public/test_app_tabbar.py](../tests/public/test_app_tabbar.py), the
> panels' rows in [tests/map/test_map_page.py](../tests/map/test_map_page.py)
> and the behaviour in
> [tests/js/test_phone_tabs.js](../tests/js/test_phone_tabs.js).

**Goal**: Verify each tab opens its own panel and each switch draws its layer.

**Preconditions**: A phone with the app installed, signed in, the flag on
for you. In a phone browser, see P14j.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the app on the map | The bar shows **Avalanche**, **Weather**, **Terrain**, **Routes** and **Saved**. "?" and (i) are on the map; there is no sun, no Conditions switch, and Layers holds only **Regions**, **Basemap**, **Places** and **Downloads**, and no Today in the avatar menu |
| 2 | Tap each tab in turn, then the last one again | Each card takes the last one's place at half the screen; a black bar marks the open tab; the last tap closes it |
| 3 | In **Avalanche**, switch **Danger colours** off and on | The map's colours go and come back. The Avalanche icon is blue while any of its layers is drawn |
| 4 | In **Avalanche**, tap **Display settings**, then its back arrow | A card titled "Display settings" with that layer's options; the arrow brings the panel back. In **Terrain**, the **‹ Terrain** pill does |
| 5 | Sign out, open **Routes** and switch **Your routes** on | The sign-in prompt opens and the switch stays off |
| 6 | Open `/help/` and tap **Weather** | The map opens with the Weather panel up |
| 7 | Tap a region, then **Terrain**, then **Terrain** again | The region's sheet comes back and the map does not move. The same for a resort, a pin and a weather point, and after ×, a drag down and a swap of tabs |
| 8 | Tap a resort, then **Weather**, then the map outside every region, then × | The resort does not come back |
| 9 | On an Android phone, open a panel and press Back, then Back again | The panel closes; the second press does what it did before |
| 10 | In each panel, tap the **?** beside the × | The panel turns over to its "how it works" side under the same title, at the same height, with the ? lit and still under your thumb. Longer help scrolls. The map does not move |
| 11 | Scroll a panel, tap **?** twice | The panel comes back at the same height, in the same place, with the same switches |
| 12 | On the back, press Back (Android), then again | It turns to its front, then closes |
| 13 | In airplane mode, open a panel and tap **?** | The help is there. **Read more in Help** opens the page if it was opened before |
| 14 | Turn on Reduce Motion and tap **?** | The sides swap with no turn |

### Scenario P14d: The Weather panel (SNOW-1750, behind `phone_tabs`)

> Manual for the app, as P14 is. What the panel says is asserted in
> [tests/map/test_weather_panel.py](../tests/map/test_weather_panel.py), and
> loading, the reveals and the ways out in
> [tests/js/test_subject_panel_body.js](../tests/js/test_subject_panel_body.js)
> and [tests/js/test_weather_panel.js](../tests/js/test_weather_panel.js).

**Goal**: Verify the panel gives the Alpine forecast, then the reader's own
places, for the day the map shows.

**Preconditions**: As P14c, with four or more places followed, one a dropped
pin.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap **Weather** | **Weather points** and its switch; **Across the Alps** shut, with the wind in one line; **Your places** open, with every place A to Z, each with its height, sky, high and new snow |
| 2 | Tap **Across the Alps** | It opens in place: four days of snowfall for the Northern, Inner and Southern Alps, the map's day tinted |
| 3 | Move the date row a day on | The table and every place follow it; Across the Alps stays open |
| 4 | Scroll the panel, then tap **Your places** twice | Every place is in the list; the first tap hides them all, the second brings them back |
| 5 | Tap a resort, then **‹ Weather** in its sheet | The resort's sheet opens with its snowfall chart; the pill brings the Weather panel back |
| 6 | Tap the dropped pin's row | The pin's sheet opens; the map does not move |
| 7 | Move the date row past the forecast | "There is no Alpine forecast for this day" with **Go to today**, which moves the date row back |
| 8 | Remove every followed place and open the panel | **Across the Alps** is open, and a line says how to follow a place |

### Scenario P14e: The Avalanche panel and an alert (SNOW-1751, behind `phone_tabs`)

> Manual for the app, as P14 is. What the panel says is asserted in
> [tests/public/test_avalanche_panel.py](../tests/public/test_avalanche_panel.py),
> loading and an alert's day in
> [tests/js/test_subject_panel_body.js](../tests/js/test_subject_panel_body.js),
> and the way from Today in
> [tests/js/test_today_to_map.js](../tests/js/test_today_to_map.js).

**Goal**: Verify the panel lists the danger where the reader follows, and that
an alert opens it.

**Preconditions**: As P14c, with four or more regions followed, two of them
through resorts, and bulletin alerts on.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap **Avalanche** | The switches, **Add observation** and **Display settings**, then **Your regions**, open, with every region, A to Z, each with its danger tile and the resorts it is followed for |
| 2 | Scroll to the last region, then tap **Your regions** twice | Every region is there, under its country when there are several, with who released the bulletin and when. The first tap hides the list and the second shows it |
| 3 | Tap a region, then **‹ Avalanche** in its sheet | The region's bulletin opens on the map's day; the pill brings the panel back |
| 4 | Move the date row to a day with no bulletin | Each row says there is none, and its tile is a dash |
| 5 | Tap **Add observation**, then come back and tap **Display settings** | The observation form opens. The bulletin providers and opacity open in a card titled "Display settings", with **Highlight problem terrain** and its two choices one level in |
| 5a | Back on the panel, switch **Avalanche bulletin** off, then on again (SNOW-1769) | Off: the danger colour and the purple slopes go together, and **Highlight problem terrain** is greyed and says "Needs the bulletin". On: both come back; if the highlight was switched off first, it stays off |
| 5b | With both on in Switzerland, look at z9, z11 and z13 | The region's danger colour is there at all three, lighter closer in. From z11 the described slopes are purple over it, light for elevated and dark for high |
| 6 | With the app open on the map on another day, tap a bulletin alert | The Avalanche panel opens scrolled to **Your regions** and the date row moves to today. The red dot on the tab goes |
| 7 | Close the app and tap an alert | The map opens with the Avalanche panel up on today |
| 8 | On today, once tomorrow's bulletin is out, tap **Tomorrow's bulletin is out** | The date row and the rows move to tomorrow |
| 9 | Tap an alert on a tablet or in a phone's browser | The Today page opens, as before |

### Scenario P14f: The Terrain panel and Sync with bulletin (SNOW-1749, behind `phone_tabs`)

> Manual for the app, as P14 is. The rows are asserted in
> [tests/map/test_map_page.py](../tests/map/test_map_page.py), what is painted in
> [tests/js/test_terrain_sync_core.js](../tests/js/test_terrain_sync_core.js) and
> [tests/js/test_map_terrain_sync.js](../tests/js/test_map_terrain_sync.js), and
> the panel in [tests/js/test_terrain_panel.js](../tests/js/test_terrain_panel.js).

**Goal**: Verify the panel shows and sets the steep terrain filter, and that the
bulletin can set it.

**Preconditions**: As P14c, on a day with bulletins, the map at zoom 12 or closer
over Swiss mountains.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap **Terrain** | **Steep terrain**, **Sync with bulletin** with the day beside it, **Wildlife rest zones** and **Display settings** |
| 2 | With Steep terrain off, tap **Display settings** and pick the north sectors | A card titled "Display settings" has the colour, slope angle, aspect and elevation, and says the layer is off; the map does not change. **‹ Terrain** brings the panel back |
| 3 | Switch **Steep terrain** on, then **Sync with bulletin** | The map marks the aspects and heights of each region's bulletin; the day stands after Sync with bulletin's name |
| 4 | Move the date row | The old day's ground clears at once and the new day's is drawn |
| 5 | Pan to a region with no bulletin | Its steep ground is hatched and the row says "no bulletin here" in place of the day |
| 6 | Switch **Sync with bulletin** off | Display settings and the map go back to your own settings |
| 7 | Tap **Display settings** and pick **By slope**, with sync on and off | With sync on, the colour is there and the filters are not. Steep terrain is shaded by its slope classes, and stays off if it was off |
| 8 | Open the site in the phone's browser with sync left on | The map shows your own filter, and Layers has no sync |

### Scenario P14g: The Routes panel (SNOW-1753, behind `phone_tabs`)

> Manual for the app, as P14 is. The rows are asserted in
> [tests/map/test_map_page.py](../tests/map/test_map_page.py), the upload in
> [tests/js/test_routes_panel.js](../tests/js/test_routes_panel.js) and the way
> back in [tests/js/test_map_panel_trail.js](../tests/js/test_map_panel_trail.js).

**Goal**: Verify routes are shown, drawn, uploaded and listed from one panel.

**Preconditions**: As P14c, signed in, with one GPX file that has times and one
that has none.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap **Routes** | **SAC routes**, **Summits and huts**, **Your routes** and **Your recordings**, then **Saved routes**, **Draw a route** and **Upload GPX** |
| 2 | Zoom in over Swiss mountains, then switch **SAC routes** and **Summits and huts** off and on | Each hides and shows its own: the lines, and the black dots and rings |
| 3 | Tap **Upload GPX** and pick the file with no times | "Route saved!", with "On the map under Your routes."; the map frames the line |
| 4 | Upload the file with times | "Trip saved!", with "On the map under Your recordings" and the day; the date row is on that day and the recording is drawn |
| 5 | Tap **Upload GPX**, then cancel the picker | The Routes panel is still open |
| 6 | Tap **Saved routes**, then **‹ Routes** | Saved opens at Routes; the pill brings the panel back |
| 7 | Tap **Draw a route** | The panel closes and drawing starts |
| 8 | Sign out and tap **Routes** | No **Your recordings** and no **Upload GPX**; **Draw a route** still starts drawing |

### Scenario P14h: Saved's five rows (SNOW-1752, behind `phone_tabs`)

> Manual for the app, as P14 is. The rows are asserted in
> [tests/map/test_map_page.py](../tests/map/test_map_page.py), the tab in
> [tests/js/test_phone_tabs.js](../tests/js/test_phone_tabs.js) and the way back
> in [tests/js/test_map_panel_trail.js](../tests/js/test_map_panel_trail.js).

**Goal**: Verify every saved list is reached by name and leads back.

**Preconditions**: As P14c, signed in, with a saved place and a past trip.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap **Saved**, then switch **Show places on map** off and on | Under the switch, **Places**, **Routes**, **Trips**, **Observations** and **Downloads**, each with its name. Your saved resorts and pins leave the map and come back; the Saved icon is blue while they are drawn |
| 2 | Tap each row in turn, then its **‹ Saved** | The list opens with its + and no icon tabs; the pill brings the five rows back at the same height |
| 3 | Open **Trips** | Each day under Earlier says Recorded or Planned |
| 4 | Tap **Routes**, then **Saved routes** | The same list as Saved's, with **‹ Routes** |
| 5 | Tap **Saved** with a list open | Saved closes; tapped again, it opens on the rows |
| 6 | Sign out and open **Trips** and **Observations** | Each says why it needs an account and offers **Sign in** |
| 7 | Open the site in the phone's browser and open Saved | The five icon tabs are there, and no pill |

### Scenario P14i: How to use the map (SNOW-1756, SNOW-1771, behind `phone_tabs`)

> Manual for the app, as P14 is. The walkthrough's steps, the card and the
> "?" menu are asserted in
> [tests/map/test_map_page.py](../tests/map/test_map_page.py), when the
> walkthrough opens in
> [tests/js/test_phone_guide_core.js](../tests/js/test_phone_guide_core.js) and
> [tests/js/test_phone_guide.js](../tests/js/test_phone_guide.js), and what it
> does in [tests/js/test_map_help.js](../tests/js/test_map_help.js).

**Goal**: Verify a new reader is walked through the menus once, can use the
app on their own after it, and can walk through it again.

**Preconditions**: As P14c. For steps 1 to 4, the app newly installed. A phone
browser has its own first visit (P14j).

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the app | The eight picture cards, as before |
| 2 | Tap **Get started** | The walkthrough: step 1 of 8 lights the tabs. "Turn on alerts?" waits for it to close |
| 3 | Tap **Next** through every step | The panel's switches, its "?" and Display settings with the Avalanche panel open, then the date, search, Layers and Help, each lit with one line. The panel closes at the date. The map never moves |
| 4 | On step 3, tap **Back** twice, then **×** | Back to the tabs with the panel closed; × ends it |
| 5 | Close the app and open it again | No walkthrough |
| 6 | Tap **?** on the map | Where to start, Walkthrough, Controls on the map, Map key and Help pages. No Map tour and no Test 3D |
| 7 | Tap **Walkthrough** | The walkthrough alone, from step 1 |
| 8 | Tap **Controls on the map**, then press Back (Android) | The date, search, Layers, where you are and zoom; Back closes it |
| 9 | **?** → **Where to start**, then **Get started** | The pictures, then the walkthrough |
| 10 | **?** → **Where to start**, then **Show me** on Routes | The Routes panel opens, and no walkthrough |
| 11 | On a device that had the first bar and has seen the pictures, open the app | The walkthrough, once |
| 12 | In airplane mode, open the walkthrough and the card from **?** | They are there |

### Scenario P14k: The map's sidebar (SNOW-1774, SNOW-1775, behind `desktop_tabs`)

> The markup and flags are asserted in
> [tests/public/test_app_tabbar.py](../tests/public/test_app_tabbar.py), the
> panels in [tests/js/test_phone_tabs.js](../tests/js/test_phone_tabs.js), the
> fold and Help in [tests/js/test_side_nav.js](../tests/js/test_side_nav.js).
> How it stands on a real screen is manual.

**Goal**: Verify the five subjects work beside the map on a tablet and a
desktop as they do on a phone.

**Preconditions**: `desktop_tabs` on for you.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open `/map/` in a window 1024px wide or more | A column on the left: the wordmark, Avalanche, Weather, Terrain, Routes, Saved, then Help, the network and your account. The date and search are at the top left of the map, the timeline at its foot. No Saved rail, sun, Conditions switch or footer |
| 2 | Tap a region, then each subject, then the last one again | Each panel takes the last one's place under the date; the region's sheet comes back and the map does not move |
| 3 | In **Avalanche**, tap **Display settings**, then its back arrow | The settings stand where the panel stood; the arrow brings it back |
| 4 | Press **Hide names** at the sidebar's foot, hover a subject, reload | It slides to 72px of icons and no icon moves up or down; the subject's name shows beside it, with "layers on" where it is blue; still folded after the reload |
| 5 | Open a route, then **Terrain**, then **Terrain** again | The panel covers the route's card; the line stays on the map; the card comes back |
| 6 | With a panel open, narrow the window under 640px and widen it again | The bar at the foot, or the roundels with the phone flags off; then the sidebar |
| 7 | Press **Full map**, then again | The sidebar and every control go; both come back, folded or not as before |
| 8 | Tab through the page from the top | Wordmark, the five subjects, Hide names, Help, the header's menus, then the map's controls |
| 9 | Turn a phone on its side | Icons only, every one reachable, scrolling if need be |
| 10 | In a private window with the flag on for you, open `/map/`, close the first-visit pictures | The walkthrough: step 1 of 8 lights the five subjects, its card beside them. Steps 2 to 4 open Avalanche and stand beside it; the last lights **Help** in the sidebar |
| 11 | Close it and reload; then **Help** → **Walkthrough** | It does not open by itself again; Help opens it from step 1. Help has **Controls on the map** and no Map tour |
| 12 | On step 1, narrow the window under 640px (phone flags on) | The same step, now over the bar |
| 13 | Open `/help/`, **The map** | The five subjects first, for the screens that have them; the old way after, for those that do not |

### Scenario P14j: The bar in a phone browser (SNOW-1768, behind `phone_tabs_browser`)

> Manual, on a real phone: a desktop browser's phone view has no bars of its
> own to fold. Who gets the bar is asserted in
> [tests/public/test_app_tabbar.py](../tests/public/test_app_tabbar.py).

**Goal**: Verify the five tabs work beside the browser's own bars, before the
flag opens to everyone.

**Preconditions**: Safari on an iPhone, then Chrome on an Android phone. Not
installed. `phone_tabs` and `phone_tabs_browser` on for you; to try it signed
out on staging, set both to everyone there. Do every step signed out, then
signed in.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the map for the first time | The walkthrough of the menus, once. The five tabs stand above the browser's bar, with nothing under either |
| 2 | Look round the map | No Saved rail, no sun, no Conditions switch and no footer. The header still says Snowdesk |
| 3 | Tap each tab, drag its panel up and down, close it | As in the installed app (P14c). No tap opens the browser's bar instead |
| 4 | Open a panel and press Back (Android) | The panel closes and the page stays |
| 5 | Open `/help/` and scroll until the browser's bar folds, then tap **Weather** | The tabs stay at the foot of the screen, and the map opens with the Weather panel up |
| 6 | Tap search and type | The keyboard covers the tabs or lifts them; the field and its results stay in view |
| 7 | Turn the phone on its side | Wider than 640 px: no bar, and the controls of a tablet |
| 8 | Signed in, open the avatar menu, then "?" | **Install the app** is in both |

### Scenario P14b: Saved from the star, in a browser (SNOW-1481)

> Manual: the docking is layout, asserted from the stylesheet and the
> rendered sheets in
> [tests/public/test_app_tabbar.py](../tests/public/test_app_tabbar.py) and
> [tests/map/test_ugc_panels.py](../tests/map/test_ugc_panels.py); the star
> and the remembered tab in
> [tests/js/test_saved_panel.js](../tests/js/test_saved_panel.js). The phone
> card's heights and insets in a browser are walked by
> [tests/e2e/test_favourites.py](../tests/e2e/test_favourites.py).

**Goal**: Verify the star opens the app's Saved panel on a desktop and in a
phone browser, and the binoculars start a new observation (SNOW-1578).

**Preconditions**: Signed in, not installed, with a pin, a route and an
observation. A desktop browser and a phone browser.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On a desktop, tap the star | Saved opens on **Places**, docked left under search; the header is the five tabs, a + and the ×. The star inverts (dark ground, light outline star) |
| 2 | Tap the **Routes** tab, close Saved, tap the star again | Saved reopens on **Routes**; the Routes roundel inverts, not the star. Nothing is inverted while Saved is shut |
| 3 | Tap the star while Saved is open | Saved closes |
| 4 | In a phone browser, tap the star | Saved opens as the app's card (P14 steps 2–4): at half, up to the date row by its handle, closed by a drag down or ×. At half it may sit over part of the right-hand roundels |
| 4a | In a phone browser, tap the "?" roundel | The "?" menu is the same card as in the app (P14 step 13a) |
| 5 | With Saved open on Places, tap the binoculars; tap **Place pin**, then **Add observation**; tap the binoculars again | Saved closes and the map clears to **Place pin**, with no location asked for and no route or trip asked for. The pin drops at the middle of the map, and the new-observation form opens there; the binoculars invert, not the star. The second tap closes the form |
| 5a | Open Saved and tap the **Observations** tab | It lists your observation; its + starts a new one through Place pin |
| 6 | Go offline and open Saved on Places | It says your places couldn't be loaded; no cached pins show |
| 7 | Signed out, tap the star | Saved opens on Places with the sign-in prompt |

## Offline Downloads (map coverage)

One pass over the downloads feature, weighted towards the question it
exists to answer: **where does the stored map stop?** Architecture
reference: [`offline-map.md`](offline-map.md) ("Download basemap",
"Custom-area download", "Download budget and whole-area eviction",
"Downloaded-tiles overlay", "Manage downloads" sheet, "Account sync for
download areas"). The user-facing copy is the "Offline downloads" panel
on `/help/`.

> **What a download is, before you judge any result**
>
> - It stores **basemap tiles only**. Bulletin pages and danger colours
>   cache separately, by visiting them (see PWA Shell above).
> - The band is **z10–14** (`MICRO_BAND`). Past z14 the stored tiles
>   overzoom (bigger, no new detail).
> - Below z10 a **shared base layer** takes over (SNOW-856) — z0–7 over
>   the whole area the camera can reach, fetched on the tail of any
>   download and shared by every area under that basemap. So zooming out
>   offline keeps drawing. z8 and z9 are deliberately not stored
>   (SNOW-863: they were 86% of the layer's size); they draw from the z7
>   tile, softer but never blank.
> - **Consequently the map no longer goes blank outside a download.**
>   MapLibre stretches a stored z9 tile over ground you never fetched, so
>   at z11 one valley over you get a coarse basemap rather than nothing.
>   That is deliberate (accepted 2026-09-07).
> - **So the coverage overlay is what marks the edge, and offline it turns
>   itself on** (SNOW-857) unless you have set the "Display downloaded
>   areas" row yourself — a hatch over ground downloaded for the basemap you
>   are on, an outline in another basemap's colour over ground downloaded
>   for that one. The legend card carries the key while it is showing.
> - A **region** download is clipped to the region's real boundary plus
>   about one z14 tile (~1.7 km) of margin — not its bounding rectangle.
>   A **custom area** genuinely is the rectangle you framed.
> - One Cache Storage bucket per area:
>   `snowdesk-basemap-pinned-region-<REGION_ID>` or
>   `snowdesk-basemap-pinned-custom-<uuid>`, plus one
>   `snowdesk-basemap-pinned-base-<basemapKey>` for the shared layer.
> - Coverage is **per basemap**. An area stored under IGN (FR) is not
>   coverage for swisstopo.
> - Tiles alone are not coverage. A bucket also needs its **render
>   dependencies** — the style document, the TileJSON each vector source
>   is declared by, and the sprite (SNOW-844). An area holding every tile
>   and missing one of those reads `incomplete`, not `done`, and is
>   repaired rather than re-downloaded: that is P13's subject, and these
>   scenarios assume it passes rather than repeating it.
> - Per-run ceiling 200 MB; standing budget 500 MB, device-local and
>   settable in the sheet.

> **Preconditions**
>
> 1. The prerequisites at the top of this file (server, Tailwind, seeded
>    data — the `eaws_*` fixtures already carry each region's precomputed
>    `basemap_download`, so no extra command is needed).
> 2. **Signed in** (Scenario 10 or 21) — *starting* a download needs an
>    account. D9 covers the signed-out and offline gates.
> 3. Browser state reset per the PWA Shell universal preconditions above.
> 4. DevTools: **Application → Cache storage**, **Network → Offline**,
>    **Console**.

**Coverage probe.** Paste into the Console at any point to see exactly
what is on disk, per area and per zoom:

```js
for (const n of (await caches.keys()).filter(n => n.startsWith('snowdesk-basemap-pinned-'))) {
  const urls = (await (await caches.open(n)).keys()).map(r => r.url);
  const byZoom = {};
  for (const u of urls) {
    const m = u.match(/\/(\d{1,2})\/\d+\/\d+/);
    if (m) byZoom[m[1]] = (byZoom[m[1]] || 0) + 1;
  }
  console.log(n, urls.length, 'entries', byZoom,
    'glyphs:', urls.filter(u => /font/i.test(u)).length,
    'docs:', urls.filter(u => /\.json/i.test(u)).length);
}
```

Healthy region bucket: tiles at **10, 11, 12, 13, 14 and no other zoom**,
a non-zero `glyphs` count (labels survive offline) and a `docs` count
covering the style, one TileJSON per vector source, and the sprite —
without those the pinned tiles are unreachable however complete they are.
A `docs` count that looks short is the `incomplete` state's territory:
run P13 rather than diagnosing it from here.

### Scenario D1: Download a region

**Goal**: The per-region roundel runs a download and reports the cache
truthfully across a reload.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Select CH-4115 (Martigny/Verbier) — search or tap the map | The readout chip fills, and a download roundel appears beside the region name |
| 2 | Hover / inspect the roundel | `data-download-state="idle"`; the tooltip carries the size ("up to N MB") |
| 3 | Tap it | State goes `busy`: the roundel fills bottom-up in the active basemap's colour, and the on-map grid fills square by square |
| 4 | Wait for it to finish | State goes `done` — a solid disc, same glyph in white. **No toast**: the roundel is the only feedback. `done` asserts both halves: every tile, *and* every render dependency (P13) |
| 5 | Run the coverage probe | One bucket, `snowdesk-basemap-pinned-region-CH-4115`, with tiles at z10–14 only, plus glyphs and docs |
| 6 | Reload the page, reselect the region | Still `done` — the state is a live cache read of both halves, never a stored flag |

### Scenario D2: See the coverage you hold

**Goal**: The sheet and the on-map squares agree with what is on disk.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap the framed-square roundel, bottom-right | The "Your downloads" sheet opens |
| 2 | Read the header | Budget row: segmented bar, "Using N MB of", and a 500 MB pill. Caption: areas follow the account, map data and budget stay on this device |
| 3 | Read the list | One group headed by the active basemap (swatch + name + this device's total); D1's row reads `Region · N MB` |
| 4 | Close the sheet, open the layers menu and turn on "Display downloaded areas" (under Basemap) | Translucent squares appear over the downloaded area, one per z14 tile, in the basemap's identity colour |
| 5 | Close the menu | The squares **stay** — that row is the only thing that turns them off |
| 6 | Compare the shaded edge with the region outline | Coverage follows the boundary plus roughly one tile of margin — a ragged edge, not a rectangle |

### Scenario D3: Where coverage stops, offline

**Goal**: The headline test. Inside the shading the map draws with no
network; outside it, it does not — and neither state is a broken page.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | With D1 downloaded and the squares on, note a landmark just inside and one just outside the shaded edge | — |
| 2 | DevTools → Network → **Offline** (or the network menu → Offline mode) | The header network symbol switches to the struck-through glyph |
| 3 | Hard-reload the map page | The map page loads from the shell cache; region overlays and the danger choropleth paint |
| 4 | Pan to the landmark **inside** coverage | Basemap tiles draw, **with place labels** — glyphs are promoted into the pinned bucket at the end of a run |
| 5 | Pan just past the shaded edge | The basemap keeps painting, but **coarsely** — stretched z9 tiles from the shared base layer (SNOW-856), not the detail you downloaded. The hatched overlay is what marks the real edge, and offline it is on by default (SNOW-857). Overlays keep painting either way. No error page, no spinner that never ends |
| 6 | Inside coverage, zoom past z14, then out below z10 | Past z14 the tiles overzoom — larger, no new detail, never blank. Below z10 the shared base layer draws (SNOW-856): less detail, never blank |

### Scenario D4: Download a custom area

**Goal**: Framing behaves under the ceiling and stores the box you framed.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Open the sheet → "Download a custom area" | Map furniture (ribbon, legend, control stack) disappears; a dim mask with a fixed frame and a CTA sheet reading "up to N MB" |
| 2 | Pan and zoom the map under the frame | Zoom pivots on the **frame**, not the pointer; the ground under the frame does not shift through a zoom gesture; the readout tracks with no flicker |
| 3 | Zoom out until the readout reaches 200 MB | The frame locks to a fixed ground size and stops growing; the readout holds at the ceiling |
| 4 | Zoom back in | The frame releases and refills the gutter — the transition is continuous, no jump |
| 5 | Tap Download | Progress runs; on completion the CTA reads "N MB downloaded", Download is hidden, Cancel is relabelled Close |
| 6 | Close, then reopen the sheet | A new row under the same basemap heading (`Custom area · N MB`, renameable via the pencil); the squares extend over the framed box; the probe shows a new `custom-<uuid>` bucket |

### Scenario D5: Coverage is per basemap

**Goal**: A basemap switch is a switch to a map you have not stored, and
the UI says so rather than looking like a deletion.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | With D1/D4 stored, open the layers menu and switch basemap (e.g. IGN (FR) → Swisstopo winter) | The map repaints in the new basemap |
| 2 | Look at the squares | They repaint for the **new** basemap — i.e. empty. Nothing was deleted |
| 3 | Reselect the downloaded region | The roundel is a **hollow ring** (`other-basemap`) painted in the *other* basemap's colour — not `idle`, not `done`, and still tappable |
| 4 | Open the sheet | The rows sit under the previous basemap's heading; the new basemap has no group of its own |
| 5 | Back online, tap the ring | The same region downloads under the active basemap; afterwards both basemaps read `done` and the bucket's byte total has grown |
| 6 | Go offline and switch basemap back and forth | Each basemap draws only where it was stored |

### Scenario D6: Budget and eviction

**Goal**: Making room removes whole areas, with consent — it never
perforates the areas that remain.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | In the sheet header, set the budget to the smallest value that still holds one area | The bar re-segments; nothing is deleted |
| 2 | Download further areas until the next run needs room | A confirm banner appears **before** any fetch, naming the exact areas that would go (oldest first) |
| 3 | Dismiss it with × | Nothing is downloaded and nothing is removed; the existing rows and squares are unchanged |
| 4 | Repeat and accept | The named areas disappear from the list *and* their squares disappear whole; the surviving areas keep unbroken coverage (re-run the probe: their z14 counts are unchanged) |
| 5 | Frame an area larger than the whole budget | Refused outright with the budget toast — distinct from the device-quota toast — and no run starts |
| 6 | Lower the budget below what you already hold | The sheet reports being over budget; nothing is deleted behind your back |

### Scenario D7: Remove, and an interrupted run

**Goal**: A deletion is complete, and a half-finished download never
claims to be coverage.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Tap the bin on a row | Its squares go and its bucket is gone from the probe. Signed in, the row moves to "Not on this device" (Remove means this device — SNOW-1135); signed out, it goes |
| 2 | Start a region download and interrupt it mid-run (Network → Offline while `busy`) | The run reports cancelled, not failed; the roundel rests at `idle` — a partial run records nothing |
| 3 | Reopen the sheet | The leftover bucket lists under "Unknown basemap" with its bucket id as the title and "Incomplete" as its whole meta line — no size, no kind, **Remove the only action** |
| 4 | Note what distinguishes it from P13's row | Both read "Incomplete", and the actions are the difference: an orphan has no record to repair *from*, so it gets Remove alone, where a render-incomplete area carries **Repair** as well |
| 5 | Remove it, re-run the probe | The bucket is gone |

### Scenario D8: Areas follow the account, tiles do not

**Goal**: A listed area is not the same thing as an available one.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | With areas downloaded in browser A, sign in as the same account in a clean profile B | — |
| 2 | Open the sheet in B | Each area is listed, dimmed, with **no size**, and carries a "Download here" button |
| 3 | Turn on "Display downloaded areas" in B's layers menu | No squares — B holds no tiles. The budget total in B reads 0 for those rows |
| 4 | Tap "Download here" | A region downloads directly; a custom area reopens framing fitted to the stored box |
| 5 | Rename the custom area in A, then reload B | The new name shows in B — the definition syncs, the bytes never do |
| 6 | In B, open a listed row's "…" menu | Download here, then Forget (SNOW-1135) |
| 7 | Choose Forget and accept | The confirmation says it comes off your account and that a device still holding it adds it back; the row leaves B's sheet. Reopen A's sheet online, then reload B — the area is listed in B again, because A still holds it |

### Scenario D8b: Restore a new device's downloads

**Goal**: A new device learns its account's areas exist, and gets them
back in one tap — and nothing downloads without one.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | With two or more areas downloaded in browser A, sign in as the same account in a clean profile B and open the map online | A notice reads "N of your downloads aren't on this device", with "Show downloads". Nothing is downloading |
| 2 | Reload B | The notice does not come back — it is shown once per account per device |
| 3 | Clear B's site data, sign in as a different account that has areas, open the map | That account gets its own notice |
| 4 | Repeat step 1 with B offline (network menu → Offline mode) | No notice |
| 5 | Tap "Show downloads" (re-arm by removing `snowdesk.downloadsRestoreNotice.*` from localStorage) | The sheet opens; "Download all" heads "Not on this device" |
| 6 | Switch to a basemap different from one area's, tap "Download all" | One confirm, naming the count and saying the areas saved for another basemap download with the current one. No per-row question follows |
| 7 | Accept | The sheet closes; the areas download one after another — never two progress grids at once. Reopen the sheet mid-way: "Download all" is disabled |
| 8 | When it finishes, reopen the sheet | Every area is under "On this device", each synced |
| 9 | In B, Remove one restored area, so it is alone under "Not on this device" | "Download all" is not offered — that row's own "Download here" is the action |
| 10 | Start "Download all" with three restorable, go offline after the first | The queue stops; the rest stay under "Not on this device" |

### Scenario D9: The two gates

**Goal**: Signing out and going offline restrict *starting* a download
and nothing else.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Sign out, then select a region and open the sheet | The region roundel and "Download a custom area" are still visible and tappable, and take you to sign-in |
| 2 | While signed out, check what you already hold | The sheet still lists, sizes, renames and deletes; the squares still draw; an offline reload still shows the stored map |
| 3 | Sign back in, then go offline (Network → Offline, or the network menu → Offline mode) | The sheet's add-CTA is disabled and reads "Downloading needs a connection"; the region roundel is dimmed and non-actionable (`aria-disabled="true"`) — both explained, neither hidden |
| 4 | Return online | Both controls re-enable without a reload |

### Scenario D10: The full offline run, end to end

**Goal**: The pass to run before shipping anything that touches the
worker, the download runner or the basemap layers. D1–D9 each isolate one
mechanism; this walks the journey they decompose — download at home, lose
the network on the hill, open the app — and it deliberately covers the
three things that survive every isolated test: **which** kind of offline
you are in, a **recycled** worker, and a **cold** start.

It is longer than the scenarios above and duplicates a few of their
assertions on purpose. Where a step has a scenario of its own, it is named
rather than repeated.

> **Read this before you judge a result**
>
> - **"Offline" is three different states**, and they exercise different
>   code (see [`offline-map.md`](offline-map.md), "Network mode"):
>   DevTools → Network → Offline is a **dead radio** (`fetch` rejects,
>   `navigator.onLine` false); the network menu's **Offline mode** switch
>   is a user instruction with the radio still **up** (`offline-forced`);
>   a network that accepts and never answers makes `fetch` **hang**, which
>   is the only state that exercises the read-path latch
>   ([`decisions/bounded-offline-read-paths.md`](decisions/bounded-offline-read-paths.md)).
>   Part B runs the first two. The third has no comfortable manual
>   recipe — a throttling profile with an enormous latency approximates it
>   — and no automated suite covers it.
> - **"No network requests" proves nothing under DevTools Offline.** The
>   browser blocks everything, so zero is guaranteed whatever the app
>   does. The claim worth testing — that the app *declines* to spend a
>   connection it has — needs the Offline mode switch with the radio up.
>   That is Part B, step 3 — the only step here that can catch a leak.
> - **The map no longer goes blank outside a download** (SNOW-856).
>   MapLibre stretches a stored z9 tile from the shared base layer over
>   ground nobody fetched, so "it still draws" is not evidence of
>   coverage. The hatch is (SNOW-857). Judge the edge by the overlay, and
>   the bucket by the coverage probe above.

**Preconditions**

1. Signed in (Scenario 10 or 21) — *starting* a download needs an
   account (D9).
2. A clean slate: `/account/settings/` → **Reset local data** (P12).
   Note what that clears — every Cache Storage bucket including the
   **shell**, every IndexedDB database, and local/sessionStorage. It is
   not a downloads-only control; to clear only downloads, use the bin on
   each row in the sheet (D7).
3. `localStorage.removeItem('snowdesk.map.overlay.downloads')` in the
   Console. The auto-on rule in Part D fires only for a reader who has
   never touched "Display downloaded areas" — an explicit choice, either
   way, is persisted and always wins (SNOW-857). Running D2 first sets it.
4. DevTools open on **Application → Cache storage**, **Application →
   Service workers**, **Network** and **Console**.

#### Part A — prime and download

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | After the reset, reload the map **online** once | The shell re-caches. Skipping this is the most common false failure in this scenario: the reset took the shell with it, so an offline reload later fails for a reason that has nothing to do with the download |
| 2 | Switch the basemap to **Swisstopo** | Swisstopo is the sharpest subject: its style declares two vector sources, so it has two TileJSON documents to lose (P13) |
| 3 | Select CH-4115 and run the download (D1) | The roundel settles on `done` — which asserts every tile **and** every render dependency, not tiles alone |
| 4 | Run the coverage probe from the top of this section | The region bucket holds tiles at z10–14 **only**, a non-zero `glyphs` count, and a `docs` count covering the style, **both** `tiles.json` documents and the sprite. A short `docs` count is P13's subject, not a finding here |
| 5 | Look for a second new bucket | `snowdesk-basemap-pinned-base-swisstopo…` — the shared z0–9 layer (SNOW-856), topped up on the tail of the run. Without it Part D's zoom-out has nothing to draw |

#### Part B — the two kinds of offline

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | DevTools → Network → **Offline** | The header symbol goes struck-through, `data-network-state="offline"` |
| 2 | Trigger any API-backed interaction (change the date, open a region) | Requests answer **504 with `X-SW-Cache: miss`** from the worker — not `net::ERR_INTERNET_DISCONNECTED`. A native browser failure here means `_mayPassThrough` has drifted back from `_shouldUseNetwork` (SNOW-862) |
| 3 | Network → **No throttling**, then the network menu → **Offline mode** on. Clear the Network panel and use the app: pan, zoom, change date, open a region | The symbol is struck-through while `navigator.onLine` is still true, and **nothing leaves the machine**. Expected exemptions, and only these: `/sw.js` (a worker cannot intercept its own script) and `/csp/report-uri/` (the browser's policy engine, specified to bypass workers). Anything else is a leak — this is the one step here that can find one |
| 4 | Watch for a `/livez` request | None. The probe belongs to the worker's own auto-latch; a mode the user asked for is never probed out from under them |
| 5 | Panel copy: press the symbol | "Offline mode — last synced …", "You asked the app to stay offline", and a **Use the network again** button (P8) |

#### Part C — a recycled worker, and a cold start

This is the part no other scenario covers, and it is where the last two
offline defects actually shipped (SNOW-722, SNOW-854): both were found by
hand on staging while the automated suites were green.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Still offline, DevTools → Application → **Service workers** → **Stop** | The worker is terminated. Its in-memory basemap-origin allowlist dies with it |
| 2 | Reload the map | It draws. The worker rehydrates the allowlist from `meta:app`, and any tile it still cannot classify gets a read-only probe of the pinned buckets before it would reach the network. A blank map here is the SNOW-854 class of fault, not a missing download — check the buckets are still populated before blaming the download |
| 3 | Close the tab entirely. Reopen the app (installed PWA, or a new tab) with the network still down | Cold start: the shell paints from cache and the map draws. A refresh of a page that was already open never reaches this path |

#### Part D — where the coverage stops

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Look at the map without touching any switch | The coverage hatch is **on** — offline it switches itself on for a reader who has never set it (SNOW-857) — and the legend card carries the key explaining it |
| 2 | Pan to a landmark inside the hatch | Tiles draw **with place labels**. Missing labels mean the glyph promotion did not run; the tiles themselves are a separate question |
| 3 | Pan just past the hatched edge | The basemap keeps drawing, **coarsely** — stretched z9 tiles. The hatch is the only honest edge. No error page, no spinner that never ends |
| 4 | Zoom past z14, then out below z10 | Past z14 the stored tiles overzoom: larger, no new detail, never blank. Below z10 the shared base layer draws |
| 5 | Switch to a basemap you did not download under | The region roundel is a **hollow ring** in the other basemap's colour, and the downloaded ground is drawn as an **outline** rather than a hatch (SNOW-857) — "downloaded, for a different map", not data loss (D5) |
| 6 | SNOW-1453, with the `map_3d` and `map_modes` flags, and CH-4115 downloaded on **swisstopo winter** (a download on another basemap pins no elevation tiles): back inside it, tap "3D", then reload with `?view=3d` still offline | The map tilts into relief with no network: the region bucket holds elevation tiles at z7–13 (`/dem/` URLs) beside its basemap tiles. The reload opens in 3D once the downloaded areas are read; the 3D switch stays disabled until then. Pan out of the region and the map lays itself flat with one line |

#### Part E — the things that are not tiles

A download stores basemap tiles and nothing else. Every step above can
pass while the safety data the map exists to carry is missing.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Still offline, look at the danger choropleth | It paints — `/api/ratings/` is stale-while-revalidate cached per `?d=` (P7) |
| 2 | Reload a bulletin page visited online earlier | It renders from cache with its freshness stamp |
| 3 | Navigate to a URL never visited | The branded `/static/offline.html`, with a working "Reset local data" control (P9, P12b) |
| 4 | Open a favourite whose rating is older than 48h | It reads **EXPIRED** — "Rating expired — reconnect to see today's danger level" — never a stale-looking danger chip. Weather, being non-safety, does not expire this way |
| 5 | Submit a field report, then return online | It queues offline without spending an attempt and goes out on reconnect ([`mutation-queue.md`](mutation-queue.md)) |

**What this pass does not prove.** Glyph coverage is legitimately partial
— only the ranges ordinary browsing already cached are promoted, so a
label can be missing on ground you downloaded without anything being
broken (SNOW-847). And a green run says nothing about a **hanging**
network: that is the third state above, and only a manual run covers it.

### Scenario D11: Get ready for offline (the car park)

> Automated: [tests/js/test_offline_ready_core.js](../tests/js/test_offline_ready_core.js)
> (the order and the summary),
> [tests/js/test_pwa_offline.js](../tests/js/test_pwa_offline.js) (the
> network menu) and [tests/js/test_offline_audit.js](../tests/js/test_offline_audit.js)
> (`/offline/?sync=all`). What stays manual is the run over a real
> connection, and the read of the menu on a phone.

**Goal**: one press in the network menu sends queued edits and brings
every downloaded area up to date (SNOW-1141), and each area says how it
came out.

**Preconditions**: signed in, two or more areas downloaded (D1, D4), one of
them with yesterday's bulletins (or older). To see the queue line, file a
field report while in Offline mode so one edit is waiting, then switch
Offline mode back off with DevTools → Network → **Offline** still set, and
release it only at step 2.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | On `/map/`, press the connectivity symbol | Under the switch: "Heading out? …", one **Get ready for offline** button, and a row per area reading "Bulletins from today", "Bulletins from <day>" or "No bulletins saved yet" — no per-area buttons |
| 2 | Network → **No throttling**, press **Get ready for offline** | The queued edit goes out first (Network panel: its POST precedes every area's fetches). The button reads "Getting ready… (1 of N)", counting up; the row being fetched reads "Getting ready…". The menu stays open |
| 3 | Wait for it to finish | One line: "Ready — N areas up to date", or "M of N ready". Each row reads "Up to date" or "Parts missing". If an edit could not be sent, a second line reads "1 change still waiting to send" |
| 4 | Close the menu and open it again | The summary has gone and the rows show their bulletin stamps again — the answer belonged to that press |
| 5 | Delete one area's `snowdesk-basemap-pinned-*` bucket (Application → Cache Storage), then repeat step 2 | That row reads "Tiles gone · Download again", with no retry. Pressing **Download again** closes the menu and opens the Manage downloads sheet |
| 6 | On a bulletin page, open the menu and press **Get ready for offline** | The browser goes to `/offline/`; the report runs, then the status line counts "Getting ready… (n of N)", the report runs again, and the status line ends on the summary. The address bar shows `/offline/` with no `?sync=` |
| 7 | Switch **Offline mode** on and open the menu | The button is disabled and "Syncing needs a connection." shows |

---

## Staff storm page

The storm page is staff only: weather.snowdesk.info in production, and
http://localhost:8000/weather/ with `WEATHER_SITE_AT_PATH=True` in `.env`.
It needs a storm grid run: `generate_storm_grid --commit` once, then
`fetch_storm_grid --commit` and `detect_storms --commit` (or use staging).

### Scenario W1: Read the storm map on the winter map

**Goal**: Verify the storm map (SNOW-1665) is MapLibre on the swisstopo
winter map, with pan and zoom, that switching days changes only the
dots and the wind, that the timeline (SNOW-1693) plays it hour by hour,
and that the Wind switch (SNOW-1695) draws the 3,000 m wind as particles.

| Step | Action | Expected Result |
|------|--------|-----------------|
| 1 | Signed in as staff, open http://localhost:8000/weather/ | The map shows the winter map with relief and towns, framed on the grid's dots; no country names sit under the dots. Snow dots have a white ring; dry dots are small and grey. No storm region is outlined or named, and the key has no "region with a resort ≥20 cm" item |
| 2 | Scroll on the map, or pinch on a phone, then drag it | It zooms and pans; it does not turn or tilt. The + and − buttons are top right, and the credits are folded to an (i) bottom right |
| 3 | Tap another day tab | The dots change to that day, the wind line and the wind arrows round the map's edges follow, and the address bar names the day. The map stays where you put it |
| 4 | Press Back | The previous day comes back: dots, wind, tab and address |
| 5 | Look under the map | No border switches; the micro-region (L4) borders are always drawn |
| 6 | Tap the reset button (top left) | The map frames the whole grid again |
| 7 | Switch the site to dark mode and reload | The card goes dark; the map, its dots and the key's swatches keep their light colours |
| 8 | Look under the map (latest forecast only; staging holds no hours, so it shows no timeline) | A timeline: Play, a scrubber and a label reading the shown day and "whole day". The map is the day's total, as before |
| 9 | Press Play | The label reads the day's hours in UTC, from 00:00, one every half second; the dots change hour by hour. On the forecast's first day the label adds "since 00:00 UTC" |
| 10 | Let it run past midnight, or drag the scrubber into another day | The day tab, heading, wind line, the snowfall table's shaded day and the address bar move to the new day; the map stays put |
| 11 | Press Pause, then tap another day tab | Play stops where it is. The tap jumps the scrubber to that day's 23:00, where the dots match that day on the daily map |
| 12 | Press Back | The previous day comes back at its 23:00: tab, heading, table shading and address |
| 13 | Turn on reduced motion on the device and reload | There is no Play button; the scrubber and the day tabs still work |
| 14 | Open an earlier forecast with the "Forecast from" arrow | No timeline; the page works by day as before |
| 15 | Leave the page open until a newer forecast lands, then press Play | The timeline's controls turn off and say the hours are not available; the day tabs still work |
| 16 | On a latest forecast where the timeline shows (staging holds no hours, so it shows no Wind switch), find the Wind switch under the timeline | It is off. Turn it on: particles flow over the map with the 3,000 m wind of the shown day's 12:00 UTC; they move faster and look brighter where the wind is stronger. The wind line and edge arrows stay |
| 17 | Drag the scrubber, or press Play | The particles change with each hour. Tap another day tab: they show that day's 23:00 |
| 18 | With Wind on, drag, pinch and tap the map | The map pans, zooms and takes taps as before; the particles never get in the way. When it stops, the particles reappear over the right places with no smear |
| 19 | Turn on reduced motion on the device, reload, and turn Wind on | Nothing moves: still wind streaks are drawn for the shown hour. They change when you scrub, and redraw over the right places after a pan or zoom |
| 20 | Turn Wind off | The particles or streaks go; the map is as it was |

---

## Offline, as a user meets it

D10 above is the engineering pass: it needs DevTools, the Console and a
cache probe, and it is written to localise a fault. This section answers
the question the person holding the phone actually asks — **"is this
working offline?"** — using nothing but the phone, the app and a place
with no signal.

Run it on a **real phone**, on the app installed to the home screen, on
whichever basemap you would really use. Everything below is judged by
what is on the screen. If you find yourself opening a developer tool, you
have left this script and joined D10.

> **Two things to know before you start, or you will report the wrong
> thing**
>
> - **Outside the area you downloaded, the map still draws — just
>   roughly.** Streets and place names thin out and it goes coarse, like
>   a map seen from much higher up. That is deliberate, not a fault. The
>   **shaded pattern** is what marks the ground you actually stored.
> - **A download stores the map, not the avalanche bulletin.** Danger
>   ratings and bulletin pages are kept by *visiting* them before you
>   lose signal. U1 step 6 is what sets that up, and U2 steps 7–8 check it.

### Scenario U1: The night before (at home, on wifi)

| Step | What you do | What you should see |
|------|-------------|---------------------|
| 1 | Open the app and sign in | The map |
| 2 | Find the area you are going to — search for the region or tap it on the map | Its name fills the bar at the top, with a small circular download button beside it |
| 3 | Press the download button | It fills up as it works, and squares appear on the map showing what is being stored. Nothing else demands your attention |
| 4 | Wait for it to finish | The button becomes a solid filled disc. That is the only "done" signal there is — there is no message or tick |
| 5 | Press the framed-square button at the bottom right | A panel listing what you have stored, with a size against each one and a bar showing how much of your allowance you have used |
| 6 | Look at the region you are going to, and open its bulletin page. Look at the day you are going, too | You have now *read* them, which is what keeps them available later |
| 7 | Before you leave, press the connection symbol at the top and choose **Get ready for offline** | The button counts through your areas, then says "Ready — … up to date". Any area that says "Tiles gone" needs downloading again |

### Scenario U2: On the hill (no signal)

Genuinely no signal is the real test. If you cannot get to one, put the
phone in **aeroplane mode**, which is the same thing from the app's point
of view. Doing it from your desk with wifi on is a weaker test — for that
one, use the **Offline mode** switch in the network menu
instead, which tells the app to behave as though the signal were gone.

| Step | What you do | What you should see |
|------|-------------|---------------------|
| 1 | With no signal, open the app **from the home screen icon** — not from a tab you left open | It opens to the map, as usual. Not a browser error page, not a blank screen, not a spinner that never stops |
| 2 | Look at the top of the screen | The signal symbol has a line through it. Press it and the app tells you it is offline and when it last managed to fetch anything |
| 3 | Look at the map | A shaded pattern is showing, over the ground you downloaded. You did not turn it on — offline the app puts it there, because it is the only way to see where your stored map ends. A key explaining it sits with the legend |
| 4 | Zoom into the area you downloaded | Streets, contours and **place names** all draw, at full detail, straight away |
| 5 | Pan out of the shaded area | The map keeps drawing but goes coarse. Correct — see the note above. The edge of the shading is the honest answer to "where does my map stop" |
| 6 | Zoom right in, past where you downloaded, then right out | Zoomed in, the detail stops improving and the map goes soft — it never goes blank. Zoomed out, you keep getting a whole-country view |
| 7 | Open the region you looked at last night | The bulletin and its danger rating are there, with a note saying when they were last fetched |
| 8 | Open a region you have never opened | It cannot show you a bulletin — it has never had one to keep — and says so in a sentence ("Region details are unavailable offline."). Not a spinner, not an empty panel |
| 9 | Try to start a new download | The control is visibly unavailable and says it needs a connection. It should not be hidden, and it should not fail silently after you press it |
| 10 | Leave the app for twenty minutes, then open it again, still with no signal | Everything in steps 3–7 is still true. This is the step most likely to catch a real fault: the app is more thoroughly asleep than it was, and has to rebuild more of itself |

### Scenario U3: Back in signal

| Step | What you do | What you should see |
|------|-------------|---------------------|
| 1 | Turn the signal back on (or aeroplane mode off) | Within a few seconds the symbol at the top loses its line. You should not have to reload anything |
| 2 | Look at the map | The shading turns itself off again, and the download control works once more |
| 3 | Open a bulletin | It refreshes to today's |

### What counts as a pass

Everything above happened, and at no point did you see: a browser error
page, a blank grey map inside the shading, a spinner that never resolved,
a danger rating that looked current but was days old, or a control that
did nothing when pressed.

**If something fails**, write down — before you do anything else — the
time, roughly where you were, what you had done in the app just before,
and whether the phone had partial signal rather than none. Partial signal
is a genuinely different case from none, and it is the one hardest to
reproduce later.
