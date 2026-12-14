const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("static/js/v2_field_selection.js","utf8");
function setup(closed=false,mode="bulk") {
  const element = (extra={}) => ({value:"",checked:false,disabled:false,hidden:false,
    handlers:{},addEventListener(k,f){this.handlers[k]=f;},fire(k){this.handlers[k]?.();},...extra});
  const select=()=>element({replaceChildren(){this.options=[];this.value="";},add(x){this.options.push(x);}});
  const rows=[["1","1","1",10],["1","2","1",20],["1","2","2",30],["2","3","2",40]].map(([cluster,company,culture,area])=>{
    const checkbox=element({disabled:true});
    return {dataset:{cluster,clusterName:"Cluster "+cluster,company,companyName:"Company "+company,culture,cultureName:"Crop "+culture,area},hidden:false,querySelector(){return checkbox;}};
  });
  const groups = ["1","2","3"].map(company => {
    const count = element(), classes = new Set();
    return element({open:false, count, classes,
      classList:{toggle(k,on){if(on)classes.add(k);else classes.delete(k);}},
      querySelectorAll(){return rows.filter(r=>r.dataset.company===company);},
      querySelector(){return count;}});
  });
  const clusters = ["1","2"].map(cluster => {
    const count = element(), classes = new Set();
    return element({open:false,count,classes,
      classList:{toggle(k,on){if(on)classes.add(k);else classes.delete(k);}},
      querySelectorAll(){return rows.filter(r=>r.dataset.cluster===cluster);},
      querySelector(){return count;}});
  });
  const els={"v2-selection":element({dataset:{mode},querySelectorAll(selector){return selector==="[data-company-group]"?groups:selector==="[data-cluster-group]"?clusters:rows;}}),
    "v2-single-empty":element(),"v2-bulk-empty":element(),
    "v2-filter-cluster":select(),"v2-filter-company":select(),"v2-filter-culture":select(),
    "v2-select-all":element(),"v2-selection-total":element(),"v2-selection-hint":element()};
  if(!closed) els["v2-continue"]=element();
  vm.runInNewContext(source,{document:{getElementById:id=>els[id]},Option:function(n,v){this.text=n;this.value=v;}});
  return {rows,els,groups,clusters};
}
let {rows,els}=setup();
const cb=r=>r.querySelector("input");
assert.ok(rows.every(r=>!cb(r).disabled));
assert.equal(els["v2-select-all"].disabled,true);
cb(rows[0]).checked=true;cb(rows[0]).fire("change");
assert.equal(els["v2-filter-culture"].value,"1");
assert.ok(rows[2].hidden&&cb(rows[2]).disabled);
assert.equal(els["v2-continue"].disabled,false);
assert.equal(els["v2-selection-total"].textContent,"1 полів · 10.00 га");
els["v2-select-all"].checked=true;els["v2-select-all"].fire("change");
assert.equal(els["v2-selection-total"].textContent,"2 полів · 30.00 га");
els["v2-filter-culture"].value="";els["v2-filter-culture"].fire("change");
assert.ok(rows.every(r=>!cb(r).disabled&&!cb(r).checked));
assert.equal(els["v2-continue"].disabled,true);
els["v2-filter-company"].value="1";els["v2-filter-company"].fire("change");
assert.equal(els["v2-select-all"].disabled,false);
els["v2-select-all"].checked=true;els["v2-select-all"].fire("change");
assert.equal(els["v2-filter-culture"].value,"1");
assert.equal(els["v2-selection-total"].textContent,"1 полів · 10.00 га");
({rows,els}=setup(true));assert.ok(rows.every(r=>cb(r).disabled));assert.equal(els["v2-select-all"].disabled,true);
const single = setup(false,"single");
assert.ok(single.groups.every(g=>!g.open&&!g.hidden));
assert.equal(single.groups[1].count.textContent,"2 полів");
single.groups[1].open=true;
single.els["v2-filter-culture"].value="1";single.els["v2-filter-culture"].fire("change");
assert.equal(single.groups[1].count.textContent,"1 полів");
assert.equal(single.groups[1].open,true);
assert.ok(single.groups[2].hidden&&single.groups[2].classes.has("d-none"));
single.els["v2-filter-culture"].value="";single.els["v2-filter-culture"].fire("change");
assert.ok(single.groups.every(g=>!g.hidden&&!g.classes.has("d-none")));
assert.equal(single.groups[1].count.textContent,"2 полів");
const bulk = setup();
assert.ok(bulk.groups.every(g=>!g.open&&!g.hidden));
assert.equal(bulk.groups[1].count.textContent,"2 полів");
bulk.groups[0].open=true;
cb(bulk.rows[0]).checked=true;cb(bulk.rows[0]).fire("change");
assert.equal(bulk.els["v2-filter-culture"].value,"1");
assert.ok(bulk.groups[2].hidden&&bulk.groups[2].classes.has("d-none"));
assert.equal(bulk.groups[1].count.textContent,"1 полів");
bulk.els["v2-select-all"].checked=true;bulk.els["v2-select-all"].fire("change");
assert.equal(bulk.els["v2-selection-total"].textContent,"2 полів · 30.00 га");
// A matching enterprise remains selectable even while collapsed.
assert.equal(bulk.groups[1].open,false);
assert.equal(cb(bulk.rows[1]).checked,true);
bulk.groups[0].open=false;bulk.groups[1].open=true;
assert.equal(cb(bulk.rows[0]).checked,true);
bulk.els["v2-filter-culture"].value="";bulk.els["v2-filter-culture"].fire("change");
assert.ok(bulk.groups.every(g=>!g.hidden&&!g.classes.has("d-none")));
assert.ok(bulk.rows.every(r=>!cb(r).checked));
for (const mode of ["single","bulk"]) {
  const s = setup(false,mode);
  assert.ok(s.clusters.every(c=>!c.open&&!c.hidden));
  assert.equal(s.clusters[0].count.textContent,"3 полів · 2 підпр.");
  assert.equal(s.clusters[1].count.textContent,"1 полів · 1 підпр.");
  s.clusters[0].open=true;
  s.els["v2-filter-culture"].value="1";s.els["v2-filter-culture"].fire("change");
  assert.equal(s.clusters[0].count.textContent,"2 полів · 2 підпр.");
  assert.ok(s.clusters[1].hidden&&s.clusters[1].classes.has("d-none"));
  assert.equal(s.clusters[0].open,true);
  s.els["v2-filter-company"].value="2";s.els["v2-filter-company"].fire("change");
  assert.equal(s.clusters[0].count.textContent,"1 полів · 1 підпр.");
  s.els["v2-filter-company"].value="";s.els["v2-filter-company"].fire("change");
  s.els["v2-filter-culture"].value="2";s.els["v2-filter-culture"].fire("change");
  assert.ok(!s.clusters[1].hidden);
  if(mode==="bulk"){
    s.els["v2-select-all"].checked=true;s.els["v2-select-all"].fire("change");
    assert.equal(s.els["v2-selection-total"].textContent,"2 полів · 70.00 га");
    assert.equal(s.clusters[1].open,false);
    assert.ok(cb(s.rows[3]).checked);
  }
}
console.log("PASS: nested collapsed groups, cluster filters, cross-cluster select all, crop, reset and closed-season guard");


// Regression: changing a filter must not query every nested company/cluster
// again or recreate unchanged <select> option DOM on every keystroke.
const fast = setup(false,"single");
for (const g of [...fast.groups, ...fast.clusters]) {
  g.querySelectorAll = () => { throw new Error("Repeated nested DOM scan on filter change"); };
}
const fastCompany = fast.els["v2-filter-company"];
let optionRebuilds = 0;
const originalReplace = fastCompany.replaceChildren.bind(fastCompany);
fastCompany.replaceChildren = (...args) => {
  optionRebuilds++;
  return originalReplace(...args);
};
fast.els["v2-filter-culture"].value = "1";
fast.els["v2-filter-culture"].fire("change");
fast.els["v2-filter-culture"].value = "";
fast.els["v2-filter-culture"].fire("change");
assert.equal(optionRebuilds,0,"Culture changes must preserve unchanged company options");
assert.ok(fast.rows.every(r=>!r.hidden),"Clearing the culture restores all field rows");
