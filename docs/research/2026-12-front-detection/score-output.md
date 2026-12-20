# SNOW-1675 score output, 20 Dec 2026

`uv run python scripts/front_study/score.py` on commit `1297a37`, with the
figures in `data/params.json`. Its calibrate section is the same as the
output of `score.py --calibrate`. The tables and hits are copied
verbatim. The false alarms are grouped by date or step rather than listed
one per line. Detection ids number each method's detections within a split.

## Calibrate windows

| Method | Kind | Passages | Unscored | Hits | Misses | False alarms | Hit rate | Mean \|Δt\| | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| Freezing-level rules | cold | 2 | 0 | 1 | 1 | 0 | 1/2 | 0.0 h | no-go |
| Freezing-level rules | warm | 1 | 0 | 0 | 1 | 0 | 0/1 | – | no-go |
| Freezing-level rules | occluded | 8 | 0 | 7 | 1 | 23 | 7/8 | 0.9 h | no-go |
| 850 hPa method | cold | 2 | 0 | 2 | 0 | 45 | 2/2 | 3.0 h | no-go |
| 850 hPa method | warm | 1 | 0 | 0 | 1 | 51 | 0/1 | – | no-go |

Föhn split (information only):

| Method | Kind | Föhn hits/passages | Other hits/passages | Föhn false alarms | Other false alarms |
|---|---|---:|---:|---:|---:|
| Freezing-level rules | cold | 0/0 | 1/2 | 0 | 0 |
| Freezing-level rules | warm | 0/0 | 0/1 | 0 | 0 |
| Freezing-level rules | occluded | 0/0 | 7/8 | 0 | 23 |
| 850 hPa method | cold | 0/0 | 2/2 | 0 | 45 |
| 850 hPa method | warm | 0/0 | 0/1 | 0 | 51 |

Coverage: 100.0% for both rule sets in W01, W03, W05, W07, W09, W11, W13
and W15.

Per passage:

