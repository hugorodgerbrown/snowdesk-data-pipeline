---
name: the-map-pointer-asks-the-tap-resolver
description: Map desktop pointer cursor asks the click dispatcher's resolveMapTap on mousemove; tours, rest zones expose hit()
status: current
last-reviewed: 2026-11-29
---

# The map pointer asks the tap resolver

**Decision.** On the map page, the desktop pointer cursor shows exactly
where a click would open something (SNOW-1585). One `mousemove` handler in
`static/js/map.js`, throttled to one resolve per animation frame, asks
`resolveMapTap(point)`, the same side-effect-free function the click
dispatcher acts on, and shows `pointer` when its answer has `target: true`.
A module that decides its own taps exposes a predicate beside its `tap`:
`pwaSkiTours.hit(point)`, `pwaRestZones.hit(point)`, and
`pwaRegionSheet.canReopen()` beside `reopen()`. The overlay-control guard
(`isOverlayControlEvent`) and the route-draw guard read the event or a mode,
not the point, so both handlers apply them before resolving.

**Why.** The pointer used to be twelve per-layer `mouseenter`/`mouseleave`
handlers on six layers, while every tap went through one dispatcher
(SNOW-445). The two drifted: a route line is hit with an 8px box
(`ROUTE_TAP_SLOP_PX`), tours and rest zones decide their own taps, and the
dispatcher's guards (playback, an open route, Terrain, zoom) were only
partly copied. Routes, trips, tours and rest zones never showed a pointer,
and a region showed one during playback when a click did nothing. Asking the
click's own question makes disagreement impossible.

**Consequences.**

- A new tap target joins `resolveMapTap` and gets the pointer with it. Do not
  add a per-layer cursor handler on the map page.
- `resolveMapTap` must stay free of side effects: it runs on every frame the
  mouse moves. A module's tap logic it consults needs a predicate, not its
  `tap`.
- The hover only clears a pointer it set itself, so a staff editor's layer
  cursor (`map_edit_resorts.js`) survives, and it stands down entirely while
  a route is drawn.
- During timelapse playback no region answers a click, not even the
  selected one with its sheet closed (Hugo, 29 Nov 2026), so none shows the
  pointer; markers still do.
- Other maps (the GPX explorer, the trip meeting-point picker) have their own
  click handling and are not covered.
