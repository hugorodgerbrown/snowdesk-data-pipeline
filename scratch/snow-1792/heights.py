# scratch/snow-1792/heights.py — EU-DEM 25 m heights (OpenTopoData) for every OSM lift end and FR/IT/AT resort pin.
# One-off research script; reads lifts.json and resorts.tsv, writes heights.json.
# ruff: noqa: T201, E501, E741, D103 — one-off research script kept as a record, not app code;
# print is its output and it is not held to the app's style rules.
"""Fetch DEM heights for every lift end and resort pin."""

import csv
import json
import time
import urllib.parse
import urllib.request

KINDS = set(
    "cable_car gondola mixed_lift chair_lift drag_lift t-bar j-bar platter rope_tow".split()
)
d = json.load(open("lifts.json"))["elements"]
pts = set()
for e in d:
    if e["type"] == "way" and e["tags"].get("aerialway") in KINDS and e.get("geometry"):
        g = e["geometry"]
        for n in (g[0], g[-1]):
            pts.add((round(n["lat"], 5), round(n["lon"], 5)))
for r in csv.DictReader(open("resorts.tsv"), delimiter="\t"):
    if r["region"][:2].upper() in ("FR", "IT", "AT"):
        pts.add((round(float(r["latitude"]), 5), round(float(r["longitude"]), 5)))
pts = sorted(pts)
out = {}
try:
    out = {
        tuple(map(float, k.split(","))): v
        for k, v in json.load(open("heights.json")).items()
    }
except FileNotFoundError:
    pass
todo = [p for p in pts if p not in out]
print(len(pts), "points", len(todo), "to fetch")
for i in range(0, len(todo), 100):
    chunk = todo[i : i + 100]
    q = "locations=" + "|".join(f"{p[0]},{p[1]}" for p in chunk)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(
                "https://api.opentopodata.org/v1/eudem25m?" + q, timeout=60
            ) as resp:
                ele = [x["elevation"] for x in json.load(resp)["results"]]
            break
        except Exception as exc:
            print("retry", exc)
            time.sleep(5 * (attempt + 1))
    else:
        raise SystemExit("failed")
    out.update(zip(chunk, ele))
    time.sleep(1.2)
    json.dump({f"{k[0]},{k[1]}": v for k, v in out.items()}, open("heights.json", "w"))
json.dump({f"{k[0]},{k[1]}": v for k, v in out.items()}, open("heights.json", "w"))
print("done", len(out))
