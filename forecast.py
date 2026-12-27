"""Ambrosia Edge • public forecasts."""
import json, math, statistics as st, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "model-cache"
API = "https://external-api.kalshi.com/trade-api/v2/markets"
CITIES = {
    "NY": ("New York", "KNYC", 40.779, -73.969, "New_York"),
    "PHIL": ("Philadelphia", "KPHL", 39.872, -75.241, "New_York"),
    "MIA": ("Miami", "KMIA", 25.795, -80.29, "New_York"),
    "CHI": ("Chicago", "KMDW", 41.786, -87.752, "Chicago"),
    "DEN": ("Denver", "KDEN", 39.846, -104.656, "Denver"),
}
import blend, signals, rain
CITIES.update({
 "AUS":("Austin","KAUS",30.195,-97.67,"Chicago"),
 "LAX":("Los Angeles","KLAX",33.94,-118.4,"Los_Angeles"),
 "ATL":("Atlanta","KATL",33.64,-84.43,"New_York"),
 "BOS":("Boston","KBOS",42.36,-71.01,"New_York"),
 "DAL":("Dallas","KDFW",32.9,-97.04,"Chicago"),
 "DC":("Washington DC","KDCA",38.85,-77.04,"New_York"),
 "EWR":("Newark","KEWR",40.69,-74.17,"New_York"),
 "HOU":("Houston","KHOU",29.645,-95.28,"Chicago"),
 "LV":("Las Vegas","KLAS",36.08,-115.15,"Los_Angeles"),
 "MEM":("Memphis","KMEM",35.04,-89.98,"Chicago"),
 "MIN":("Minneapolis","KMSP",44.88,-93.23,"Chicago"),
 "NOLA":("New Orleans","KMSY",29.99,-90.26,"Chicago"),
 "OKC":("Oklahoma City","KOKC",35.39,-97.6,"Chicago"),
 "ORL":("Orlando","KMCO",28.43,-81.31,"New_York"),
 "PHX":("Phoenix","KPHX",33.43,-112.01,"Phoenix"),
 "SAN":("San Diego","KSAN",32.73,-117.19,"Los_Angeles"),
 "SATX":("San Antonio","KSAT",29.53,-98.47,"Chicago"),
 "SDF":("Louisville","KSDF",38.18,-85.74,"Kentucky/Louisville"),
 "SEA":("Seattle","KSEA",47.45,-122.31,"Los_Angeles"),
 "SFO":("San Francisco","KSFO",37.62,-122.38,"Los_Angeles"),
 "TTN":("Trenton","KTTN",40.28,-74.81,"New_York")
})
parse = datetime.fromisoformat


_market_lock = Lock()


def get(url, **params):
    if url != API:
        return _read(url, params, 2)
    # Share a single paced lane across both metrics and all cities.
    with _market_lock:
        time.sleep(.45)
    return _read(url, params, 4)


def _read(url, params, attempts):
    for attempt in range(attempts):
        try:
            req = Request(url+"?"+urlencode(params), headers={"User-Agent":"AmbrosiaEdge/1.0 (public weather dashboard)"})
            with urlopen(req, timeout=18) as response:
                return json.load(response)
        except (ValueError, OSError) as exc:
            if attempt+1 == attempts:
                raise
            delay = 2**attempt
            if isinstance(exc, HTTPError):
                if exc.code == 429:
                    retry = (exc.headers or {}).get("Retry-After", "")
                    delay = max(3*delay, int(retry) if retry.isdigit() else 0)
                    if delay > 60:
                        raise
                elif 400 <= exc.code < 500 and exc.code != 408:
                    raise
            time.sleep(delay)


def bounds(m):
    t = m["strike_type"]
    if t == "greater":
        return math.floor(m["floor_strike"])+1, math.inf
    if t == "less":
        return -math.inf, math.ceil(m["cap_strike"])-1
    if t == "between":
        return math.ceil(m["floor_strike"]), math.floor(m["cap_strike"])
    raise ValueError("Unrecognized contract boundaries")


def series_id(city,kind):
    if kind=="low":
        return "KXLOWT"+("NYC" if city=="NY" else city)
    if kind=="high":
        return "KXHIGH"+(city if city in ("NY","PHIL","CHI","DEN","MIA","AUS","LAX") else "T"+city)
    raise ValueError("Unknown temperature metric")


