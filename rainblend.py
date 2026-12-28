"""Experimental rain guidance. Station-day verification uses finalized contracts only."""
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from statistics import mean
from math import cos,radians
import json
from blend import DET
from signals import cached,CACHE
UTC=timezone.utc
URL='https://api.open-meteo.com/v1/forecast'
WET=.254
def windows(day,zone,now):
    start=datetime.fromisoformat(day).replace(tzinfo=zone)
    end=(start+timedelta(days=1)).astimezone(UTC)
    start=start.astimezone(UTC)
    return start,end,max(start,now)

def samples(lat,lon):
    yield lat,lon
    for km in (4.9,9.9,19.9):
        for x,y in ((1,0),(-1,0),(0,1),(0,-1)):
            yield lat+y*km/111.2,lon+x*km/(111.2*cos(radians(lat)))

def inputs(site,now,get):
    _,station,lat,lon,_=site
    def call(points,models,fields):
        return get(URL,latitude=','.join(f'{a:.5f}' for a,b in points),longitude=','.join(f'{b:.5f}' for a,b in points),
                   hourly=fields,models=','.join(models),forecast_days=3,past_days=1)
    def point():
        h=call([(lat,lon)],DET.values(),'precipitation')['hourly']
        out={k:h['precipitation_'+v] for k,v in DET.items() if 'precipitation_'+v in h}
        return dict(time=h['time'],values=out)
    def rings():
        data=call(list(samples(lat,lon)),[DET['HRRR'],DET['RRFS']],'precipitation')
        return dict(time=data[0]['hourly']['time'],values={k:[r['hourly'].get('precipitation_'+DET[k],[]) for r in data] for k in ('HRRR','RRFS')})
    def nbm():
        h=call([(lat,lon)],[DET['NBM']],'precipitation_probability')['hourly']
        return dict(time=h['time'],values=h['precipitation_probability'])
    def ens(k,m):
        h=get('https://ensemble-api.open-meteo.com/v1/ensemble',latitude=lat,longitude=lon,
              hourly='precipitation',models=m,forecast_days=3,past_days=1)['hourly']
        return dict(time=h['time'],values=[v for key,v in h.items() if key.startswith('precipitation')])
    out={}
    for key,ttl,fn in [('point',58,point),('rings',115,rings),('nbm',58,nbm),('GEFS',175,lambda:ens('GEFS','gfs025')),('EPS',175,lambda:ens('EPS','ecmwf_ifs025'))]:
        try:out[key]=cached('rain2'+key+station,now,ttl,fn)
        except Exception as exc:print('Rain input',key,station,str(exc)[:75])
    return out

def totals(feed,start,end):
    # Hourly amounts end at their timestamp. Prorate only the current partial hour.
    times=[datetime.fromisoformat(x).replace(tzinfo=UTC) for x in feed['time']]
    ix=[(i,min(1,(t-start).total_seconds()/3600)) for i,t in enumerate(times) if start<t<=end]
    def amount(v):
        if not ix or abs(sum(f for _,f in ix)-(end-start).total_seconds()/3600)>1e-5:return None
        if any(i>=len(v) or v[i] is None or not 0<=v[i]<600 for i,_ in ix):return None
        return sum(v[i]*f for i,f in ix)
    return amount

def guidance(feeds,start,end):
    models,amounts,area={},{},{}
    for key,feed in feeds.items():
        total=totals(feed,start,end)
        vals=feed['values']
        if key in ('GEFS','EPS'):
            mm=[z for v in vals if (z:=total(v)) is not None]
            if len(mm)>=10:models[key]=[sum(z>=WET for z in mm),len(mm),round(mean(mm)/25.4,4)]
        elif key=='point':
            amounts={k:z for k,v in vals.items() if (z:=total(v)) is not None}
        elif key=='rings':
            for n,radius in [(5,5),(9,10),(13,20)]:
                shares=[]
                for vectors in vals.values():
                    mm=[total(v) for v in vectors[:n]]
                    if len(mm)==n and None not in mm:shares.append(mean(z>=WET for z in mm))
                if shares:area[radius]=round(mean(shares),4)
    return models,amounts,area

def refs_window(ref,start,end):
    frames=sorted((x for x in ref.get('frames',[]) if start<=datetime.fromisoformat(x['end'])-timedelta(hours=x['hours']) and datetime.fromisoformat(x['end'])<=end),key=lambda x:x['end'])
    return frames

