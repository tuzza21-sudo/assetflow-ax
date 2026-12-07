const instrumentRows = document.querySelector("#instrument-rows");
const rowExample = document.querySelector("#instrument-template");
const saveButton = document.querySelector("#portfolio-save");

function updateWeights() {
  let total = 0;
  for (const row of instrumentRows.rows) {
    const enabled = row.querySelector('[name="enabled"]').value === "1";
    const weight = row.querySelector('[name="weight_pct"]');
    weight.readOnly = !enabled;
    row.classList.toggle("excluded-position", !enabled);
    row.querySelector("[data-exclude]").textContent = enabled ? "제외" : "복원";
    if (enabled) total += Number(weight.value || "0");
  }
  const over = total > 100 + 1e-9;
  document.querySelector("#portfolio-invested").textContent = total.toFixed(2) + "%";
  document.querySelector("#portfolio-cash").textContent = over ? "100% 초과" : Math.max(0, 100 - total).toFixed(2) + "%";
  saveButton.disabled = over || !instrumentRows.rows.length;
}

function changeState(row, enabled) {
  const state = row.querySelector('[name="enabled"]');
  const weight = row.querySelector('[name="weight_pct"]');
  if (!enabled) {
    if (weight.value !== "0") row.dataset.previousWeight = weight.value;
    weight.value = "0";
  } else if (row.dataset.previousWeight) {
    weight.value = row.dataset.previousWeight;
  }
  state.value = enabled ? "1" : "0";
  updateWeights();
}

document.querySelector("#instrument-add").addEventListener("click", () => {
  const fragment = rowExample.content.cloneNode(true);
  const first = fragment.querySelector("input");
  instrumentRows.append(fragment);
  first.focus();
  updateWeights();
});

instrumentRows.addEventListener("input", (event) => {
  if (event.target.name === "weight_pct") updateWeights();
});
instrumentRows.addEventListener("change", (event) => {
  if (event.target.name === "enabled") changeState(event.target.closest("tr"), event.target.value === "1");
});
instrumentRows.addEventListener("click", (event) => {
  const button = event.target.closest("[data-exclude]");
  if (!button) return;
  const row = button.closest("tr");
  if (row.dataset.new === "1") {
    row.remove();
    updateWeights();
    return;
  }
  changeState(row, row.querySelector('[name="enabled"]').value !== "1");
});

updateWeights();
