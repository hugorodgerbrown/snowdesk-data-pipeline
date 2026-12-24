---
name: the-map-address-names-one-selection
description: Map address names the one resort, weather point or region open (?resort=, ?weather=, #region) so a reload or shared link reopens it
status: current
last-reviewed: 2026-12-24
---

# The map's address names one selection

## Decision

**The address bar names the one thing open on the map, and nothing else
selected.** A resort is `/map/?resort=<slug>`, a weather point
`/map/?weather=<short_id>` and a region `/map/#<region_id>`. Opening one
replaces whichever of the others the address held; closing its sheet takes
it out. Every other parameter (`?d=`, `?mode=`, `?view=`) is kept. The rule
lives in `static/js/map_address_core.js` (`pwaMapAddressCore.addressFor`);
map.js writes what it returns (SNOW-1744).

Opening a resort or a weather point also **unselects the region** that was
selected: its highlight goes and a null `snowdesk:region-selected` clears
the search pill's readout. The pill names one thing, and the resort sheet
already links to its own region's bulletin.

A resort or weather point **replaces the history entry** rather than
pushing one. Only a region pushes, once per visit, so the back button
still steps out of a region and nothing else adds a step.

## Why

The December 2026 usability walkthrough (SD-01) found that a region wrote
its hash but a resort and a weather point wrote nothing. Open Mont-Blanc,
then Verbier, and the address still read `#FR-03`; a reload or a shared
link reopened Mont-Blanc, and the search pill still named it.

## What it keeps

The arrival links are still **consumed at boot**
(`consumeResortDeepLink`, `consumeWeatherDeepLink`): read once and taken out,
so a parameter is never a standing instruction that a later refetch acts on
again (SNOW-1155, SNOW-1603). The sheet the link opens then writes its
parameter back, as any open does, so the address is a record of what is
open rather than of the link that arrived.

Saved pins, places, routes and trips keep their own links and are not
selections in this sense: opening one takes a resort or weather point out
of the address and names nothing in its place.

Related: [`the-map-opens-a-resort-in-the-sheet`](the-map-opens-a-resort-in-the-sheet.md).