def add(e,feeds,zone,now,reports,radar,ref):
    start,end,left=windows(e['date'],zone,now)
    e["zone"]=str(zone)
    models,amounts,area=guidance(feeds,start,end)
    e.update(models=models,area=area,mm=amounts)
    if e['lead']==0:
        rem,qpf,near=guidance(feeds,left,end)
        e['remaining']=dict(models=rem,area=near,mm=qpf,at=now.isoformat())
        obs=[(t,v) for t,v in reports.get(e['station'],[]) if start<=datetime.fromisoformat(t)<=now]
        if obs:
            wet=[(t,v) for t,v in obs if v and datetime.fromisoformat(t)-timedelta(hours=1)>=start]
            e['gauge']=dict(at=max(t for t,v in obs),wet=max(wet) if wet else None)
        e['radar']=radar.get(e['city'])
    if 'nbm' in feeds:
        h=feeds['nbm']
        v=[(p,t) for t,p in zip(h['time'],h['values']) if p is not None and 0<=p<=100 and left<datetime.fromisoformat(t).replace(tzinfo=UTC)<=end]
        if v:
            p,t=max(v)
            e['peak']=dict(p=p,end=t+'Z')
    frames=[x for x in refs_window(ref,left,end) if e['city'] in x['mm']]
    if frames:
        hrs=sum(x['hours'] for x in frames)
        z=sum(x['mm'][e['city']] for x in frames)
        e['refs']=dict(run=ref['run'],product=ref['product'],hours=hrs,mm=round(z,3),end=frames[-1]['end'])
        if hrs*3600==(end-start).total_seconds():amounts['REFS']=z

def history(now,get,api):
    path=CACHE/'rain-verification-v2.json'
    rows=json.loads(path.read_text()) if path.exists() else {}
    rows={k:d for k,d in rows.items() if 0<=(now.timestamp()-d['at'])<=45*86400}
    pending=sorted({d['ticker'].rsplit('-',1)[0] for d in rows.values() if 'y' not in d and now.timestamp()>d['close'] and now.timestamp()-d.get('checked',0)>3600})
    for event in pending[:5]:
        try:
            results={m['ticker']:int(m['result']=='yes') for m in get(api,event_ticker=event,limit=200)['markets']
                     if m.get('status')=='finalized' and m.get('result') in ('yes','no')}
            for d in rows.values():
                if d['ticker'].rsplit('-',1)[0]==event:
                    d['checked']=now.timestamp()
                    if d['ticker'] in results:d['y']=results[d['ticker']]
        except Exception as ex:print('Rain results pending',str(ex)[:80])
    return path,rows

def fit(e,rows,now,zone):
    # Separate tomorrow from early, midday and evening snapshots. One per station/day/bucket.
    bucket='next' if e['lead'] else str(now.astimezone(zone).hour//6)
    group=e['station']+'_'+bucket
    old=[r for r in rows.values() if r['group']==group and 'y' in r]
    raw={k:h/n for k,(h,n,_) in e['models'].items()}
    wet={k:int(z>=WET) for k,z in e['mm'].items()}
    if e.get('refs'):wet['REFS']=int(e['refs']['mm']>=WET)
    if e.get('peak'):wet['NBM PoP']=int(e['peak']['p']>=30)
    if e.get('area'):wet['Nearby']=int(mean(e['area'].values())>=.25)
    if e.get('radar') and 'eta' in e['radar']:wet['MRMS']=int(e['radar']['eta'] is not None)
    if e.get('gauge',{}).get('wet'):wet['ASOS']=1
    # Estimate P(wet day | model wet/dry) only from prior finalized days.
    # Shrink small samples toward the station rate, then score out of sample.
    prob=dict(raw)
    for k,v in wet.items():
        sample=[r['y'] for r in old if r['wet'].get(k)==v]
        if len(old)>=7 and len(sample)>=3:
            prob[k]=(sum(sample)+5*(sum(r['y'] for r in old)+1)/(len(old)+2))/(len(sample)+5)
    weights={}
    for k,p in prob.items():
        loss=[(r['prob'][k]-r['y'])**2 for r in old if k in r['prob']]
        if len(loss)<7 and k not in raw:continue
        brier=(sum(loss)+14*.25)/(len(loss)+14) if len(loss)>=7 else .25
        factor=1 if k in raw else .35
        if not e['lead']:
            late=now.astimezone(zone).hour/24
            if k in ('HRRR','RRFS','REFS','Nearby','NBM PoP'):factor*=1+late
            if k in ('MRMS','ASOS'):factor*=1+3*late
        weights[k]=factor/brier
    if weights:
        weights={k:w/sum(weights.values()) for k,w in weights.items()}
        e['blend']=dict(p=sum(prob[k]*w for k,w in weights.items()),days=len(old),weights=weights,prob={k:prob[k] for k in weights})
    q=e.get('quote')
    if q and raw and e['lead'] in (0,1) and now<datetime.fromisoformat(q['close']):
        rows.setdefault(group+'_'+q['ticker'],dict(group=group,at=now.timestamp(),ticker=q['ticker'],
                        close=datetime.fromisoformat(q['close']).timestamp(),prob=prob,wet=wet))
