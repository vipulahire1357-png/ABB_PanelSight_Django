(() => {
  "use strict";

  document.querySelectorAll("[data-image-acquisition]").forEach(init);

  function init(root) {
    const find = (selector) => root.querySelector(selector);
    const fileInput = find("[data-file]");
    const drop = find("[data-drop]");
    const editor = find("[data-editor]");
    const canvas = find("[data-canvas]");
    const ctx = canvas.getContext("2d");
    const preview = find("[data-preview]");
    const previewCtx = preview.getContext("2d");
    const fields = [...root.querySelectorAll("[data-coordinate]")];
    const confirm = find("[data-confirm-crop]");
    const panel = find("[data-camera-panel]");
    const video = find("[data-video]");
    const cameraSelect = find("[data-camera-select]");
    const capture = find("[data-capture]");
    const csrf = find("[name=csrfmiddlewaretoken]").value;
    const min = Number(root.dataset.minCrop);
    let image = null, acquisition = null, rect = null, drag = null, prepared = false, preparing = false;
    let stream = null, cameraSequence = 0, uploadSequence = 0, controller = null;
    let method = "upload";
    const keys = ["x", "y", "width", "height"];

    function message(text = "", error = false) {
      const box = find("[data-message]");
      box.textContent = text;
      box.classList.toggle("error", error);
      box.hidden = !text;
    }

    async function request(url, options) {
      const response = await fetch(url, {
        ...options, credentials: "same-origin",
        headers: { ...options.headers, "X-CSRFToken": csrf },
      });
      let body;
      try { body = await response.json(); }
      catch (_) { throw new Error("The request could not be completed. Reload and try again."); }
      if (!response.ok) throw new Error(body.error || "The request failed.");
      return body;
    }

    function stopCamera() {
      cameraSequence += 1;
      if (stream) stream.getTracks().forEach((track) => track.stop());
      stream = null;
      video.srcObject = null;
      panel.hidden = true;
      capture.disabled = true;
    }

    async function openCamera(deviceId = "") {
      stopCamera();
      const sequence = cameraSequence;
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        message("Camera access requires localhost or an approved HTTPS connection.", true);
        return;
      }
      panel.hidden = false;
      message("Requesting camera access…");
      try {
        const constraints = deviceId ? { deviceId: { exact: deviceId } } : { facingMode: { ideal: "environment" } };
        const acquired = await navigator.mediaDevices.getUserMedia({ video: constraints, audio: false });
        if (sequence !== cameraSequence) {
          acquired.getTracks().forEach((track) => track.stop());
          return;
        }
        stream = acquired;
        video.srcObject = stream;
        await video.play();
        if (sequence !== cameraSequence) return;
        capture.disabled = false;
        message();
        try {
          const devices = await navigator.mediaDevices.enumerateDevices();
          if (sequence !== cameraSequence) return;
          const current = stream.getVideoTracks()[0]?.getSettings().deviceId;
          cameraSelect.replaceChildren();
          devices.filter((device) => device.kind === "videoinput").forEach((device, index) => {
            const option = document.createElement("option");
            option.value = device.deviceId;
            option.textContent = device.label || `Camera ${index + 1}`;
            cameraSelect.append(option);
          });
          if (current) cameraSelect.value = current;
        } catch (_) { /* The active camera still works without device labels. */ }
      } catch (error) {
        if (sequence !== cameraSequence) return;
        stopCamera();
        const detail = error.name === "NotAllowedError" ? "Camera permission was denied." : "No available camera could be opened.";
        message(detail, true);
      }
    }

    function clearEditor() {
      uploadSequence += 1;
      if (controller) controller.abort();
      controller = null;
      image = acquisition = rect = drag = null;
      prepared = preparing = false;
      root.dispatchEvent(new CustomEvent("panelsight:acquisition", { bubbles: true, detail: { id: null } }));
      editor.hidden = true;
      find("[data-file-label]").textContent = "Choose image";
      find("[data-preview-wrap]").hidden = true;
      find("[data-result]").hidden = true;
      confirm.disabled = true;
      fields.forEach((field) => { field.disabled = false; field.value = ""; });
      find("[data-reset]").disabled = false;
      find("[data-full]").disabled = false;
    }

    async function selectFile(file, selectedMethod) {
      if (!file) return;
      stopCamera();
      clearEditor();
      if (file.size > Number(root.dataset.maxBytes)) {
        message("The image exceeds the configured file size limit.", true);
        return;
      }
      const sequence = uploadSequence;
      controller = new AbortController();
      const body = new FormData();
      body.append("image", file, file.name || "capture.png");
      body.append("method", selectedMethod);
      message("Validating and preparing the image preview…");
      try {
        const result = await request(root.dataset.uploadUrl, { method: "POST", body, signal: controller.signal });
        const normalized = new Image();
        await new Promise((resolve, reject) => {
          normalized.onload = resolve;
          normalized.onerror = () => reject(new Error("The normalized preview could not be loaded."));
          normalized.src = result.preview_url;
        });
        if (sequence !== uploadSequence) return;
        image = normalized;
        acquisition = result.acquisition_id;
        method = selectedMethod;
        const dimensions = result.source.normalized_dimensions;
        if (image.naturalWidth !== dimensions.width || image.naturalHeight !== dimensions.height) {
          throw new Error("The preview dimensions do not match the server image.");
        }
        const scale = Math.min(1, 1600 / dimensions.width, 900 / dimensions.height);
        canvas.width = Math.max(1, Math.round(dimensions.width * scale));
        canvas.height = Math.max(1, Math.round(dimensions.height * scale));
        canvas.style.maxWidth = `${canvas.width}px`;
        find("[data-filename]").textContent = `${file.name || "Camera capture"} · ${dimensions.width} × ${dimensions.height} px`;
        find("[data-retake]").hidden = method !== "camera";
        editor.hidden = false;
        find("[data-file-label]").textContent = "Replace image";
        message();
        update();
      } catch (error) {
        if (sequence === uploadSequence && error.name !== "AbortError") {
          clearEditor();
          message(error.message, true);
        }
      }
    }

    function valid(box) {
      return image && box && keys.every((key) => Number.isInteger(box[key])) &&
        box.x >= 0 && box.y >= 0 && box.width >= min && box.height >= min &&
        box.x + box.width <= image.naturalWidth && box.y + box.height <= image.naturalHeight;
    }

    function handles(box) {
      if (!box) return [];
      const { x, y, width: w, height: h } = box;
      return [
        ["nw", x, y], ["n", x + w / 2, y], ["ne", x + w, y],
        ["e", x + w, y + h / 2], ["se", x + w, y + h],
        ["s", x + w / 2, y + h], ["sw", x, y + h], ["w", x, y + h / 2],
      ];
    }

    function paint() {
      if (!image) return;
      const sx = canvas.width / image.naturalWidth;
      const sy = canvas.height / image.naturalHeight;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      if (!rect || rect.width <= 0 || rect.height <= 0) return;
      const x = rect.x * sx, y = rect.y * sy, w = rect.width * sx, h = rect.height * sy;
      ctx.fillStyle = "rgba(0,0,0,.38)";
      ctx.fillRect(0, 0, canvas.width, y);
      ctx.fillRect(0, y + h, canvas.width, canvas.height - y - h);
      ctx.fillRect(0, y, x, h);
      ctx.fillRect(x + w, y, canvas.width - x - w, h);
      ctx.strokeStyle = "#ff2424";
      ctx.lineWidth = Math.max(2, canvas.width / 650);
      ctx.strokeRect(x, y, w, h);
      ctx.fillStyle = "#fff";
      const radius = Math.max(3, canvas.width / 220);
      handles(rect).forEach(([, hx, hy]) => {
        ctx.beginPath();
        ctx.arc(hx * sx, hy * sy, radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      });
    }

    function update(sync = true) {
      if (!image) return;
      if (sync) fields.forEach((field) => { field.value = rect ? rect[field.dataset.coordinate] : ""; });
      paint();
      const ok = Boolean(valid(rect));
      confirm.disabled = !ok || prepared || preparing;
      find("[data-preview-wrap]").hidden = !ok;
      if (ok) {
        const scale = Math.min(1, 600 / rect.width, 400 / rect.height);
        preview.width = Math.max(1, Math.round(rect.width * scale));
        preview.height = Math.max(1, Math.round(rect.height * scale));
        previewCtx.drawImage(image, rect.x, rect.y, rect.width, rect.height, 0, 0, preview.width, preview.height);
      }
    }

    function position(event) {
      const bounds = canvas.getBoundingClientRect();
      const clamp = (n, max) => Math.max(0, Math.min(max, Math.round(n)));
      return {
        x: clamp((event.clientX - bounds.left) * image.naturalWidth / bounds.width, image.naturalWidth),
        y: clamp((event.clientY - bounds.top) * image.naturalHeight / bounds.height, image.naturalHeight),
      };
    }

    canvas.addEventListener("pointerdown", (event) => {
      if (!image || prepared || preparing || event.button !== 0) return;
      const point = position(event);
      const bounds = canvas.getBoundingClientRect();
      const handle = handles(rect).find(([, x, y]) =>
        Math.hypot((x - point.x) * bounds.width / image.naturalWidth,
          (y - point.y) * bounds.height / image.naturalHeight) <= 10);
      let mode = handle?.[0] || "new";
      if (!handle && rect && point.x >= rect.x && point.x <= rect.x + rect.width &&
          point.y >= rect.y && point.y <= rect.y + rect.height) mode = "move";
      drag = { point, mode, initial: rect ? { ...rect } : null, pointer: event.pointerId };
      canvas.setPointerCapture(event.pointerId);
      if (mode === "new") rect = { ...point, width: 0, height: 0 };
      update();
    });

    canvas.addEventListener("pointermove", (event) => {
      if (!image || !drag || drag.pointer !== event.pointerId) return;
      const p = position(event), start = drag.point, initial = drag.initial;
      const maxX = image.naturalWidth, maxY = image.naturalHeight;
      if (drag.mode === "new") {
        rect = { x: Math.min(start.x, p.x), y: Math.min(start.y, p.y),
          width: Math.abs(p.x - start.x), height: Math.abs(p.y - start.y) };
      } else if (drag.mode === "move") {
        rect = { ...initial,
          x: Math.max(0, Math.min(maxX - initial.width, initial.x + p.x - start.x)),
          y: Math.max(0, Math.min(maxY - initial.height, initial.y + p.y - start.y)) };
      } else {
        let x0 = initial.x, y0 = initial.y, x1 = x0 + initial.width, y1 = y0 + initial.height;
        if (drag.mode.includes("w")) x0 = Math.min(p.x, x1 - 1);
        if (drag.mode.includes("e")) x1 = Math.max(p.x, x0 + 1);
        if (drag.mode.includes("n")) y0 = Math.min(p.y, y1 - 1);
        if (drag.mode.includes("s")) y1 = Math.max(p.y, y0 + 1);
        rect = { x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
      }
      update();
    });
    const endDrag = (event) => {
      if (drag?.pointer === event.pointerId) { drag = null; update(); }
    };
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);
    canvas.addEventListener("lostpointercapture", endDrag);

    fields.forEach((field) => field.addEventListener("input", () => {
      if (!image || prepared || preparing) return;
      const candidate = Object.fromEntries(fields.map((input) => [
        input.dataset.coordinate, input.value === "" ? NaN : Number(input.value),
      ]));
      rect = valid(candidate) ? candidate : null;
      update(false);
    }));
    find("[data-reset]").addEventListener("click", () => { rect = null; update(); });
    find("[data-full]").addEventListener("click", () => {
      if (!image) return;
      rect = { x: 0, y: 0, width: image.naturalWidth, height: image.naturalHeight };
      update();
    });
    confirm.addEventListener("click", async () => {
      if (!valid(rect) || prepared || preparing || !acquisition) return;
      const sequence = uploadSequence;
      const url = root.dataset.prepareUrl.replace("00000000-0000-0000-0000-000000000000", acquisition);
      preparing = true;
      fields.forEach((field) => { field.disabled = true; });
      find("[data-reset]").disabled = true;
      find("[data-full]").disabled = true;
      confirm.disabled = true;
      message("Preparing the selected crop…");
      try {
        const result = await request(url, { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ crop: rect }) });
        if (sequence !== uploadSequence) return;
        prepared = true;
        preparing = false;
        fields.forEach((field) => { field.disabled = true; });
        find("[data-reset]").disabled = true;
        find("[data-full]").disabled = true;
        const output = result.output;
        const summary = find("[data-result]");
        summary.textContent = `Image prepared · ${output.crop_dimensions.width} × ${output.crop_dimensions.height} px` +
          (output.quality_warnings.length ? ` · ${output.quality_warnings.join(" ")}` : "");
        summary.hidden = false;
        root.dispatchEvent(new CustomEvent("panelsight:acquisition", {
          bubbles: true, detail: { id: acquisition },
        }));
        message();
      } catch (error) {
        if (sequence === uploadSequence) {
          preparing = false;
          fields.forEach((field) => { field.disabled = false; });
          find("[data-reset]").disabled = false;
          find("[data-full]").disabled = false;
          message(error.message, true);
          confirm.disabled = !valid(rect);
          root.dispatchEvent(new CustomEvent("panelsight:acquisition-error", { bubbles: true }));
        }
      }
    });

    fileInput.addEventListener("change", () => {
      const file = fileInput.files[0];
      fileInput.value = "";
      selectFile(file, "upload");
    });
    ["dragenter", "dragover"].forEach((name) => drop.addEventListener(name, (event) => {
      event.preventDefault(); drop.classList.add("drag-over");
    }));
    ["dragleave", "drop"].forEach((name) => drop.addEventListener(name, (event) => {
      event.preventDefault(); drop.classList.remove("drag-over");
    }));
    drop.addEventListener("drop", (event) => {
      if (event.dataTransfer.files.length !== 1) { message("Select one image at a time.", true); return; }
      selectFile(event.dataTransfer.files[0], "upload");
    });
    find("[data-remove]").addEventListener("click", () => { clearEditor(); stopCamera(); message(); });
    find("[data-camera]").addEventListener("click", () => openCamera());
    find("[data-retake]").addEventListener("click", () => openCamera());
    find("[data-stop-camera]").addEventListener("click", () => { stopCamera(); message(); });
    cameraSelect.addEventListener("change", () => openCamera(cameraSelect.value));
    capture.addEventListener("click", () => {
      if (!stream || !video.videoWidth || !video.videoHeight) return;
      const snapshot = document.createElement("canvas");
      snapshot.width = video.videoWidth; snapshot.height = video.videoHeight;
      snapshot.getContext("2d").drawImage(video, 0, 0);
      stopCamera();
      snapshot.toBlob((blob) => {
        if (blob) selectFile(new File([blob], "camera-capture.png", { type: "image/png" }), "camera");
        else message("The camera image could not be captured.", true);
      }, "image/png");
    });
    window.addEventListener("pagehide", () => { stopCamera(); if (controller) controller.abort(); });
  }
})();
