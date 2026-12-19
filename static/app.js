const $=i=>document.getElementById(i);
const el=(t,c,...x)=>{const e=document.createElement(t);if(c)e.className=c;e.append(...x.filter(v=>v!=null));return e};
const svg=(t,a)=>{const e=document.createElementNS("http://www.w3.org/2000/svg",t);for(const k in a)e.setAttribute(k,a[k]);return e};
const usd=(n,d=2)=>(n<0?"−":"")+"$"+Math.abs(n).toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d});
const sign=(n,d=2)=>(n>0?"+":"")+usd(n,d),pct=x=>Math.round(x*100)+"%",cls=n=>n>0?"up":n<0?"down":"";
const NAME={reverse:"Ανάποδα από τα Maths",signal:"Maths (μόνο για σύγκριση)",coin:"Κέρμα",up:"Πάντα Up",down:"Πάντα Down",maths:"Maths",strict:"Strict maths",old:"Παλιά στρατηγική",fade:"Ανάποδα, πρώτη δοκιμή",late:"Maths, 2 δευτερόλεπτα αργά"};
const VERD={running:t=>`Δεν ξέρουμε ακόμα. Κρίνουμε μία φορά, στα ${t.target} στοιχήματα.`,passed:()=>"Πέρασε το τεστ: κερδίζει περισσότερο απ’ όσο εξηγεί η τύχη.",failed:t=>t.broke?"Δεν πέρασε: τελείωσαν τα ψεύτικα λεφτά.":"Δεν πέρασε: δεν αποδείχτηκε κέρδος."};
const bars=(R,M)=>R.map(r=>{const d=el("div","r",el("div","h",el("span","",NAME[r.name]||r.name),el("span",cls(r.avg),r.n?sign(r.avg):"–")));
if(r.lo!=null){const k=v=>50+Math.max(-50,Math.min(50,v/M*50)),i=el("i",r.lo>0?"up":r.hi<0?"down":"");i.style.left=k(r.lo)+"%";i.style.width=Math.max(1,k(r.hi)-k(r.lo))+"%";d.append(el("div","rng",i))}
d.append(el("small","",r.n?`Κέρδισε ${pct(r.wins/r.n)} από ${r.n}, οι τιμές περίμεναν ${pct(r.expected)}. `+(r.lo==null?"Πολύ λίγα για να πούμε κάτι.":`Πιθανό εύρος ${sign(r.lo)} έως ${sign(r.hi)}.`):"Τίποτα ακόμα."));return d});
const most=R=>Math.max(2,...R.flatMap(r=>r.lo==null?[]:[Math.abs(r.lo),Math.abs(r.hi)]));
const nav=document.createElement("nav");nav.setAttribute("aria-label","Σελίδες");
for(const [u,t] of [["/","BTC"],["/details","Τύχη ή όχι"],["/weather","Καιρός"]]){const a=el("a","",t);a.href=u;if(location.pathname==u)a.setAttribute("aria-current","page");nav.append(a)}
document.body.prepend(nav);
async function poll(url,draw,ms){let ok=0;const go=async()=>{try{const r=await fetch(url,{cache:"no-store"});if(!r.ok)throw 0;const d=await r.json();ok=Date.now();$("note").hidden=true;draw(d)}catch(e){if(Date.now()-ok>15000){$("note").hidden=false;$("note").textContent="Δεν απαντάει το bot. Τα νούμερα μπορεί να είναι παλιά."}}};await go();setInterval(go,ms)}
