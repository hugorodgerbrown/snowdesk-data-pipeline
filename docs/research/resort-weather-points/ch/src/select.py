"""Second pass: ski-area component + lift chain from the village, using run.py's cached swisstopo data."""
import csv, json, math, re, sys, urllib.parse
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, "/tmp/wp2")
import run
from run import get, height, dist, tiles, tile_data, API, LIFT_VM

rows = list(csv.DictReader(open("/home/user/snowdesk-data-pipeline/apps/regions/data/resorts.tsv"), delimiter="\t"))
pins = json.load(open("/tmp/wp2/pins.json"))
todo = []
for r in rows:
    if not (r["region"].startswith("CH-") and r["status"] != "NOT_A_SKI_RESORT" and r["kind"] == "RESORT"): continue
    if r["latitude"]: lat, lon, src = float(r["latitude"]), float(r["longitude"]), "existing"
    elif r["uuid"] in pins: lat, lon, src = pins[r["uuid"]]["lat"], pins[r["uuid"]]["lon"], "proposed"
    else: continue
    todo.append(dict(uuid=r["uuid"], name=r["name"], lat=lat, lon=lon, pin=src,
                     top=int(r["top_elevation_m"]) if r["top_elevation_m"] else None,
                     base=int(r["base_elevation_m"]) if r["base_elevation_m"] else None,
                     km=float(r["total_piste_km"] or 0), notes=r["notes"]))
PIN_FIX = {"Flumserberg": (47.0908, 9.2844), "Frutigen": (46.5291, 7.6065), "Gryon": (46.2839, 7.0776),
           "Blenio": (46.5567, 8.9364), "Bergell": (46.3911, 9.6659), "Rosswald": (46.3045, 8.0415)}
for d in todo:
    if d["name"] in PIN_FIX:
        d["lat"], d["lon"] = PIN_FIX[d["name"]]; d["pin_moved"] = True
R0 = 14000
tl = sorted({t for d in todo for t in tiles(d["lat"], d["lon"], R0)})
print("tiles", len(tl), file=sys.stderr)
with ThreadPoolExecutor(8) as ex:
    td = dict(zip(tl, ex.map(lambda t: tile_data(*t), tl)))
lifts, stops = {}, {}
for L, S in td.values():
    for r in L: lifts[r["id"]] = r
    for r in S: stops[r["id"]] = r
LINES = []
for r in lifts.values():
    p = r["properties"]
    if p["objektart"] not in (0,1,2,3,5): continue
    g = r["geometry"]; c = g["coordinates"]
    if g["type"] == "MultiLineString": c = [q for l in c for q in l]
    LINES.append(dict(id=r["id"], name=p.get("name") or "", kind=p["objektart"], a=(c[0][1], c[0][0]), b=(c[-1][1], c[-1][0])))
ST = []
for r in stops.values():
    a = r["properties"]; vm = a.get("verkehrsmittel_de") or ""; nm = a.get("name")
    if not nm or (vm and not any(k in vm for k in LIFT_VM)): continue
    c = r["geometry"]["coordinates"]
    while isinstance(c[0], list): c = c[0]
    ST.append((c[1], c[0], nm))
pts = {q for l in LINES for q in (l["a"], l["b"])} | {(d["lat"], d["lon"]) for d in todo}
pts = sorted(pts)
with ThreadPoolExecutor(8) as ex:
    H = dict(zip(pts, ex.map(lambda q: round(height(*q)), pts)))
json.dump(run.cache, open(run.CACHE, "w"))
for l in LINES:
    if H[l["a"]] > H[l["b"]]: l["a"], l["b"] = l["b"], l["a"]
    l["ha"], l["hb"] = H[l["a"]], H[l["b"]]
    l["samples"] = [(l["a"][0] + (l["b"][0]-l["a"][0])*t/8, l["a"][1] + (l["b"][1]-l["a"][1])*t/8) for t in range(9)]
print("lines", len(LINES), "stops", len(ST), file=sys.stderr)

def D(p, q): return dist(p[0], p[1], q[0], q[1])

def stop_name(p, within=250):
    best = None
    for la, lo, nm in ST:
        if abs(la-p[0]) < 0.004:
            dd = dist(p[0], p[1], la, lo)
            if dd < within and (best is None or dd < best[0]): best = (dd, nm)
    if not best: return None
    n = re.sub(r"\s*\(.*?\)\s*", " ", best[1]).strip()
    return n or best[1]

def names_near(p):
    dl = 400/110540; dn = 400/(111320*math.cos(math.radians(p[0])))
    q = dict(layers="all:ch.swisstopo.swissnames3d", geometryType="esriGeometryEnvelope",
             geometry=f"{p[1]-dn},{p[0]-dl},{p[1]+dn},{p[0]+dl}", sr="4326", tolerance="0",
             returnGeometry="true", geometryFormat="geojson", limit="200")
    res = get(f"{API}/api/MapServer/identify?" + urllib.parse.urlencode(q)).get("results", [])
    best = None
    rank = {"TLM_HALTESTELLE": 0, "TLM_NAME_PKT": 1, "TLM_FLURNAME": 2, "TLM_EINZELOBJEKT": 3}
    for r in res:
        pr = r["properties"]; k = pr.get("objektklasse")
        if k not in rank or r["geometry"]["type"] not in ("Point", "MultiPoint"): continue
        c = r["geometry"]["coordinates"]
        while isinstance(c[0], list): c = c[0]
        dd = dist(p[0], p[1], c[1], c[0])
        if dd > 400: continue
        key = (rank[k], dd)
        if best is None or key < best[0]: best = (key, pr["name"])
    return best[1] if best else None

