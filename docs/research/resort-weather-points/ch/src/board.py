"""Build the 10-resort Mid/Top proposal board as HTML (swisstopo grey basemap)."""
import json, math, html

hubs = json.load(open("/tmp/wp/hubs.json"))

# name -> (mid, top, note, doubtful)
# mid/top: (label, lat, lon, ele)
def hub(resort, name):
    for h in hubs[resort]["hubs"]:
        if h["name"] == name:
            return h
    raise KeyError((resort, name))

def P(resort, name, label=None):
    h = hub(resort, name)
    return (label or name, h["lat"], h["lon"], h["ele"])

PICKS = [
 ("Zermatt", P("Zermatt","Trockener Steg"), ("Klein Matterhorn",45.939047,7.729621,3837),
  "Mid is the Matterhorn Glacier sector's hub. Sunnegga–Rothorn and Gornergrat sectors aren't covered.", False),
 ("St. Moritz", P("St. Moritz","Corviglia (Bergstation)","Corviglia"), P("St. Moritz","Piz Nair"),
  "Corviglia sector only, as the resort sheet says. Corvatsch is its own resort.", False),
 ("Davos", P("Davos","Höhenweg"), P("Davos","Weissfluhgipfel"),
  "Parsenn only. Jakobshorn, Rinerhorn, Pischa and Madrisa aren't covered. Weissfluhjoch (2,664 m) is too close to the top to add much.", True),
 ("Laax", P("Laax","Crap Sogn Gion"), ("Vorab Glacier",46.877921,9.15415,2976),
  "Summit is the top of the Vorab glacier lift. swisstopo terrain at the lift’s top end reads 2,976 m; the advertised height is 3,017 m.", False),
 ("Saas-Fee", P("Saas-Fee","Saas-Fee Mast 4","Morenia"), P("Saas-Fee","Mittelallalin"),
  "Top is Allalin (3,450 m); the sheet's 3,573 m looks wrong. Morenia is the Alpin Express mid-station, listed as “Mast 4”.", True),
 ("Crans-Montana", P("Crans-Montana","Cabane-des-Violettes"), P("Crans-Montana","Glacier-de-la-Plaine-Morte","Plaine Morte"),
  "Violettes is where four lifts meet. Cry d’Er (2,250 m) is the other choice.", False),
 ("Engelberg", P("Engelberg","Stand"), P("Engelberg","Titlis"),
  "Stand is the biggest lift hub in 2,000–3,000 m. Most skiing is lower, round Trübsee (1,799 m).", False),
 ("Andermatt", P("Andermatt","Gurschen"), P("Andermatt","Gemsstock"),
  "Gemsstock side. The Nätschen–Oberalp side towards Sedrun isn't covered.", False),
 ("Grindelwald", P("Grindelwald","Kleine Scheidegg"), P("Grindelwald","Lauberhorn"),
  "Kleine Scheidegg–Männlichen area, 7 km from the village. First is a separate area and isn't covered.", False),
 ("Arosa", P("Arosa","Arosa (Mittelstation 2)","Weisshorn mid-station"), P("Arosa","Weisshorn"),
  "Only 880 m from village to top, so the mid is just 245 m above the village. It could stay at two points.", True),
]

