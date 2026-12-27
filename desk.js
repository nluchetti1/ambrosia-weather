let lead=0, rainOpen=false
const cents=x=>(x*100).toFixed(1)+'¢',signed=x=>(x>0?'+':'')+cents(x), fmt=(x,u='')=>x==null?'—':x+u
let pageNo=0
const percent=x=>x<.005?'<1%':x>.995?'>99%':Math.round(x*100)+'%'
function statusFor(c){
 const {e,r,side,reasons}=c
 const missing=reasons.some(v=>['Old or closed quote','Station gap','No two-sided quote'].includes(v))
 const conflict=reasons.includes('Model disagreement')||reasons.includes('Forecast conflict')
 if(missing)return [reasons.includes('Old or closed quote')?'Price expired':reasons.includes('Station gap')?'Station data incomplete':'Price comparison unavailable',reasons.includes('Old or closed quote')?'This price is old or the market is closed. Check the latest price in your app.':reasons.includes('Station gap')?'The station report is old or part of the day is missing. The forecast could miss the real high or low.':'Kalshi is missing a buy or sell price. The weather forecast is still available.',3]
 if(conflict)return ['Forecast conflict','The forecast disagrees sharply with the market, other models or station readings. A large difference can mean our forecast is wrong.',2]
 if(!reasons.length)return ['Practice signal',side+' passed the research checks. This is a simulation. We haven’t established that it makes money.',0]
 if(e.days<14)return ['Still learning','We have '+e.days+' of 14 days of results needed for this forecast. No practice signal yet.',1]
 if(reasons.includes('Wide spread'))return ['Watchlist','The buying and selling prices are too far apart for a reliable comparison.',1]
 return ['No clear advantage','The difference between the forecast and the price is too small after estimated costs.',1]
}
function better(a,b){
 const rank=c=>statusFor(c)[2]
 return rank(a)-rank(b)||(b.gap??-1)-(a.gap??-1)
}
function modelBreakdown(r){
 const row=(name,w,p)=>'<tr><th scope="row">'+safe(name)+'</th><td>'+pct(w)+'</td><td class="yes">'+pct(p)+'</td><td class="no">'+pct(1-p)+'</td></tr>'
 return '<section style="grid-column:1/-1;min-width:0;margin:6px 0 0;padding:0;background:none;border:0">'+
 '<table style="font-variant-numeric:tabular-nums"><caption style="text-align:left;font-size:16px;font-weight:700">Model probabilities</caption>'+
 '<thead><tr><th>Model</th><th>Weight</th><th class="yes">YES</th><th class="no">NO</th></tr></thead>'+
 '<tbody>'+r.votes.map(([name,,,,w,p])=>row(name,w,p)).join('')+'</tbody>'+
 '<tfoot style="font-weight:700;background:#081923">'+row('Blend',1,r.p)+'</tfoot></table>'+
 '<p>Weight shows how much each model counts. Each estimate allows for forecast error, so a model can give YES a chance even if it predicts a temperature outside the range.</p></section>'
}
function explain(){
 if(!s)return
 const r=s.rows[idx],two=['YES','NO'].map(side=>check(s,r,side)).sort(better)
 const [title,why,rank]=statusFor(two[0])
 $('reason').innerHTML='<strong class="'+['yes','sub','warn','sub'][rank]+'">'+title+'</strong><p>'+why+'</p>'
 const old=age(s.at)>15||Date.parse(s.close)<=Date.now()
 $('probs').innerHTML=two.sort((a,b)=>b.side.localeCompare(a.side)).map(c=>{
  const y=c.side==='YES'
  return '<div class="outcome '+c.side.toLowerCase()+'"><div class="row">'+c.side+'<strong>'+safe(percent(c.p))+'</strong></div><p>Wins at '+words(r)[y?0:1]+'.</p><small>'+(old?'Price expired':c.valid?'Costs '+Number((100*c.a).toFixed(2))+'¢':'Price unavailable')+'</small></div>'
 }).join('')+'<small>YES and NO show our weighted forecast. Kalshi prices are for a $1 payout before fees. Coinbase prices may differ.</small>'+modelBreakdown(r)
}
function scanDesk(){
 if(!data)return
 const list=data.events.filter(e=>e.lead===lead&&e.kind===kind)
 const cards=[]
 for(const e of list)for(const r of e.rows)for(const side of ['YES','NO']){
  if($('which').value!=='Both'&&$('which').value!==side)continue
  const c=check(e,r,side)
  if(c.valid&&(!$('only').checked||!c.reasons.length))cards.push(c)
 }
 // Keep the default list to one representative question per city.
 cards.sort((a,b)=>statusFor(a)[2]-statusFor(b)[2]||
  (!a.reasons.length&&!b.reasons.length?b.gap-a.gap:0)||
  data.cities[a.e.city].localeCompare(data.cities[b.e.city])||b.r.p-a.r.p||b.p-a.p)
 const seen=new Set(),cities=cards.filter(c=>!seen.has(c.e.city)&&seen.add(c.e.city))
 const good=cards.filter(c=>!c.reasons.length)
 $('scanNote').textContent='Daily '+kind+'s · One question per city. Tap a city to see all its ranges.'
 $('board').replaceChildren()
 const pages=Math.ceil(cities.length/5)
 pageNo=Math.max(0,Math.min(pageNo,pages-1))
 $('paging').hidden=pages<2
 $('prev').disabled=pageNo===0
 $('next').disabled=pageNo>=pages-1
 $('page').textContent=(pageNo+1)+' of '+pages
 for(const c of cities.slice(pageNo*5,pageNo*5+5)){
  const {e,r,side,a,p}=c,b=document.createElement('button')
  const [label,why,rank]=statusFor(c)
  b.innerHTML='<span><b>'+safe(data.cities[e.city])+' · '+words(r)[0]+'</b><small>'+label+'</small></span><span class="'+['yes','sub','warn','sub'][rank]+'">'+side+' '+safe(percent(p))+'<small>'+(age(e.at)>15?'Old price':cents(a))+'</small></span>'
  b.onclick=()=>{$('city').value=e.city;show(e.kind);choose(e.rows.indexOf(r));$('side').value=side;$('scanner').open=false;$('filters').scrollIntoView({block:'start'})}
  $('board').append(b)
 }
 if(!cities.length)$('board').textContent='No matching cities. Try showing both sides or clearing the filter.'
 $('watch').textContent=good.length?good.length+' practice signals':'No practice signals'
 if(good.length&&$('bell').checked){
  const key=good[0].r.ticker+good[0].side
  if(window.lastWatch!==key){
   window.lastWatch=key
   if('vibrate' in navigator)navigator.vibrate(120)
   if('Notification' in window&&Notification.permission==='granted')try{new Notification('Ambrosia · paper signal',{body:key})}catch{}
  }
 }
}
function desk(){
 const r=s.rows[idx],a=s.env,m=s.ml,h=kind==='high'
 $('side').value='YES'
 $('cost').value=$('payout').value=$('calc').textContent=''
 $('book').innerHTML=['YES','NO'].map(side=>{
  const c=check(s,r,side)
  return '<div class="quote"><div class="row"><b>'+side+' · '+pct(c.p)+'</b><span>'+(c.valid?signed(c.gap)+' net estimate':'No offer')+'</span></div><p>Bid '+cents(c.b)+' · Ask '+cents(c.a)+' · Size '+c.size+'</p><small class="'+(c.reasons.length?'warn':'yes')+'">'+(c.reasons.length?'NO TRADE · '+c.reasons.join(' · '):'Paper watch only')+'</small></div>'
 }).join('')+'<p>Kalshi snapshot · Closes '+clock(s.close,s.zone)+' · '+Math.max(0,Math.round(-age(s.close)))+' min remaining</p>'
 $('moves').innerHTML='<table><tr><th>Lookback</th><th>YES ask</th><th>NO ask</th><th>Model YES</th></tr>'+r.moves.map((v,i)=>'<tr><td>'+(v?v[3]:[5,15,60][i])+' min</td>'+(v?'<td>'+signed(v[0])+'</td><td>'+signed(v[1])+'</td><td>'+(100*v[2]).toFixed(1)+' pp</td>':'<td colspan="3">No matched snapshot</td>')+'</tr>').join('')+'</table>'
 const latest=r.updates?.find(v=>v)
 if(latest)$('moves').innerHTML+='<p>Since the closest matched snapshot · '+(latest[0]?'New station report':'No new station report')+' · '+(latest[1]?'HRRR or RRFS track changed':'No short-range track change')+'. Coincident changes do not establish a cause.</p>'
 const unit=(k,u='')=>fmt(a[k],u)
 const sun=n=>n==null?'—':Math.floor(n)+':'+String(Math.floor(n*60)%60).padStart(2,'0')
 const fields=[['Sunrise (approx.)',sun(a.sunrise)],['Sunset (approx.)',sun(a.sunset)],['6 h reports',fmt(a['six_'+kind],'°F')],['Latest report',s.latest==null?'—':F(s.latest.toFixed(1))],['1 h change',unit('trend','°F')],['HRRR hour − latest',unit('error','°F')],['Dew point',unit('dew','°F')],['1 h dew change',unit('dewChange','°F')],['Wind from',unit('wind','°')+' / '+unit('speed',' kt')],['1 h wind shift',unit('turn','°')],['3 h advection proxy',unit('adv','°F')],['Surface − 850 hPa',unit('lapse','°C')],['Snow depth',unit('snow',' cm')],['Topsoil moisture',unit('soil','%')],['GOES cloud fraction',unit('cloud','%')],['GOES solar',unit('solar',' W/m²')],['GFS hourly solar',unit('sun',' W/m²')],['Source spread (SD)',s.spread+'°F'],['Nowcast adjustment',s.delta+'°F']]
 $('wx').parentElement.hidden=!!s.lead
 $('wx').innerHTML='<h3>'+safe(a.regime||'Limited station coverage')+'</h3><p>'+(s.time?clock(s.time,s.zone):'No station time')+' · '+a.rapid+' additional 5-minute reports today</p><div class="tiles">'+fields.map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join('')+'</div><p>GOES-19 · Cloud '+(a.cloudAt?clock(a.cloudAt,s.zone):'unavailable')+' · Solar '+(a.solarAt?clock(a.solarAt,s.zone):'unavailable')+'. Satellite estimates cover a 7 × 7 pixel box. Wind shifts and mixing indicators are approximate. A dash means missing data.</p>'
 $('ml').innerHTML='<h3>YES probability for '+words(r)[0]+'</h3><p>Blend '+pct(r.p)+(s.lead?' · Day-ahead model': ' · Nowcast '+pct(r.now)+' · ML '+(r.ml==null?'pending':pct(r.ml)))+'</p>'+(m?'<p>Station model · '+m.n+' daily records · Median '+F(m.q[1])+' · 10th–90th percentile '+F(m.q[0])+' to '+F(m.q[2])+' · 20 analogs '+F(m.analog)+'</p><p>Last 60 held-out days · Mean absolute error '+F(m.mae)+' vs '+F(m.raw)+' for one-day-lag GFS. Mean historical station minus GFS '+F(m.bias)+'. These scores use IEM climate observations, not market settlements. ML probabilities approximate a distribution from the quantiles and preliminary observations.</p>':s.lead?'':'<p>Station training pending or insufficient matched days.</p>')+'<p>'+s.days+' settled days for the best-covered source. Automatic weights begin at seven. The blend remains the reference while challengers are tested.</p>'
 $('ladder').innerHTML='<p>Probability that the final '+kind+(h?' reaches at least':' falls to or below')+' each temperature.</p>'+s.thresholds.map(([n,p],i,arr)=>[n,h?p:1-(arr[i+1]?.[1]??0)]).slice(0,-1).map(([n,p])=>'<div class="lad"><b>'+(h?'≥ ':'≤ ')+F(n)+'</b><div class="meter"><div style="width:'+pct(p)+'"></div></div><span>'+pct(p)+'</span></div>').join('')
}
function calc(){
 const cost=$('cost').valueAsNumber,win=$('payout').valueAsNumber
 const p=$('side').value==='YES'?s.rows[idx].p:1-s.rows[idx].p
 $('calc').textContent=cost>0&&win>cost?'Break-even '+pct(cost/win)+' · Model '+pct(p)+' · Estimated average net $'+(p*win-cost).toFixed(2)+' · Loss if wrong $'+cost.toFixed(2):'Enter total cost and a larger net payout.'
}
for(const id of ['cost','payout','side'])$(id).oninput=calc
$('prev').onclick=()=>{pageNo--;scanDesk()}
$('next').onclick=()=>{pageNo++;scanDesk()}
$('which').onchange=$('only').onchange=()=>{pageNo=0;scanDesk()}
$('bell').onchange=async()=>{if($('bell').checked&&'Notification' in window&&Notification.permission==='default')await Notification.requestPermission();scanDesk()}
setInterval(async()=>{
 try{
  const d=await (await fetch('forecast.json',{cache:'no-store'})).json()
  if(Date.parse(d.at)>Date.parse(data.at)){
   const old=s?.rows[idx].ticker
   const saved=['side','cost','payout','sample'].map(k=>$(k).value)
   data=d;setDates();show(kind)
   const i=s?.rows.findIndex(r=>r.ticker===old)
   if(i>=0){
    choose(i)
    ;['side','cost','payout','sample'].forEach((k,j)=>$(k).value=saved[j])
    test()
    if(saved[1]||saved[2])calc()
   }
  }
  refresh()
 }catch{ $('stamp').textContent='Refresh failed · check quote times';if(data)scanDesk() }
},60000)
function refresh(){
 $('stamp').textContent='Updated '+clock(data.at,'America/New_York')+(age(data.at)>15?' · Stale':'')
 $('stamp').className=age(data.at)>15?'warn':'sub'
 scanDesk()
 if(rainOpen)renderRain()
 if(s)deskStatus()
}
function deskStatus(){
 explain()
 if(age(s.at)>15||Date.parse(s.close)<=Date.now())$('book').innerHTML='<b class="warn">NO TRADE · Stale or closed market</b>'
}
function setDates(){
 for(const [i,key] of ['today','tomorrow'].entries()){
  const active=data.events.find(e=>e.lead===i) || data.rain?.find(e=>e.lead===i)
  $(key).textContent=(i?'Tomorrow':'Today')+(active?(innerWidth<620?'\n':' · ')+new Date(active.date.slice(0,4).match(/^\d{4}$/)?active.date+'T12:00:00':active.date).toLocaleDateString('en-US',{month:'short',day:'numeric'}):'')
  $(key).setAttribute('aria-pressed',lead===i)
 }
 $('rainBtn').setAttribute('aria-pressed',rainOpen)
 $('tempView').hidden=rainOpen
 $('rainView').hidden=!rainOpen
}
function switchDay(d,rainMode){
 lead=d;rainOpen=rainMode
 setDates();show(kind);refresh()
}
$('today').onclick=()=>switchDay(0,rainOpen)
$('tomorrow').onclick=()=>switchDay(1,rainOpen)
$('rainBtn').onclick=()=>{const c=$('city').value;switchDay(lead,!rainOpen);if(rainOpen){$('rainCity').value=c;renderRain()}}
$('back').onclick=()=>switchDay(lead,false)
$('rainCity').onchange=renderRain
function rainChance(e){
 const v=Object.values(e.models)
 return v.length?v.reduce((sum,[hits,n])=>sum+hits/n,0)/v.length:null
}
function renderRain(){
 const rows=(data.rain||[]).filter(e=>e.lead===lead).sort((a,b)=>a.name.localeCompare(b.name))
 const selector=$('rainCity'),start=selector.value||$('city').value
 selector.replaceChildren();$('rainList').replaceChildren()
 const n=rows.filter(e=>e.quote).length
 $('rainCount').textContent=n+' verified Kalshi contracts · '+rows.length+' cities checked'
 if(!rows.length){$('rainAnswer').textContent='Rain feed unavailable for this day.';return}
 for(const e of rows){
  selector.add(new Option(e.name+' · '+e.date+(e.quote?'':' · Forecast only'),e.city))
  const b=document.createElement('button'),p=rainChance(e)
  b.textContent=e.name+' · '+(p==null?'No guidance':pct(p)+' wet')+(e.quote?' · YES '+cents(e.quote.ask)+' / NO '+cents(e.quote.no):' · No quote')
  b.onclick=()=>{selector.value=e.city;renderRain();$('rainAnswer').scrollIntoView()}
  $('rainList').append(b)
 }
 const e=rows.find(e=>e.city===start)||rows.find(e=>e.quote)||rows[0]
 selector.value=e.city
 const q=e.quote,p=rainChance(e)
 const label=v=>v>0&&v<1?cents(v):'Unavailable'
 $('rainAnswer').innerHTML='<div class="k">'+safe(e.station)+' · '+safe(e.date)+'</div><h2>Will '+safe(e.name)+' record more than 0 inches of precipitation?</h2>'+
 (q?'<div class="rule yes"><b>YES wins</b> if the official total is above zero, for example 0.01 inches.</div><div class="rule no"><b>NO wins</b> if the total is zero. A trace or missing daily value counts as zero under these rules.</div><p>Liquid equivalent can include snow. A passing shower elsewhere in town does not count.</p><div class="quote"><b>YES ask '+label(q.ask)+' · NO ask '+label(q.no)+'</b><p>'+clock(q.at,'America/New_York')+' · '+(age(q.at)>15||age(q.close)>=0?'Stale or closed':'Kalshi snapshot')+'</p></div>':'<p class="warn">Forecast only · No verified open contract for this station and date.</p>')+
 '<h3>'+(p==null?'Forecast unavailable':pct(p)+' of paths wet, weighted equally by model')+'</h3>'+
 Object.entries(e.models).map(([k,[hit,count,mean]])=>'<p>'+'<b>'+safe(k)+'</b> · '+pct(hit/count)+' wet · '+hit+' of '+count+' wet · mean '+mean+' in</p>').join('')+
 (q&&p!=null?'<div class="quote"><p>Vote share minus ask · YES '+(q.ask>0&&q.ask<1?signed(p-q.ask):'—')+' · NO '+(q.no>0&&q.no<1?signed(1-p-q.no):'—')+' · Before costs. This is a comparison, not an expected return.</p></div>':'')+
 '<p>Wet means at least 0.01 inches of modeled liquid equivalent for the local day. These are raw ensemble votes, not calibrated odds. Same-day estimates do not include observed gauge totals.</p><p style="color:#8fcaff">Learning mode · We’re checking rain forecasts against results. Rain markets don’t generate practice signals.</p>'+
 (q?'<details><summary>Official contract wording</summary><p>'+safe(q.ticker)+'</p><p>'+safe(q.rule)+'</p><p>'+safe(q.secondary)+'</p></details>':'')
}