def validate(ms, station, kind="high"):
    if not ms:
        raise ValueError("No active contracts today")
    ms.sort(key=bounds)
    end = -math.inf
    for m in ms:
        rule = m["rules_primary"].lower()
        if not all(k in rule for k in (("minimum" if kind=="low" else "maximum")+" temperature","cli"+station[1:].lower(),"weather company","fahrenheit")):
            raise ValueError("Review settlement source or station")
        a,b = bounds(m)
        if a != end+1 or b<a:
            raise ValueError("Incomplete or overlapping temperature bins")
        end = b
    if end != math.inf:
        raise ValueError("Missing upper tail")


def inputs(city, now, sat, study, fast):
    _, station, lat, lon, zone = CITIES[city]
    tz = ZoneInfo("America/"+zone)
    local = now.astimezone(tz)
    def models():
        stamps,series=blend.get_series(get,lat,lon)
        if not stamps or not series: raise ValueError("No forecast inputs")
        return stamps,series
    stamps,series=signals.cached("d2model"+city,now,52,models)
    detail={}
    try:env=signals.context(city,CITIES[city],now,get)
    except Exception:env={}
    times = [parse(t+"+00:00") for t in stamps]
    ix = [i for i,t in enumerate(times) if t.astimezone(tz).date()==local.date()]
    start = local.replace(hour=0,minute=0,second=0,microsecond=0)
    expected = int(((start+timedelta(days=1)).timestamp()-start.timestamp())/3600)
    if len(ix)!=expected:
        raise ValueError("Incomplete weather day")
    obs = []
    try:
        for f in get("https://api.weather.gov/stations/"+station+"/observations",limit=100)["features"]:
            p = f["properties"]
            stamp = parse(p["timestamp"])
            signals.report(p,detail,stamp)
            signals.six_hour(p,stamp,start,now,env)
            temp = p["temperature"]
            v = temp["value"]
            if (v is not None and temp["unitCode"].endswith("degC") and -50<v<60
                    and temp.get("qualityControl") not in ("X","Q") and start<=stamp<=now):
                obs.append((stamp, v*1.8+32))
    except (ValueError,OSError,KeyError,TypeError):
        obs = []
    obs.sort()
    # A busy five-minute station can exhaust the 100-record page before midnight.
    if obs and obs[0][0]-start>timedelta(minutes=95):
        try:
            earlier=get("https://api.weather.gov/stations/"+station+"/observations",
                        start=start.astimezone(timezone.utc).isoformat(),limit=500)
            for f in earlier["features"]:
                p=f["properties"]
                stamp=parse(p["timestamp"])
                signals.report(p,detail,stamp)
                signals.six_hour(p,stamp,start,now,env)
                temp=p["temperature"]
                v=temp["value"]
                if (start<=stamp<obs[0][0] and v is not None and -50<v<60
                        and temp["unitCode"].endswith("degC") and temp.get("qualityControl") not in ("X","Q")):
                    obs.append((stamp,v*1.8+32))
            obs.sort()
        except (ValueError,OSError,KeyError,TypeError):
            obs.sort()
    merged=dict(obs)
    added=0
    for t,(temp,fields) in fast.result().get(station[1:],{}).items():
        if t>=start and t not in merged:
            merged[t]=temp
            detail[t]=fields
            added+=1
    obs=sorted(merged.items())
    env['rapid']=added
    a=signals.enrich(city,obs,detail,env,{k:v.result() for k,v in sat.items()},now)
    return station,local,stamps,series,times,ix,obs,a,study


def daily_extreme(past,tail,reported,kind):
    # Apply the same sparse-report adjustment with the sign reversed for minima.
    op,sign=(min,-1) if kind=="low" else (max,1)
    candidates=list(tail)
    if reported is None:
        candidates.extend(past)
    else:
        limit=reported
        if past:
            limit+=.25*(op(reported,op(past))-reported)
        candidates.append(limit)
    return round(op(candidates)+sign*.35,2)


