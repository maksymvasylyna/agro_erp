(() => {
  const form = document.getElementById("v2-selection");
  if (!form) return;
  const rows = [...form.querySelectorAll("[data-select-row]")];
  const keys = ["cluster", "company", "culture"];
  const controls = Object.fromEntries(keys.map(k => [k, document.getElementById("v2-filter-" + k)]));
  const bulk = form.dataset.mode === "bulk";
  const all = document.getElementById("v2-select-all");
  const next = document.getElementById("v2-continue");
  const hint = document.getElementById("v2-selection-hint");
  const groups = [...form.querySelectorAll("[data-company-group]")];
  const clusters = [...form.querySelectorAll("[data-cluster-group]")];
  const empty = document.getElementById(bulk ? "v2-bulk-empty" : "v2-single-empty");
  const matches = (r, ks) => ks.every(k => !controls[k].value || r.dataset[k] === controls[k].value);
  const input = r => r.querySelector("input");
  const eligible = () => rows.filter(r => !r.hidden && !input(r).disabled);
  function options(k, source) {
    const s = controls[k], old = s.value;
    const m = new Map(source.map(r => [r.dataset[k], r.dataset[k + "Name"]]));
    s.replaceChildren(new Option("Усі", ""));
    [...m].sort((a,b) => a[1].localeCompare(b[1], "uk")).forEach(([v,n]) => s.add(new Option(n,v)));
    s.value = m.has(old) ? old : "";
  }
  function totals() {
    if (!bulk) return;
    const available = eligible(), selected = available.filter(r => input(r).checked);
    const mixed = new Set(available.map(r => r.dataset.culture)).size > 1;
    document.getElementById("v2-selection-total").textContent =
      selected.length + " полів · " + selected.reduce((s,r) => s + Number(r.dataset.area),0).toFixed(2) + " га";
    all.disabled = !available.length || mixed;
    all.checked = available.length > 0 && selected.length === available.length;
    all.indeterminate = selected.length > 0 && selected.length < available.length;
    if (next) next.disabled = !selected.length;
    if (hint) hint.textContent = !next ? "Сезон закритий." : mixed ?
      "Оберіть будь-яке поле або культуру, щоб активувати масовий вибір." :
      "Можна обрати всі доступні поля цієї культури.";
  }
  function refresh() {
    keys.forEach((k,i) => options(k, rows.filter(r => matches(r, keys.slice(0,i)))));
    rows.forEach(r => {
      r.hidden = !matches(r, keys);
      if (bulk) {
        const i = input(r);
        i.disabled = r.hidden || !next;
        if (i.disabled) i.checked = false;
      }
    });
    groups.forEach(group => {
      const count = [...group.querySelectorAll("[data-select-row]")].filter(r => !r.hidden).length;
      group.hidden = count === 0;
      // Bootstrap .card sets display:flex; explicitly hide filtered groups.
      group.classList.toggle("d-none", count === 0);
      group.querySelector("[data-company-count]").textContent = count + " полів";
    });
    clusters.forEach(cluster => {
      const visible = [...cluster.querySelectorAll("[data-select-row]")].filter(r => !r.hidden);
      const count = new Set(visible.map(r => r.dataset.company)).size;
      cluster.hidden = !visible.length;
      cluster.classList.toggle("d-none", !visible.length);
      cluster.querySelector("[data-cluster-count]").textContent = visible.length + " полів · " + count + " підпр.";
    });
    if (empty) empty.hidden = rows.some(r => !r.hidden);
    totals();
  }
  keys.forEach(k => controls[k].addEventListener("change", () => {
    // Changing filters clears choices that no longer belong to the result.
    // Resetting culture explicitly clears the prior selection to avoid mixing.
    if (bulk && k === "culture") rows.forEach(r => { input(r).checked = false; });
    refresh();
  }));
  if (bulk) {
    all.addEventListener("change", () => {
      const available = eligible();
      if (all.disabled || new Set(available.map(r => r.dataset.culture)).size !== 1) return;
      if (all.checked && !controls.culture.value) {
        controls.culture.value = available[0].dataset.culture;
      }
      available.forEach(r => { input(r).checked = all.checked; });
      refresh();
    });
    rows.forEach(r => input(r).addEventListener("change", () => {
      if (input(r).checked && !controls.culture.value) {
        controls.culture.value = r.dataset.culture;
        refresh();
      } else totals();
    }));
  }
  refresh();
})();
