// Run the same screens as the browser. Only public forecasts and quotes go to Pages.
const fs = require('node:fs')
const {check}=require('./filters.js')
function scan(data){
 const hits=[]
 let contracts=0
 for(const e of data.events){
  let best=null
  for(const r of e.rows){
   contracts++
   for(const side of ['YES','NO']){
    const c=check(e,r,side)
    if(!c.valid||c.reasons.length||!Number.isFinite(c.gap)||!Number.isFinite(e.days)||!Number.isFinite(Date.parse(e.at))||!Number.isFinite(Date.parse(e.close)))continue
    if(c.p<0||c.p>1||!Number.isFinite(c.size)||!Number.isFinite(c.b)||!Number.isFinite(e.spread))continue
    if(!e.lead&&!Number.isFinite(Date.parse(e.time)))continue
    if(best&&best.margin>=c.gap)continue
    best={ticker:r.ticker,side,station:e.station,city:data.cities[e.city],date:e.date,kind:e.kind,
      lowF:r.lo,highF:r.hi,probability:c.p,ask:c.a,margin:c.gap,quoted:e.at,
      expires:new Date(Math.min(Date.parse(e.at)+900000,Date.parse(e.close))).toISOString()}
   }
  }
  if(best)hits.push(best)
 }
 return {generated:new Date().toISOString(),contracts,verifiedDays:Math.max(0,...data.events.map(e=>e.days)),
  rainContracts:(data.rain||[]).filter(x=>x.quote).length,signals:hits.sort((a,b)=>b.margin-a.margin)}
}
if(process.argv.includes('--test')){
 const assert=require('node:assert/strict')
 const now=Date.now()
 const e={lead:0,days:14,at:new Date(now).toISOString(),close:new Date(now+3600000).toISOString(),
  time:new Date(now).toISOString(),fresh:true,spread:1,rows:[{ticker:'example',p:.65,ask:.5,bid:.48,no:.52,nb:.50,ys:1,ns:1,now:.65,ml:null}]}
 const test=x=>scan({events:[{...e,...x}],cities:{}}).signals
 assert.equal(test({})[0].side,'YES')
 for(const x of [{days:13},{fresh:false},{spread:5},{at:new Date(now-910000).toISOString()},{close:e.at}])assert.equal(test(x).length,0)
 e.rows[0].p=e.rows[0].now=.25
 assert.equal(test({})[0].side,'NO')
 e.rows[0].p=e.rows[0].now=.05
 assert.equal(test({}).length,0)
}else{
 const report=scan(JSON.parse(fs.readFileSync('forecast.json','utf8')))
 fs.writeFileSync('signals.json',JSON.stringify(report))
 console.log(report.contracts,'temperature contracts,',report.signals.length,'passing events')
}
