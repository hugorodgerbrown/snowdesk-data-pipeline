"""Apply Hugo's rule B (2027-01-01): summit if 500 m+ above resort; mid in 2,000–3,000 m, 300 m+ from both."""
import json
P = json.load(open("/tmp/wp2/final.json"))
for p in P:
    s = p["summit"] if p["summit"] and p["summit"]["h"] - p["pin_h"] >= 500 else None
    m = p["mid"] if (s and p["mid"] and p["mid"]["h"] - p["pin_h"] >= 300 and s["h"] - p["mid"]["h"] >= 300) else None
    p["summit"], p["mid"] = s, m
    p["flags"] = [f for f in p["flags"] if not f.startswith(("no summit", "no mid"))]
json.dump(P, open("/tmp/wp2/final.json", "w"), ensure_ascii=False, indent=1)
print(sum(1 for p in P if p["mid"]), sum(1 for p in P if p["summit"]))
