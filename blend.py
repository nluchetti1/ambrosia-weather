"""Independent station-day probability pools, trained only on finalized events."""
from statistics import mean
from math import isfinite
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

DET = dict(HRRR="ncep_hrrr_conus", RRFS="ncep_rrfs_conus", NBM="ncep_nbm_conus",
           GFS="gfs_global", IFS="ecmwf_ifs", AIFS="ecmwf_aifs025_single",
           ICON="icon_global", GEM="gem_global")
CONTROL = dict(GFS3="gfs_seamless", ICON3="icon_seamless", IFS3="ecmwf_ifs025")
ENS = dict(GEFS="gfs025", EPS="ecmwf_ifs025")
FAMILY = dict(GEFS="GFS", EPS="IFS", AIFS="IFS")


def get_series(get,lat,lon):
    params=dict(latitude=lat,longitude=lon,hourly="temperature_2m",
                temperature_unit="fahrenheit",forecast_days=2,past_days=1)
    def fetch(keys):
        ensemble = len(keys)==1 and next(iter(keys)) in ENS
        url = ("https://ensemble-api.open-meteo.com/v1/ensemble" if ensemble
               else "https://api.open-meteo.com/v1/forecast")
        try:
            h=get(url,models=",".join(keys.values()),**params)["hourly"]
            if ensemble:
                cols=[v for k,v in h.items() if k.startswith("temperature_2m")]
                return {next(iter(keys))+"."+str(i):dict(zip(h["time"],col)) for i,col in enumerate(cols)}
            return {k:dict(zip(h["time"],h.get("temperature_2m_"+v,[]))) for k,v in keys.items()}
        except (ValueError,KeyError,OSError,TypeError) as exc:
            print("Unavailable",list(keys),exc)
            return {}
    with ThreadPoolExecutor(3) as pool:
        groups=[DET,CONTROL]+[{k:v} for k,v in ENS.items()]
        series={k:v for group in pool.map(fetch,groups) for k,v in group.items()}
        if not any(k in series for k in DET):
            for group in pool.map(fetch,[dict(list(DET.items())[:4]),dict(list(DET.items())[4:])]):
                series.update(group)
    stamps=sorted(set().union(*(set(v) for v in series.values())))
    return stamps,{k:[v.get(t) for t in stamps] for k,v in series.items()}


def lagged(city,now,history):
    # Previous distinct forecast snapshots, never identified as distinct model runs.
    previous=[]
    for d in history.values():
        if d["first"]["city"]==city:
            for s in d.get("samples",{}).values():
                if "tracks" in s and timedelta(0)<now-datetime.fromisoformat(s["at"])<=timedelta(hours=10):
                    previous.append(s)
    return sorted(previous,key=lambda s:s["at"],reverse=True)


def smooth(k,stamps,values,previous,now):
    track=dict(zip(stamps,values))
    pool=[track]
    for s in previous:
        candidate=s["tracks"].get(k,{})
        shared=[t for t in stamps if t>=now.strftime("%Y-%m-%dT%H:00") and candidate.get(t)!=None]
        if shared and all(any(candidate[t]!=other.get(t) for t in shared) for other in pool):
            pool.append(candidate)
        if len(pool)>=(4 if k=="HRRR" else 3):
            break
    return [mean(m[t] for m in pool if m.get(t)!=None) if v!=None else None
            for t,v in zip(stamps,values)],len(pool)


def weights(names,city,history,now):
    # One matched first Super Blend vector per resolved station-day.
    losses=defaultdict(list)
    for d in history.values():
        s=d.get("paired")
        if not s or s["city"]!=city or "settled" not in d:
            continue
        if not timedelta(0)<now-datetime.fromisoformat(s["at"])<=timedelta(days=45):
            continue
        winner=d["settled"]["winner"]
        for key in s["weights"]:
            losses[key].append(sum((r["components"][key]-int(r["ticker"]==winner))**2 for r in s["rows"]))
    count=Counter(FAMILY.get(k,k) for k in names)
    raw={}
    for k in names:
        x=losses[k]
        loss=(sum(x)+14*.75)/(len(x)+14) if len(x)>=7 else .75
        raw[k]=1/(loss*count[FAMILY.get(k,k)])
    if len(count)<4:
        raise ValueError("Insufficient independent forecast families")
    return {k:v/sum(raw.values()) for k,v in raw.items()},{k:len(losses[k]) for k in names}


def pool(peaks,city,history,now):
    members=defaultdict(list)
    for k,v in peaks.items():
        if k not in CONTROL and isfinite(v):
            members[k.split(".")[0]].append(v)
    for k in ENS:
        if len(members[k])<10:
            del members[k]
    w,n=weights(members,city,history,now)
    return dict(members),w,n


def votes(w, low, high):
    """Point votes use exactly the same half-degree cuts as the probability model."""
    from decimal import Decimal
    import math
    def yes(v):
        return low-.5 <= v < high+.5

    counts = {k:sum(yes(v) for v in vs) for k,vs in w["groups"].items()}
    # Compare ensemble averages without rounding them to display precision first.
    sources = {k:yes(mean(Decimal(str(v)) for v in vs)) for k,vs in w["groups"].items()}
    paths = sum(map(len,w["groups"].values()))
    weighted = sum(w["weights"][k]*n/len(w["groups"][k]) for k,n in counts.items())
    if not math.isclose(sum(w["weights"].values()),1):
        raise ValueError("Source weights must sum to one")
    return dict(sources=sources,counts=counts,yes=sum(counts.values()),total=paths,
                weighted=min(1.,max(0.,weighted)))