def weather(city,now,history,kind,shared):
    station,local,stamps,series,times,ix,obs,env,study=shared
    previous=blend.lagged(city,now,history)
    tracks,lags={},{}
    low=kind=="low"
    age = (now-obs[-1][0]).total_seconds()/60 if obs else None
    latest = obs[-1][1] if obs else None
    reported = (min if low else max)((v for t,v in obs),default=None)
    op=min if low else max
    six=env.get('six_'+kind)
    if six is not None:reported=op(reported,six) if reported is not None else six
    fresh = age is not None and age<=95
    coverage=[times[ix[0]],*(t for t,v in obs),now]
    covered=all(b-a<=timedelta(minutes=95) for a,b in zip(coverage,coverage[1:]))
    env=dict(env)
    remaining={}
    constrained=fresh and covered and age<=75
    if constrained:
        sunrise,sunset=signals.sun_window(local,*CITIES[city][2:4])
        env.update(sunrise=round(sunrise,2),sunset=round(sunset,2))
        hour=local.hour+local.minute/60
        # Hours still favorable to a new extreme. Warm/cold advection and fronts
        # can still drive a new extreme at night or during the afternoon.
        hours=(times[ix[-1]]+timedelta(hours=1)-now).total_seconds()/3600
        sunlight=max(0,sunset-max(hour,sunrise))
        favorable=max(0,hours-sunlight) if low else sunlight
        uncertainty=min(3.,.75+.12*favorable+.045*hours+.12*abs(env.get('adv') or 0))
        obs_error=.55 if six is not None or env.get('rapid',0)>60 else .85
    peaks = {}
    for model,values in series.items():
        if model in ("HRRR","RRFS"):
            tracks[model]={stamps[i]:values[i] for i in ix}
            values,lags[model]=blend.smooth(model,stamps,values,previous,now)
        if not values or any(values[i] is None or not math.isfinite(values[i]) for i in ix):
            continue
        offset = 0
        if fresh:
            t = obs[-1][0]
            j = max(i for i in ix if times[i]<=t)
            frac = (t-times[j]).total_seconds()/3600
            nxt = values[j+1] if j+1<len(values) else None
            ref = values[j]+frac*((values[j] if nxt is None else nxt)-values[j])
            offset = min(4,max(-4,latest-ref))*.7
        tail = [values[i]+offset*math.exp(-(times[i]-obs[-1][0]).total_seconds()/10800)
                if fresh else values[i] for i in ix if times[i]>=now]
        past = [values[i] for i in ix if times[i]<now]
        # Include the end of the final hour, without counting the next day's first report.
        if low or constrained:
            j=ix[-1]
            if j+1<len(values) and values[j+1] is not None:
                endpoint=values[j]+(values[j+1]-values[j])*59/60
                t=times[j]+timedelta(minutes=59)
                if t>=now:
                    if fresh:
                        endpoint+=offset*math.exp(-(t-obs[-1][0]).total_seconds()/10800)
                    tail.append(endpoint)
        if constrained:
            # Keep each path's future separate from the observed extreme.
            sign=-1 if low else 1
            future=op([latest,*tail])+sign*.2
            remaining.setdefault(model.split('.')[0],[]).append(future)
            peaks[model]=round(op(reported,future),2)
        else:
            peaks[model]=daily_extreme(past,tail,reported,kind)
    if len(peaks)<2:
        raise ValueError("Fewer than two complete models")
    sigma = max(1.15,2.2-.105*max(0,local.hour-9))+(0 if fresh else 1)
    if low:
        sigma=max(1.15,2.2-.105*max(0,local.hour-4))+(0 if fresh else 1)
    if low and fresh and not covered:
        sigma+=1
    groups,weights,training=blend.pool(peaks,city,history,now)
    baseline=[peaks[k] for k in blend.CONTROL if k in peaks]
    centers={k:st.mean(v) for k,v in groups.items()}
    env=dict(env)
    if fresh and 'HRRR' in series:
        v=series['HRRR'][j0:=max(i for i in ix if times[i]<=obs[-1][0])]
        if v!=None:env['error']=round(v-latest,1)
    constraint=None
    if constrained:
        constraint=dict(paths=remaining,observed=reported,err=obs_error,sd=uncertainty)
    return dict(constraint=constraint,env=env,ml=study.get(kind),peaks=centers,groups=groups,weights=weights,training=training,
                tracks=tracks,lags=lags,baseline=baseline,version=2,sigma=sigma,kind=kind,latest=latest,covered=covered,
                **{kind:reported},
                time=obs[-1][0].isoformat() if obs else None,fresh=fresh,
                local=local.isoformat(),station=station,city=city)


