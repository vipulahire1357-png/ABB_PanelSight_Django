(() => {
  const root = document.documentElement;
  document.querySelectorAll(".theme-toggle").forEach((button) => {
    const update = () => button.setAttribute("aria-pressed", String(root.dataset.theme === "dark"));
    update();
    button.addEventListener("click", () => {
      root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
      try { localStorage.setItem("panelsight-theme", root.dataset.theme); } catch (_) {}
      update();
    });
  });

  const sidebar = document.querySelector(".sidebar");
  const toggle = document.querySelector(".mobile-toggle");
  const scrim = document.querySelector(".sidebar-scrim");
  const setMenu = (open) => {
    if (!sidebar || !toggle || !scrim) return;
    sidebar.classList.toggle("open", open);
    toggle.setAttribute("aria-expanded", String(open));
    scrim.hidden = !open;
    if (open) sidebar.querySelector(".nav-link")?.focus();
  };
  toggle?.addEventListener("click", () => setMenu(!sidebar.classList.contains("open")));
  scrim?.addEventListener("click", () => {
    setMenu(false);
    toggle?.focus();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sidebar?.classList.contains("open")) {
      setMenu(false);
      toggle?.focus();
    }
  });
  window.matchMedia("(min-width: 901px)").addEventListener("change", (event) => {
    if (event.matches) setMenu(false);
  });

  const dialog = document.querySelector("#confirm-dialog");
  let pending = null;
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.confirmed === "yes" || !dialog?.showModal) return;
      event.preventDefault();
      pending = form;
      dialog.querySelector("[data-confirm-message]").textContent = form.dataset.confirm;
      dialog.showModal();
    });
  });
  dialog?.querySelector("[data-cancel]").addEventListener("click", () => dialog.close());
  dialog?.querySelector("[data-confirm-action]").addEventListener("click", () => {
    const form = pending;
    dialog.close();
    if (form) {
      form.dataset.confirmed = "yes";
      form.requestSubmit();
    }
  });
  dialog?.addEventListener("close", () => { pending = null; });
  document.querySelectorAll("form[data-loading]").forEach((form) => {
    const label = form.querySelector("[data-button-label]");
    if (label) form.dataset.originalLabel = label.textContent;
    form.addEventListener("submit", (event) => {
      if (event.defaultPrevented) return;
      const button = form.querySelector("button[type=submit]");
      if (!button) return;
      button.disabled = true;
      button.querySelector(".spinner")?.removeAttribute("hidden");
      if (label) label.textContent = form.dataset.loadingLabel || "Loading…";
    });
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-loading] button[type=submit]").forEach((button) => {
      button.disabled = false;
      button.querySelector(".spinner")?.setAttribute("hidden", "");
      const label = button.querySelector("[data-button-label]");
      if (label) label.textContent = button.form.dataset.originalLabel || "Submit";
    });
  });
  document.querySelectorAll("[data-dismiss-toast]").forEach((button) => {
    button.addEventListener("click", () => button.closest(".toast")?.remove());
  });
})();
