"""Apply the approved 10-resort picks, drop resorts that already have points, add pin checks."""
import json
P = json.load(open("/tmp/wp2/picks2.json"))
H1 = json.load(open("/tmp/wp/hubs.json"))
def hub(res, name, label=None):
    for h in H1[res]["hubs"]:
        if h["name"] == name: return dict(name=label or name, lat=h["lat"], lon=h["lon"], h=h["ele"], named=True)
    raise KeyError(name)
APPROVED = {
 "Zermatt": (hub("Zermatt","Trockener Steg"), dict(name="Klein Matterhorn", lat=45.939047, lon=7.729621, h=3837, named=True)),
 "St. Moritz": (hub("St. Moritz","Corviglia (Bergstation)","Corviglia"), hub("St. Moritz","Piz Nair")),
 "Davos": (hub("Davos","Höhenweg"), hub("Davos","Weissfluhgipfel")),
 "Laax": (hub("Laax","Crap Sogn Gion"), dict(name="Vorab Glacier", lat=46.877921, lon=9.15415, h=2976, named=True)),
 "Saas-Fee": (hub("Saas-Fee","Saas-Fee Mast 4","Morenia"), hub("Saas-Fee","Mittelallalin")),
 "Crans-Montana": (hub("Crans-Montana","Cabane-des-Violettes"), hub("Crans-Montana","Glacier-de-la-Plaine-Morte","Plaine Morte")),
 "Engelberg": (hub("Engelberg","Stand"), hub("Engelberg","Titlis")),
 "Andermatt": (hub("Andermatt","Gurschen"), hub("Andermatt","Gemsstock")),
 "Grindelwald": (hub("Grindelwald","Kleine Scheidegg"), hub("Grindelwald","Lauberhorn")),
 "Arosa": (hub("Arosa","Arosa (Mittelstation 2)","Weisshorn mid-station"), hub("Arosa","Weisshorn")),
}
out = []
for p in P:
    if p["name"] in ("Verbier", "Mürren"): continue
    if p["name"] in APPROVED:
        p["mid"], p["summit"] = APPROVED[p["name"]]; p["flags"] = []; p["status"] = "approved"
    else:
        p["status"] = "proposed"
        if p["base"] and abs(p["pin_h"] - p["base"]) > 300:
            p["flags"].insert(0, f"resort pin is at {p['pin_h']:,} m but the sheet's base is {p['base']:,} m")
        for k in ("summit", "mid"):
            if p[k] and p[k]["name"].strip() in ("Top of", ""): p[k]["name"] = "Unnamed lift top"
    out.append(p)
byname = {p["name"]: p for p in out}
LINK = {"Santa Maria VM": ("Münstertal", ("mid", "summit")), "Pontresina": ("Diavolezza", ("summit",)),
        "Bettmeralp": ("Fiescheralp", ("summit",)), "Riederalp": ("Fiescheralp", ("summit",)),
        "Veysonnaz": ("Nendaz", ("summit",))}
for n, (src, keys) in LINK.items():
    for k in keys: byname[n][k] = byname[src][k]
    byname[n]["flags"] = [f for f in byname[n]["flags"] if "no lifts" not in f and "under the sheet" not in f]
    byname[n]["shared"] = f"shares {' and '.join(keys)} with {src}"
ACCEPT = {"Meiringen": "pin is the town, which connects by gondola", "Melchsee-Frutt": "pin is the car-free village",
          "Moléson": "pin is Plan-Francey, where the lifts start", "Münstertal": "pin is Tschierv, where people stay",
          "Parsenn": "sheet base is Küblis, the end of the long run", "Morgins": "local top; the sheet's is Portes du Soleil-wide",
          "Gstaad": "sheet top is Glacier 3000, which is its own resort", "Saanen": "sheet top is Glacier 3000, which is its own resort",
          "Schönried": "sheet top is Glacier 3000, which is its own resort",
          "Avers": "lifts too small for the lift map", "Bedretto": "one T-bar, 60 m", "Riffenmatt": "one beginner lift",
          "Brunni - Alpthal": "tiny", "Poschiavo": "children's tow only"}
for n, why in ACCEPT.items():
    byname[n]["flags"] = [f for f in byname[n]["flags"] if f in ("resort pin is new",)]
    byname[n]["accepted"] = why
for p in out:
    if p.get("pin_moved"):
        p["flags"] = [f for f in p["flags"] if not f.startswith("resort pin is at")]
        p["flags"].append("resort pin moved")
json.dump(out, open("/tmp/wp2/final.json", "w"), ensure_ascii=False, indent=1)
n3 = sum(1 for p in out if p["mid"] and p["summit"]); n2 = sum(1 for p in out if p["summit"] and not p["mid"]); n1 = sum(1 for p in out if not p["summit"])
fl = sum(1 for p in out if p["flags"])
new_pts = sum((p["mid"] is not None) + (p["summit"] is not None) + (p["pin"] == "proposed") for p in out)
print(len(out), "3pts", n3, "2pts", n2, "resort only", n1, "flagged", fl, "new points", new_pts)
import collections
print(collections.Counter(f.split(" is ")[0].split(":")[0] if not f.startswith("resort pin is at") else "pin vs base" for p in out for f in p["flags"]))
