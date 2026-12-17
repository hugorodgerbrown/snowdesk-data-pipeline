# ALBINA sentinel E — AINEVA, split day, unscheduled, key message (AINEVA Lombardia)

| Field | Value |
|---|---|
| **bulletinID** | `c57f6133-572e-42c0-86ed-da890d138f8c` |
| **Date** | 2026-03-01 (validTime startTime 2026-02-28T23:00:00Z, endTime 2026-03-01T23:00:00Z) |
| **Region** | IT-25-SO-03 (Retiche Orientali), covering 4 micro-regions |
| **Service** | `source.provider.name`: AINEVA Lombardia |
| **Source** | `https://static.avalanche.report/eaws_bulletins/2026-03-01/2026-03-01-IT-25.json` (SNOW-1458) |

## Why this is variant E

The AINEVA services publish differently from the Austrian ones, and this
bulletin carries every difference at once:

- **A 23:00Z validity window.** AINEVA's day runs midnight to midnight in
  Italian time, not 17:00 to 17:00, so `validTime.startTime` is the previous
  day at 23:00Z.
- **A split day with elevation bands.** `earlier`: `low` below the treeline,
  `considerable` above; `later`: `moderate` below 2000 m, `considerable`
  above. Six problems across the two periods (`wind_slab`,
  `persistent_weak_layers`, `wet_snow` in each).
- **Unscheduled.** `unscheduled: true` — issued off the regular schedule.
- **A top-level `highlights`.** The forecaster's key message for the day,
  which the page shows as the Key message (render model v12,
  `prose.highlights`).

It was found by reading the 2025/26 season's files; no live 2026-12-13
bulletin carries a top-level `highlights`.

## PDF

AINEVA does not write its bulletins in ALBINA, so avalanche.report's PDF
endpoint has nothing for them and the bulletin stores no `pdf_url`.
`source.pdf` is absent.
