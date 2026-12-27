"""Public weather inputs. Missing data is never replaced by a zero."""
import json, math, re, statistics as st, io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

CACHE=Path("model-cache")
CACHE.mkdir(exist_ok=True)
UTC=timezone.utc

def cached(key,now,minutes,func):
    p=CACHE/(key+".json")
    if p.exists():
        t,obj=json.loads(p.read_text())
        if 0<=(now.timestamp()-t)<minutes*60:
            return obj
    obj=func()
    if obj:
        tmp=p.with_suffix('.tmp')
        tmp.write_text(json.dumps([now.timestamp(),obj],allow_nan=False))
        tmp.replace(p)
    return obj


def satellite_grid(raw,cities,field):
    import numpy as np, h5py, pyproj
    def val(a,k):
        return float(np.asarray(a[k]).item())
    with h5py.File(io.BytesIO(raw)) as f:
        a=f['goes_imager_projection'].attrs
        h=val(a,'perspective_point_height')
        proj=pyproj.Proj(proj='geos',h=h,lon_0=val(a,'longitude_of_projection_origin'),sweep='x')
        def coord(k):
            d=f[k]
            return (d[:]*val(d.attrs,'scale_factor')+val(d.attrs,'add_offset'))*h
        xs,ys=coord('x'),coord('y')
        v=f[field]
        result={}
        for city,(_,_,lat,lon,_) in cities.items():
            x,y=proj(lon,lat)
            j,i=int(np.argmin(abs(ys-y))),int(np.argmin(abs(xs-x)))
            if i<3 or j<3 or j>=len(ys)-3 or i>=len(xs)-3: continue
            box=np.s_[j-3:j+4,i-3:i+4]
            z=v[box]
            good=z[(f['DQF'][box]==0)&(z!=val(v.attrs,'_FillValue'))]
            if len(good)>=25:
                result[city]=round(float(good.mean())*(100 if field=='BCM' else val(v.attrs,'scale_factor')))
        return result


def satellite(cities,now,product,field):
    url='https://noaa-goes19.s3.amazonaws.com/'
    def fetch():
        for hour in (now,now-timedelta(hours=1)):
            prefix=hour.strftime('ABI-L2-'+product+'/%Y/%j/%H/')
            with urlopen(url+'?list-type=2&prefix='+prefix,timeout=10) as res:
                keys=re.findall(r'<Key>([^<]+\.nc)</Key>',res.read().decode())
            for k in reversed(keys):
                t=datetime.strptime(k.split('_e')[-1][:13],'%Y%j%H%M%S').replace(tzinfo=UTC)
                if not timedelta(0)<=now-t<=timedelta(minutes=35):continue
                with urlopen(url+k,timeout=30) as res:
                    return [t.isoformat(),satellite_grid(res.read(),cities,field)]
        return None
    try:
        item=cached(product,now,5 if field=='BCM' else 12,fetch)
        if item and now-datetime.fromisoformat(item[0])<timedelta(minutes=35):return item
    except Exception as exc:print(product,str(exc)[:100])
    return [None,{}]


def features(v,d):
    angle=d.timetuple().tm_yday*2*math.pi/365.25
    return [min(v),max(v),max(v)-min(v),v[6],v[12],v[18],v[-1]-v[0],math.sin(angle),math.cos(angle)]


def train(city,info,now,get):
    import numpy as np
    from sklearn.ensemble import GradientBoostingRegressor
    _,station,lat,lon,zone=info
    tz='America/'+zone
    today=now.astimezone(ZoneInfo(tz)).date()
    start=today-timedelta(days=730)
    api='https://previous-runs-api.open-meteo.com/v1/forecast'
    var='temperature_2m_previous_day1'
    h=get(api,latitude=lat,longitude=lon,temperature_unit='fahrenheit',models='gfs_seamless',
          timezone=tz,start_date=start.isoformat(),end_date=today.isoformat(),hourly=var)['hourly']
    days={}
    for t,v in zip(h['time'],h[var]):
        days.setdefault(t[:10],[]).append(v)
    x={k:features(v,datetime.fromisoformat(k)) for k,v in days.items() if len(v)==24 and None not in v}
    if str(today) not in x:return {}
    obs={}
    for year in range(start.year,today.year+1):
        try:
            values=iem_request(lambda base:get(base+'/json/cli.py',station=station,year=year)['results'])
        except OSError as exc:
            print("Missing training year",station,year,str(exc)[:70])
            continue
        for r in values:
            if r['station']==station and r['valid']<str(today-timedelta(days=1)):
                obs[r['valid']]=r
    out={}
    for kind,col in [('low',0),('high',1)]:
        ks=sorted(k for k in x if k in obs and isinstance(obs[k].get(kind),(int,float)) and -70<obs[k][kind]<140)
        if len(ks)<120:continue
        X=np.array([x[k] for k in ks])
        y=np.array([obs[k][kind] for k in ks])-X[:,col]
        target=np.array(x[str(today)])
        def fit(t,q):
            return GradientBoostingRegressor(loss='quantile',alpha=q,n_estimators=45,max_depth=2,
                    min_samples_leaf=12,random_state=7).fit(X[:t],y[:t])
        # Chronological holdout, never used to fit the evaluated estimator.
        err=y[-60:]-fit(-60,.5).predict(X[-60:])
        qs=sorted(round(float(fit(len(y),q).predict([target])[0]+target[col]),2) for q in (.1,.5,.9))
        analog=np.argsort(np.sum(((X-target)/np.maximum(X.std(axis=0),.1))**2,axis=1))[:20]
        out[kind]=dict(n=len(y),q=qs,mae=round(float(abs(err).mean()),2),
                       raw=round(float(abs(y[-60:]).mean()),2),date=str(today),
                       analog=round(float(target[col]+y[analog].mean()),1),bias=round(float(y.mean()),2))
    return out


