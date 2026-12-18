(() => {
  try {
    const saved = localStorage.getItem("panelsight-theme");
    if (saved === "dark" || saved === "light") document.documentElement.dataset.theme = saved;
  } catch (_) {
    // Storage may be disabled by the browser.
  }
})();
