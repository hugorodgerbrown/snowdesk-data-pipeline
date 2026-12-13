# ALBINA sentinel D — a service beyond the EUREGIO three (LWD Salzburg)

| Field | Value |
|---|---|
| **bulletinID** | `c3de1c93-6634-4ae8-a82d-34ea31e9a67c` |
| **Date** | 2026-12-13 (validTime startTime 2026-12-12T16:00:00Z, endTime 2026-12-13T16:00:00Z) |
| **Region** | AT-05-01 (Nock Mountains), Salzburg |
| **Service** | `source.provider.name`: LWD Salzburg |
| **Source** | `https://static.avalanche.report/eaws_bulletins/2026-12-13/2026-12-13-AT-05.json` (SNOW-1458) |

## Why this is variant D

ALBINA sentinels A–C are all from the EUREGIO three, read from the old
avalanche.report CDN. Since SNOW-1458 the source is the EAWS feed, which
carries every Austrian and northern-Italian warning service. D is one of the
new services, read from that feed, and carries what the feed adds:

- `source.provider.name` and `source.provider.website` — the service that
  wrote the bulletin. The page credits it in the Source cell
  (`ALBINA_SERVICE_LINKS`).
- `customData.ALBINA.tendencyProgression` — the past week's danger levels per
  micro-region, keyed by region id (excluded; see `fidelity.py`).

Structurally it is an elevation split with one problem: `low` below the
treeline, `moderate` above it, both `all_day`, and one `wind_slab` problem.

Salzburg's other bulletins that day merge two problem types (`new_snow` and
`persistent_weak_layers`) into one card, which shows only the first problem's
aspects. That is how a trait's card is built for every provider, so it is
left out of this sentinel rather than fixed here.

## PDF

Salzburg does not write its bulletin in ALBINA, so avalanche.report's PDF
endpoint has nothing for it and the bulletin stores no `pdf_url`. `source.pdf`
is absent.
