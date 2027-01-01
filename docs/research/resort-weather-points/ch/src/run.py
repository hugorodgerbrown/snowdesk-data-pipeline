"""Propose Mid/Summit weather points for every curated Swiss resort from swisstopo data."""
import csv, json, math, os, sys, time, re, urllib.request, urllib.parse, threading
from concurrent.futures import ThreadPoolExecutor

API = "https://api3.geo.admin.ch/rest/services"
CACHE = "/tmp/wp2/cache.json"
cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
lock = threading.Lock()

def get(url):
    with lock:
        if url in cache: return cache[url]
    err = None
    for i in range(5):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                d = json.load(r)
            with lock: cache[url] = d
            return d
        except Exception as ex:
            err = ex; time.sleep(2 * (i + 1))
    raise err

def lv95(lat, lon):
    p=(lat*3600-169028.66)/10000; l=(lon*3600-26782.5)/10000
    e=2600072.37+211455.93*l-10938.51*l*p-0.36*l*p*p-44.54*l**3
    n=1200147.07+308807.95*p+3745.25*l*l+76.63*p*p-194.56*l*l*p+119.79*p**3
    return e,n

def height(lat, lon):
    e,n = lv95(lat,lon)
    return float(get(f"{API}/height?easting={e:.0f}&northing={n:.0f}&sr=2056")["height"])

def dist(a,b,c,d):
    return math.hypot((d-b)*111320*math.cos(math.radians(a)),(c-a)*110540)

def identify(layer, w, s, e, n, depth=0):
    q = dict(layers=f"all:{layer}", geometryType="esriGeometryEnvelope", geometry=f"{w:.5f},{s:.5f},{e:.5f},{n:.5f}",
             sr="4326", tolerance="0", returnGeometry="true", geometryFormat="geojson", limit="200")
    res = get(f"{API}/api/MapServer/identify?" + urllib.parse.urlencode(q)).get("results", [])
    uniq = {r["id"]: r for r in res}
    if len(res) >= 50 and depth < 4:   # possibly capped: split in four
        mx, my = (w+e)/2, (s+n)/2
        for box in ((w,s,mx,my),(mx,s,e,my),(w,my,mx,n),(mx,my,e,n)):
            for r in identify(layer, *box, depth=depth+1): uniq[r["id"]] = r
    return list(uniq.values())

STEP = 0.04
def tiles(lat, lon, R):
    dlat = R/110540; dlon = R/(111320*math.cos(math.radians(lat)))
    for i in range(math.floor((lon-dlon)/STEP), math.floor((lon+dlon)/STEP)+1):
        for j in range(math.floor((lat-dlat)/STEP), math.floor((lat+dlat)/STEP)+1):
            yield i, j

def tile_data(i, j):
    w, s = i*STEP, j*STEP
    lifts = identify("ch.swisstopo.swisstlm3d-uebrigerverkehr", w, s, w+STEP, s+STEP)
    stops = identify("ch.bav.haltestellen-oev", w, s, w+STEP, s+STEP)
    return lifts, stops

LIFT_VM = ("Sessel","Kabinen","Luftseil","Standseil","Gondel","Seilbahn","Skilift")