TILE = 256
def merc(lat, lon, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n * TILE
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n * TILE
    return x, y

W, H = 560, 380
PAD = 70

def panel(resort, mid, top, note, doubtful):
    r = hubs[resort]
    base = ("Resort", r["lat"], r["lon"], r["base_ele"])
    pts = [base, mid, top]
    lats = [p[1] for p in pts]; lons = [p[2] for p in pts]
    for z in range(16, 8, -1):
        xs = [merc(la, lo, z)[0] for la, lo in zip(lats, lons)]
        ys = [merc(la, lo, z)[1] for la, lo in zip(lats, lons)]
        if max(xs) - min(xs) < W - 2 * PAD and max(ys) - min(ys) < H - 2 * PAD:
            break
    cx = (max(xs) + min(xs)) / 2; cy = (max(ys) + min(ys)) / 2
    x0 = cx - W / 2; y0 = cy - H / 2
    tiles = []
    for tx in range(int(x0 // TILE), int((x0 + W) // TILE) + 1):
        for ty in range(int(y0 // TILE), int((y0 + H) // TILE) + 1):
            tiles.append(f'<img class="t" style="left:{tx*TILE-x0:.0f}px;top:{ty*TILE-y0:.0f}px" '
                         f'src="https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{z}/{tx}/{ty}.jpeg">')
    svg = []
    chosen = {(round(p[1], 4), round(p[2], 4)) for p in pts}
    for h in r["hubs"]:
        x, y = merc(h["lat"], h["lon"], z); x -= x0; y -= y0
        if 0 < x < W and 0 < y < H and (round(h["lat"], 4), round(h["lon"], 4)) not in chosen:
            svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" class="other"/>')
    cls = ["base", "mid", "top"]
    lab = ["Resort", "Mid", "Summit"]
    for i, p in enumerate(pts):
        x, y = merc(p[1], p[2], z); x -= x0; y -= y0
        svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" class="{cls[i]}"/>')
        name = "" if i == 0 else html.escape(p[0])
        anchor = "start" if x < W - 170 else "end"
        dx = 13 if anchor == "start" else -13
        t1 = f"{lab[i]} · {p[3]:,} m"
        svg.append(f'<text x="{x+dx:.1f}" y="{y-2:.1f}" text-anchor="{anchor}" class="l1">{t1}</text>')
        if name:
            svg.append(f'<text x="{x+dx:.1f}" y="{y+14:.1f}" text-anchor="{anchor}" class="l2">{name}</text>')
    flag = '<span class="flag">Check</span>' if doubtful else ''
    gap = top[3] - r["top"]
    sheet = f'Sheet top {r["top"]:,} m' + (f' <b class="warn">({gap:+,} m)</b>' if abs(gap) > 100 else f' ({gap:+,} m)')
    return f'''<div class="card{' doubt' if doubtful else ''}">
 <div class="hd"><h2>{html.escape(resort)}</h2>{flag}<span class="ladder"><i class="base"></i>{r["base_ele"]:,} <i class="mid"></i>{mid[3]:,} <i class="top"></i>{top[3]:,} m</span></div>
 <div class="map" style="width:{W}px;height:{H}px">{''.join(tiles)}<svg width="{W}" height="{H}">{''.join(svg)}</svg></div>
 <p class="note">{html.escape(note)} <span class="sheet">{sheet}</span></p>
</div>'''

cards = "\n".join(panel(*p) for p in PICKS)
doc = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{{margin:0;padding:32px 36px;background:#f4f5f7;font-family:Inter,sans-serif;color:#1d2530;width:1232px}}
h1{{font-size:26px;margin:0 0 6px}} .sub{{color:#5b6573;font-size:15px;margin:0 0 18px;line-height:1.45}}
.legend{{display:flex;gap:22px;font-size:14px;margin-bottom:20px;align-items:center}}
.legend i,.ladder i{{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:6px;vertical-align:-1px;border:2px solid #fff;box-shadow:0 0 0 1px #0003}}
.grid{{display:grid;grid-template-columns:repeat(2,{W}px);gap:22px 36px}}
.card{{background:#fff;border-radius:12px;padding:14px 14px 10px;box-shadow:0 1px 3px #0002;width:{W}px}}
.card.doubt{{box-shadow:0 0 0 2px #e08a00}}
.hd{{display:flex;align-items:center;gap:10px;margin-bottom:10px}} h2{{font-size:19px;margin:0}}
.flag{{background:#e08a00;color:#fff;font-size:12px;font-weight:600;padding:2px 8px;border-radius:99px}}
.ladder{{margin-left:auto;font-size:13px;color:#3b4450;font-variant-numeric:tabular-nums}} .ladder i{{margin-left:8px;width:9px;height:9px}}
.map{{position:relative;overflow:hidden;border-radius:8px}} .t{{position:absolute;width:256px;height:256px}}
svg{{position:absolute;left:0;top:0}}
circle.base,i.base{{fill:#2f6fde;background:#2f6fde}} circle.mid,i.mid{{fill:#1a9a5a;background:#1a9a5a}} circle.top,i.top{{fill:#c2332f;background:#c2332f}}
circle.base,circle.mid,circle.top{{stroke:#fff;stroke-width:3}}
circle.other{{fill:#fff;stroke:#5b6573;stroke-width:1.4}} i.other{{background:#fff}}
text{{paint-order:stroke;stroke:#fff;stroke-width:4px;stroke-linejoin:round}}
.l1{{font-size:14px;font-weight:700;fill:#1d2530}} .l2{{font-size:13px;fill:#3b4450}}
.note{{font-size:13.5px;line-height:1.45;color:#3b4450;margin:10px 2px 2px}} .sheet{{color:#7a8391}} .warn{{color:#c2332f}}
</style></head><body>
<h1>Mid-station and summit points: 10 Swiss resorts</h1>
<p class="sub">Proposed, not loaded. Every pick is a named lift station from the federal transport stop register (swisstopo), heights from swisstopo's terrain model. Mid = the biggest lift hub in 2,000–3,000 m near the middle of the ski area. Summit = the highest lift station. Orange cards need your judgement.</p>
<div class="legend"><span><i class="base"></i>Resort (existing pin)</span><span><i class="mid"></i>Mid (proposed)</span><span><i class="top"></i>Summit (proposed)</span><span><i class="other"></i>Other lift stations considered</span></div>
<div class="grid">{cards}</div>
</body></html>'''
open("/tmp/wp/board.html", "w").write(doc)
print("ok")
