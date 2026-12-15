/* AgroERP V2 demo editor: operations own their materials and execution order.
 * Client math is an indication only; server validates every source, unit and
 * recomputes Decimal quantities from FieldSeason.area before transaction commit.
 */
(() => {
  "use strict";

  const form = document.getElementById("v2-plan-form");
  if (!form) return;

  const operations = document.getElementById("v2-operations");
  const opTemplate = document.getElementById("v2-operation-template");
  const materialTemplate = document.getElementById("v2-material-template");
  const error = document.getElementById("v2-form-error");
  const payloadField = document.getElementById("v2-plan-payload");
  const saveButton = document.getElementById("v2-save-plan");
  const area = Number(String(form.dataset.fieldArea || "0").replace(",", "."));
  const bulk = form.dataset.bulk === "true";
  let activeOperation = null;

  function showError(text) {
    error.textContent = text;
    error.hidden = !text;
  }

  function allOperations() {
    return Array.from(operations.querySelectorAll(":scope > [data-v2-operation]"));
  }

  function updateOperations() {
    const rows = allOperations();
    rows.forEach((op, index) => {
      op.querySelector("[data-operation-number]").textContent =
        `Операція №${index + 1}`;
      op.querySelector("[data-move-up]").disabled = index === 0;
      op.querySelector("[data-move-down]").disabled = index === rows.length - 1;
      updateEmpty(op);
    });
  }

  function updateEmpty(op) {
    const empty = op.querySelector("[data-operation-empty]");
    empty.hidden = op.querySelectorAll("[data-v2-material]").length > 0;
  }

  function calculate(row) {
    const input = row.querySelector("[data-material-rate]");
    const rate = Number(input.dataset.exactRate || input.value);
    const total = row.querySelector("[data-material-quantity]");
    const areaInput = row.querySelector("[data-material-area]");
    const hectares = areaInput ? Number(areaInput.value) : area;
    total.textContent = Number.isFinite(rate) && rate > 0 &&
      rate <= 1000000 && Number.isFinite(hectares) && hectares > 0 &&
      (!areaInput || hectares <= area)
      ? (Math.round((rate * hectares + Number.EPSILON) * 100) / 100).toFixed(2)
      : "—";
  }

  function addMaterial(operation, material) {
    if (!material?.material_key ||
        !/^(product|seed|fertilizer|biostimulant):[1-9][0-9]*$/.test(material.material_key)) {
      showError("Не вдалося визначити ТМЦ із довідника.");
      return;
    }
    if (!material.unit_id || !material.unit_name) {
      showError("Для цієї ТМЦ необхідно заповнити одиницю виміру в довіднику.");
      return;
    }
    const rows = operation.querySelectorAll("[data-v2-material]");
    if (rows.length >= 200) {
      showError("Для однієї операції допускається не більше 200 ТМЦ.");
      return;
    }
    const row = materialTemplate.content.firstElementChild.cloneNode(true);
    row.dataset.materialKey = material.material_key;
    if (material.id) row.dataset.materialId = String(material.id);
    row.querySelector("[data-material-name]").textContent = material.name || material.material_key;
    row.querySelector("[data-material-manufacturer]").textContent = material.manufacturer_name || "—";
    row.querySelector("[data-material-category]").textContent = material.category_name || "—";
    row.querySelector("[data-material-unit]").textContent = material.unit_name;
    const rate = row.querySelector("[data-material-rate]");
    if (material.rate !== null && material.rate !== undefined) {
      rate.value = Number(material.rate).toFixed(2);
      // Preserve exact saved rate unless the user edits the input.
      rate.dataset.exactRate = String(material.rate);
    }
    rate.addEventListener("input", () => { delete rate.dataset.exactRate; calculate(row); });
    const areaInput = row.querySelector("[data-material-area]");
    if (areaInput) {
      areaInput.value = material.application_area !== undefined && material.application_area !== null
        ? String(material.application_area) : String(area);
      areaInput.addEventListener("input", () => calculate(row));
    }
    row.querySelector("[data-remove-material]").addEventListener("click", () => {
      row.remove();
      updateEmpty(operation);
    });
    operation.querySelector("[data-operation-materials]").appendChild(row);
    calculate(row);
    updateEmpty(operation);
    showError("");
  }

  function addOperation(initial = null) {
    if (allOperations().length >= 300) {
      showError("Максимум 300 технологічних операцій у плані.");
      return;
    }
    const op = opTemplate.content.firstElementChild.cloneNode(true);
    if (initial?.id) op.dataset.operationId = String(initial.id);
    if (initial?.treatment_type_id) {
      op.querySelector("[data-operation-type]").value = String(initial.treatment_type_id);
    }
    op.querySelector("[data-remove-operation]").addEventListener("click", () => {
      if (activeOperation === op) activeOperation = null;
      op.remove();
      updateOperations();
    });
    op.querySelector("[data-move-up]").addEventListener("click", () => {
      const previous = op.previousElementSibling;
      if (previous) operations.insertBefore(op, previous);
      updateOperations();
    });
    op.querySelector("[data-move-down]").addEventListener("click", () => {
      const next = op.nextElementSibling;
      if (next) operations.insertBefore(next, op);
      updateOperations();
    });
    op.querySelector("[data-add-material]").addEventListener("click", () => {
      activeOperation = op;
    });
    operations.appendChild(op);
    (initial?.materials || []).forEach(material => addMaterial(op, material));
    updateOperations();
    showError("");
  }

  document.getElementById("v2-add-operation").addEventListener("click", () => {
    addOperation();
  });

  document.addEventListener("agroerp:material-selected", event => {
    if (!activeOperation || !activeOperation.isConnected) return;
    addMaterial(activeOperation, event.detail);
  });

  function collect() {
    return allOperations().map(op => ({
      ...(op.dataset.operationId ? {id: Number(op.dataset.operationId)} : {}),
      treatment_type_id: Number(op.querySelector("[data-operation-type]").value),
      materials: Array.from(op.querySelectorAll("[data-v2-material]")).map(row => ({
        ...(row.dataset.materialId ? {id: Number(row.dataset.materialId)} : {}),
        material_key: row.dataset.materialKey,
        rate: row.querySelector("[data-material-rate]").dataset.exactRate || row.querySelector("[data-material-rate]").value,
        ...(!bulk ? {application_area: row.querySelector("[data-material-area]").value} : {}),
      })),
    }));
  }

  form.addEventListener("submit", event => {
    showError("");
    const rows = allOperations();
    if (!rows.length) {
      showError("Додайте хоча б одну технологічну операцію.");
      event.preventDefault();
      return;
    }
    if (!form.reportValidity()) {
      showError("Перевірте вид обробітку, норму та площу застосування ТМЦ.");
      event.preventDefault();
      return;
    }
    payloadField.value = JSON.stringify(collect());
    saveButton.disabled = true;
  });

  try {
    const data = JSON.parse(document.getElementById("v2-initial-payload").textContent);
    if (!Array.isArray(data)) throw new Error("Invalid initial operations");
    data.forEach(operation => addOperation(operation));
  } catch {
    showError("Не вдалося відновити операції, оновіть сторінку.");
  }
  updateOperations();
})();
