"""Draw the pin-rule comparison: one point per height band (A) vs points spaced by vertical (B)."""
import json
P = {p["name"]: p for p in json.load(open("/tmp/wp2/final.json"))}
EX = ["Zermatt", "Crans-Montana", "Laax", "Arosa", "Beatenberg", "Balmberg"]
def band(h): return 0 if h < 2000 else 1 if h < 3000 else 2
def pts(p):
    out = [("Resort", p["pin_h"], "")]
    if p["mid"]: out.append(("Mid", p["mid"]["h"], p["mid"]["name"]))
    if p["summit"]: out.append(("Summit", p["summit"]["h"], p["summit"]["name"]))
    return out
def rule_a(p):
    o = [("Resort", p["pin_h"], "")]; b0 = band(p["pin_h"])
    top = max(h for _, h, _ in pts(p))
    if band(top) >= 1 and b0 < 1:
        c = p["mid"] if p["mid"] else p["summit"] if band(p["summit"]["h"]) == 1 else None
        if c: o.append(("2–3k", c["h"], c["name"]))
    if band(top) == 2 and b0 < 2: o.append(("3k+", p["summit"]["h"], p["summit"]["name"]))
    return o
def rule_b(p):
    o = [("Resort", p["pin_h"], "")]
    s = p["summit"] if p["summit"] and p["summit"]["h"] - p["pin_h"] >= 500 else None
    if s and p["mid"] and p["mid"]["h"] - p["pin_h"] >= 300 and s["h"] - p["mid"]["h"] >= 300: o.append(("Mid", p["mid"]["h"], p["mid"]["name"]))
    if s: o.append(("Summit", s["h"], s["name"]))
    return o
LO, HI, HH = 700, 4000, 300
def y(h): return 20 + (HI - h) / (HI - LO) * HH
COL = {"Resort": "#2f6fde", "Mid": "#1a9a5a", "Summit": "#c2332f", "2–3k": "#1a9a5a", "3k+": "#c2332f"}
def ladder(name, ps, x):
    p = P[name]; top = max(h for _, h, _ in pts(p))
    s = [f'<line x1="{x}" y1="{y(top):.0f}" x2="{x}" y2="{y(p["pin_h"]):.0f}" stroke="#c9ced6" stroke-width="3"/>']
    for lab, h, nm in ps:
        s.append(f'<circle cx="{x}" cy="{y(h):.0f}" r="7" fill="{COL[lab]}" stroke="#fff" stroke-width="2"/>')
        s.append(f'<text x="{x+11}" y="{y(h)+4:.0f}" class="pt">{h:,}</text>')
    s.append(f'<text x="{x}" y="{HH+44}" text-anchor="middle" class="nm">{name}</text>')
    s.append(f'<text x="{x}" y="{HH+60}" text-anchor="middle" class="ct">{len(ps)} point{"s" if len(ps)>1 else ""}</text>')
    return "".join(s)
def panel(title, sub, fn, counts, verdict):
    bands = "".join(f'<rect x="0" y="{y(hi):.0f}" width="620" height="{y(lo)-y(hi):.0f}" fill="{c}"/><text x="614" y="{y(hi)+14:.0f}" text-anchor="end" class="bd">{t}</text>'
                    for lo, hi, c, t in ((LO, 2000, "#f1f3f6", "below 2,000 m"), (2000, 3000, "#e6f2ec", "2,000–3,000 m"), (3000, HI, "#f1f3f6", "above 3,000 m")))
    lad = "".join(ladder(n, fn(P[n]), 60 + i * 96) for i, n in enumerate(EX))
    return f'''<div class="panel"><h2>{title}</h2><p class="rule">{sub}</p><svg width="620" height="{HH+70}">{bands}{lad}</svg>
<div class="counts">{counts}</div><p class="verdict">{verdict}</p></div>'''
def counts(fn):
    c = {1: 0, 2: 0, 3: 0}
    for p in P.values(): c[len(fn(p))] += 1
    return c
ca, cb = counts(rule_a), counts(rule_b)
cc = lambda c: f'<span><b>{c[3]}</b> three</span><span><b>{c[2]}</b> two</span><span><b>{c[1]}</b> one</span><span><b>{c[2]+2*c[3]}</b> extra points</span>'
A = panel("A. One point per height band", "A point in each band the lifts reach: the village below 2,000 m, one station in 2,000–3,000 m, the top above 3,000 m.", rule_a, cc(ca),
          "Simple, but a hill with 750 m of vertical below 2,000 m (Beatenberg) gets one point, and Crans-Montana's 2,222 m and 2,868 m become one.")
B = panel("B. Points spaced by vertical  ·  recommended", "Resort always. Summit if the top lift is 500 m or more above it. Mid only in 2,000–3,000 m, and 300 m or more from both.", rule_b, cc(cb),
          "Every point says something the others don't: about 3 °C and a real change in snow per 500 m. The mid still comes from the 2,000–3,000 m band.")
doc = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{{margin:0;padding:28px 32px;background:#f4f5f7;font-family:Inter,sans-serif;color:#1d2530;width:1300px}}
h1{{font-size:24px;margin:0 0 4px}} .sub{{color:#5b6573;font-size:14px;margin:0 0 18px}}
.row{{display:flex;gap:24px}} .panel{{background:#fff;border-radius:12px;padding:16px 16px 12px;box-shadow:0 1px 3px #0002;width:620px}}
.panel:last-child{{box-shadow:0 0 0 2px #1a9a5a}} h2{{font-size:18px;margin:0 0 6px}} .rule{{font-size:14px;line-height:1.45;margin:0 0 10px;color:#3b4450;min-height:40px}}
.bd{{font-size:11px;fill:#7a8391}} .pt{{font-size:12px;font-weight:600;fill:#1d2530}} .nm{{font-size:12.5px;font-weight:600;fill:#1d2530}} .ct{{font-size:11.5px;fill:#5b6573}}
.counts{{display:flex;gap:18px;font-size:13px;color:#5b6573;margin:4px 0 6px}} .counts b{{font-size:20px;color:#1d2530;margin-right:4px}}
.verdict{{font-size:13.5px;line-height:1.45;margin:6px 0 0;color:#3b4450}}
.legend{{display:flex;gap:18px;font-size:13px;margin:0 0 14px}} .legend i{{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:5px;vertical-align:-1px}}
</style></head><body><h1>When a resort gets one, two or three weather points</h1>
<p class="sub">189 Swiss resorts. Both rules use the same picks; only the rule for how many points differs.</p>
<div class="legend"><span><i style="background:#2f6fde"></i>Resort (where the lifts start)</span><span><i style="background:#1a9a5a"></i>Mid</span><span><i style="background:#c2332f"></i>Summit (highest lift top)</span></div>
<div class="row">{A}{B}</div></body></html>'''
open("/tmp/wp2/rules.html", "w").write(doc)
print(ca, cb)
