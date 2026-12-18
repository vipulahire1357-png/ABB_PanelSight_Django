(() => {
  "use strict";

  function message(text, error = false) {
    const box = document.querySelector("[data-panel-message]");
    if (!box) return;
    box.textContent = text;
    box.classList.toggle("notice", error);
    box.hidden = !text;
  }

  async function post(url, payload) {
    const token = document.querySelector("[name=csrfmiddlewaretoken]").value;
    const response = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": token },
      body: JSON.stringify(payload),
    });
    let data;
    try { data = await response.json(); }
    catch (_) { throw new Error("The request could not be completed. Reload and try again."); }
    if (!response.ok) throw new Error(data.error || "The request failed.");
    return data;
  }

  const workspace = document.querySelector("[data-panel-workspace]");
  if (workspace) {
    const device = workspace.querySelector("[data-device]");
    const area = workspace.querySelector("[data-acquisition-area]");
    let pending = null;
    let selection = null;
    let busy = false;
    const revision = Number(workspace.dataset.revision);
    async function action(payload) {
      return post(workspace.dataset.actionUrl, { ...payload, revision });
    }
    async function stage() {
      if (!pending || busy) return;
      busy = true;
      message("Staging the verified crop…");
      try {
        const result = await action(pending);
        window.location.assign(result.url);
      } catch (error) {
        message(error.message, true);
        workspace.querySelector("[data-stage-retry]").hidden = false;
      } finally { busy = false; }
    }
    if (device && area) {
      device.addEventListener("change", () => { area.hidden = !device.value; });
      workspace.addEventListener("click", (event) => {
        if (!event.target.closest("[data-confirm-crop]") || !device.value) return;
        selection = device.value;
        device.disabled = true;
      }, true);
      workspace.addEventListener("panelsight:acquisition-error", () => {
        if (!workspace.querySelector("[data-replaces]")) device.disabled = false;
      });
      workspace.addEventListener("panelsight:acquisition", (event) => {
        if (!event.detail.id || !selection) return;
        pending = {
          action: "stage", device: selection, acquisition: event.detail.id,
          operation_key: workspace.dataset.stageKey,
          replaces: workspace.querySelector("[data-replaces]")?.value || null,
        };
        stage();
      });
    }
    workspace.querySelector("[data-retry-stage]")?.addEventListener("click", stage);
    workspace.querySelector("[data-cancel-stage]")?.addEventListener("click", () => window.location.reload());
    workspace.querySelectorAll("[data-panel-action]").forEach((button) => {
      button.addEventListener("click", async () => {
        const name = button.dataset.panelAction;
        if (busy || (name === "remove" && !window.confirm("Remove this prepared image?")) ||
            (name === "submit" && !window.confirm("Submit this panel for paid perception processing?"))) return;
        busy = true; button.disabled = true;
        message("Saving…");
        try {
          const result = await action({ action: name, prepared: button.dataset.id });
          window.location.assign(result.url);
        } catch (error) { message(error.message, true); button.disabled = false; }
        finally { busy = false; }
      });
    });
    workspace.querySelectorAll("[data-rebind]").forEach((form) => {
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (busy) return;
        busy = true;
        try {
          const result = await action({ action: "rebind", prepared: form.dataset.rebind,
            device: form.elements.device.value });
          window.location.assign(result.url);
        } catch (error) { message(error.message, true); }
        finally { busy = false; }
      });
    });
  }

  const progress = document.querySelector("[data-panel-progress]");
  if (progress) {
    const labels = { queued: "Queued", processing: "Processing", complete: "Perception complete",
      partial: "Partial perception", review_required: "Review required", error: "Technical error",
      unknown: "Outcome unknown" };
    progress.querySelectorAll("[data-retry-url]").forEach((form) => {
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = form.querySelector("button");
        button.disabled = true;
        try {
          const result = await post(form.dataset.retryUrl, {
            attempt: form.dataset.attempt, note: form.elements.note?.value || "",
            acknowledge: Boolean(form.elements.acknowledge?.checked),
          });
          window.location.assign(result.url);
        } catch (error) { message(error.message, true); button.disabled = false; }
      });
    });
    async function poll() {
      if (["complete", "attention"].includes(progress.dataset.state)) return;
      try {
        const response = await fetch(progress.dataset.statusUrl, { credentials: "same-origin" });
        if (!response.ok) throw new Error("Progress is temporarily unavailable.");
        const data = await response.json();
        const c = data.counts;
        progress.querySelector("[data-counts]").textContent = `Queued ${c.queued} · Processing ${c.processing} · Perception completed ${c.completed} · Attention ${c.attention} · Technical errors ${c.errors}`;
        data.devices.forEach((d) => {
          const row = progress.querySelector(`[data-device-state="${d.id}"]`);
          if (row) row.textContent = labels[d.state] || d.state;
        });
        message();
        progress.dataset.state = data.state;
        if (["complete", "attention"].includes(data.state)) { window.location.reload(); return; }
      } catch (error) { message(error.message, true); }
      window.setTimeout(poll, 3000);
    }
    window.setTimeout(poll, 1500);
  }
})();