def component(d):
    near = [l for l in LINES if abs(l["a"][0]-d["lat"]) < 0.2 and abs(l["a"][1]-d["lon"]) < 0.3]
    start = [l for l in near if min(D((d["lat"], d["lon"]), s) for s in l["samples"]) < 2500]
    if not start: return [], None
    comp = {l["id"]: l for l in start}
    frontier = list(start)
    while frontier:
        nf = []
        for l in near:
            if l["id"] in comp: continue
            for f in frontier:
                if abs(l["a"][0]-f["a"][0]) > 0.1: continue
                if min(D(s, t) for s in l["samples"][::2] for t in f["samples"][::2]) < 700:
                    comp[l["id"]] = l; nf.append(l); break
        frontier = nf
        if len(comp) > 400: break
    comp = [l for l in comp.values() if D((d["lat"], d["lon"]), l["b"]) < 20000]
    # first lift of the chain: bottom nearest the pin, climbing 200 m+, cable cars/gondolas/chairs first
    first = sorted([l for l in comp if l["hb"]-l["ha"] >= 200],
                   key=lambda l: (D((d["lat"], d["lon"]), l["a"]) > 1500, l["kind"] == 5, D((d["lat"], d["lon"]), l["a"])))
    return comp, (first[0] if first else None)

def chain(comp, first, cap):
    out = [first]; cur = first
    while True:
        nxt = [l for l in comp if l not in out and D(l["a"], cur["b"]) < 300 and l["hb"] > cur["hb"] + 100 and l["hb"] <= cap]
        if not nxt: return out
        cur = max(nxt, key=lambda l: (l["kind"] != 5, l["hb"] - l["ha"]))
        out.append(cur)

res = []
for d in todo:
    pin = (d["lat"], d["lon"]); d["pin_h"] = H[pin]
    comp, first = component(d)
    if not comp:
        cands = [l for l in LINES if abs(l["a"][0]-d["lat"]) < 0.06 and D(pin, l["a"]) < 6000 and l["hb"] - l["ha"] >= 150]
        if cands:
            l0 = min(cands, key=lambda l: D(pin, l["a"]))
            d["lat"], d["lon"] = l0["a"]; d["pin_moved"] = True; pin = l0["a"]; d["pin_h"] = H[pin]
            comp, first = component(d)
    flags = []
    cap = (d["top"] or 9999) + 100
    tops = [(l["hb"], l["b"], l) for l in comp if l["hb"] <= cap]
    summit = mid = None
    if tops:
        h, p, l = max(tops, key=lambda t: t[0])
        summit = dict(h=h, lat=p[0], lon=p[1], lift=l["name"])
    if summit and summit["h"] - d["pin_h"] < 300: summit = None
    if first and summit:
        ch = chain(comp, first, cap)
        stations = [(l["hb"], l["b"], l["name"]) for l in ch]
        stations = [s for s in stations if 2000 <= s[0] <= 3000 and s[0] >= d["pin_h"] + 200 and s[0] <= summit["h"] - 150]
        if stations:
            target = (d["pin_h"] + summit["h"]) / 2
            h, p, nm = min(stations, key=lambda s: abs(s[0]-target))
            mid = dict(h=h, lat=p[0], lon=p[1], lift=nm)
        d["chain"] = [(l["name"], l["ha"], l["hb"]) for l in ch]
    for k, pt in (("summit", summit), ("mid", mid)):
        if pt:
            nm = stop_name((pt["lat"], pt["lon"]))
            pt["named"] = bool(nm)
            pt["name"] = nm or names_near((pt["lat"], pt["lon"])) or f"Top of {pt['lift']}"
    if not comp: flags.append("no lifts found near the resort pin")
    elif summit is None: flags.append("no summit: no lift goes 300 m above the resort")
    elif d["top"] and d["top"] - summit["h"] > 100: flags.append(f"summit is {d['top']-summit['h']} m under the sheet's top ({d['top']:,} m)")
    if summit and not mid and summit["h"] >= 2300: flags.append("no mid-station found in 2,000–3,000 m")
    if d["pin"] == "proposed": flags.append("resort pin is new")
    if d["top"] is None: flags.append("sheet has no top height")
    res.append(dict(d, summit=summit, mid=mid, flags=flags,
                    others=[[round(l["b"][0],5), round(l["b"][1],5)] for l in comp][:300]))
json.dump(run.cache, open(run.CACHE, "w"))
json.dump(res, open("/tmp/wp2/picks2.json", "w"), ensure_ascii=False, indent=1)
print("done", len(res), file=sys.stderr)