def probability(w,a,b):
    def mass(mu):
        cdf = st.NormalDist(mu,w["sigma"]).cdf
        # Allow rounding and differences between station and settlement feeds.
        lower = w["high"]-1.5 if w.get("high") is not None else -math.inf
        upper = w["low"]+1.5 if w.get("low") is not None else math.inf
        return max(0,cdf(min(upper,b+.5))-cdf(max(lower,a-.5)))/(cdf(upper)-cdf(lower))
    if "groups" not in w:
        return st.mean(mass(v) for v in w["peaks"].values())
    c=w.get("constraint")
    if c:
        # Distribution of max/min of a provisional report and a future extreme.
        # Keep a measurement error allowance, even late in the day.
        observed=st.NormalDist(c["observed"],c["err"])
        def outcome(mu):
            future=st.NormalDist(mu+w.get("shift",0),c["sd"])
            def cdf(x):
                u,v=observed.cdf(x),future.cdf(x)
                return u*v if w["kind"]=="high" else 1-(1-u)*(1-v)
            return max(0,cdf(b+.5)-cdf(a-.5))
        components={k:st.mean(outcome(v) for v in c["paths"][k]) for k in w["groups"]}
    else:
        components={k:st.mean(mass(v) for v in vs) for k,vs in w["groups"].items()}
    p=sum(w["weights"][k]*v for k,v in components.items())
    control=st.mean(mass(v) for v in w["baseline"]) if len(w["baseline"])==3 else None
    return p,components,control


def metric_history(archive,kind):
    return {k:d for k,d in archive.items() if d["first"].get("kind","high")==kind}


