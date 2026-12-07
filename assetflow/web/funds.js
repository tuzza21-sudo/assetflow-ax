const rows = document.querySelector("#fund-rows");
const rowTemplate = document.querySelector("#fund-row-template");

document.querySelector("#fund-add").addEventListener("click", () => {
  const row = rowTemplate.content.cloneNode(true);
  const codes = new Set([...rows.querySelectorAll('[name="account_id"]')].map(input => input.value.toUpperCase()));
  let index = 1;
  while (codes.has(`FUND-${String(index).padStart(3, "0")}`)) index++;
  row.querySelector('[name="account_id"]').value = `FUND-${String(index).padStart(3, "0")}`;
  const nameInput = row.querySelector('[name="name"]');
  rows.append(row);
  nameInput.focus();
});

rows.addEventListener("click", (event) => {
  const remove = event.target.closest("[data-remove-fund]");
  if (!remove) return;
  if (rows.rows.length === 1) {
    rows.rows[0].querySelector("input").focus();
    return;
  }
  remove.closest("tr").remove();
  document.querySelector("#fund-add").focus();
});
