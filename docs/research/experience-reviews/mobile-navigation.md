# Snowdesk mobile navigation · Build handoff

27 December 2026 · Navigation design review · Mobile browser and installed app

**Where should we go tomorrow?** Snowdesk helps people understand mountain conditions, explore terrain and plan days in the snow. Someone should be able to find an unfamiliar tour by sight, check conditions along it and return to it later without learning how the app stores data.

**Decision.** Keep one map and one permanent bottom row. Give Avalanche, Weather, Terrain and Routes equal prominence. Saved is the way back to personal items. A tab opens its panel. Only an explicit visibility control changes a layer.

## Why change the existing navigation?

The release 120 review used an isolated copy at `b8352702`, sample data, emulated phones and source inspection. The benefits below are design predictions. We have no usage ranking or participant results.

| Previous experience | Change and expected benefit |
| --- | --- |
| The installed app uses Map, Today, Saved and Help. Mobile browsers use a side toolbar. | Use the same five labels on both. Reuse the installed bar position. The map stays present, so reopening it needs no destination. This costs direct access to Today and Help. |
| Avalanche and Weather live under Layers → Conditions. Opening Steep terrain settings can enable the filter. | Give each subject a predictable entry point. A person can inspect settings or read the Alpine forecast without altering the map. Showing a hidden layer takes an extra deliberate tap. |
| Routes opens Saved, where a guest encounters sign-in. Discovering published tours requires finding + → Find a route or the SAC layer. | Put published tours, personal lines, drawing and GPX directly in Routes. A person can explore without a route name or an account. |
| A settings panel or duplicated legend can cover the terrain someone needs to see. | Keep the key on the map, lasting preferences in Layers and immediate task controls in the tab. Keep weather icons because they convey actual forecasts. |
| A selected line can lose context when a different task takes focus. | Temporarily replace its panel. Return to the same object, date and camera on dismissal. Keep independent layers visible together. |

## Visual reference

![Five navigation panels and independent layer and panel indicators](navigation-panels.png)

The top row illustrates panel state while Weather and Routes remain enabled. Each card below is a separate example. Only one appears at a time. Forecasts are illustrative. The exact active icon stroke and Saved categories remain proposals.

## Interaction rules

1. Tapping a closed tab opens its panel whether its layer is on or off. Tap again or use × to close. Another tab replaces the open panel. Never stack navigation panels or change visibility as a side effect.
2. When a map object is selected, show its existing detail sheet. A tab can temporarily replace it. Dismissing the tab restores the previous selection. Selecting another object supersedes it. Preserve date, centre, zoom and visible lines unless the user explicitly changes them.
3. Show enabled layers with stronger blue icon strokes on a neutral background. A short black bar identifies the open tab independently. Multiple icons can be active. Saved has no layer indicator. Expose both states accessibly. Enabled means chosen, even when data is unavailable. Explain missing dates, coverage and zoom limits in context.
4. Use the existing design system for tab cards, switches, icons, spacing, focus and dismissal. Keep controls stationary when toggling. Keep the full legend reachable on the map. Routes and Saved shortcuts must resolve to the same list, with Back returning to the entry point.

## Panel contract

| Tab | Contents and behaviour |
| --- | --- |
| Avalanche | Show on map, shortcut to Avalanche settings in Layers, close. Keep opacity and SLABS preferences in Layers. SLABS applies automatically where eligible in Switzerland at sufficient zoom. Preserve existing bulletin terrain fallbacks and the map key. A rating belongs to a region and date. |
| Weather | Show on map controls weather points. Keep the Alpine overview available independently. Use the shared date, prevailing wind, snowfall icons for Northern, Inner and Southern Alps and a link to the full Alpine forecast at /weather/. Identify archived forecasts and distinguish absent data from no snowfall. Never imply an arbitrary tap creates a forecast. |
| Terrain | Keep Show on map usable as the steep terrain master switch. Below it put slope, aspect, elevation, then Sync with bulletin. Sync locks all three. Slope stays visible and fixed. Aspect and elevation follow each region’s bulletin across the Alps on the calendar date. No region label. Keep the date line present in both modes. Wildlife rest zones have a separate switch. |
| Routes | Independent SAC routes and Your routes switches. Your routes includes drawn and imported lines, plans and recordings. Preserve their distinct map styles. Either switch lights the Routes icon. Follow with Saved routes, Draw a route and Upload GPX. No ascent filter, section heading or inline legend. |
| Saved | Working list of Places, Saved routes, Trips, Observations and Downloads. Both Saved routes links open the same library. A row selects the line and opens its existing map detail. No link loops between the two menus. |

## Build boundaries and open decisions

- Preserve existing object sheets, provider bulletins, map interpretation, GPX handling and deep links. Untimed GPX creates a route. Timed GPX is a recording. Keep a saved reference distinct from a private copy. Check how a new import is revealed when Your routes is off.
- Guest direction is durable local saves for places and routes, device downloads and optional sync through sign-in. Track any missing storage or permission work separately. This design review changed no functionality.
- Confirm Today in the header and Help through Account before retiring old entry points. Verify access to Trips, observations, downloads and support. Confirm first-use layer defaults and whether wildlife alone lights Terrain. Decide how to expose any global Conditions control without contradicting icon states.
- Confirm that the map key remains discoverable with panels open. Validate sync when a bulletin is unavailable. Missing information must never suggest safe terrain.

## Acceptance walkthrough

Run on the installed app and mobile browser as guest and signed-in user. Include a narrow phone, larger text and translated labels. Record screenshots, first choices, detours, completion and lost context against the December baseline.

- Find a tour by sight. Enable SAC and personal lines independently. Open a line, visit Weather and Avalanche, then close. Verify the original selection, camera, date and chosen layers.
- Read the Alpine outlook with points off. Turn points on, close the panel and identify the enabled icon. Change to a date outside forecast coverage. Verify an explanation without a date jump.
- Toggle terrain sync in both directions. Check all locks, master switch, wildlife independence and stable positions. Change date and pan across a region boundary.
- Reach the same route through both library shortcuts. Verify Back, close, browser history and reopening after restart. Check that a guest can start exploring without a sign-in detour.
- Find Today, Help and Downloads. Verify users can still reach the full bulletin and map key. Record any regressions before replacing existing navigation.

See the [December baseline](2026-12-27.md) and [monthly IA review framework](README.md). This handoff supersedes earlier navigation mockups, including automatic layer activation on first tap.
