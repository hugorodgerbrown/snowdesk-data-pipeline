"""Build SNOW-1786 sheet rows from the approved proposal CSV."""
import csv, math, uuid, collections, sys, json
from shapely.geometry import Point, shape
POLYS=[(o['fields']['region_id'],shape(o['fields']['boundary'])) for o in json.load(open('/home/user/snowdesk-data-pipeline/apps/regions/fixtures/eaws_CH.json')) if o['model']=='regions.microregion' and o['fields'].get('boundary')]
REPO='/home/user/snowdesk-data-pipeline'
CSV='/mnt/project-files/resort-weather-points/all-resorts-proposed-points.csv'
NS=uuid.UUID('6f1c1786-0000-5000-8000-000000000000')
# resorts whose resort point is already a curated BASE village in production
HAS_BASE={'Silvaplana','Sils-Maria','Thyon','Verbier'}
KEEP_LOC={'0d0a2b6e-3f1f-4a9d-9f5b-1b0f6c2a7d01','0d0a2b6e-3f1f-4a9d-9f5b-1b0f6c2a7d06',
 '0d0a2b6e-3f1f-4a9d-9f5b-1b0f6c2a7d0a','0d0a2b6e-3f1f-4a9d-9f5b-1b0f6c2a7d0b',
 'e82198bc-8a47-55e9-9273-586cdf9d67fe','a97a66ee-4bca-5e4b-b792-ccaca6983572'}
MONT_FORT='e82198bc-8a47-55e9-9273-586cdf9d67fe'
def dist(a,b):
    la1,lo1,la2,lo2=map(math.radians,(*a,*b))
    h=math.sin((la2-la1)/2)**2+math.cos(la1)*math.cos(la2)*math.sin((lo2-lo1)/2)**2
    return 2*6371000*math.asin(math.sqrt(h))
locs=list(csv.DictReader(open(f'{REPO}/apps/locations/data/locations.tsv'),delimiter='\t'))
links=list(csv.DictReader(open(f'{REPO}/apps/locations/data/resort_locations.tsv'),delimiter='\t'))
LF=list(locs[0].keys()); KF=list(links[0].keys())
keep=[l for l in locs if l['uuid'] in KEEP_LOC]
for l in keep:
    if l['uuid']==MONT_FORT:
        # production's Mont Fort sits here: it was re-placed in the editor
        l['latitude'],l['longitude']='46.08009','7.31855'
        l['note']=('Top for Verbier, Nendaz, Veysonnaz and Thyon: the Mont Fort top station. '
                   'Placed in the location editor; ele=3292 m resolved. SNOW-1786.')
seen=set(); keep_links=[]
for k in links:
    key=(k['resort_uuid'],k['location_uuid'])
    if k['location_uuid'] in KEEP_LOC and key not in seen:
        seen.add(key); keep_links.append(k)
R=list(csv.DictReader(open(CSV)))
R.sort(key=lambda r:(r['status']!='approved', r['resort']))
points=[]  # dicts: uuid,name,lat,lon,h,roles,members
existing={l['uuid']:(float(l['latitude']),float(l['longitude'])) for l in keep}
def find(lat,lon):
    for uid,(a,b) in existing.items():
        if dist((lat,lon),(a,b))<150: return uid
    for p in points:
        if dist((lat,lon),(p['lat'],p['lon']))<150: return p
    return None
new_links=[]
kept_members=collections.defaultdict(list)
for r in R:
    for role,key in (('MID','mid'),('TOP','summit')):
        if not r[key+'_lat']: continue
        lat,lon,h=float(r[key+'_lat']),float(r[key+'_lon']),int(float(r[key+'_m']))
        hit=find(lat,lon)
        member=f"{r['resort']} (resort {int(float(r['resort_m']))} m)"
        if isinstance(hit,str): uid=hit; name=next(l['name'] for l in keep if l['uuid']==uid); kept_members[uid].append(member)
        elif hit: uid=hit['uuid']; name=hit['name']; hit['roles'].add(role); hit['members'].append(member)
        else:
            uid=str(uuid.uuid5(NS,f'{lat:.5f},{lon:.5f}'))
            name=r[key+'_name']
            points.append(dict(uuid=uid,name=name,lat=lat,lon=lon,h=h,roles={role},members=[member]))
        k2=(r['uuid'],uid)
        if k2 in seen: continue
        seen.add(k2)
        new_links.append(dict(resort_uuid=r['uuid'],location_uuid=uid,role=role,is_primary='no',resort_name=r['resort'],location_name=name))
# names must be unique-ish; report dup names
cnt=collections.Counter(p['name'] for p in points)
for p in points:
    kind='PEAK' if 'TOP' in p['roles'] else 'MID'
    if len(p['roles'])>1: print('both roles',p['name'],p['members'],file=sys.stderr)
    p['kind']=kind
dups=[n for n,c in cnt.items() if c>1]
print('dup names',dups,file=sys.stderr)
for l in keep:
    if l['uuid']==MONT_FORT:
        l['note']=(f"Top for Verbier (kept), {', '.join(sorted(kept_members[MONT_FORT]))}: the Mont Fort top station, "
                   "re-placed in the location editor. ele=3292 m resolved. SNOW-1786.")
out_locs=keep+[dict(uuid=p['uuid'],name=p['name'],kind=p['kind'],latitude=f"{p['lat']:.6f}",longitude=f"{p['lon']:.6f}",
   note=f"{'Top' if p['kind']=='PEAK' else 'Mid'} for {', '.join(sorted(p['members']))}. swisstopo swissTLM3D lift station; ele={p['h']} m on the swissALTI3D terrain model. SNOW-1786.")
   for p in sorted(points,key=lambda p:p['name'])]
out_links=keep_links+sorted(new_links,key=lambda k:(k['resort_name'],k['role']))
with open(f'{REPO}/apps/locations/data/locations.tsv','w',newline='') as f:
    w=csv.DictWriter(f,LF,delimiter='\t',lineterminator='\n'); w.writeheader(); w.writerows(out_locs)
with open(f'{REPO}/apps/locations/data/resort_locations.tsv','w',newline='') as f:
    w=csv.DictWriter(f,KF,delimiter='\t',lineterminator='\n'); w.writeheader(); w.writerows(out_links)
print(len(out_locs),len(points),len(out_links),len(new_links),collections.Counter(k['role'] for k in new_links),file=sys.stderr)
# resorts.tsv pins
rows=list(csv.DictReader(open(f'{REPO}/apps/regions/data/resorts.tsv'),delimiter='\t'))
RF=list(rows[0].keys()); by={r['uuid']:r for r in rows}
placed=moved=0
for r in R:
    if r['pin'] not in ('proposed','moved') or r['resort'] in HAS_BASE: continue
    row=by[r['uuid']]
    if row['latitude']: moved+=1
    else: placed+=1
    row['latitude'],row['longitude']=str(round(float(r['resort_lat']),6)),str(round(float(r['resort_lon']),6))
    row['geocode_source']='MANUAL'; row['geocode_confidence']='1'; row['needs_review']='false'
    pt=Point(float(row['longitude']),float(row['latitude']))
    inside=[rid for rid,g in POLYS if g.contains(pt)]
    if inside and inside[0]!=row['region']:
        print('region',row['name'],row['region'],'->',inside[0],file=sys.stderr); row['region']=inside[0]
with open(f'{REPO}/apps/regions/data/resorts.tsv','w',newline='') as f:
    w=csv.DictWriter(f,RF,delimiter='\t',lineterminator='\n'); w.writeheader(); w.writerows(rows)
print('pins placed',placed,'moved',moved,file=sys.stderr)
