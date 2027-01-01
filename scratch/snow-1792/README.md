# FR/IT/AT resort weather points — proposal (research scratch)

Rule B (the one chosen for Swiss resorts in SNOW-1786) applied to the 124
French, Italian and Austrian resorts in `apps/regions/data/resorts.tsv`.

- `q.overpass`, `qs.overpass`: Overpass queries (lift lines; named stations)
  within 7 km of each resort pin. Run against overpass-api.de on 2027-01-01.
- `heights.py`: EU-DEM 25 m heights for each lift end and pin, via OpenTopoData.
- `rule.py`: lifts connected when their ends are within 400 m, seeded by lifts
  whose bottom is within 2.5 km of the pin, kept within 6 km; summit = highest
  lift top if 500 m+ above the pin; mid = a lift end in 2,000–3,000 m, 300 m+
  from both, nearest halfway.
- `fr-it-at-proposed-points.csv`: one row per resort, with flags.

Inputs (`lifts.json`, `stations.json`, `heights.json`) are not committed; the
queries and scripts rebuild them. Lift data © OpenStreetMap contributors, ODbL.
Not for merge.
