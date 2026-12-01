const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("static/js/v2_ready_dashboard.js", "utf8");
function setup(stage) {
  const el = (extra={}) => {
    const classes = new Set(), handlers = {};
    return {value:"",hidden:false,open:false,checked:false,disabled:false,style:{},
      classList:{toggle(k,on){if(on)classes.add(k);else classes.delete(k);},contains:k=>classes.has(k)},
      addEventListener(k,f){handlers[k]=f;},fire(k){handlers[k]?.();},setAttribute(){},...extra};
  };
  const progress = () => {
    const nodes = Object.fromEntries(["ratio","percent","ready","approved","detail","bar"].map(k=>["[data-progress-"+k+"]",el()]));
    return el({querySelector:s=>nodes[s]});
  };
  const select = () => el({replaceChildren(){this.options=[];this.value="";},add(x){this.options.push(x);}});
  const makeGroup = (cluster, company, fields) => {
    const rows = fields.filter(f=>f.state===stage).map(f=>{
      const checkbox=el();
      return el({dataset:{fieldId:String(f.id)},checkbox,querySelector:()=>checkbox});
    });
    const p=progress(), empty=el(), table=el();
    return el({dataset:{cluster,company,clusterName:"Cluster "+cluster,companyName:"Company "+company,fields:JSON.stringify(fields)},rows,
      querySelectorAll:()=>rows,querySelector:s=>s==="[data-no-ready]"?empty:s==="[data-ready-table]"?table:p.querySelector(s)});
  };
  const f = (id,state,crop) => ({id,state,cultures:[{id:crop,name:"Crop "+crop}]});
  const groups=[makeGroup("1","1",[f(1,"ready",1),f(2,"approved",2)]),
    makeGroup("1","2",[f(3,"approved",1)]),makeGroup("2","3",[f(4,"none",2),f(5,"ready",2)])];
  const clusters=["1","2"].map(cluster=>{
    const p=progress(), count=el();
    return el({dataset:{cluster},p,count,querySelector:s=>s==="[data-cluster-progress]"?p:count});
  });
  const buttons=[el()], bulk=el({querySelectorAll:()=>buttons});
  const els={"ready-dashboard":el({dataset:{stage},querySelectorAll:s=>s==="[data-ready-company]"?groups:clusters}),
    "ready-filter-cluster":select(),"ready-filter-company":select(),"ready-filter-culture":select(),
    "ready-overall":progress(),"ready-empty":el(),"ready-select-all":el(),"ready-bulk":bulk,"ready-selected":el()};
  vm.runInNewContext(source,{document:{getElementById:id=>els[id]},Option:function(n,v){this.text=n;this.value=v;}});
  return {els,groups,clusters};
}
const ratio = c=>c.p.querySelector("[data-progress-ratio]").textContent;
for(const stage of ["ready","approved"]){
  const {els,groups,clusters}=setup(stage);
  assert.ok(clusters.every(c=>!c.open));
  assert.ok(groups.every(g=>!g.open));
  assert.equal(ratio(clusters[0]),stage==="ready"?"3 / 3":"3 / 2");
  assert.equal(ratio(clusters[1]),stage==="ready"?"2 / 1":"2 / 0");
  assert.equal(clusters[0].count.textContent,2);
  els["ready-select-all"].checked=true;els["ready-select-all"].fire("change");
  assert.equal(els["ready-selected"].textContent,"Обрано: 2");
  clusters[0].open=true;groups[0].open=true;
  els["ready-filter-culture"].value="1";els["ready-filter-culture"].fire("change");
  assert.equal(ratio(clusters[0]),stage==="ready"?"2 / 2":"2 / 1");
  assert.ok(clusters[1].classList.contains("d-none"));
  assert.equal(els["ready-selected"].textContent,"Обрано: 1");
  assert.ok(clusters[0].open&&groups[0].open);
  els["ready-filter-company"].value="2";els["ready-filter-company"].fire("change");
  assert.equal(clusters[0].count.textContent,1);
  assert.equal(ratio(clusters[0]),"1 / 1");
  els["ready-filter-company"].value="";els["ready-filter-company"].fire("change");
  els["ready-filter-culture"].value="";els["ready-filter-culture"].fire("change");
  assert.ok(!clusters[1].classList.contains("d-none"));
  assert.equal(clusters[0].count.textContent,2);
}
console.log("PASS: nested collapse, cluster totals, filters and bulk selections for both V2 statuses");