- Freezing-level rules: P01 hit by #1 at 2025-12-05 00:00Z (Δt 0.0 h, north, south)
- Freezing-level rules: P02 hit by #3 at 2025-12-06 06:00Z (Δt 6.0 h, south)
- Freezing-level rules: P06 hit by #35 at 2026-01-24 00:00Z (Δt 0.0 h, north, south)
- Freezing-level rules: P07 hit by #39 at 2026-01-26 06:00Z (Δt 0.0 h, inner, north, south)
- Freezing-level rules: P09 hit by #53 at 2026-02-03 12:00Z (Δt 0.0 h, north)
- Freezing-level rules: P13 hit by #61 at 2026-02-12 06:00Z (Δt 0.0 h, south)
- Freezing-level rules: P16 hit by #82 at 2026-02-19 06:00Z (Δt 0.0 h, north, south)
- Freezing-level rules: P21 hit by #112 at 2026-03-25 18:00Z (Δt 0.0 h, inner, north)
- Freezing-level rules: P03, P12, P17 missed
- Freezing-level rules: 23 false alarms, all occluded: #2 (2025-12-05 06Z), #34 (01-22 06Z), #36 (01-24 06Z), #37 (01-25 06Z), #38 (01-26 00Z), #50, #51 (02-01 00Z), #52 (02-03 06Z), #60 (02-10 06Z), #62, #63 (02-12 18Z), #79, #80, #81 (02-17 00Z), #83 (02-19 06Z), #104, #105, #106 (03-03 06Z), #107, #108 (03-04 06Z), #113 (03-25 18Z), #114 (03-26 00Z), #115 (03-27 06Z)
- 850 hPa method: P03 hit by #24 at 2026-01-02 18:00Z (Δt 6.0 h, north)
- 850 hPa method: P21 hit by #116 at 2026-03-25 18:00Z (Δt 0.0 h, south)
- 850 hPa method: P17 missed
- 850 hPa method: 45 cold and 51 warm false alarms (ids #4–#23, #25–#33, #40–#49, #54–#59, #64–#78, #84–#103, #109–#111, #117–#129)

## Evaluate windows

| Method | Kind | Passages | Unscored | Hits | Misses | False alarms | Hit rate | Mean \|Δt\| | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| Freezing-level rules | cold | 2 | 0 | 0 | 2 | 5 | 0/2 | – | no-go |
| Freezing-level rules | warm | 2 | 0 | 1 | 1 | 0 | 1/2 | 6.0 h | no-go |
| Freezing-level rules | occluded | 6 | 0 | 2 | 4 | 15 | 2/6 | 6.0 h | no-go |
| 850 hPa method | cold | 2 | 0 | 2 | 0 | 44 | 2/2 | 3.0 h | no-go |
| 850 hPa method | warm | 2 | 0 | 1 | 1 | 39 | 1/2 | 0.0 h | no-go |

Föhn split (information only):

| Method | Kind | Föhn hits/passages | Other hits/passages | Föhn false alarms | Other false alarms |
|---|---|---:|---:|---:|---:|
| Freezing-level rules | cold | 0/0 | 0/2 | 0 | 5 |
| Freezing-level rules | warm | 0/0 | 1/2 | 0 | 0 |
| Freezing-level rules | occluded | 0/0 | 2/6 | 0 | 15 |
| 850 hPa method | cold | 0/0 | 2/2 | 0 | 44 |
| 850 hPa method | warm | 0/0 | 1/2 | 0 | 39 |

Coverage: 100.0% for both rule sets in W02, W04, W06, W08, W10, W12 and
W14.

Per passage:

- Freezing-level rules: P04 hit by #20 at 2026-01-09 06:00Z (Δt 6.0 h, inner)
- Freezing-level rules: P08 hit by #33 at 2026-01-29 00:00Z (Δt 6.0 h, inner, north)
- Freezing-level rules: P11 hit by #52 at 2026-02-06 06:00Z (Δt 6.0 h, inner, south)
- Freezing-level rules: P05, P10, P14, P15, P18, P19, P20 missed
- Freezing-level rules: cold false alarms #1, #2, #3 (2025-12-11 00Z), #4 (12-11 06Z), #5 (12-13 18Z)
- Freezing-level rules: occluded false alarms #6 (2025-12-13 00Z), #18 (2026-01-07 06Z), #19 (01-09 18Z), #34 (01-30 06Z), #35, #36, #37 (01-31 06Z), #53 (02-06 06Z), #54 (02-08 06Z), #77 (02-27 06Z), #84, #85 (03-13 00Z), #86 (03-13 06Z), #87 (03-16 06Z), #88 (03-17 06Z)
- 850 hPa method: P05 hit by #26 at 2026-01-11 06:00Z (Δt 6.0 h, inner, south)
- 850 hPa method: P14 hit by #73 at 2026-02-14 18:00Z (Δt 0.0 h, south)
- 850 hPa method: P20 hit by #94 at 2026-03-16 06:00Z (Δt 0.0 h, inner, north)
- 850 hPa method: P04 missed
- 850 hPa method: cold false alarms by step: 00Z 24 (#7–#10, #25, #39–#43, #56, #63, #65–#68, #78, #79, #89–#91, #95–#97), 06Z 7 (#21, #27, #28, #44, #46, #64, #69), 12Z 5 (#22, #23, #45, #57, #58), 18Z 8 (#24, #38, #55, #70–#72, #92, #93)
- 850 hPa method: warm false alarms by step: 00Z 8 (#12–#15, #51, #75, #76, #98), 06Z 5 (#16, #47, #60, #61, #81), 12Z 23 (#11, #17, #29–#31, #48, #49, #59, #62, #74, #80, #82, #83, #99–#108), 18Z 3 (#32, #50, #109)

## Verdict (evaluate windows)

- Freezing-level rules: no-go
- 850 hPa method: no-go
- Winner: none
