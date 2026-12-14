/* Async race and perceived-latency regression for the TMC modal.
 * No network, no real DOM, no production writes. Run with Node >=20.
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const script = fs.readFileSync("static/js/material_picker.js", "utf8");

function node(extra = {}) {
  return {
    value: "", hidden: false, disabled: false, textContent: "", children: [],
    dataset: {}, handlers: {}, options: [{textContent:"Усі", value:""}],
    classList: {toggle() {}},
    addEventListener(event, callback) {this.handlers[event] = callback;},
    fire(event) {this.handlers[event]?.();},
    replaceChildren(...children) {this.children = children;},
    appendChild(child) {this.children.push(child);},
    setAttribute() {}, removeAttribute() {},
    focus() {}, querySelector() {return null;}, closest() {return null;},
    ...extra,
  };
}
const modeButtons = [
  node({dataset: {pickerMode:"quick"}}),
  node({dataset: {pickerMode:"filters"}}),
];
const q = node();
const source = node({value:"product"});
const filter = node({
  dataset: {pickerFilter:"manufacturer_id",pickerFacet:"manufacturers"},
  selectedOptions: [{textContent:"Усі"}],
  replaceChildren(...args) {this.options=args;this.value="";},
});
const controls = [
  q, source, filter, node(), node(), node(), node(), node(), node(),
  node(), node(), node(), node(),
];
const selectors = {
  "[data-picker-query]":q,
  "[data-picker-source]":source,
  "[data-picker-advanced]":node(),
  "[data-picker-product-filters]":node(),
  "[data-picker-seed-filters]":node(),
  "[data-picker-results]":node(),
  "[data-picker-status]":node(),
  "[data-picker-reset]":node(),
  "[data-picker-page]":node(),
  "[data-picker-previous]":node(),
  "[data-picker-next]":node(),
};
const root = node({
  dataset: {searchUrl:"/materials/api/search",facetsUrl:"/materials/api/facets"},
  querySelector(name) {return selectors[name] || null;},
  querySelectorAll(name) {
    if(name === "[data-picker-mode]") return modeButtons;
    if(name === "[data-picker-filter]") return [filter];
    return [];
  },
  dispatchEvent() {},
});
const calls = [];
function fakeFetch(url, {signal}) {
  const request = {url,signal};
  calls.push(request);
  return new Promise((resolve,reject) => {
    request.resolve = data => resolve({ok:true,json:async()=>data});
    signal.addEventListener("abort",()=>{
      const error = new Error("Aborted");
      error.name="AbortError";
      reject(error);
    });
  });
}
const dom = {
  querySelectorAll(name) {return name === "[data-material-picker]" ? [root]:[];},
  createElement() {return node();},
};
vm.runInNewContext(script, {
  document:dom,fetch:fakeFetch,
  Option:function(text,value){this.textContent=text;this.value=value;},
  URLSearchParams, AbortController,
  setTimeout,clearTimeout,
  window:{bootstrap:null},
  CustomEvent:function(){},
});
const microtasks = async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
(async()=>{
  // Switch to advanced filters: 2 requests must start immediately.
  modeButtons[1].fire("click");
  assert.equal(calls.length,2,"Both endpoints must be requested concurrently");
  const initialSearch=calls.find(x=>x.url.startsWith("/materials/api/search?"));
  const initialFacets=calls.find(x=>x.url.startsWith("/materials/api/facets?"));
  assert.ok(initialSearch && initialFacets);
  initialSearch.resolve({items:[],page:1,page_size:40,has_more:false,has_previous:false});
  await microtasks();
  assert.match(selectors["[data-picker-status]"].textContent,/Знайдено на сторінці/);
  assert.equal(initialFacets.signal.aborted,false,"Facet still pending while results are visible");

  // Switching catalog aborts the previous facet request and starts new GETs.
  source.value="fertilizer";
  source.fire("change");
  assert.ok(initialFacets.signal.aborted,"Stale facet request must be aborted");
  assert.equal(calls.length,4);
  for(const req of calls.slice(2)) {
    if(req.url.startsWith("/materials/api/facets?")) {
      req.resolve({facets:{manufacturers:{options:[],truncated:false}}});
    } else {
      req.resolve({items:[],page:1,page_size:40,has_more:false,has_previous:false});
    }
  }
  await microtasks();
  assert.match(selectors["[data-picker-status]"].textContent,/Сторінка 1/);
  root.fire("hidden.bs.modal");
  assert.ok(true);
  console.log("PASS: concurrent results/facets and stale request cancellation");
})().catch(error=>{console.error(error);process.exitCode=1;});
