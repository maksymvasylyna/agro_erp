/* Export only expanded material details currently visible in the summary. */
(() => {
  "use strict";
  const link = document.getElementById("v2-summary-export-pdf");
  if (!link) return;
  link.addEventListener("click", () => {
    const url = new URL(link.href, window.location.href);
    const expanded = [...document.querySelectorAll("#v2-summary-table [data-summary-detail]")]
      .filter(row => row.classList.contains("show"))
      .map(row => row.dataset.summaryDetail);
    if (expanded.length) url.searchParams.set("expanded", expanded.join(","));
    else url.searchParams.delete("expanded");
    link.href = url.toString();
  });
})();
