"""Hand fixes after review: Flumserberg summit to Leist; keep tiny resorts' original pins."""
import json, csv
P = json.load(open("/tmp/wp2/final.json"))
rows = {r["name"]: r for r in csv.DictReader(open("/home/user/snowdesk-data-pipeline/apps/regions/data/resorts.tsv"), delimiter="\t")}
for p in P:
    if p["name"] == "Flumserberg":
        p["summit"] = dict(name="Leist", lat=47.065068, lon=9.233175, h=2219, named=True)
        p["flags"] = ["resort pin moved"]
    if p["name"] in ("Riffenmatt", "Brunni - Alpthal", "Bedretto"):
        r = rows[p["name"]]; p["lat"], p["lon"] = float(r["latitude"]), float(r["longitude"])
        p.pop("pin_moved", None); p["flags"] = []; p["summit"] = p["mid"] = None; p["others"] = []
        import sys; sys.path.insert(0, "/tmp/wp2"); import run
        p["pin_h"] = round(run.height(p["lat"], p["lon"]))
json.dump(P, open("/tmp/wp2/final.json", "w"), ensure_ascii=False, indent=1)