def context(city,info,now,get):
    _,station,lat,lon,zone=info
    hour=now.strftime('%Y-%m-%dT%H:00')
    fields='temperature_2m,temperature_850hPa,shortwave_radiation,snow_depth,soil_moisture_0_to_10cm,wind_direction_10m,wind_speed_10m'
    def download():
        return get('https://api.open-meteo.com/v1/forecast',latitude=lat,longitude=lon,
                   hourly=fields,models='gfs_seamless',forecast_days=2)['hourly']
    h=cached('env2'+city,now,55,download)
    i=h['time'].index(hour)
    t=h['temperature_2m'][i]
    d=h['wind_direction_10m'][i]
    # Estimate 3-hour advection from a model point ~60 km upwind.
    def upstream():
        rad=math.radians(round(d/30)*30)
        return get('https://api.open-meteo.com/v1/forecast',latitude=lat+.54*math.cos(rad),
            longitude=lon+.54*math.sin(rad)/math.cos(math.radians(lat)),models='gfs_seamless',
            hourly='temperature_2m',forecast_days=2)['hourly']
    up=None
    try:
        a=cached('up'+city+str(round(d/30)),now,90,upstream)
        up=round((a['temperature_2m'][a['time'].index(hour)]-t)*1.8*min(1,h['wind_speed_10m'][i]*3/60),1)
    except Exception:pass
    def mul(key,n):
        v=h[key][i]
        return None if v is None else round(v*n,2)
    return dict(sun=h['shortwave_radiation'][i+1],snow=mul('snow_depth',100),
                soil=mul('soil_moisture_0_to_10cm',100),adv=up,
                lapse=round(t-h['temperature_850hPa'][i],1) if city!='DEN' and h['temperature_850hPa'][i]!=None else None)


def enrich(city,obs,detail,env,sat,now):
    a=dict(env)
    for key,(time,grid) in sat.items():
        if city in grid:a.update({key:grid[city],key+'At':time})
    if not obs:return a
    t,v=obs[-1]
    if (now-t).total_seconds()>5400:return a
    def near(minutes):
        return min(obs,key=lambda r:abs((t-r[0]).total_seconds()-minutes*60))
    t0,v0=near(60)
    if 2400<=(t-t0).total_seconds()<=4800:
        a['trend']=round((v-v0)*3600/(t-t0).total_seconds(),1)
    dew,wind,speed=detail.get(t,(None,None,None))
    old,prev,_=detail.get(t0,(None,None,None))
    a.update(dew=dew,wind=wind,speed=speed)
    if old!=None and dew!=None and 'trend' in a:a['dewChange']=round(dew-old,1)
    if wind!=None and prev!=None and 'trend' in a and speed and speed>=5:
        turn=abs((wind-prev+180)%360-180)
        a['turn']=round(turn)
        coasts={'NY':150,'EWR':120,'BOS':90,'MIA':90,'LAX':250,'SAN':270,'SFO':270,'CHI':60,'ORL':90}
        if city in coasts and abs((wind-coasts[city]+180)%360-180)<65 and turn>40 and a['trend']<=0 and a.get('dewChange',0)>0:
            a['regime']='Possible lake / sea breeze'
        elif turn>=55 and abs(a['trend'])>=3 and abs(a.get('dewChange',0))>=3:a['regime']='Possible frontal passage'
    a.setdefault('regime','Warming' if a.get('trend',0)>1 else 'Cooling' if a.get('trend',0)<-1 else 'Steady' if 'trend' in a else 'Trend unavailable')
    return a

def report(p,detail,stamp):
    def unit(k,end,factor=1,offset=0):
        v=p.get(k) or {}
        if v.get("value") is not None and v.get('unitCode','').endswith(end) and v.get('qualityControl') not in ('X','Q'):
            return round(v['value']*factor+offset,1)
    detail[stamp]=(unit('dewpoint','degC',1.8,32),unit('windDirection','degree_(angle)'),unit('windSpeed','km_h-1',.539957))


