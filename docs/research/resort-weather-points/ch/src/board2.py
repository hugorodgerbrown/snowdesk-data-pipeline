"""Render the all-resort proposal: an overview of Switzerland plus pages of resort cards."""
import json, math, html
P = json.load(open("/tmp/wp2/final.json"))
import csv as _csv
_rows = {r["name"]: r for r in _csv.DictReader(open("/home/user/snowdesk-data-pipeline/apps/regions/data/resorts.tsv"), delimiter="\t")}
_pins = json.load(open("/tmp/wp2/pins.json"))
for p in P:
    if p.get("pin_moved"):
        r = _rows[p["name"]]
        if r["latitude"]: p["old"] = (float(r["latitude"]), float(r["longitude"]))
        elif p["uuid"] in _pins: p["old"] = (_pins[p["uuid"]]["lat"], _pins[p["uuid"]]["lon"])
TILE = 256
def merc(lat, lon, z):
    n = 2 ** z
    return ((lon + 180) / 360 * n * TILE,
            (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n * TILE)
INFO = ("resort pin is new", "no summit: no lift goes 300 m above the resort", "no mid-station found in 2,000–3,000 m", "resort pin moved")
for p in P:
    p["check"] = [f for f in p["flags"] if f not in INFO]
    p["info"] = [f for f in p["flags"] if f in INFO]
def tiles_html(x0, y0, W, H, z):
    t = []
    for tx in range(int(x0 // TILE), int((x0 + W) // TILE) + 1):
        for ty in range(int(y0 // TILE), int((y0 + H) // TILE) + 1):
            t.append(f'<img class="t" style="left:{tx*TILE-x0:.0f}px;top:{ty*TILE-y0:.0f}px" src="https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{z}/{tx}/{ty}.jpeg">')
    return "".join(t)
CSS = """body{margin:0;padding:28px 32px;background:#f4f5f7;font-family:Inter,sans-serif;color:#1d2530}
h1{font-size:24px;margin:0 0 6px} .sub{color:#5b6573;font-size:14px;margin:0 0 14px;line-height:1.45;max-width:1200px}
.legend{display:flex;gap:20px;font-size:13px;margin-bottom:16px;align-items:center;flex-wrap:wrap}
.legend i{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:5px;vertical-align:-1px;border:2px solid #fff;box-shadow:0 0 0 1px #0003}
.grid{display:grid;grid-template-columns:repeat(3,400px);gap:16px 18px}
.card{background:#fff;border-radius:10px;padding:10px 10px 8px;box-shadow:0 1px 3px #0002;width:400px}
.card.doubt{box-shadow:0 0 0 2px #e08a00}
.hd{display:flex;align-items:center;gap:7px;margin-bottom:7px} h2{font-size:15px;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:170px}
.flag{background:#e08a00;color:#fff;font-size:10.5px;font-weight:600;padding:1px 6px;border-radius:99px}
.flag.new{background:#2f6fde} .flag.ok{background:#1a9a5a}
.ladder{margin-left:auto;font-size:11.5px;color:#3b4450;font-variant-numeric:tabular-nums;white-space:nowrap}
.ladder i{display:inline-block;width:8px;height:8px;border-radius:50%;margin:0 3px 0 6px}
.map{position:relative;overflow:hidden;border-radius:6px} .t{position:absolute;width:256px;height:256px}
svg{position:absolute;left:0;top:0}
.base,i.base{fill:#2f6fde;background:#2f6fde} .mid,i.mid{fill:#1a9a5a;background:#1a9a5a} .top,i.top{fill:#c2332f;background:#c2332f}
circle.base,circle.mid,circle.top{stroke:#fff;stroke-width:2.5}
circle.other{fill:#fff;stroke:#5b6573;stroke-width:1.2} i.other{background:#fff}
text{paint-order:stroke;stroke:#fff;stroke-width:3.5px;stroke-linejoin:round}
.l1{font-size:12px;font-weight:700;fill:#1d2530} .l2{font-size:11px;fill:#3b4450}
.note{font-size:11.5px;line-height:1.4;color:#3b4450;margin:6px 1px 1px;min-height:16px} .warn{color:#b3261e}"""
def card(p, W=400, H=250, PAD=52):
    base = dict(name="", lat=p["lat"], lon=p["lon"], h=p["pin_h"])
    pts = [base] + [x for x in (p["mid"], p["summit"]) if x] + ([dict(lat=p["old"][0], lon=p["old"][1])] if p.get("old") else [])
    lats = [q["lat"] for q in pts]; lons = [q["lon"] for q in pts]
    for z in range(15, 8, -1):
        xs = [merc(a, b, z)[0] for a, b in zip(lats, lons)]; ys = [merc(a, b, z)[1] for a, b in zip(lats, lons)]
        if max(xs) - min(xs) < W - 2*PAD and max(ys) - min(ys) < H - 2*PAD: break
    if len(pts) == 1:
        z = 13; xs = [merc(lats[0], lons[0], z)[0]]; ys = [merc(lats[0], lons[0], z)[1]]
    cx = (max(xs) + min(xs)) / 2; cy = (max(ys) + min(ys)) / 2; x0 = cx - W/2; y0 = cy - H/2
    svg = []
    for o in p["others"]:
        x, y = merc(o[0], o[1], z); x -= x0; y -= y0
        if 0 < x < W and 0 < y < H: svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" class="other"/>')
    if p.get("old"):
        x, y = merc(p["old"][0], p["old"][1], z); x -= x0; y -= y0
        svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" fill="#fff" stroke="#2f6fde" stroke-width="2.5" stroke-dasharray="3 2"/>')
        svg.append(f'<text x="{x+10:.1f}" y="{y+4:.1f}" class="l2">Old pin</text>')
    roles = [("base", "Resort", base)] + ([("mid", "Mid", p["mid"])] if p["mid"] else []) + ([("top", "Summit", p["summit"])] if p["summit"] else [])
    for cls, lab, q in roles:
        x, y = merc(q["lat"], q["lon"], z); x -= x0; y -= y0
        svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" class="{cls}"/>')
        anchor = "start" if x < W - 130 else "end"; dx = 10 if anchor == "start" else -10
        svg.append(f'<text x="{x+dx:.1f}" y="{y-1:.1f}" text-anchor="{anchor}" class="l1">{lab} · {q["h"]:,} m</text>')
        if q["name"]: svg.append(f'<text x="{x+dx:.1f}" y="{y+12:.1f}" text-anchor="{anchor}" class="l2">{html.escape(q["name"][:30])}</text>')
    badges = ""
    if p["status"] == "approved": badges += '<span class="flag ok">Approved</span>'
    if p["check"]: badges += '<span class="flag">Check</span>'
    if p["pin"] == "proposed": badges += '<span class="flag new">New pin</span>'
    elif p.get("pin_moved"): badges += '<span class="flag">Pin moved</span>'
    lad = f'<i class="base"></i>{p["pin_h"]:,}' + (f'<i class="mid"></i>{p["mid"]["h"]:,}' if p["mid"] else "") + (f'<i class="top"></i>{p["summit"]["h"]:,}' if p["summit"] else "") + " m"
    notes = [f'<span class="warn">{html.escape(f[:1].upper()+f[1:])}.</span>' for f in p["check"]]
    if not p["summit"] and not p["check"]: notes.append("Top lift under 500 m above: one point.")
    elif p["summit"] and not p["mid"] and not p["check"]: notes.append("No station in 2,000–3,000 m 300 m from both: two points.")
    if p.get("shared"): notes.append(html.escape(p["shared"][:1].upper() + p["shared"][1:]) + ".")
    if p.get("accepted"): notes.append(html.escape(p["accepted"][:1].upper() + p["accepted"][1:]) + ".")
    if p["top"]: notes.append(f'<span style="color:#7a8391">Sheet top {p["top"]:,} m</span>')
    return f'''<div class="card{' doubt' if p['check'] else ''}"><div class="hd"><h2>{html.escape(p["name"])}</h2>{badges}<span class="ladder">{lad}</span></div>
<div class="map" style="width:{W}px;height:{H}px">{tiles_html(x0,y0,W,H,z)}<svg width="{W}" height="{H}">{"".join(svg)}</svg></div><p class="note">{" ".join(notes)}</p></div>'''
def order(p):
    return (0 if p["check"] else 1 if p.get("pin_moved") else 2 if p["pin"] == "proposed" else 3 if p["status"] == "proposed" else 4, p["name"])
P.sort(key=order)
LEG = '<div class="legend"><span><i class="base" style="background:#2f6fde"></i>Resort</span><span><i style="background:#1a9a5a"></i>Mid (proposed)</span><span><i style="background:#c2332f"></i>Summit (proposed)</span><span><i style="background:#fff"></i>Other lift tops in the same ski area</span></div>'
pages = [P[i:i+24] for i in range(0, len(P), 24)]
for n, pg in enumerate(pages, 1):
    doc = f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS} body{{width:1236px}}</style></head><body><h1>Swiss resort weather points, page {n} of {len(pages)}</h1>{LEG}<div class="grid">{"".join(card(p) for p in pg)}</div></body></html>'
    open(f"/tmp/wp2/page{n}.html", "w").write(doc)
# overview
z = 8; lat0, lat1, lon0, lon1 = 47.85, 45.78, 5.9, 10.55
xa, ya = merc(lat0, lon0, z); xb, yb = merc(lat1, lon1, z)
W, H = xb - xa, yb - ya; S = 2.0
dots = []
for p in sorted(P, key=lambda p: bool(p.get("pin_moved"))):
    x, y = merc(p["lat"], p["lon"], z); x = (x - xa) * S; y = (y - ya) * S
    col = "#1a9a5a" if p["mid"] and p["summit"] else "#c2332f" if p["summit"] else "#8a93a0"
    ring = ' stroke="#e08a00" stroke-width="3.5"' if p.get("pin_moved") else ' stroke="#2f6fde" stroke-width="3"' if p["pin"] == "proposed" else ' stroke="#fff" stroke-width="1.5"'
    dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6"{ring} fill="{col}"/>')
    if p.get("pin_moved"): dots.append(f'<text x="{x+9:.1f}" y="{y+4:.1f}" class="l2">{html.escape(p["name"])}</text>')
n3 = sum(1 for p in P if p["mid"] and p["summit"]); n2 = sum(1 for p in P if p["summit"] and not p["mid"]); n1 = len(P) - n3 - n2
nc = sum(1 for p in P if p["check"]); nmv = sum(1 for p in P if p.get("pin_moved")); npin = sum(1 for p in P if p["pin"] == "proposed")
timg = "".join(f'<img class="t" style="left:{(tx*TILE-xa)*S:.0f}px;top:{(ty*TILE-ya)*S:.0f}px;width:{TILE*S}px;height:{TILE*S}px" src="https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{z}/{tx}/{ty}.jpeg">'
               for tx in range(int(xa//TILE), int(xb//TILE)+1) for ty in range(int(ya//TILE), int(yb//TILE)+1))
doc = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS} body{{width:{W*S+64:.0f}px}} .l2{{font-size:13px;font-weight:600}}
.stats{{display:flex;gap:14px;margin:6px 0 16px}} .stat{{background:#fff;border-radius:10px;padding:10px 16px;box-shadow:0 1px 3px #0002}} .stat b{{font-size:24px;display:block}} .stat span{{font-size:13px;color:#5b6573}}</style></head><body>
<h1>Weather points for {len(P)} Swiss resorts</h1>
<p class="sub">Proposed, nothing loaded. Verbier and Mürren keep their points. Resort = existing pin (34 new pins from swisstopo place names). Rule B: summit (highest lift top) if 500 m or more above the resort; mid only in 2,000–3,000 m and 300 m or more from both. Sources: swissTLM3D lift lines, the federal transport stop register, swisstopo heights.</p>
<div class="stats"><div class="stat"><b>{n3}</b><span>Resort + Mid + Summit</span></div><div class="stat"><b>{n2}</b><span>Resort + Summit</span></div><div class="stat"><b>{n1}</b><span>Resort only</span></div><div class="stat"><b style="color:#e08a00">{nmv}</b><span>Resort pins moved</span></div><div class="stat"><b style="color:#2f6fde">{npin}</b><span>New resort pins</span></div></div>
<div class="legend"><span><i style="background:#1a9a5a"></i>Three points</span><span><i style="background:#c2332f"></i>Resort + Summit</span><span><i style="background:#8a93a0"></i>Resort only</span><span><i style="background:#fff;box-shadow:0 0 0 3px #e08a00"></i>Resort pin moved (named)</span><span><i style="background:#fff;box-shadow:0 0 0 3px #2f6fde"></i>New resort pin</span></div>
<div class="map" style="width:{W*S:.0f}px;height:{H*S:.0f}px">{timg}<svg width="{W*S:.0f}" height="{H*S:.0f}">{"".join(dots)}</svg></div></body></html>'''
open("/tmp/wp2/overview.html", "w").write(doc)
print(len(pages), "pages", n3, n2, n1, nc, npin)

mv = [p for p in P if p.get("pin_moved")]
doc = f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS} body{{width:1236px}}</style></head><body><h1>Resort pins I would move</h1><p class="sub">Each pin sits where the skiing is not: down in a valley town, or kilometres from any lift. The new pin is the village or valley station the lifts start from. Dashed circle = where the pin is today.</p>{LEG}<div class="grid">{"".join(card(p) for p in mv)}</div></body></html>'
open("/tmp/wp2/moved.html", "w").write(doc)
