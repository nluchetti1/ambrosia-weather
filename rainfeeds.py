"""Shared CONUS feeds. Only public observations and forecasts enter this module."""
import gzip, re, time
from datetime import datetime, timedelta, timezone
from urllib.request import urlopen, Request
from signals import cached

UTC=timezone.utc
NOMADS='https://nomads.ncep.noaa.gov/pub/data/nccf/com/refs/prod'
MRMS='https://mrms.ncep.noaa.gov/2D/PrecipRate/MRMS_PrecipRate'

def read(url,span=None):
    req=Request(url,headers={'Range':span} if span else {})
    with urlopen(req,timeout=9) as res:
        if span and res.status!=206:raise ValueError('Missing byte range')
        return res.read(12000000)

def refs(sites,now):
    import eccodes as ec
    deadline=time.monotonic()+115
    indices={}
    base=now.replace(hour=now.hour//6*6,minute=0,second=0,microsecond=0)
    # Inspect the actual accumulation interval. Never treat a multi-hour mean as a PoP.
    for back in (0,6,12):
        cycle=base-timedelta(hours=back)
        root=f'{NOMADS}/refs.{cycle:%Y%m%d}/{cycle:%H}/ensprod/refs.t{cycle:%H}z.'
        for product in ('mean','pmmn'):
            def fetch(h):
                url=root+f'{product}.f{h:02}.conus.grib2'
                lines=read(url+'.idx').decode().splitlines()
                if h==24:print('REFS inventory',product,[x for x in lines if ':APCP:' in x][:6])
                choices=[]
                for i,line in enumerate(lines):
                    m=re.search(r':APCP:surface:(\d+)-(\d+) hour acc',line)
                    if m and int(m[2])==h and 0<h-int(m[1])<=6:
                        choices.append((h-int(m[1]),i))
                if not choices:return
                length,i=min(choices)
                start=lines[i].split(':')[1]
                end=int(lines[i+1].split(':')[1])-1 if i+1<len(lines) else ''
                g=ec.codes_new_from_message(read(url,f'bytes={start}-{end}'))
                try:
                    grid=ec.codes_get(g,'md5GridSection')
                    if grid not in indices:
                        points=ec.codes_grib_find_nearest_multiple(g,False,[s[2] for s in sites.values()],[s[3] for s in sites.values()])
                        indices[grid]={k:pt['index'] for k,pt in zip(sites,points) if pt['distance']<=5}
                    ix=indices[grid]
                    values=ec.codes_get_elements(g,'values',list(ix.values()))
                    vals={k:round(float(v),3) for k,v in zip(ix,values) if 0<=v<600}
                    return dict(hours=length,mm=vals,end=(cycle+timedelta(hours=h)).isoformat())
                finally:ec.codes_release(g)
            try:
                sample=fetch(24)
                if not sample:continue
            except Exception as ex:
                print('REFS probe',cycle,product,str(ex)[:70])
                continue
            step=sample['hours']
            frames=[sample]
            # Retain distinct, non-overlapping accumulation windows for both days.
            for hour in range(step,61,step):
                if time.monotonic()>deadline:break
                if hour==24 or cycle+timedelta(hours=hour)<=now:continue
                try:
                    item=fetch(hour)
                    if item and item['hours']==step:frames.append(item)
                except Exception as ex:print('REFS missing',hour,str(ex)[:60])
            return dict(run=cycle.isoformat(),product=product,frames=frames)
    return {}

def gauge_reports(sites,now,get):
    result={}
    ids=[s[1] for s in sites.values()]
    for i in range(0,len(ids),10):
        try:
            reports=get('https://aviationweather.gov/api/data/metar',ids=','.join(ids[i:i+10]),format='json',hours=26)
            for r in reports:
                t=datetime.fromtimestamp(r['obsTime'],UTC)
                if t>now:continue
                raw=r.get('rawOb','')
                match=re.search(r'\bP(\d{4})\b',raw)
                # Keep the largest single report, never sum overlapping SPECIALs.
                value=int(match[1]) if match and 'PNO' not in raw else None
                result.setdefault(r['icaoId'],[]).append([t.isoformat(),value])
        except Exception as ex:print('ASOS unavailable',str(ex)[:80])
    return result

def radar_frame(raw,sites):
    import eccodes as ec, numpy as np
    g=ec.codes_new_from_message(gzip.decompress(raw))
    try:
        val=lambda k:ec.codes_get(g,k)
        stamp=datetime.strptime(f"{val('dataDate')}{val('dataTime'):04}",'%Y%m%d%H%M').replace(tzinfo=UTC)
        if (val('Ni'),val('Nj'),val('jScansPositively'))!=(7000,3500,0):raise ValueError('Unexpected MRMS grid')
        grid=ec.codes_get_values(g).reshape(3500,7000)
        patches={}
        for k,(_,_,lat,lon,_) in sites.items():
            i=round((lon%360-val('longitudeOfFirstGridPointInDegrees'))*100)
            j=round((val('latitudeOfFirstGridPointInDegrees')-lat)*100)
            patches[k]=grid[j-50:j+51,i-50:i+51].copy()
        return stamp,patches
    finally:ec.codes_release(g)

def track(a,b,lat,minutes):
    """Estimate 30-minute echo motion by local pattern matching."""
    import numpy as np
    from scipy.signal import correlate
    scale=np.cos(np.radians(lat))
    y,x=np.mgrid[-50:51,-50:51]
    dist=np.hypot(y,x*scale)*1.112
    valid=(b>=0)&(b<500)
    if not valid[50,50]:return None
    wet=valid&(b>=.5)
    nearby=wet&(dist<=30)
    out=dict(rate=round(float(b[50,50]),2),near=round(float(dist[nearby].min()),1) if nearby.any() else None)
    if a is None or not 6<=minutes<=16 or wet.sum()<20:return out
    old=np.log1p(np.where((a>=.5)&(a<500),a,0))
    new=np.log1p(np.where(wet,b,0))[15:-15,15:-15]
    if not new.any() or not old.any():return out
    energy=correlate(old**2,np.ones_like(new),mode='valid')
    score=correlate(old,new,mode='valid')/np.sqrt(np.maximum(energy,1e-6)*(new**2).sum())
    j,i=np.unravel_index(score.argmax(),score.shape)
    if score[j,i]<.6 or max(abs(j-15),abs(i-15))>=15:return out
    hits=[]
    for t in range(0,31,2):
        row,col=round(50+(j-15)*t/minutes),round(50+(i-15)*t/minutes)
        if not valid[row,col]:return out
        if wet[row,col]:hits.append(t)
    out['eta']=min(hits) if hits else None
    return out

def radar(sites,now):
    t,b=radar_frame(read(MRMS+'.latest.grib2.gz'),sites)
    if not -60<=(now-t).total_seconds()<=1200:return {}
    try:u,a=radar_frame(read(MRMS+(t-timedelta(minutes=10)).strftime('_00.00_%Y%m%d-%H%M%S.grib2.gz')),sites)
    except Exception:u,a=t,{}
    return {k:dict(v,at=t.isoformat()) for k in b if (v:=track(a.get(k),b[k],sites[k][2],(t-u).total_seconds()/60))}
