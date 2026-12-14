/* Universal AgroERP TMC picker.
 * Server returns only 40 results per request, including name/code matches
 * anywhere in the string. This component never posts or saves plan data.
 */
(() => {
  "use strict";

  const selectors = {
    mode: "[data-picker-mode]",
    query: "[data-picker-query]",
    source: "[data-picker-source]",
    advanced: "[data-picker-advanced]",
    products: "[data-picker-product-filters]",
    seeds: "[data-picker-seed-filters]",
    filter: "[data-picker-filter]",
    results: "[data-picker-results]",
    status: "[data-picker-status]",
    reset: "[data-picker-reset]",
    page: "[data-picker-page]",
    previous: "[data-picker-previous]",
    next: "[data-picker-next]",
  };

  for (const root of document.querySelectorAll("[data-material-picker]")) {
    const el = Object.fromEntries(
      Object.entries(selectors).map(([key, selector]) => [key, root.querySelector(selector)])
    );
    const modeButtons = Array.from(root.querySelectorAll(selectors.mode));
    const filters = Array.from(root.querySelectorAll(selectors.filter));
    let mode = "quick";
    let page = 1;
    let timer;
    let requestId = 0;
    let inFlight = null;

    function visibleSource() {
      return mode === "quick" ? "all" : el.source.value;
    }

    function setMode(nextMode) {
      mode = nextMode;
      el.advanced.hidden = mode !== "filters";
      modeButtons.forEach((button) => {
        const selected = button.dataset.pickerMode === mode;
        button.classList.toggle("btn-primary", selected);
        button.classList.toggle("btn-outline-primary", !selected);
        button.setAttribute("aria-pressed", String(selected));
      });
      refreshSourceVisibility();
      page = 1;
      load();
    }

    function refreshSourceVisibility() {
      const source = visibleSource();
      el.seeds.hidden = source !== "seed";
      el.seeds.classList.toggle("d-none", source !== "seed");
      el.products.hidden = !["product", "fertilizer", "biostimulant"].includes(source);
      el.products.classList.toggle("d-none", !["product", "fertilizer", "biostimulant"].includes(source));
    }

    function isActiveFilter(filter) {
      if (mode !== "filters") return false;
      const source = visibleSource();
      if (filter.closest("[data-picker-seed-filters]")) return source === "seed";
      if (filter.closest("[data-picker-product-filters]")) {
        return ["product", "fertilizer", "biostimulant"].includes(source);
      }
      return true;
    }

    function parameters() {
      const params = new URLSearchParams({
        q: el.query.value.trim(),
        source: visibleSource(),
        page: String(page),
      });
      for (const filter of filters) {
        if (isActiveFilter(filter) && filter.value) {
          params.set(filter.dataset.pickerFilter, filter.value);
        }
      }
      return params;
    }

    function appendCell(row, value, className = "") {
      const cell = document.createElement("td");
      if (className) cell.className = className;
      cell.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
      row.appendChild(cell);
      return cell;
    }

    function message(text) {
      el.results.replaceChildren();
      const row = document.createElement("tr");
      const cell = appendCell(row, text, "text-muted text-center py-3");
      cell.colSpan = 6;
      el.results.appendChild(row);
    }

    function renderItems(result) {
      el.results.replaceChildren();
      for (const material of result.items) {
        const row = document.createElement("tr");
        appendCell(row, material.name, "fw-semibold");
        appendCell(row, ({
        "seed": "Насіння", "product": "Продукти (ЗЗР)",
        "fertilizer": "Добрива", "biostimulant": "Біостимулятори"
      })[material.source] || material.source);
        appendCell(row, material.category_name);
        appendCell(row, material.manufacturer_name);
        appendCell(row, material.unit_name);
        const action = document.createElement("td");
        const choose = document.createElement("button");
        choose.type = "button";
        choose.className = "btn btn-sm btn-outline-primary";
        choose.textContent = material.unit_id === null ? "Немає одиниці" : "Вибрати";
        choose.disabled = material.unit_id === null;
        if (choose.disabled) {
          choose.title = "Заповніть одиницю виміру у вихідному довіднику";
        }
        choose.addEventListener("click", () => {
          // A host plan form must re-resolve material_key on the server at save.
          const detail = {
            material_key: material.material_key,
            source: material.source,
            source_id: material.source_id,
            name: material.name,
            unit_id: material.unit_id,
            unit_name: material.unit_name,
            category_name: material.category_name,
            manufacturer_name: material.manufacturer_name,
          };
          root.dispatchEvent(new CustomEvent("agroerp:material-selected", {
            bubbles: true,
            detail,
          }));
          if (window.bootstrap?.Modal) {
            window.bootstrap.Modal.getOrCreateInstance(root).hide();
          }
        });
        action.appendChild(choose);
        row.appendChild(action);
        el.results.appendChild(row);
      }
      if (!result.items.length) {
        message("За цими умовами ТМЦ не знайдено. Спробуйте змінити запит або фільтри.");
      }
      el.previous.disabled = !result.has_previous;
      el.next.disabled = !result.has_more;
      el.page.textContent = String(result.page);
      el.status.textContent = `Знайдено на сторінці: ${result.items.length}. Сторінка ${result.page}.`;
    }

    function updateOptions(filter, dataset) {
      const selected = filter.value;
      const oldSelected = filter.selectedOptions[0]?.textContent || selected;
      const firstOption = filter.options[0];
      const defaultText = firstOption?.textContent || "Усі";
      const options = [new Option(defaultText, "")];
      let found = false;
      for (const item of dataset.options || []) {
        options.push(new Option(item.label, item.value));
        if (item.value === selected) found = true;
      }
      if (selected && !found) options.push(new Option(oldSelected, selected));
      filter.replaceChildren(...options);
      filter.value = selected;
      if (dataset.truncated) {
        filter.title = "Показано перші 200 варіантів; уточніть пошук для інших";
      } else {
        filter.removeAttribute("title");
      }
    }

    async function readJSON(endpoint, params, signal) {
      const response = await fetch(`${endpoint}?${params}`, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
        cache: "no-store",
        signal,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Помилка пошуку ТМЦ");
      return data;
    }

    async function load({ refreshFacets = true } = {}) {
      clearTimeout(timer);
      const currentRequest = ++requestId;
      // Cancel superseded GETs when filters are changed in quick succession.
      if (inFlight) inFlight.abort();
      const controller = new AbortController();
      inFlight = controller;
      const params = parameters();
      el.status.textContent = "Шукаємо у довідниках…";
      try {
        // Start independent facet and result GETs together, then show the
        // items without holding the table behind an extra roundtrip.
        const facetPromise = mode === "filters" && refreshFacets
          ? readJSON(root.dataset.facetsUrl, params, controller.signal)
              .then(data => ({ data }), error => ({ error }))
          : null;
        const result = await readJSON(root.dataset.searchUrl, params, controller.signal);
        if (currentRequest !== requestId) return;
        renderItems(result);
        if (facetPromise) {
          const facets = await facetPromise;
          if (currentRequest !== requestId) return;
          if (facets.error) throw facets.error;
          for (const filter of filters) {
            if (isActiveFilter(filter)) {
              updateOptions(filter, facets.data.facets[filter.dataset.pickerFacet] || {});
            }
          }
        }
      } catch (error) {
        if (currentRequest !== requestId || error.name === "AbortError") return;
        message(error.message || "Не вдалося отримати матеріали.");
        el.previous.disabled = true;
        el.next.disabled = true;
        el.status.textContent = "Пошук тимчасово недоступний";
      } finally {
        if (inFlight === controller) inFlight = null;
      }
    }

    function scheduleLoad() {
      clearTimeout(timer);
      page = 1;
      timer = setTimeout(load, 320);
    }

    for (const button of modeButtons) {
      button.addEventListener("click", () => setMode(button.dataset.pickerMode));
    }
    el.query.addEventListener("input", scheduleLoad);
    el.source.addEventListener("change", () => {
      // Switching catalog resets incompatible directory filters only.
      for (const filter of filters) {
        if (filter.closest("[data-picker-product-filters]") ||
            filter.closest("[data-picker-seed-filters]")) filter.value = "";
      }
      page = 1;
      refreshSourceVisibility();
      load();
    });
    for (const filter of filters) {
      filter.addEventListener("change", () => {
        if (isActiveFilter(filter)) {
          page = 1;
          load();
        }
      });
    }
    el.reset.addEventListener("click", () => {
      el.query.value = "";
      el.source.value = "all";
      filters.forEach((filter) => { filter.value = ""; });
      page = 1;
      refreshSourceVisibility();
      load();
    });
    el.previous.addEventListener("click", () => {
      if (page > 1) { page -= 1; load({ refreshFacets: false }); }
    });
    el.next.addEventListener("click", () => {
      if (!el.next.disabled) { page += 1; load({ refreshFacets: false }); }
    });
    root.addEventListener("shown.bs.modal", () => {
      el.query.focus();
      load();
    });
    root.addEventListener("hidden.bs.modal", () => {
      // Closed dialogs should not continue processing stale filter requests.
      ++requestId;
      clearTimeout(timer);
      if (inFlight) inFlight.abort();
      inFlight = null;
    });
    // Initial state is a reusable component; opening the modal performs GET.
    refreshSourceVisibility();
  }
})();
