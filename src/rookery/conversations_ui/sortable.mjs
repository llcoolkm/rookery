// Input rows arrive in the view's default order. Stable sort preserves that
// order for equal values and the third click restores it exactly.
const selections = new Map();

export function statusRank(status) {
  return ({waiting:0, busy:1, idle:2, unknown:3, offline:4})[status] ?? 3;
}

function readSelection(id, count) {
  if (selections.has(id)) return selections.get(id);
  try {
    const saved = JSON.parse(localStorage.getItem("rookery.sort." + id));
    if (Number.isInteger(saved?.column) && saved.column >= 0 && saved.column < count &&
        (saved.direction === "ascending" || saved.direction === "descending")) return saved;
  } catch { /* Storage may be unavailable. */ }
  return null;
}

function compare(left, right, direction) {
  // Keep unavailable measurements at the end in both directions.
  if (left == null || right == null) return Number(left == null) - Number(right == null);
  const delta = typeof left === "number" ? left - right :
    left.localeCompare(right, undefined, {numeric:true});
  return direction === "ascending" ? delta : -delta;
}

export function sortableTable(id, headerRow, body) {
  const headers = [...headerRow.children];
  let selected = readSelection(id, headers.length);
  let rows = [];

  function render() {
    headers.forEach((header, i) => header.setAttribute("aria-sort", selected?.column === i ? selected.direction : "none"));
    const ordered = selected ? [...rows].sort((a, b) =>
      compare(a.values[selected.column], b.values[selected.column], selected.direction)) : rows;
    body.replaceChildren(...ordered.map(entry => entry.row));
  }
  headers.forEach((header, column) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "table-sort";
    button.id = "sort-" + id + "-" + column;
    button.textContent = header.textContent;
    const indicator = document.createElement("span");
    indicator.className = "sort-indicator";
    indicator.setAttribute("aria-hidden", "true");
    button.append(indicator);
    header.replaceChildren(button);
    button.addEventListener("click", () => {
      if (selected?.column !== column) selected = {column, direction:"ascending"};
      else if (selected.direction === "ascending") selected = {column, direction:"descending"};
      else selected = null;
      selections.set(id, selected);
      try {
        if (selected) localStorage.setItem("rookery.sort." + id, JSON.stringify(selected));
        else localStorage.removeItem("rookery.sort." + id);
      } catch { /* The in-memory selection lasts for the current page. */ }
      render();
    });
  });
  return entries => {
    rows = entries;
    render();
  };
}
