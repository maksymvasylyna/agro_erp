(() => {
  const root = document.getElementById("ready-dashboard");
  if (!root) return;
  const approvedOnly = root.dataset.stage === "approved";
  const keys = ["cluster", "company", "culture"];
  const controls = Object.fromEntries(keys.map(k => [k, document.getElementById("ready-filter-" + k)]));
  const groups = [...root.querySelectorAll("[data-ready-company]")].map(el => ({
    el, fields: JSON.parse(el.dataset.fields).map(f => ({...f, group: el.dataset})),
    rows: [...el.querySelectorAll("[data-ready-row]")]
  }));
  const fields = groups.flatMap(g => g.fields);
  const clusters = [...root.querySelectorAll("[data-ready-cluster]")];
  const all = document.getElementById("ready-select-all");
  const bulk = document.getElementById("ready-bulk");
  const selected = document.getElementById("ready-selected");
  const matches = (f, ks) => ks.every(k => !controls[k].value ||
    (k === "culture" ? f.cultures.some(c => String(c.id) === controls[k].value) : f.group[k] === controls[k].value));
  function options(k, source) {
    const s = controls[k], old = s.value, m = new Map();
    source.forEach(f => {
      if (k === "culture") f.cultures.forEach(c => m.set(String(c.id), c.name));
      else m.set(f.group[k], f.group[k+"Name"]);
    });
    s.replaceChildren(new Option("Усі", ""));
    [...m].sort((a,b) => a[1].localeCompare(b[1],"uk")).forEach(([v,n]) => s.add(new Option(n,v)));
    s.value = m.has(old) ? old : "";
  }
  function progress(el, list) {
    const total = list.length, ready = list.filter(f=>f.state==="ready").length, approved = list.filter(f=>f.state==="approved").length;
    const pct = n => total ? n/total*100 : 0;
    const completed = approvedOnly ? approved : ready+approved;
    el.querySelector("[data-progress-ratio]").textContent = total+" / "+completed;
    el.querySelector("[data-progress-percent]").textContent = pct(completed).toLocaleString("uk-UA",{maximumFractionDigits:1})+"%";
    el.querySelector("[data-progress-ready]").style.width = (approvedOnly ? 0 : pct(ready))+"%";
    el.querySelector("[data-progress-approved]").style.width = pct(approved)+"%";
    el.querySelector("[data-progress-detail]").textContent = approvedOnly ?
      "Затверджені: "+approved+" · Не затверджені: "+(total-approved) :
      "Готові: "+ready+" · Затверджені: "+approved;
    el.querySelector("[data-progress-bar]").setAttribute("aria-label", approvedOnly ?
      "Затверджені "+approved+", всього "+total : "Готові "+ready+", затверджені "+approved+", всього "+total);
  }
  const boxes = () => groups.flatMap(g=>g.rows).map(r=>r.querySelector('input[name="plan_ids"]')).filter(b=>b&&!b.disabled);
  function totals() {
    if (!bulk) return;
    const available = boxes(), n = available.filter(b=>b.checked).length;
    all.disabled = !available.length;
    all.checked = !!available.length && n === available.length;
    all.indeterminate = n > 0 && n < available.length;
    selected.textContent = "Обрано: "+n;
    bulk.querySelectorAll("[data-bulk-action]").forEach(b=>b.disabled=!n);
  }
  function refresh() {
    keys.forEach((k,i)=>options(k,fields.filter(f=>matches(f,keys.slice(0,i)))));
    const visible = fields.filter(f=>matches(f,keys));
    const set = new Set(visible.map(f=>String(f.id)));
    groups.forEach(g=>{
      const list = g.fields.filter(f=>set.has(String(f.id)));
      g.el.classList.toggle("d-none", !list.length);
      progress(g.el,list);
      let n=0;
      g.rows.forEach(r=>{
        r.hidden = !set.has(r.dataset.fieldId);
        if (!r.hidden) n++;
        const b = r.querySelector('input[name="plan_ids"]');
        if (b) { b.disabled=r.hidden; if (r.hidden) b.checked=false; }
      });
      g.el.querySelector("[data-no-ready]").hidden=!!n;
      g.el.querySelector("[data-ready-table]").hidden=!n;
    });
    clusters.forEach(c=>{
      const list = visible.filter(f=>f.group.cluster===c.dataset.cluster);
      const companyCount = new Set(list.map(f=>f.group.company)).size;
      c.classList.toggle("d-none", !list.length);
      c.querySelector("[data-cluster-company-count]").textContent = companyCount;
      progress(c.querySelector("[data-cluster-progress]"),list);
    });
    document.getElementById("ready-empty").hidden=!!visible.length;
    progress(document.getElementById("ready-overall"),visible);
    totals();
  }
  keys.forEach(k=>controls[k].addEventListener("change",refresh));
  if (bulk) {
    boxes().forEach(b=>b.addEventListener("change",totals));
    all.addEventListener("change",()=>{boxes().forEach(b=>b.checked=all.checked);totals();});
    bulk.addEventListener("submit",e=>{
      const n=boxes().filter(b=>b.checked).length;
      const action = e.submitter?.value;
      if (!n ||
          (action==="delete" && !window.confirm("Видалити обрані плани ("+n+") разом із операціями та матеріалами?")) ||
          (action==="unlock" && !window.confirm("Дозволити редагування обраних планів ("+n+")? Вони повернуться до готових."))) e.preventDefault();
    });
  }
  refresh();
})();