def scan(city,now,archive,kind,shared,lead,book):
    archive={k:v for k,v in archive.items() if v['first'].get('lead',0)==lead}
    history=metric_history(archive,kind)
    inputs_day=shared.result()
    if lead:
        station,local,stamps,series,times,_,_,_,_=inputs_day
        target=(local+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        ix=[i for i,t in enumerate(times) if t.astimezone(local.tzinfo).date()==target.date()]
        if len(ix)!=round(((target+timedelta(days=1)).timestamp()-target.timestamp())/3600):
            raise ValueError('Incomplete next day')
        inputs_day=station,target,stamps,series,times,ix,[],{},{}
    w=weather(city,now,history,kind,inputs_day)
    w['lead']=lead
    if lead:w['sigma']=3.2
    series=series_id(city,kind)
    event=series+"-"+parse(w["local"]).strftime("%y%b%d").upper()
    data,fetched=book.result()
    ms = [m for m in data["markets"] if m["event_ticker"]==event and m["status"]=="active"]
    validate(ms,w["station"],kind)
    if fetched.astimezone(ZoneInfo("America/"+CITIES[city][-1])).date()+timedelta(days=lead)!=parse(w["local"]).date():
        raise ValueError("Local date changed")
    hourly=parse(w["local"]).hour
    delta=signals.adjust(w["env"],hourly,kind,24-hourly) if w["fresh"] else 0
    adjusted=dict(w,shift=delta,groups={k:[v+delta for v in vals] for k,vals in w["groups"].items()})
    ml=w["ml"]
    if ml:
        l,med,u=ml["q"]
        # Keep station observations as a soft constraint on the historical challenger.
        if w[kind]!=None: med=(max if kind=="high" else min)(med,w[kind])
        machine=dict(peaks={"mos":med},sigma=max(1.2,(u-l)/2.563),**{kind:w[kind]})
    rows = []
    for m in ms:
        if not parse(m["open_time"])<=fetched<parse(m["close_time"]):
            raise ValueError("Market outside trading hours")
        a,b = bounds(m)
        p,components,control = probability(w,a,b)
        ask=float(m.get("yes_ask_dollars") or 0)
        if not 0<=ask<=1:
            raise ValueError("Invalid quote")
        bid,no,nb,ys,ns=[float(m.get(k) or 0) for k in ("yes_bid_dollars","no_ask_dollars","no_bid_dollars","yes_ask_size_fp","yes_bid_size_fp")]
        if not (0<=bid<=ask<=1 and 0<=nb<=no<=1): raise ValueError("Invalid book")
        rows.append(dict(bid=bid,no=no,nb=nb,ys=ys,ns=ns,now=probability(adjusted,a,b)[0],
                         ml=probability(machine,a,b) if ml else None,ticker=m["ticker"],rule=m["rules_primary"],
                         lo=a if math.isfinite(a) else None,hi=b if math.isfinite(b) else None,
                         votes=blend.votes(w,a,b),p=p,components=components,ask=ask))
    if not math.isclose(sum(r["p"] for r in rows),1):
        raise ValueError("Invalid probability mass")
    for k,group in w["groups"].items():
        if sum(r["votes"]["counts"][k] for r in rows)!=len(group) or sum(r["votes"]["sources"][k] for r in rows)!=1:
            raise ValueError("Forecast votes must cover exactly one bin per path and source")
    center=sum(w["weights"][k]*v for k,v in w["peaks"].items())
    thresholds=[[n,round(probability(w,n,math.inf)[0],5)] for n in range(int(center)-7,int(center)+9)]
    if w["constraint"]:
        n=math.floor(w[kind]+.5)
        change=probability(w,n+1,math.inf) if kind=="high" else probability(w,-math.inf,n-1)
        w['env']['change']=round(change[0],5)
    old=archive.get(event+("_next" if lead else ""),{}).get("samples",{})
    for r in rows:
        r["moves"]=[]
        r["updates"]=[]
        for mins,tolerance in [(5,2),(15,4),(60,10)]:
            target=fetched-timedelta(minutes=mins)
            points=[q for q in old.values() if r["ticker"] in q.get("prices",{}) and abs((parse(q["at"])-target).total_seconds())<=60*tolerance]
            if not points:r["moves"].append(None);r["updates"].append(None);continue
            q=min(points,key=lambda q:abs((parse(q["at"])-target).total_seconds()))
            r["updates"].append([q.get("obs")!=w.get("time") and w.get("time")!=None,
                                 q.get("tracks")!=w["tracks"]])
            y,n,p=q["prices"][r["ticker"]]
            r["moves"].append([round(r["ask"]-y,4),round(r["no"]-n,4),round(r["p"]-p,4),round((fetched-parse(q["at"])).total_seconds()/60)])
    return dict(w,thresholds=thresholds,delta=delta,close=min(m["close_time"] for m in ms),
                spread=round(st.pstdev(w["peaks"].values()),2),days=max(w["training"].values(),default=0),event=event,rows=rows,at=fetched.isoformat())


PLACES = dict(NY="New York City’s Central Park", PHIL="Philadelphia International Airport",
              MIA="Miami International Airport", CHI="Chicago Midway Airport",
              DEN="Denver International Airport")


def display(s):
    city, kind = s["city"], s["kind"]
    rows = []
    for r in s["rows"]:
        v = r["votes"]
        votes = [[k, hit, v["counts"][k], len(s["groups"][k]), round(s["weights"][k],6),
                  round(r["components"][k],6)] for k,hit in v["sources"].items()]
        rows.append(dict(**{k:r[k] for k in ("bid","no","nb","ys","ns","now","ml","moves","updates")},lo=r["lo"], hi=r["hi"], ticker=r["ticker"], rule=r["rule"],
                         p=round(r["p"],6), ask=r["ask"], votes=votes,
                         total=v["total"], weighted=round(v["weighted"],6)))
    return dict(kind=kind, city=city, station=s["station"], place=PLACES.get(city,CITIES[city][0]+" ("+s["station"]+")"),
                **{k:s[k] for k in ("lead","thresholds","delta","env","ml","close","spread","days","latest","time")},
                date=parse(s["local"]).strftime("%b %d, %Y"), zone="America/"+CITIES[city][-1],
                forecast=round(sum(s["weights"][k]*v for k,v in s["peaks"].items()),3),
                observed=s[kind], at=s["at"], fresh=s["fresh"] and s["covered"], rows=rows)


def payload(events):
    return dict(at=max(s["at"] for s in events),cities={k:v[0] for k,v in CITIES.items()},events=events)


def main():
    now = datetime.now(timezone.utc)
    STORE.mkdir(exist_ok=True)
    path = STORE/"state.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    state = {k:d for k,d in state.items() if now-parse(d["first"]["at"])<timedelta(days=46)}
    study={}
    pending=[]
    for city,info in CITIES.items():
        path_ml=STORE/("mos"+city+".json")
        if path_ml.exists():
            obj=json.loads(path_ml.read_text())
            if obj.get("date")==str(now.astimezone(ZoneInfo("America/"+info[-1])).date()):
                study[city]=obj["output"]
                continue
        pending.append(city)
    def fit(city):
        try:
            o=signals.train(city,CITIES[city],now,get)
            if not o: return
            (STORE/("mos"+city+".json")).write_text(json.dumps(dict(date=str(now.astimezone(ZoneInfo("America/"+CITIES[city][-1])).date()),output=o)))
            study[city]=o
        except Exception as exc:print("Training deferred",city,str(exc)[:110])
    with ThreadPoolExecutor(4) as workers:
        # Rotate the first station so a single unavailable provider cannot starve later cities.
        pending.sort(key=lambda c:(list(CITIES).index(c)-4*int(now.timestamp()//300))%len(CITIES))
        list(workers.map(fit,pending[:4]))
    now=datetime.now(timezone.utc)
    current = []
    def market(k,c):
        return get(API,series_ticker=series_id(c,k),status='open'),datetime.now(timezone.utc)
    with ThreadPoolExecutor(10) as pool:
        rain_job=pool.submit(rain.collect,CITIES,now,get,API)
        fast=pool.submit(signals.fast_reports,CITIES,now)
        sat={key:pool.submit(signals.satellite,CITIES,now,prod,field)
             for key,prod,field in [("cloud","ACMC","BCM"),("solar","DSRF","DSR")]}
        shared = {c:pool.submit(inputs,c,now,sat,study.get(c,{}),fast) for c in CITIES}
        books={(k,c):pool.submit(market,k,c) for k in ("high","low") for c in CITIES}
        jobs={(k,c,d):pool.submit(scan,c,now,state,k,shared[c],d,books[k,c]) for d in (0,1) for k,c in books}
        for key,job in jobs.items():
            try:
                current.append(job.result())
            except Exception as exc:
                print(f"::warning::Missing {key} market: {exc}")
    if not current:
        raise SystemExit("No verified markets. Retaining previous deployment.")
    # Independently train on public outcomes. Only the current display goes to Pages.
    for s in current:
        first = {k:s[k] for k in ("city","kind","at","weights","lead")}
        first["rows"] = [dict(ticker=r["ticker"],components=r["components"]) for r in s["rows"]]
        d = state.setdefault(s["event"]+("_next" if s["lead"] else ""),dict(first=first,samples={}))
        if "paired" not in d:
            d["paired"] = first
        d["samples"][s["at"]] = dict(at=s["at"],obs=s["time"],tracks=s["tracks"],prices={r["ticker"]:[r["ask"],r["no"],r["p"]] for r in s["rows"]})
    active = {s["event"] for s in current}
    tries=0
    for cache_id,d in state.items():
        event=cache_id.removesuffix("_next")
        d["samples"] = {k:v for k,v in d["samples"].items() if now-parse(k)<timedelta(hours=10)}
        if "settled" in d or event in active or now-parse(d["first"]["at"])>timedelta(days=5):
            continue
        if tries>=10 or now.timestamp()-d.get("checked",0)<3600:continue
        tries+=1
        d["checked"]=now.timestamp()
        try:
            results = {m["ticker"]:m["result"] for m in get(API,event_ticker=event)["markets"]
                       if m["status"]=="finalized"}
            keys = [r["ticker"] for r in d["first"]["rows"]]
            winners = [k for k in keys if results.get(k)=="yes"]
            if len(winners)==1 and all(results.get(k) in ("yes","no") for k in keys):
                d["settled"] = dict(winner=winners[0])
        except (OSError,ValueError,KeyError):
            print("Result pending",event)
    path.write_text(json.dumps(state,allow_nan=False))
    events = [display(s) for s in current]
    try:rain_rows=rain_job.result()
    except Exception as exc:
        print("Rain unavailable",exc)
        rain_rows=[]
    print("Rain",len(rain_rows),"station days",sum(bool(r["quote"]) for r in rain_rows),"contracts")
    (ROOT/"forecast.json").write_text(json.dumps(dict(payload(events),rain=rain_rows),allow_nan=False,ensure_ascii=False))
    print(len(events),"markets,",sum(len(e["rows"]) for e in events),"contracts")


if __name__=="__main__":
    main()
