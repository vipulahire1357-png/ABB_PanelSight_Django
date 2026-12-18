(() => {
  "use strict";
  const status = document.querySelector("[data-draft-status]");
  if (status && ["queued", "processing", "promoting", "submitting"].includes(status.dataset.state)) {
    const poll = async () => {
      try {
        const response = await fetch(status.dataset.draftStatus, { credentials: "same-origin", cache: "no-store" });
        if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) return;
        const data = await response.json();
        if (data.state !== status.dataset.state) { location.reload(); return; }
      } catch (_) { /* A later status poll can recover from a transient connection error. */ }
      window.setTimeout(poll, 5000);
    };
    window.setTimeout(poll, 5000);
  }
  const root = document.querySelector("[data-review-editor]");
  if (!root) return;
  const review = JSON.parse(document.querySelector("#review-data").textContent);
  const resolutions = JSON.parse(document.querySelector("#review-resolutions").textContent);
  const fields = root.querySelector("[data-review-fields]");
  const canvas = root.querySelector("[data-review-canvas]");
  const ctx = canvas.getContext("2d");
  const image = new Image();
  const message = root.querySelector("[data-review-message]");
  const save = root.querySelector("[data-save-review]");
  let selected = "device", drag = null, dirty = false;

  function changed() {
    dirty = true;
    document.querySelectorAll("[data-review-confirm] button").forEach((button) => { button.disabled = true; });
    message.textContent = "Unsaved corrections. Save before confirming the review.";
    draw();
  }
  function element(tag, text, parent) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (parent) parent.append(node);
    return node;
  }
  function input(parent, label, value, type, onChange) {
    const wrap = element("label", label, parent);
    const node = element("input", "", wrap);
    node.type = type;
    node.value = value ?? "";
    if (type === "text") node.maxLength = 240;
    node.addEventListener("input", () => { onChange(node.value); changed(); });
    return node;
  }
  function select(parent, label, value, options, onChange) {
    const wrap = element("label", label, parent);
    const node = element("select", "", wrap);
    options.forEach((option) => {
      const item = element("option", option, node);
      item.value = option;
    });
    node.value = value;
    node.addEventListener("change", () => { onChange(node.value); changed(); });
  }
  function boxFor(id) {
    if (id === "device") return review.device_bbox;
    if (id === review.device_id.id) return review.device_id.bbox;
    return review.ferrules.find((f) => f.id === id)?.bbox || null;
  }
  function setBox(id, box) {
    if (id === "device") review.device_bbox = box;
    else if (id === review.device_id.id) review.device_id.bbox = box;
    else {
      const f = review.ferrules.find((item) => item.id === id);
      if (f) f.bbox = box;
    }
  }
  function boxInputs(parent, id) {
    const selectBox = element("button", "Select box", parent);
    selectBox.type = "button";
    selectBox.addEventListener("click", () => { selected = id; render(); draw(); });
    const box = boxFor(id) || [0, 0, 0, 0];
    const group = element("div", "", parent);
    group.className = "box-fields";
    ["X min", "Y min", "X max", "Y max"].forEach((label, index) => {
      const wrap = element("label", label, group);
      const node = element("input", "", wrap);
      node.type = "number"; node.min = "0"; node.step = "1"; node.value = box[index];
      node.addEventListener("input", () => {
        box[index] = Number(node.value);
        setBox(id, [...box]); selected = id; changed();
      });
    });
  }
  function render() {
    fields.replaceChildren();
    const device = element("fieldset", "", fields);
    element("legend", "Device", device);
    input(device, "Physical device count", review.device_count, "number", (v) => {
      review.device_count = v === "" ? null : Number(v);
    }).min = "0";
    boxInputs(device, "device");
    const label = element("fieldset", "", fields);
    element("legend", "Device ID", label);
    input(label, "Text", review.device_id.text, "text", (v) => { review.device_id.text = v; });
    boxInputs(label, review.device_id.id);
    const ferrules = element("fieldset", "", fields);
    element("legend", "Ferrule observations", ferrules);
    review.ferrules.forEach((f) => {
      const item = element("div", "", ferrules);
      item.className = "review-observation";
      element("strong", f.id, item);
      input(item, "Text", f.text, "text", (v) => { f.text = v; });
      select(item, "Row", f.row, ["upper", "lower", "unassigned"], (v) => { f.row = v; });
      boxInputs(item, f.id);
      const remove = element("button", "Remove observation", item);
      remove.type = "button";
      remove.addEventListener("click", () => {
        review.ferrules = review.ferrules.filter((entry) => entry.id !== f.id);
        if (selected === f.id) selected = "device";
        changed(); render();
      });
    });
    const add = element("button", "Add ferrule observation", ferrules);
    add.type = "button";
    add.addEventListener("click", () => {
      if (review.ferrules.length >= 128) return;
      const id = "m-" + crypto.randomUUID();
      review.ferrules.push({ id, text: "", bbox: null, row: "unassigned" });
      selected = id; changed(); render();
    });
    const rows = element("fieldset", "", fields);
    element("legend", "Physical row expectations", rows);
    ["upper", "lower"].forEach((row) => {
      select(rows, row + " row", review.rows[row], ["unresolved", "present", "empty"], (v) => { review.rows[row] = v; });
    });
    const issues = element("fieldset", "", fields);
    element("legend", "Resolve recorded uncertainties", issues);
    Object.entries(resolutions).forEach(([key, description]) => {
      const wrap = element("label", description, issues);
      const node = element("textarea", "", wrap);
      node.maxLength = 500; node.rows = 2; node.value = review.resolutions[key] || "";
      node.addEventListener("input", () => { review.resolutions[key] = node.value; changed(); });
    });
    fields.querySelectorAll("fieldset").forEach((fieldset) => {
      fieldset.addEventListener("focusin", draw);
    });
  }
  function draw() {
    if (!image.complete || !image.naturalWidth) return;
    const sx = canvas.width / image.naturalWidth, sy = canvas.height / image.naturalHeight;
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    const boxes = [["device", review.device_bbox], [review.device_id.id, review.device_id.bbox],
      ...review.ferrules.map((f) => [f.id, f.bbox])];
    if (drag) {
      const entry = boxes.find(([id]) => id === selected);
      if (entry) entry[1] = [Math.min(drag.start.x, drag.end.x), Math.min(drag.start.y, drag.end.y),
        Math.max(drag.start.x, drag.end.x), Math.max(drag.start.y, drag.end.y)];
    }
    boxes.forEach(([id, b]) => {
      if (!b || b.length !== 4) return;
      ctx.strokeStyle = id === selected ? "#ff3131" : "#00a67a";
      ctx.lineWidth = id === selected ? 3 : 1.5;
      ctx.strokeRect(b[0] * sx, b[1] * sy, (b[2] - b[0]) * sx, (b[3] - b[1]) * sy);
      ctx.fillStyle = ctx.strokeStyle;
      ctx.font = "bold 14px sans-serif";
      ctx.fillText(id, Math.max(0, b[0] * sx), Math.max(15, b[1] * sy - 3));
    });
  }
  function point(event) {
    const rect = canvas.getBoundingClientRect();
    return { x: Math.max(0, Math.min(image.naturalWidth, Math.round((event.clientX - rect.left) * image.naturalWidth / rect.width))),
      y: Math.max(0, Math.min(image.naturalHeight, Math.round((event.clientY - rect.top) * image.naturalHeight / rect.height))) };
  }
  canvas.addEventListener("pointerdown", (event) => {
    if (!image.naturalWidth || event.button !== 0) return;
    const p = point(event);
    drag = { start: p, end: p, pointer: event.pointerId };
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (drag?.pointer === event.pointerId) { drag.end = point(event); draw(); }
  });
  canvas.addEventListener("pointerup", (event) => {
    if (drag?.pointer !== event.pointerId) return;
    const a = drag.start, b = point(event);
    drag = null;
    if (a.x !== b.x && a.y !== b.y) {
      setBox(selected, [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.max(a.x, b.x), Math.max(a.y, b.y)]);
      changed(); render();
    } else draw();
  });
  canvas.addEventListener("pointercancel", () => { drag = null; draw(); });
  image.onload = () => {
    const scale = Math.min(1, 1200 / image.naturalWidth, 900 / image.naturalHeight);
    canvas.width = Math.round(image.naturalWidth * scale);
    canvas.height = Math.round(image.naturalHeight * scale);
    draw();
  };
  image.onerror = () => { message.textContent = "The private crop could not be loaded."; };
  image.src = root.dataset.cropUrl;
  save.addEventListener("click", async () => {
    const reason = root.querySelector("[data-reason]").value.trim();
    if (reason.length < 3) { message.textContent = "Enter a correction reason."; return; }
    save.disabled = true;
    try {
      const response = await fetch(root.dataset.saveUrl, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": root.querySelector("[name=csrfmiddlewaretoken]").value },
        body: JSON.stringify({ revision: Number(root.dataset.revision), review, reason }),
      });
      const data = await response.json();
      if (!response.ok) { message.textContent = data.error || "The review could not be saved."; return; }
      dirty = false;
      location.reload();
    } catch (_) { message.textContent = "The review could not be saved. Reload to check the current revision."; }
    finally { save.disabled = false; }
  });
  window.addEventListener("beforeunload", (event) => { if (dirty) { event.preventDefault(); event.returnValue = ""; } });
  render();
})();
