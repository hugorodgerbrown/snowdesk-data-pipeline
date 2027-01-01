"""Propose pins for curated Swiss resorts that have none, from the swisstopo gazetteer."""
import csv, json, re, sys, urllib.parse
sys.path.insert(0, "/tmp/wp2")
from run import get, height, API

OVERRIDE = {  # name -> search text for the village or valley station people start from
    "Parsenn": "Davos Dorf", "Corvatsch": "Surlej", "Diavolezza": "Bernina Diavolezza",
    "Val d'Entremont": "Vichères", "Obergoms": "Ulrichen", "Bergell": "Vicosoprano",
    "Münstertal": "Tschierv", "Pizol": "Wangs", "Santa Maria VM": "Santa Maria Val Müstair",
    "Safiental": "Tenna", "Bosco Gurin": "Bosco/Gurin",
}
BASES = {"Thyon": (46.16970, 7.36280), "Silvaplana": None, "Sils-Maria": None}
rows = list(csv.DictReader(open("/home/user/snowdesk-data-pipeline/apps/regions/data/resorts.tsv"), delimiter="\t"))
locs = {r["name"]: r for r in csv.DictReader(open("/home/user/snowdesk-data-pipeline/apps/locations/data/locations.tsv"), delimiter="\t")}
out = {}
for r in rows:
    if not (r["region"].startswith("CH-") and r["status"] != "NOT_A_SKI_RESORT" and r["kind"] == "RESORT" and not r["latitude"]):
        continue
    nm = r["name"]
    vill = [l for l in locs.values() if l["kind"] == "VILLAGE" and l["name"].split()[0] in (nm, nm.split("-")[0])]
    if vill:
        v = vill[0]; out[r["uuid"]] = dict(name=nm, lat=float(v["latitude"]), lon=float(v["longitude"]), how=f"existing base {v['name']}"); continue
    q = OVERRIDE.get(nm, nm)
    res = get(f"{API}/api/SearchServer?" + urllib.parse.urlencode(dict(searchText=q, type="locations", sr="4326", limit="10")))["results"]
    pick = None
    for x in res:
        lab = re.sub("<.*?>", "", x["attrs"]["label"])
        if x["attrs"]["origin"] == "gazetteer" and x["attrs"]["label"].startswith("<i>Ort</i>"):
            pick = (x, "village " + lab.replace("Ort ", "")); break
    if not pick:
        st = [x for x in res if x["attrs"]["origin"] == "haltestellen" or "Bahnen" in x["attrs"]["label"]]
        if st:
            x = min(st, key=lambda x: height(x["attrs"]["lat"], x["attrs"]["lon"]))
            pick = (x, "valley station " + re.sub("<.*?>", "", x["attrs"]["label"]))
    if pick:
        a = pick[0]["attrs"]; out[r["uuid"]] = dict(name=nm, lat=a["lat"], lon=a["lon"], how=pick[1], q=q)
    else:
        print("NONE", nm, q)
for v in out.values(): print(v["name"], "|", v["how"], "|", round(v["lat"],4), round(v["lon"],4))
json.dump(out, open("/tmp/wp2/pins.json", "w"), ensure_ascii=False, indent=1)
