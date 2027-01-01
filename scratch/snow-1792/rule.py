# scratch/snow-1792/rule.py — apply rule B (spaced by vertical) to FR/IT/AT resorts from OSM lifts.
# One-off research script; reads lifts.json, stations.json, heights.json and resorts.tsv,
# writes fr-it-at-proposed-points.csv.
# ruff: noqa: T201, E501, E741, D103 — one-off research script kept as a record, not app code;
# print is its output and it is not held to the app's style rules.
"""Apply rule B (spaced by vertical) to FR/IT/AT resorts from OSM lifts and EU-DEM heights."""

import collections
import csv
import json
import math

KINDS = set(
    "cable_car gondola mixed_lift chair_lift drag_lift t-bar j-bar platter rope_tow".split()
)
LINK_M, SEED_M, FAR_M, REACH_M = 400, 2500, 1500, 6000
H = {
    tuple(map(float, k.split(","))): v
    for k, v in json.load(open("heights.json")).items()
}


def hd(p):
    return H[(round(p[0], 5), round(p[1], 5))]


def dist(a, b):
    la = math.radians((a[0] + b[0]) / 2)
    return math.hypot((a[0] - b[0]) * 111320, (a[1] - b[1]) * 111320 * math.cos(la))


lifts = {}
for e in json.load(open("lifts.json"))["elements"]:
    t = e.get("tags", {})
    if e["type"] != "way" or t.get("aerialway") not in KINDS or not e.get("geometry"):
        continue
    if t.get("disused") == "yes" or "disused:aerialway" in t:
        continue
    g = e["geometry"]
    a = (g[0]["lat"], g[0]["lon"])
    b = (g[-1]["lat"], g[-1]["lon"])
    ha, hb = hd(a), hd(b)
    lo, hi = ((a, ha), (b, hb)) if ha <= hb else ((b, hb), (a, ha))
    lifts[e["id"]] = dict(
        id=e["id"],
        name=t.get("name", ""),
        kind=t["aerialway"],
        bottom=lo[0],
        hb=lo[1],
        top=hi[0],
        ht=hi[1],
    )
stations = []
for e in json.load(open("stations.json"))["elements"]:
    c = (e["lat"], e["lon"]) if "lat" in e else (e["center"]["lat"], e["center"]["lon"])
    if e.get("tags", {}).get("name"):
        stations.append((c, e["tags"]["name"]))


def label(p, lift, end):
    best = min(stations, key=lambda s: dist(s[0], p), default=None)
    if best and dist(best[0], p) <= 200:
        return best[1]
    return f"{lift['name'] or lift['kind']} ({end})"


# connectivity: endpoints within LINK_M
ids = list(lifts)
ends = [(i, lifts[i][k]) for i in ids for k in ("bottom", "top")]
cell = collections.defaultdict(list)
for i, p in ends:
    cell[(int(p[0] * 200), int(p[1] * 140))].append((i, p))
parent = {i: i for i in ids}


def find(x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


for (cx, cy), items in cell.items():
    near = [
        it
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        for it in cell.get((cx + dx, cy + dy), [])
    ]
    for i, p in items:
        for j, q in near:
            if i != j and dist(p, q) <= LINK_M:
                parent[find(i)] = find(j)
comp = collections.defaultdict(list)
for i in ids:
    comp[find(i)].append(i)
rows = [
    r
    for r in csv.DictReader(open("resorts.tsv"), delimiter="\t")
    if r["region"][:2].upper() in ("FR", "IT", "AT")
]
out = []
for r in rows:
    pin = (float(r["latitude"]), float(r["longitude"]))
    hpin = hd(pin)
    seeds = [i for i in ids if dist(lifts[i]["bottom"], pin) <= SEED_M]
    rec = dict(
        country=r["region"][:2].upper(),
        resort=r["name"],
        uuid=r["uuid"],
        pin_lat=pin[0],
        pin_lon=pin[1],
        pin_h=round(hpin),
    )
    if not seeds:
        near = min(ids, key=lambda i: dist(lifts[i]["bottom"], pin))
        rec.update(
            flag=f"no lift within {SEED_M} m; nearest bottom {dist(lifts[near]['bottom'], pin) / 1000:.1f} km",
            points=1,
        )
        out.append(rec)
        continue
    members = sorted(
        {
            m
            for s in seeds
            for m in comp[find(s)]
            if min(dist(lifts[m]["bottom"], pin), dist(lifts[m]["top"], pin)) <= REACH_M
        }
    )
    L = [lifts[m] for m in members]
    nb = min((l for l in L), key=lambda l: dist(l["bottom"], pin))
    dnb = dist(nb["bottom"], pin)
    base_h = hpin
    flag = ""
    if dnb > FAR_M:
        flag = f"pin {dnb / 1000:.1f} km from nearest lift bottom"
    if hpin < min(l["hb"] for l in L) - 150:
        flag = (
            flag + "; " if flag else ""
        ) + f"pin {round(min(l['hb'] for l in L) - hpin)} m below lowest lift"
    top = max(L, key=lambda l: l["ht"])
    summit = None
    if top["ht"] - base_h >= 500:
        summit = dict(
            name=label(top["top"], top, "top"),
            lat=top["top"][0],
            lon=top["top"][1],
            h=round(top["ht"]),
        )
    cands = []
    for l in L:
        for end, p, h in (("top", l["top"], l["ht"]), ("bottom", l["bottom"], l["hb"])):
            if (
                2000 <= h <= 3000
                and abs(h - base_h) >= 300
                and (summit is None or summit["h"] - h >= 300)
            ):
                cands.append((p, h, l, end))
    mid = None
    if cands:
        goal = (base_h + (summit["h"] if summit else top["ht"])) / 2
        p, h, l, end = min(cands, key=lambda c: (abs(c[1] - goal), dist(c[0], pin)))
        mid = dict(name=label(p, l, end), lat=p[0], lon=p[1], h=round(h))
    if summit and summit["h"] > 3500:
        flag = (
            flag + "; " if flag else ""
        ) + "summit over 3,500 m: check it is a ski lift"
    rec.update(
        lifts=len(L),
        lowest_lift=round(min(l["hb"] for l in L)),
        highest_top=round(top["ht"]),
        flag=flag,
        points=1 + bool(summit) + bool(mid),
    )
    for k, v in (("mid", mid), ("summit", summit)):
        if v:
            rec.update(
                {
                    f"{k}_name": v["name"],
                    f"{k}_lat": round(v["lat"], 5),
                    f"{k}_lon": round(v["lon"], 5),
                    f"{k}_h": v["h"],
                }
            )
    out.append(rec)
cols = [
    "country",
    "resort",
    "uuid",
    "points",
    "pin_lat",
    "pin_lon",
    "pin_h",
    "lifts",
    "lowest_lift",
    "highest_top",
    "mid_name",
    "mid_lat",
    "mid_lon",
    "mid_h",
    "summit_name",
    "summit_lat",
    "summit_lon",
    "summit_h",
    "flag",
]
with open("fr-it-at-proposed-points.csv", "w", newline="") as f:
    w = csv.DictWriter(f, cols)
    w.writeheader()
    [w.writerow(o) for o in sorted(out, key=lambda o: (o["country"], o["resort"]))]
c = collections.Counter((o["country"], o["points"]) for o in out)
for cc in ("FR", "IT", "AT"):
    print(cc, {n: c[(cc, n)] for n in (1, 2, 3)})
print(
    "total",
    collections.Counter(o["points"] for o in out),
    "flagged",
    sum(1 for o in out if o.get("flag")),
)
