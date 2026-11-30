(() => {
 const form=document.getElementById("v2-selection"); if(!form)return;
 const rows=[...form.querySelectorAll("[data-select-row]")];
 const keys=["cluster","company","culture"];
 const controls=Object.fromEntries(keys.map(k=>[k,document.getElementById("v2-filter-"+k)]));
 const bulk=form.dataset.mode==="bulk", all=document.getElementById("v2-select-all"), next=document.getElementById("v2-continue");
 const matches=(r,ks)=>ks.every(k=>!controls[k].value||r.dataset[k]===controls[k].value);
 function options(k,source){const s=controls[k],old=s.value,m=new Map(source.map(r=>[r.dataset[k],r.dataset[k+"Name"]]));s.replaceChildren(new Option("Усі",""));[...m].sort((a,b)=>a[1].localeCompare(b[1],"uk")).forEach(([v,n])=>s.add(new Option(n,v)));s.value=m.has(old)?old:"";}
 function totals(){if(!bulk)return;const eligible=rows.filter(r=>!r.hidden&&!r.querySelector("input").disabled),selected=eligible.filter(r=>r.querySelector("input").checked);document.getElementById("v2-selection-total").textContent=selected.length+" полів · "+selected.reduce((s,r)=>s+Number(r.dataset.area),0).toFixed(2)+" га";all.disabled=!eligible.length;all.checked=eligible.length>0&&selected.length===eligible.length;all.indeterminate=selected.length>0&&selected.length<eligible.length;if(next)next.disabled=!selected.length;}
 function refresh(){keys.forEach((k,i)=>options(k,rows.filter(r=>matches(r,keys.slice(0,i)))));rows.forEach(r=>{r.hidden=!matches(r,keys);if(bulk){const input=r.querySelector("input");input.disabled=r.hidden||!controls.culture.value||!next;if(input.disabled)input.checked=false;}});totals();}
 keys.forEach(k=>controls[k].addEventListener("change",refresh));if(bulk){all.addEventListener("change",()=>{rows.forEach(r=>{const i=r.querySelector("input");if(!i.disabled)i.checked=all.checked;});totals();});rows.forEach(r=>r.querySelector("input").addEventListener("change",totals));}refresh();
})();
