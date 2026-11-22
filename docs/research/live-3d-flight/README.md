---
name: live-3d-flight
description: Live 3D flight measurement (SNOW-1549) — pwaMap3dFlight.play on /map/?fly=verbier, frame time, pop-in, preload; verdict for SNOW-1544
status: historical
last-reviewed: 2026-11-22
---

# A live 3D flight: does a device keep up? (SNOW-1549)

**Verdict:** no-go, parked (Hugo, 22 Nov 2026). SNOW-1544 is deferred.

Hugo flew the shortened route (`/map/?fly=verbier`, one lift and one run)
on staging and judged it unusable: the flight is jerky, and the camera does
not find its way well through the mountains. The flight was judged by eye.
The four-run table below was not filled in, because the result was clear
without it. If "Fly this route" comes back, start from the two failures he
named: smoothness, and a camera path that steers around terrain rather than
following the line's bearing through it.

SNOW-1544 ("Fly this route") would play the fly-past live on a reader's own
route, in real time, rather than frame by frame as the promo recorder does
([`../../decisions/a-fly-past-is-rendered-frame-by-frame.md`](../../decisions/a-fly-past-is-rendered-frame-by-frame.md)).
Before it starts, this note records whether a laptop and a mid-range phone
can play one smoothly, with and without loading the route's tiles first.

The verdict, once the runs are in, is one of:

- **go as scoped** — both devices meet the thresholds without preloading;
- **go with preloading** — they meet them only with preloading, and
  SNOW-1544 grows to L to build a real preload;
- **go with a named kind of device left out** — say which, and why;
- **no-go**.

SNOW-1544 would start only once the verdict above was written down.

## What is measured

`/map/?fly=verbier` plays one lift and one run from the Verbier
lift-served day (`static/flyby/verbier-one-run.geojson`, 8.2 km, cut from
`apps/routes/fixtures/recordings/verbier-lift-served-day.gpx`) as a 30 s
live flight through `/map/`'s own 3D view: `pwaMap3dFlight.play` in
`static/js/map_3d_flight.js`, on the clock in
`static/js/map_3d_flight_play_core.js`. Each animation frame jumps the camera
to the flight's frame for that moment and never waits for tiles. A touch on
the map or Escape stops it, and the camera stays where it is.

`&preload=1` first eases the camera along the route at the follow zoom and
pitch, one stop per tile the line crosses, waiting at each for its tiles, so
MapLibre's cache holds them before the flight starts. It is the simplest
preload there is; a real one is SNOW-1544's.

When the flight stops, the on-device debug log holds one `map 3d.flight`
line:

| Field | What it is |
|-------|------------|
| `reason` | `end`, `user` if it was stopped early, or `failed` if the preload threw |
| `frames` | Frames drawn |
| `medianMs`, `p95Ms` | The median and 95th-percentile time between animation frames (`map_3d_core.frameStats`), over every frame interval of the flight in all four phases |
| `followFrames`, `popInShare` | Frames in the follow phase, and the share of those follow-phase frames only drawn while `map.areTilesLoaded()` was false |
| `preloaded`, `preloadTiles`, `preloadMs`, `preloadTimedOut` | Whether it preloaded, how many vector and elevation tiles the route needs at the follow zoom, how long the preload took, and whether it gave up at its 30 s deadline and started the flight anyway |
| `error` | Only when `reason` is `failed`: what made the preload throw |

## Thresholds

From SNOW-1544:

- typical (median) frame time **≤ 45 ms** (`FRAME_BUDGET_MS`);
- **≤ 2%** of follow frames drawn with tiles missing (`popInShare` ≤ 0.02);
- no untextured terrain visible for more than a moment, judged from the
  screen recording.

## Method

The tester needs two flags: `map_3d`, for `/map/`'s 3D view (on for everyone
since 15 Nov 2026, so normally nothing to do), and `debug_log`, which is
scoped to the GRP_DEBUG group ([`../../debug-log.md`](../../debug-log.md)).
Without the debug log the link does not fly; it warns in the console.

On each device, for each of the two links:

1. Join GRP_DEBUG (an admin adds the account in Django admin), and sign in.
2. Open `/map/?fly=verbier`, or `/map/?fly=verbier&preload=1`. The link turns
   the debug log's recording on if it was off, and says so in a
   `3d.flight.recording` line.
3. Start the device's screen recording, and leave the flight alone until it
   ends (about 30 s, plus the preload). Do not touch the map.
4. Tap the `▚` pill, bottom left, and **Copy**. Paste the `3d.flight` line
   into SNOW-1549. A `3d.flight.refused` line instead means the device cannot
   enter 3D here, and names why.
5. Upload the screen recording to SNOW-1549 and link it in the table below.

Start each run from a cold cache, so neither reads tiles the other loaded:
open it in a new private window and sign in there. Use the same network for
every run.

## Results

Not measured: the verdict was reached by eye on the first runs (see the top).

| Device / browser | Preload | Median ms | p95 ms | Pop-in share | Recording |
|------------------|---------|-----------|--------|--------------|-----------|
| Laptop: _to fill in_ | no | | | | |
| Laptop: _to fill in_ | yes | | | | |
| Mid-range phone: _to fill in_ | no | | | | |
| Mid-range phone: _to fill in_ | yes | | | | |
