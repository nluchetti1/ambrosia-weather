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
import blend
parse = datetime.fromisoformat


_market_lock = Lock()


def get(url, **params):
    if url != API:
        return _read(url, params, 2)
    # Share a single paced lane across both metrics and all five cities.
    with _market_lock:
        time.sleep(1.1)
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
        return "KXHIGH"+city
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


def inputs(city, now):
    _, station, lat, lon, zone = CITIES[city]
    tz = ZoneInfo("America/"+zone)
    local = now.astimezone(tz)
    stamps,series=blend.get_series(get,lat,lon)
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
                temp=p["temperature"]
                v=temp["value"]
                if (start<=stamp<obs[0][0] and v is not None and -50<v<60
                        and temp["unitCode"].endswith("degC") and temp.get("qualityControl") not in ("X","Q")):
                    obs.append((stamp,v*1.8+32))
            obs.sort()
        except (ValueError,OSError,KeyError,TypeError):
            obs.sort()
    return station,local,stamps,series,times,ix,obs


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
    station,local,stamps,series,times,ix,obs=shared
    previous=blend.lagged(city,now,history)
    tracks,lags={},{}
    low=kind=="low"
    age = (now-obs[-1][0]).total_seconds()/60 if obs else None
    latest = obs[-1][1] if obs else None
    reported = (min if low else max)((v for t,v in obs),default=None)
    fresh = age is not None and age<=95
    coverage=[times[ix[0]],*(t for t,v in obs),now]
    covered=all(b-a<=timedelta(minutes=95) for a,b in zip(coverage,coverage[1:]))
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
        if low:
            j=ix[-1]
            if j+1<len(values) and values[j+1] is not None:
                endpoint=values[j]+(values[j+1]-values[j])*59/60
                t=times[j]+timedelta(minutes=59)
                if t>=now:
                    if fresh:
                        endpoint+=offset*math.exp(-(t-obs[-1][0]).total_seconds()/10800)
                    tail.append(endpoint)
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
    return dict(peaks=centers,groups=groups,weights=weights,training=training,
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
    components={k:st.mean(mass(v) for v in vs) for k,vs in w["groups"].items()}
    p=sum(w["weights"][k]*v for k,v in components.items())
    control=st.mean(mass(v) for v in w["baseline"]) if len(w["baseline"])==3 else None
    return p,components,control


def metric_history(archive,kind):
    return {k:d for k,d in archive.items() if d["first"].get("kind","high")==kind}


def scan(city,now,archive,kind,shared):
    history=metric_history(archive,kind)
    w=weather(city,now,history,kind,shared.result())
    series=series_id(city,kind)
    event=series+"-"+parse(w["local"]).strftime("%y%b%d").upper()
    data=get(API,series_ticker=series,status="open")
    ms = [m for m in data["markets"] if m["event_ticker"]==event and m["status"]=="active"]
    validate(ms,w["station"],kind)
    fetched = datetime.now(timezone.utc)
    rows = []
    for m in ms:
        if not parse(m["open_time"])<=fetched<parse(m["close_time"]):
            raise ValueError("Market outside trading hours")
        a,b = bounds(m)
        p,components,control = probability(w,a,b)
        ask=float(m.get("yes_ask_dollars") or 0)
        if not 0<=ask<=1:
            raise ValueError("Invalid quote")
        rows.append(dict(ticker=m["ticker"],rule=m["rules_primary"],
                         lo=a if math.isfinite(a) else None,hi=b if math.isfinite(b) else None,
                         votes=blend.votes(w,a,b),p=p,components=components,ask=ask))
    if not math.isclose(sum(r["p"] for r in rows),1):
        raise ValueError("Invalid probability mass")
    for k,group in w["groups"].items():
        if sum(r["votes"]["counts"][k] for r in rows)!=len(group) or sum(r["votes"]["sources"][k] for r in rows)!=1:
            raise ValueError("Forecast votes must cover exactly one bin per path and source")
    return dict(w,event=event,rows=rows,at=fetched.isoformat())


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
        rows.append(dict(lo=r["lo"], hi=r["hi"], ticker=r["ticker"], rule=r["rule"],
                         p=round(r["p"],6), ask=r["ask"], votes=votes,
                         total=v["total"], weighted=round(v["weighted"],6)))
    return dict(kind=kind, city=city, station=s["station"], place=PLACES[city],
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
    current = []
    with ThreadPoolExecutor(5) as pool:
        shared = {c:pool.submit(inputs,c,now) for c in CITIES}
        jobs = {(k,c):pool.submit(scan,c,now,state,k,shared[c]) for k in ("high","low") for c in CITIES}
        for key,job in jobs.items():
            try:
                current.append(job.result())
            except Exception as exc:
                print(f"::warning::Missing {key} market: {exc}")
    if not current:
        raise SystemExit("No verified markets. Retaining previous deployment.")
    # Independently train on public outcomes. Only the current display goes to Pages.
    for s in current:
        first = {k:s[k] for k in ("city","kind","at","weights")}
        first["rows"] = [dict(ticker=r["ticker"],components=r["components"]) for r in s["rows"]]
        d = state.setdefault(s["event"],dict(first=first,samples={}))
        if "paired" not in d:
            d["paired"] = first
        d["samples"][s["at"]] = dict(at=s["at"],tracks=s["tracks"])
    active = {s["event"] for s in current}
    for event,d in state.items():
        d["samples"] = {k:v for k,v in d["samples"].items() if now-parse(k)<timedelta(hours=10)}
        if "settled" in d or event in active or now-parse(d["first"]["at"])>timedelta(days=5):
            continue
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
    (ROOT/"forecast.json").write_text(json.dumps(payload(events),allow_nan=False,ensure_ascii=False))
    print(len(events),"markets,",sum(len(e["rows"]) for e in events),"contracts")


if __name__=="__main__":
    main()
