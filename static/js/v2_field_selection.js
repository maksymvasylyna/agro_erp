/* AnnA V2 field filters: linear-time refresh with cached DOM references.
 * No network requests when changing cluster/company/culture.
 * Keep existing selection, grouping, nested <details> and bulk rules.
 */
(() => {
  "use strict";

  const form = document.getElementById("v2-selection");
  if (!form) return;

  const keys = ["cluster", "company", "culture"];
  const controls = Object.fromEntries(
    keys.map(key => [key, document.getElementById("v2-filter-" + key)])
  );
  const bulk = form.dataset.mode === "bulk";
  const all = document.getElementById("v2-select-all");
  const next = document.getElementById("v2-continue");
  const hint = document.getElementById("v2-selection-hint");
  const empty = document.getElementById(bulk ? "v2-bulk-empty" : "v2-single-empty");

  // Cache element references and row metadata once. Avoid querySelectorAll
  // inside every filter change (hundreds of fields and nested groups).
  const items = [...form.querySelectorAll("[data-select-row]")].map(row => ({
    row, data: row.dataset, input: row.querySelector("input"),
  }));
  const rows = items.map(item => item.row);
  const groups = [...form.querySelectorAll("[data-company-group]")].map(el => ({
    el, members: [...el.querySelectorAll("[data-select-row]")],
    count: el.querySelector("[data-company-count]"),
  }));
  const clusters = [...form.querySelectorAll("[data-cluster-group]")].map(el => ({
    el, members: [...el.querySelectorAll("[data-select-row]")],
    count: el.querySelector("[data-cluster-count]"),
  }));
  const inputs = new Map(items.map(item => [item.row, item.input]));
  const optionSignatures = {};

  function setText(el, value) {
    if (el && el.textContent !== value) el.textContent = value;
  }

  function setGroupVisible(group, visible) {
    if (group.el.hidden === visible) {
      group.el.hidden = !visible;
      group.el.classList.toggle("d-none", !visible);
    }
  }

  function matches(item, activeKeys) {
    return activeKeys.every(k => !controls[k].value ||
      item.data[k] === controls[k].value);
  }

  function options(key, source) {
    const control = controls[key];
    const oldValue = control.value;
    const map = new Map(source.map(item =>
      [item.data[key], item.data[key + "Name"]]
    ));
    const sorted = [...map].sort((a, b) => a[1].localeCompare(b[1], "uk"));
    const signature = JSON.stringify(sorted);

    // Most changes affect only a subset of facets. Do not rebuild unchanged
    // <select> elements: it causes noticeable freezes on mobile Safari.
    if (optionSignatures[key] !== signature) {
      control.replaceChildren(new Option("Усі", ""));
      for (const [value, name] of sorted) control.add(new Option(name, value));
      optionSignatures[key] = signature;
    }
    const nextValue = map.has(oldValue) ? oldValue : "";
    if (control.value !== nextValue) control.value = nextValue;
  }

  function eligible() {
    return items.filter(item => !item.row.hidden && !item.input.disabled);
  }

  function totals() {
    if (!bulk) return;
    const available = eligible();
    let count = 0, totalArea = 0;
    const cultures = new Set();
    for (const item of available) {
      cultures.add(item.data.culture);
      if (item.input.checked) {
        count++;
        totalArea += Number(item.data.area);
      }
    }
    const mixed = cultures.size > 1;
    setText(document.getElementById("v2-selection-total"),
      count + " полів · " + totalArea.toFixed(2) + " га");
    all.disabled = !available.length || mixed;
    all.checked = available.length > 0 && count === available.length;
    all.indeterminate = count > 0 && count < available.length;
    if (next) next.disabled = !count;
    setText(hint, !next ? "Сезон закритий." : mixed ?
      "Оберіть будь-яке поле або культуру, щоб активувати масовий вибір." :
      "Можна обрати всі доступні поля цієї культури.");
  }

  function refresh() {
    // Cascading facets: cluster -> company -> culture. A cleared parent
    // invalidates only selections absent from the new subset.
    let prefix = items;
    for (const key of keys) {
      options(key, prefix);
      prefix = prefix.filter(item => !controls[key].value ||
        item.data[key] === controls[key].value);
    }

    let visible = 0;
    for (const item of items) {
      const hidden = !matches(item, keys);
      if (item.row.hidden !== hidden) item.row.hidden = hidden;
      if (!hidden) visible++;
      if (bulk) {
        const disabled = hidden || !next;
        if (item.input.disabled !== disabled) item.input.disabled = disabled;
        if (disabled && item.input.checked) item.input.checked = false;
      }
    }

    // Members for each group are collected once at startup. Never run DOM
    // selector queries for every company/cluster on every filter change.
    for (const group of groups) {
      let count = 0;
      for (const row of group.members) if (!row.hidden) count++;
      setGroupVisible(group, count > 0);
      setText(group.count, count + " полів");
    }
    for (const cluster of clusters) {
      let count = 0;
      const companies = new Set();
      for (const row of cluster.members) {
        if (!row.hidden) {
          count++;
          companies.add(row.dataset.company);
        }
      }
      setGroupVisible(cluster, count > 0);
      setText(cluster.count, count + " полів · " + companies.size + " підпр.");
    }
    if (empty && empty.hidden !== (visible > 0)) empty.hidden = visible > 0;
    totals();
  }

  for (const key of keys) {
    controls[key].addEventListener("change", () => {
      if (bulk && key === "culture") {
        for (const item of items) {
          if (item.input.checked) item.input.checked = false;
        }
      }
      refresh();
    });
  }

  if (bulk) {
    all.addEventListener("change", () => {
      const available = eligible();
      if (all.disabled ||
          new Set(available.map(item => item.data.culture)).size !== 1) return;
      if (all.checked && !controls.culture.value) {
        controls.culture.value = available[0].data.culture;
      }
      for (const item of available) item.input.checked = all.checked;
      refresh();
    });
    for (const item of items) {
      item.input.addEventListener("change", () => {
        if (item.input.checked && !controls.culture.value) {
          controls.culture.value = item.data.culture;
          refresh();
        } else {
          totals();
        }
      });
    }
  }
  refresh();
})();