def main():
    rows = list(csv.DictReader(open("/home/user/snowdesk-data-pipeline/apps/regions/data/resorts.tsv"), delimiter="\t"))
    resorts = [r for r in rows if r["region"].startswith("CH-") and r["status"] != "NOT_A_SKI_RESORT" and r["kind"] == "RESORT"]
    extra = json.load(open("/tmp/wp2/pins.json")) if os.path.exists("/tmp/wp2/pins.json") else {}
    todo = []
    for r in resorts:
        if r["latitude"]:
            lat, lon, src = float(r["latitude"]), float(r["longitude"]), "existing"
        elif r["uuid"] in extra:
            lat, lon, src = extra[r["uuid"]]["lat"], extra[r["uuid"]]["lon"], "proposed"
        else:
            continue
        km = float(r["total_piste_km"] or 0)
        R = 5000 if km < 40 else 8000 if km < 150 else 11000
        todo.append(dict(uuid=r["uuid"], name=r["name"], lat=lat, lon=lon, pin=src, R=R,
                         top=int(r["top_elevation_m"]), base=int(r["base_elevation_m"] or 0), km=km))
    tl = sorted({t for d in todo for t in tiles(d["lat"], d["lon"], d["R"])})
    print("tiles", len(tl), file=sys.stderr)
    with ThreadPoolExecutor(8) as ex:
        td = dict(zip(tl, ex.map(lambda t: tile_data(*t), tl)))
    json.dump(cache, open(CACHE, "w"))
    # global lifts and stops
    lifts, stops = {}, {}
    for L, S in td.values():
        for r in L: lifts[r["id"]] = r
        for r in S: stops[r["id"]] = r
    ends = []
    for r in lifts.values():
        p = r["properties"]
        if p["objektart"] not in (0,1,2,3,5): continue
        g = r["geometry"]; c = g["coordinates"]
        if g["type"] == "MultiLineString": c = [q for l in c for q in l]
        for q in (c[0], c[-1]):
            ends.append(dict(lat=q[1], lon=q[0], lift=p.get("name") or "", lid=r["id"]))
    st = []
    for r in stops.values():
        a = r["properties"] if "properties" in r else r["attributes"]
        vm = a.get("verkehrsmittel_de") or ""; nm = a.get("name")
        if not nm: continue
        if vm and not any(k in vm for k in LIFT_VM): continue
        g = r["geometry"]; c = g["coordinates"]
        while isinstance(c[0], list): c = c[0]
        st.append(dict(lat=c[1], lon=c[0], name=nm))
    print("lifts", len(lifts), "ends", len(ends), "stops", len(st), file=sys.stderr)
    with ThreadPoolExecutor(8) as ex:
        hs = list(ex.map(lambda e: height(e["lat"], e["lon"]), ends))
    for e, h in zip(ends, hs): e["h"] = round(h)
    with ThreadPoolExecutor(8) as ex:
        ph = list(ex.map(lambda d: height(d["lat"], d["lon"]), todo))
    for d, h in zip(todo, ph): d["pin_h"] = round(h)
    json.dump(cache, open(CACHE, "w"))
    # hubs: cluster ends within 150 m (grid-bucketed)
    hubs = []
    for e in sorted(ends, key=lambda e: -e["h"]):
        for hb in hubs:
            if abs(hb["lat"]-e["lat"]) < 0.002 and dist(hb["lat"],hb["lon"],e["lat"],e["lon"]) < 150:
                hb["lids"].add(e["lid"]); hb["lifts"].add(e["lift"]); break
        else:
            hubs.append(dict(lat=e["lat"], lon=e["lon"], h=e["h"], lids={e["lid"]}, lifts={e["lift"]}))
    for hb in hubs:
        best = None
        for s in st:
            if abs(s["lat"]-hb["lat"]) < 0.004:
                dd = dist(hb["lat"],hb["lon"],s["lat"],s["lon"])
                if dd < 250 and (best is None or dd < best[0]): best = (dd, s["name"])
        nm = best[1] if best else None
        if nm:
            base = re.sub(r"\s*\(.*?\)\s*", " ", nm).strip()
            nm = base or nm
        hb["name"] = nm or ("Top of " + sorted(x for x in hb["lifts"] if x)[0] if any(hb["lifts"]) else "Unnamed lift station")
        hb["named"] = bool(best)
        hb["degree"] = len(hb["lids"])
    out = []
    for d in todo:
        near = [dict(hb, d=dist(d["lat"],d["lon"],hb["lat"],hb["lon"])) for hb in hubs
                if abs(hb["lat"]-d["lat"]) < d["R"]/100000 and dist(d["lat"],d["lon"],hb["lat"],hb["lon"]) <= d["R"]]
        flags = []
        cand = [h for h in near if h["h"] <= d["top"] + 100]
        summit = max(cand, key=lambda h: h["h"]) if cand else None
        if summit and summit["h"] - d["pin_h"] < 300: summit = None
        if summit is None:
            flags.append("no summit point: no lift reaches 300 m above the resort")
        elif d["top"] - summit["h"] > 100:
            flags.append(f"summit {summit['h']} m is {d['top']-summit['h']} m under the sheet's top")
        mid = None
        if summit:
            mc = [h for h in near if 2000 <= h["h"] <= 3000 and h["h"] >= d["pin_h"] + 200 and h["h"] <= summit["h"] - 150]
            if mc:
                target = (d["pin_h"] + summit["h"]) / 2
                mid = max(mc, key=lambda h: (h["degree"], h["named"], -abs(h["h"]-target)))
        if summit and not summit["named"]: flags.append("summit has no station name")
        if mid and not mid["named"]: flags.append("mid has no station name")
        if summit and summit["d"] > 0.8 * d["R"]: flags.append(f"summit is {summit['d']/1000:.1f} km from the resort pin")
        if d["pin"] == "proposed": flags.append("resort pin is new")
        pick = lambda h: None if h is None else dict(name=h["name"], lat=round(h["lat"],6), lon=round(h["lon"],6), h=h["h"], degree=h["degree"], lifts=sorted(x for x in h["lifts"] if x))
        out.append(dict(d, summit=pick(summit), mid=pick(mid), flags=flags,
                        others=[[round(h["lat"],5), round(h["lon"],5)] for h in near]))
    json.dump(out, open("/tmp/wp2/picks.json", "w"), ensure_ascii=False, indent=1)
    print("done", len(out), file=sys.stderr)

if __name__ == "__main__":
    main()
