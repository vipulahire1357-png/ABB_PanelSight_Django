(() => {
  "use strict";
  document.querySelectorAll("[data-auto-submit]").forEach((select) => {
    select.addEventListener("change", () => select.form.requestSubmit());
  });
  const form = document.querySelector("#generate-reference");
  if (!form) return;
  const button = form.querySelector("[data-generate]");
  const acquisition = form.querySelector("[data-acquisition-id]");
  const device = form.querySelector("[name=device]");
  function update() {
    button.disabled = button.dataset.enabled !== "1" || !acquisition.value || !device.value;
  }
  form.addEventListener("panelsight:acquisition", (event) => {
    acquisition.value = event.detail.id || "";
    update();
  });
  device.addEventListener("change", update);
  form.addEventListener("submit", () => { button.disabled = true; });
  update();
})();
