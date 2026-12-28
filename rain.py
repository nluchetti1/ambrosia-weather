"""Daily measurable precipitation. Never synthesize a market from a weather forecast."""
import math, re, statistics
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from signals import cached

EXTRA={
 'TPA':('Tampa','KTPA',27.975,-82.53,'New_York'),
 'MKE':('Milwaukee','KMKE',42.95,-87.9,'Chicago'),
 'DET':('Detroit','KDTW',42.21,-83.35,'Detroit'),
 'PIT':('Pittsburgh','KPIT',40.49,-80.23,'New_York'),
 'IND':('Indianapolis','KIND',39.72,-86.29,'Indiana/Indianapolis'),
 'CLL':('College Station','KCLL',30.59,-96.36,'Chicago'),
 'ONT':('Ontario CA','KONT',34.06,-117.6,'Los_Angeles')}
EXTRA.update({
 'CHI':('Chicago','KORD',41.98,-87.90,'Chicago'),
 'ABQ':('Albuquerque','KABQ',35.04,-106.61,'Denver'),
 'WPB':('West Palm Beach','KDJT',26.68,-80.10,'New_York'),
 'CLE':('Cleveland','KCLE',41.41,-81.85,'New_York'),
 'CLT':('Charlotte','KCLT',35.21,-80.94,'New_York'),
 'CMH':('Columbus','KCMH',40,-82.89,'New_York'),
 'LEX':('Lexington','KLEX',38.04,-84.61,'New_York'),
 'MCI':('Kansas City','KMCI',39.30,-94.71,'Chicago'),
 'NAPA':('Napa','KAPC',38.21,-122.28,'Los_Angeles'),
 'PVD':('Providence','KPVD',41.73,-71.43,'New_York'),
 'SGF':('Springfield MO','KSGF',37.24,-93.39,'Chicago'),
 'SLC':('Salt Lake City','KSLC',40.79,-111.98,'Denver'),
 'STL':('St. Louis','KSTL',38.75,-90.37,'Chicago')})
SITES='NY TPA SFO SEA SATX SAN PIT PHIL NOLA MKE MIA LV LAX IND HOU DET DC DAL CLL CHI BOS AUS ORL TTN STL SLC SGF SDF PVD PHX OKC NAPA MIN MCI LEX EWR DEN CMH CLT CLE ATL ABQ WPB'.split()


def listings(city,station,markets):
    suffix={'NY':'NYC','DET':'DTW'}.get(city,city)
    result={}
    for m in markets:
            if not m['ticker'].endswith('-'+suffix):continue
            t=datetime.now(timezone.utc)
            if m['status']!='active' or not datetime.fromisoformat(m['open_time'])<=t<datetime.fromisoformat(m['close_time']):continue
            rule=m['rules_primary']
            date=re.search(r'([A-Z][a-z]{2} \d{1,2}, \d{4})',rule)
            if not (date and 'CLI'+('DJT' if city=='WPB' else station[1:])+' ' in rule and 'weather company' in m.get('rules_secondary','').lower() and 'total precipitation' in rule.lower()
                    and 'strictly greater than 0 inches' in rule.lower() and m.get('floor_strike')==0
                    and m.get('strike_type')=='greater'):continue
            day=datetime.strptime(date[1],'%b %d, %Y').date()
            if m['event_ticker']!='KXRAIN-'+day.strftime('%y%b%d').upper():continue
            result[str(day)]=dict(rule=rule,secondary=m.get('rules_secondary',''),ticker=m['ticker'],
                ask=float(m.get('yes_ask_dollars') or 0),no=float(m.get('no_ask_dollars') or 0),
                bid=float(m.get('yes_bid_dollars') or 0),nb=float(m.get('no_bid_dollars') or 0),
                ys=float(m.get('yes_ask_size_fp') or 0),ns=float(m.get('yes_bid_size_fp') or 0),
                close=m['close_time'],at=t.isoformat())
    return result


def totals(h,zone):
    # Hourly precipitation is accumulation over the preceding hour, ending at the timestamp.
    dates={}
    for i,s in enumerate(h['time']):
        t=datetime.fromisoformat(s).replace(tzinfo=timezone.utc).astimezone(zone)-timedelta(minutes=1)
        dates.setdefault(str(t.date()),[]).append(i)
    out={}
    for day,idx in dates.items():
        dt=datetime.fromisoformat(day).replace(tzinfo=zone)
        if len(idx)!=round(((dt+timedelta(days=1)).timestamp()-dt.timestamp())/3600):continue
        amounts=[sum(v[i] for i in idx) for k,v in h.items() if k.startswith('precipitation')
                  and all(v[i]!=None and 0<=v[i]<600 for i in idx)]
        if len(amounts)>=10:
            out[day]=[sum(v>=.254 for v in amounts),len(amounts),round(statistics.mean(amounts)/25.4,3)]
    return out


def collect(cities,now,get,api):
    locations={**cities,**EXTRA}
    markets=[]
    cursor=''
    for i in range(5):
        page=get(api,series_ticker='KXRAIN',status='open',**({'cursor':cursor} if cursor else {}))
        markets.extend(page['markets'])
        cursor=page.get('cursor')
        if not cursor:break
    import rainfeeds as rf, rainblend as rb, json
    sites={k:locations[k] for k in SITES}
    def optional(key,ttl,fn):
        try:return cached(key,now,ttl,fn)
        except Exception as exc:
            print('Rain optional',key,str(exc)[:90])
            return {}
    def city_data(city):

        name,station,lat,lon,tz=locations[city]
        zone=ZoneInfo('America/'+tz)
        today=now.astimezone(zone).date()
        try:book=listings(city,station,markets)
        except Exception as exc:
            print("Rain listings unavailable",city,str(exc)[:70])
            book=None
        feeds=rb.inputs(locations[city],now,get)
        days=sorted({str(today),str(today+timedelta(days=1)),*(book or {})})
        return [(dict(city=city,name=name,station=station,date=day,lead=(datetime.fromisoformat(day).date()-today).days,
             quote=(book or {}).get(day),checked=book is not None,models={}),feeds,zone) for day in days if day>=str(today)]
    with ThreadPoolExecutor(8) as pool:
        ref=pool.submit(optional,'refsRain1',90,lambda:rf.refs(sites,now))
        radar=pool.submit(optional,'mrmsRain',4,lambda:rf.radar(sites,now))
        obs=pool.submit(optional,'asosRain',8,lambda:rf.gauge_reports(sites,now,get))
        path,rows=rb.history(now,get,api)
        groups=list(pool.map(city_data,SITES))
    print('Rain feeds',len(ref.result().get('frames',[])),'REFS frames',len(radar.result()),'MRMS sites',len(obs.result()),'ASOS sites')
    result=[]
    for group in groups:
        for e,feeds,zone in group:
            try:
                rb.add(e,feeds,zone,now,obs.result(),radar.result(),ref.result())
                rb.fit(e,rows,now,zone)
                result.append(e)
            except Exception as ex:print('Rain city unavailable',e['city'],str(ex)[:100])
    path.write_text(json.dumps(rows,allow_nan=False))
    return result
