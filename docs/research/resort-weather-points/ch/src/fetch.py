"""Fetch named lift stations near each resort from swisstopo and pick Mid/Top."""
import json, math, sys, urllib.request, urllib.parse, time

RESORTS = [
 ("Zermatt",46.022263,7.747192,1620,3899),
 ("St. Moritz",46.498736,9.837754,1772,3057),
 ("Davos",46.793666,9.820735,1560,2844),
 ("Laax",46.805433,9.257116,1100,3018),
 ("Saas-Fee",46.112224,7.930090,1800,3573),
 ("Crans-Montana",46.312732,7.481802,1510,2927),
 ("Engelberg",46.821808,8.403782,1002,3020),
 ("Andermatt",46.633566,8.595390,1444,2961),
 ("Grindelwald",46.623768,8.038411,1034,2472),
 ("Arosa",46.778506,9.677044,1775,2653),
]
LIFT = ("Sessel","Kabinen","Luftseil","Standseil","Gondel","Zahnrad","Seilbahn")

def lv95(lat, lon):
    p=(lat*3600-169028.66)/10000; l=(lon*3600-26782.5)/10000
    e=2600072.37+211455.93*l-10938.51*l*p-0.36*l*p*p-44.54*l**3
    n=1200147.07+308807.95*p+3745.25*l*l+76.63*p*p-194.56*l*l*p+119.79*p**3
    return e,n

def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=40) as r: return json.load(r)
        except Exception as ex:
            time.sleep(2*(i+1)); err=ex
    raise err

def height(lat, lon):
    e,n=lv95(lat,lon)
    return float(get(f"https://api3.geo.admin.ch/rest/services/height?easting={e:.0f}&northing={n:.0f}&sr=2056")["height"])

def dist(a,b,c,d):
    return math.hypot((d-b)*111320*math.cos(math.radians(a)),(c-a)*110540)

out={}
for name,lat,lon,base,top in RESORTS:
    dlat=9/110.54; dlon=9/(111.32*math.cos(math.radians(lat)))
    q=dict(layers="all:ch.bav.haltestellen-oev",geometryType="esriGeometryEnvelope",
        geometry=f"{lon-dlon},{lat-dlat},{lon+dlon},{lat+dlat}",sr="4326",tolerance="0",returnGeometry="true",limit="200")
    res=get("https://api3.geo.admin.ch/rest/services/api/MapServer/identify?"+urllib.parse.urlencode(q))["results"]
    seen={}; stops=[]
    for r in res:
        a=r["attributes"]; nm=a.get("name"); vm=a.get("verkehrsmittel_de") or ""
        if not nm or r["id"] in seen: continue
        seen[r["id"]]=1
        if vm and not any(k in vm for k in LIFT): continue
        if not vm and "(" not in nm: continue
        g=r["geometry"]; pt=g["points"][0] if "points" in g else [g["x"],g["y"]]
        if dist(lat,lon,pt[1],pt[0])>9000: continue
        stops.append(dict(name=nm,vm=vm,lat=pt[1],lon=pt[0]))
    # cluster within 150 m
    hubs=[]
    for s in stops:
        for h in hubs:
            if dist(h["lat"],h["lon"],s["lat"],s["lon"])<150:
                h["stops"].append(s); break
        else: hubs.append(dict(lat=s["lat"],lon=s["lon"],stops=[s]))
    for h in hubs:
        names=sorted({s["name"] for s in h["stops"]},key=lambda x:("(" in x,len(x)))
        h["name"]=names[0]; h["names"]=names
        h["degree"]=len({s["name"] for s in h["stops"]})
        h["ele"]=round(height(h["lat"],h["lon"]))
        h["dist_km"]=round(dist(lat,lon,h["lat"],h["lon"])/1000,1)
        del h["stops"]
    out[name]=dict(lat=lat,lon=lon,base=base,top=top,base_ele=round(height(lat,lon)),hubs=hubs)
    print(name,len(hubs),file=sys.stderr)
json.dump(out,open("/tmp/wp/hubs.json","w"),ensure_ascii=False,indent=1)
