"""Draw FR/IT/AT proposed weather points as vertical ladders, one image per country."""
import csv, html
R=list(csv.DictReader(open('/tmp/fr/fr-it-at-proposed-points-ruleb.csv')))
NAMES={'FR':'France','IT':'Italy','AT':'Austria'}
FIX={'Chamonix':'Decision: top at Aiguille du Midi 3,707 m (Vallée Blanche), or Grands Montets / Brévent?',
     'Cervinia':'Top shares Zermatt\'s Klein Matterhorn point (same lift top)',
     'La Grave':'Keep: Girose drag lift tops out at 3,524 m',
     'Innsbruck':'Move pin to the Nordkette valley station (Hungerburg)',
     'Galtür':'Move pin to the lift bottom, 2 km away'}
DROPPED=lambda rows:[r['resort'] for r in rows if 'mid dropped' in r['flag']]
def y(h,lo=400,hi=3900,top=60,bot=560): return bot-(float(h)-lo)/(hi-lo)*(bot-top)
def page(country):
    rows=sorted([r for r in R if r['country']==country],key=lambda r:(-int(r['points']),r['resort']))
    W=60+len(rows)*26; parts=[]
    for h in range(500,4000,500):
        parts.append(f'<line x1="50" x2="{W}" y1="{y(h):.1f}" y2="{y(h):.1f}" stroke="#e3e3e3"/><text x="44" y="{y(h)+4:.1f}" text-anchor="end" font-size="11" fill="#888">{h:,} m</text>')
    parts.append(f'<rect x="50" y="{y(3000):.1f}" width="{W-50}" height="{y(2000)-y(3000):.1f}" fill="#eaf3ff" opacity=".6"/>')
    for i,r in enumerate(rows):
        x=70+i*26; hs=[float(r['pin_h'])]+[float(r[k+'_h']) for k in('mid','summit') if r[k+'_h']]
        parts.append(f'<line x1="{x}" x2="{x}" y1="{y(min(hs)):.1f}" y2="{y(max(hs)):.1f}" stroke="#999" stroke-width="2"/>')
        parts.append(f'<circle cx="{x}" cy="{y(r["pin_h"]):.1f}" r="5" fill="#2b6cb0"/>')
        if r['mid_h']: parts.append(f'<circle cx="{x}" cy="{y(r["mid_h"]):.1f}" r="5" fill="#dd8a00"/>')
        if r['summit_h']: parts.append(f'<circle cx="{x}" cy="{y(r["summit_h"]):.1f}" r="5" fill="#c53030"/>')
        col='#c53030' if r['resort'] in FIX else '#333'
        parts.append(f'<text transform="translate({x-5},575) rotate(60)" font-size="12" fill="{col}" font-weight="{600 if r["resort"] in FIX else 400}">{html.escape(r["resort"])}</text>')
    n3=sum(r['points']=='3' for r in rows); n2=sum(r['points']=='2' for r in rows); n1=sum(r['points']=='1' for r in rows)
    flagged=[r for r in rows if r['resort'] in FIX]
    notes=''.join(f'<li><b>{html.escape(r["resort"])}</b>: {html.escape(FIX[r["resort"]])}</li>' for r in flagged)
    svg=f'<svg width="{W+40}" height="720" font-family="-apple-system,Helvetica,Arial">{"".join(parts)}</svg>'
    return f'''<section><h2>{NAMES[country]}: {len(rows)} resorts, {n3} with three points, {n2} with two, {n1} with one</h2>
<div class="key"><span style="background:#2b6cb0"></span>Resort point <span style="background:#dd8a00"></span>Mid <span style="background:#c53030"></span>Top &nbsp; shaded band 2,000–3,000 m</div>
{svg}{f"<ul>{notes}</ul>" if notes else ""}{f"<p class=d>Mid dropped, no top 500 m above (as for Swiss resorts): {', '.join(DROPPED(rows))}</p>" if DROPPED(rows) else ""}</section>'''
for c in ('FR','IT','AT'):
    open(f'/tmp/fr/{c}.html','w').write(f'''<!doctype html><meta charset="utf-8"><style>body{{font-family:-apple-system,Helvetica,Arial;margin:24px;color:#222}}h2{{font-size:20px;margin:0 0 6px}}.key{{font-size:13px;color:#555;margin-bottom:4px}}.key span{{display:inline-block;width:10px;height:10px;border-radius:50%;margin:0 4px 0 12px}}ul{{font-size:15px;line-height:1.6}}.d{{font-size:14px;color:#555}}</style>{page(c)}''')
