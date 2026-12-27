const age=t=>(Date.now()-Date.parse(t))/60000
const fee=a=>Math.ceil(7*a*(1-a)-1e-8)/100+.01
function check(e,r,side){
 const y=side==='YES',a=y?r.ask:r.no,b=y?r.bid:r.nb,size=y?r.ys:r.ns,p=y?r.p:1-r.p
 const valid=a>0&&a<1&&size>=1, gap=valid?p-a-fee(a):null, reasons=[]
 if(!valid||b<=0||b>=a)reasons.push('No two-sided quote')
 else if(a-b>.05001)reasons.push('Wide spread')
 if(age(e.at)>15||age(e.at)<-1||Date.parse(e.close)<=Date.now())reasons.push('Old or closed quote')
 if(!e.lead&&(!e.fresh||!e.time||age(e.time)>75))reasons.push('Station gap')
 if(e.spread>3||Math.abs(r.now-r.p)>.12||r.ml!=null&&Math.abs(r.ml-r.p)>.25)reasons.push('Model disagreement')
 if(e.days<14)reasons.push('Under 14 verified days')
 if(gap!=null&&gap<.08)reasons.push('Gap below 8¢')
 const crossed=e.observed!=null&&(e.kind==='high'?r.hi!=null&&e.observed>=r.hi+.5:r.lo!=null&&e.observed<r.lo-.5)
 if(Math.abs(p-a)>.35||crossed&&r.p>.15)reasons.push('Forecast conflict')
 return {e,r,side,a,b,size,p,gap,reasons,valid}
}

if(typeof module!=='undefined')module.exports={check}