def adjust(a,hour,kind,remaining):
    """Small, bounded hypothesis for testing, never substituted for the reference."""
    if 'trend' not in a or not remaining:return 0
    solar=0
    if a.get('solar')!=None and a.get('sun')!=None and a['sun']>50:
        solar=max(-.6,min(.6,(a['solar']-a['sun'])/500))
    change=.12*a['trend']+.16*(a.get('adv') or 0)+solar
    if kind=='low' and a.get('cloud')!=None and (hour>=18 or hour<7):
        change+=.4*(a['cloud']/100-.5)
    return round(max(-1.5,min(1.5,change))*min(1,remaining/2),2)


def iem_request(read):
    # Retry connection failures only. Respect HTTP throttles and client errors.
    for host in ('mesonet','mesonet2'):
        try:return read('https://'+host+'.agron.iastate.edu')
        except OSError as exc:
            if host=='mesonet2' or getattr(exc,'code',None) is not None:raise


def fast_reports(cities,now):
    """One batch of MADIS 5-minute ASOS reports, UTC. Hourly NWS takes precedence."""
    import csv
    from urllib.parse import urlencode
    data={}
    start=now-timedelta(hours=24)
    end=now+timedelta(days=1)
    params=dict(station=[v[1][1:] for v in cities.values()],data=['tmpf','dwpf','drct','sknt','metar'],
        tz='Etc/UTC',format='onlycomma',latlon='no',missing='M',trace='T',report_type=1,
        year1=start.year,month1=start.month,day1=start.day,year2=end.year,month2=end.month,day2=end.day)
    try:
        with iem_request(lambda base:urlopen(base+'/cgi-bin/request/asos.py?'+urlencode(params,doseq=True),timeout=18)) as r:
            reader=csv.DictReader(io.StringIO(r.read().decode()))
            for row in reader:
                try:
                    t=datetime.fromisoformat(row['valid']).replace(tzinfo=UTC)
                    def value(k):
                        v=row.get(k)
                        return float(v) if v and v!='M' and math.isfinite(float(v)) else None
                    temp,dew=value('tmpf'),value('dwpf')
                    if temp is None:
                        temp,dew=metar_temperature(row.get("metar",""),row['station'])
                    if temp is not None and -60<temp<135 and start<=t<=now:
                        data.setdefault(row['station'],{})[t]=(temp,(dew,value('drct'),value('sknt')))
                except (KeyError,ValueError,TypeError):continue
    except Exception as exc:print("5-minute feed unavailable",str(exc)[:100])
    print("5-minute ASOS stations",len(data))
    return data

def metar_temperature(raw,station):
    # Prefer the signed tenths Celsius remark over rounded whole-degree body values.
    if not raw.startswith("K"+station+" ") or " RMK " not in raw:return None,None
    m=re.search(r"\bT([01]\d{3})([01]\d{3})?\b",raw.split(" RMK ",1)[1])
    if not m:return None,None
    def fahrenheit(group):
        if not group:return None
        return round(32+(-1 if group[0]=="1" else 1)*int(group[1:])*.18,2)
    return fahrenheit(m[1]),fahrenheit(m[2])


def six_hour(p, stamp, start, now, env):
    """Ignore intervals that could include yesterday. Parse only METAR remarks."""
    if not start.timestamp()+21600 <= stamp.timestamp() <= now.timestamp():
        return
    remarks=(p.get("rawMessage") or "").partition(" RMK ")[2]
    for kind,key,code,op in [('high','maxTemperatureLast6Hours',1,max),
                             ('low','minTemperatureLast6Hours',2,min)]:
        obj=p.get(key) or {}
        if obj.get('qualityControl') in ('X','Q'):continue
        temp=obj.get('value') if obj.get('unitCode','').endswith('degC') else None
        if temp is None:
            match=re.search(rf'\b{code}([01])(\d{{3}})\b',remarks)
            if match:temp=(-1 if match[1]=='1' else 1)*int(match[2])/10
        if isinstance(temp,(float,int)) and -60<temp<60:
            f=round(temp*1.8+32,2)
            field='six_'+kind
            env[field]=op(f,env.get(field,f))


def sun_window(local, lat, lon):
    # Approximate solar crossing in local civil hours for the supported US cities.
    angle=2*math.pi*(local.timetuple().tm_yday-1)/365
    dec=math.radians(23.44)*math.sin(angle-1.39)
    phi=math.radians(lat)
    cos_h=(math.sin(math.radians(-.833))-math.sin(phi)*math.sin(dec))/(math.cos(phi)*math.cos(dec))
    half=math.degrees(math.acos(min(1,max(-1,cos_h))))/15
    correction=229.18*(.000075+.001868*math.cos(angle)-.032077*math.sin(angle)
                        -.014615*math.cos(2*angle)-.040849*math.sin(2*angle))
    noon=12+local.utcoffset().total_seconds()/3600-lon/15-correction/60
    return noon-half,noon+half
