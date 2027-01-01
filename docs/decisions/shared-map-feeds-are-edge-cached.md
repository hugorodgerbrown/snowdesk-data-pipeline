---
name: shared-map-feeds-are-edge-cached
description: Cloudflare caches thirteen named map feeds — allow-list not /api/, feeds left out (language, flag), no public header on errors, staleness
status: current
last-reviewed: 2027-01-01
---

# Shared map feeds are cached at Cloudflare

SNOW-1789.

## Decision

**One Cloudflare Cache Rule keeps thirteen named map feeds at the edge, for as
long as the origin's `Cache-Control` says.** The rule and its checks are in
the [runbook](../runbooks/cloudflare-edge.md).
`tests/map/test_edge_cacheable_feeds.py` holds the same list and checks what
makes each answer safe to share.

## Why

The map asks for the same outlines, ratings, weather and places for everybody.
On 1 January 2027 Cloudflare answered none of them (`cf-cache-status:
DYNAMIC`), so every visitor's requests queued at one server in Frankfurt.

## Why a list of paths, not `/api/`

`/api/` also holds MCP, per-user feeds and POST endpoints. SNOW-459 was a
per-user answer marked public by mistake; under a rule for all of `/api/` that
mistake would hand one person's data to another. A feed joins the list when
its answer depends on its URL alone.

Left out:

- `/api/ski-tours.geojson` declares `Vary: Accept-Language`, for the day the
  site negotiates a language, and `/api/rest-zones.geojson` varies by a
  per-reader flag as well. Cloudflare ignores `Vary` on anything but
  the encoding, so the first reader's answer would go to all.
- `/api/community-reports.geojson` and `/api/area-items/` are per person, and
  send `private, no-store`.
- `/api/area-content/` and `/api/region-basemap-tiles/` are asked for only by
  offline downloads.

## Errors carry no public header

The rule bypasses the cache when an answer has no `Cache-Control`. So a feed
sets the header on its successful response with `patch_cache_control`. A
`@cache_control(public=True)` on the view would mark its 400s as well.

## How old an answer can be

Cloudflare sends `Age`, and a browser counts it against `max-age`, so the edge
and the browser together hold a copy for 5 minutes. The stored answer behind
them is refreshed every 5 minutes
([`map-feeds-are-stored-encoded.md`](map-feeds-are-stored-encoded.md)). A new
bulletin therefore shows within about 10 minutes, as before.

Region outlines, ski summits, places and the ski network also send
`stale-while-revalidate` of a day, so the edge may answer with an old copy
while it fetches a new one. No bulletin feed sends it.

A settled day's outlines are `immutable` for 7 days
([`date-aware-cache-policy.md`](date-aware-cache-policy.md)). A catch-up
fetch moves the settled boundary past days it is still writing, so while
bulletins are being written only a day `warm_map_feeds` has settled goes out
`immutable`. After that the day changes only when an operator re-fetches or
re-rounds it, or a release changes the outlines' format. The runbook says what
to purge in each case.

A newly listed resort's weather symbol can take up to 5 minutes to show.
