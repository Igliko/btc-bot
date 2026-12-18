const $=i=>document.getElementById(i);
const el=(t,c,...x)=>{const e=document.createElement(t);if(c)e.className=c;e.append(...x.filter(v=>v!=null));return e};
const svg=(t,a)=>{const e=document.createElementNS("http://www.w3.org/2000/svg",t);for(const k in a)e.setAttribute(k,a[k]);return e};
const usd=(n,d=2)=>(n<0?"−":"")+"$"+Math.abs(n).toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d});
const sign=(n,d=2)=>(n>0?"+":"")+usd(n,d),pct=x=>Math.round(x*100)+"%",cls=n=>n>0?"up":n<0?"down":"";
const NAME={maths:"Maths",strict:"Strict maths",old:"Παλιά στρατηγική",coin:"Κέρμα",up:"Πάντα Up",down:"Πάντα Down",fade:"Ανάποδα από τα Maths",late:"Maths, 2 δευτερόλεπτα αργά",same:"Maths στους ίδιους γύρους"};
const nav=document.createElement("nav");nav.setAttribute("aria-label","Σελίδες");
for(const [u,t] of [["/","BTC"],["/details","Τύχη ή όχι"],["/weather","Καιρός"]]){const a=el("a","",t);a.href=u;if(location.pathname==u)a.setAttribute("aria-current","page");nav.append(a)}
document.body.prepend(nav);
async function poll(url,draw,ms){let ok=0;const go=async()=>{try{const r=await fetch(url,{cache:"no-store"});if(!r.ok)throw 0;const d=await r.json();ok=Date.now();$("note").hidden=true;draw(d)}catch(e){if(Date.now()-ok>15000){$("note").hidden=false;$("note").textContent="Δεν απαντάει το bot. Τα νούμερα μπορεί να είναι παλιά."}}};await go();setInterval(go,ms)}
