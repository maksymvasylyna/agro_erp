/* Instant, faceted filtering for seed hybrids/varieties; zero network requests. */
(() => {
  "use strict";
  const form = document.getElementById("seeds-filter-form");
  const table = document.querySelector(".erp-reference-page table.erp-reference-table");
  if (!form || !table) return;

  const search = form.elements.namedItem("q");
  const keys = ["crop", "kind", "technology", "manufacturer"];
  const selects = Object.fromEntries(keys.map((key) => [key, form.elements.namedItem(key)]));
  if (!search || keys.some((key) => !selects[key])) return;

  const normalize = (value) => (value || "").normalize("NFKC").toLocaleLowerCase("uk-UA").trim();
  const rows = [...table.querySelectorAll("tbody tr[data-seed-row]")].map((element) => ({
    element,
    search: normalize(element.dataset.search),
    crop: element.dataset.crop,
    kind: element.dataset.kind,
    technology: element.dataset.technology,
    manufacturer: element.dataset.manufacturer,
  }));
  const originals = Object.fromEntries(
    keys.map((key) => [key, [...selects[key].options].map((option) => option.cloneNode(true))]),
  );
  const blank = Object.fromEntries(keys.map((key) => [key, selects[key].options[0].value]));
  const count = document.getElementById("seeds-visible-count");
  const noMatches = document.getElementById("seeds-no-matches");
  const reset = document.getElementById("seeds-reset-filters");

  function render() {
    const q = normalize(search.value);
    const chosen = Object.fromEntries(keys.map((key) => [key, selects[key].value]));
    const matches = (row, except = null) =>
      (!q || row.search.includes(q)) &&
      keys.every((key) =>
        key === except || chosen[key] === blank[key] || row[key] === chosen[key],
      );

    let visible = 0;
    for (const row of rows) {
      const yes = matches(row);
      row.element.classList.toggle("d-none", !yes);
      if (yes) visible += 1;
    }
    if (noMatches) noMatches.classList.toggle("d-none", visible !== 0);
    if (count) count.textContent = `Показано ${visible} із ${rows.length}`;

    // The available values depend on the search + OTHER dropdowns.
    // Keep an already selected value even if the combination yields no rows,
    // otherwise users could not reverse an empty selection.
    for (const key of keys) {
      const available = new Set(rows.filter((row) => matches(row, key)).map((row) => row[key]));
      const options = originals[key]
        .filter((option) =>
          option.value === blank[key] ||
          option.value === chosen[key] ||
          available.has(option.value),
        ).map((option) => option.cloneNode(true));
      selects[key].replaceChildren(...options);
      selects[key].value = chosen[key];
    }
  }

  form.addEventListener("submit", (event) => event.preventDefault());
  search.addEventListener("input", render);
  keys.forEach((key) => selects[key].addEventListener("change", render));
  if (reset) reset.addEventListener("click", (event) => {
    event.preventDefault();
    search.value = "";
    keys.forEach((key) => { selects[key].value = blank[key]; });
    render();
  });
  window.addEventListener("pageshow", render);
  render();
})();
