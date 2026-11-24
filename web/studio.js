import { artUrl, SEASONS } from "./seasons.js";
import { imageSurface, mountSheet } from "./sheet.js";

const byId = id => document.getElementById(id);
const canvas = byId("painting");
const ctx = canvas.getContext("2d");
const picture = byId("picture");
const cursor = byId("cursor");
const status = byId("status");
const exportDialog = byId("export-dialog");
const printCanvas = byId("print-preview");
const tip = byId("format-hint");
const worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
const drafts = new Map();
const settings = { season: "autumn", tool: "brush", diameter: 88, strength: 88, softness: 55 };
const titles = { single: "", quad: "山中四时" };
let scenes = [], scene;
let epoch = 0, nextStrokeId = 1, revision = 0, lastSent = -1;
let ready = false, busy = false, scheduled = false, active = null;
let exportRequest = 0, exportFormat = "single", exportImages = null;
let originalSize = 768;
let comparePointer = false, compareKey = false;
const history = () => drafts.get(scene.id);
const season = () => SEASONS.find(item => item.id === settings.season);

function choiceButton(parent, id, title) {
  const button = document.createElement("button");
  button.type = "button";
  button.dataset.id = id;
  const label = document.createElement("span");
  label.className = "choice-name";
  label.textContent = title;
  button.append(label);
  parent.append(button);
  return button;
}

function updatePressed(container, id) {
  for (const button of container.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.id === id));
  }
}

function updateTools() {
  for (const button of document.querySelectorAll("[data-tool]")) {
    button.setAttribute("aria-pressed", String(button.dataset.tool === settings.tool));
  }
  updatePressed(byId("seasons"), settings.season);
}

function setComparing() {
  const show = ready && (comparePointer || compareKey);
  picture.classList.toggle("comparing", show);
  byId("compare").setAttribute("aria-pressed", String(show));
  if (show) cursor.hidden = true;
}

function updateButtons() {
  byId("compare").disabled = !ready;
  byId("undo").disabled = !ready || !history().length;
  byId("export-open").disabled = !ready;
  byId("stroke-count").textContent = history().length + " 笔";
}

function chooseScene(next) {
  epoch++;
  scene = next;
  if (!drafts.has(scene.id)) drafts.set(scene.id, []);
  ready = busy = false;
  canvas.setAttribute("aria-busy", "true");
  active = null;
  comparePointer = compareKey = false;
  cursor.hidden = true;
  picture.classList.remove("ready");
  setComparing();
  byId("retry").hidden = true;
  byId("original").src = artUrl(scene.id, "summer");
  byId("original").alt = scene.name + "夏景原画";
  byId("scene-name").textContent = scene.name;
  status.textContent = "正在载入" + scene.name + "的四季图…";
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  updatePressed(byId("scenes"), next.id);
  byId("seasons").style.setProperty("--subject", scene.focus);
  for (const button of byId("seasons").querySelectorAll("button")) {
    button.querySelector("img").src = artUrl(scene.id, button.dataset.id);
  }
  updateButtons();
  revision = 0;
  lastSent = -1;
  worker.postMessage({ type: "load", epoch, scene: next.id });
}

function scheduleFrame() {
  if (scheduled || busy || !ready || lastSent === revision) return;
  scheduled = true;
  requestAnimationFrame(() => {
    scheduled = false;
    if (busy || !ready || lastSent === revision) return;
    busy = true;
    lastSent = revision;
    worker.postMessage({ type: "frame", epoch, revision, strokes: history(), active: active?.stroke });
  });
}

function changed() {
  revision++;
  canvas.setAttribute("aria-busy", "true");
  scheduleFrame();
  updateButtons();
}

function showFailure(message) {
  ready = busy = false;
  canvas.setAttribute("aria-busy", "false");
  active = null;
  picture.classList.remove("ready");
  cursor.hidden = true;
  status.textContent = message || "画面载入失败。";
  byId("retry").hidden = false;
  if (scene) updateButtons();
}

worker.onmessage = ({ data }) => {
  if (data.epoch !== epoch) return;
  if (data.type === "error") {
    if (data.operation === "export") {
      if (data.requestId === exportRequest) byId("export-state").textContent = data.message;
    } else showFailure(data.message);
    return;
  }
  if (data.type === "ready") {
    ready = true;
    originalSize = data.size;
    canvas.width = canvas.height = data.size;
    picture.classList.add("ready");
    status.textContent = history().length ? "已带回这个场景的笔迹。" : scene.hint;
    updateButtons();
    scheduleFrame();
  } else if (data.type === "frame") {
    busy = false;
    const bitmap = new ImageData(new Uint8ClampedArray(data.buffers[0]), data.size, data.size);
    if (data.size === canvas.width) ctx.putImageData(bitmap, 0, 0);
    else {
      const scratch = previewScratch(data.size);
      scratch.getContext("2d").putImageData(bitmap, 0, 0);
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(scratch, 0, 0, canvas.width, canvas.height);
    }
    if (data.revision === revision) canvas.setAttribute("aria-busy", "false");
    scheduleFrame();
  } else if (data.type === "export" && data.requestId === exportRequest && exportDialog.open) {
    exportImages = data.buffers.map(buffer => imageSurface(buffer, data.size));
    byId("export-state").textContent = "";
    redrawSheet();
    byId("download").disabled = false;
  }
};
worker.onerror = () => showFailure("画笔未能启动，请从本地静态服务打开画室。");
const scratchCanvas = document.createElement("canvas");
function previewScratch(size) {
  if (scratchCanvas.width !== size) scratchCanvas.width = scratchCanvas.height = size;
  return scratchCanvas;
}

function pointAt(event, bounds) {
  const clamp = n => Math.min(1, Math.max(0, n));
  return [clamp((event.clientX - bounds.left) / bounds.width), clamp((event.clientY - bounds.top) / bounds.height)];
}

function pointCursor(event, bounds) {
  if (event.pointerType === "touch" || !ready || comparePointer || compareKey) {
    cursor.hidden = true;
    return;
  }
  const diameter = settings.diameter * bounds.width / originalSize;
  cursor.style.width = cursor.style.height = diameter + "px";
  cursor.style.left = event.clientX - bounds.left + "px";
  cursor.style.top = event.clientY - bounds.top + "px";
  cursor.hidden = false;
}

function appendPoint(stroke, point) {
  const previous = stroke.points.at(-1);
  if (!previous || Math.hypot(previous[0] - point[0], previous[1] - point[1]) >= 0.45 / originalSize) {
    stroke.points.push(point);
  }
}

canvas.addEventListener("pointerdown", event => {
  if (!ready || active || event.button !== 0 || comparePointer || compareKey) return;
  event.preventDefault();
  canvas.focus({ preventScroll: true });
  canvas.setPointerCapture(event.pointerId);
  const bounds = canvas.getBoundingClientRect();
  const stroke = {
    id: nextStrokeId++, season: settings.season, tool: settings.tool,
    diameter: settings.diameter / originalSize, strength: settings.strength / 100,
    softness: settings.softness / 100, points: [pointAt(event, bounds)],
  };
  active = { pointer: event.pointerId, stroke };
  pointCursor(event, bounds);
  changed();
});

canvas.addEventListener("pointermove", event => {
  const bounds = canvas.getBoundingClientRect();
  pointCursor(event, bounds);
  if (active?.pointer !== event.pointerId) return;
  const samples = event.getCoalescedEvents?.() ?? [];
  for (const sample of samples) appendPoint(active.stroke, pointAt(sample, bounds));
  appendPoint(active.stroke, pointAt(event, bounds));
  changed();
});

function endStroke(event, commit) {
  if (active?.pointer !== event.pointerId) return;
  if (commit) {
    appendPoint(active.stroke, pointAt(event, canvas.getBoundingClientRect()));
    history().push(active.stroke);
    status.textContent = active.stroke.tool === "eraser" ? "这一笔已擦回夏景。" : "可换个时令继续画，或按住看原图。";
  }
  active = null;
  if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
  changed();
}
canvas.addEventListener("pointerup", event => endStroke(event, true));
canvas.addEventListener("pointercancel", event => endStroke(event, false));
canvas.addEventListener("lostpointercapture", event => endStroke(event, false));
canvas.addEventListener("pointerleave", () => { cursor.hidden = true; });

function undo() {
  if (!ready || active || !history().length) return;
  history().pop();
  status.textContent = history().length ? "已撤销上一笔。" : scene.hint;
  changed();
}
byId("undo").addEventListener("click", undo);
const compare = byId("compare");
compare.addEventListener("pointerdown", event => {
  if (!ready || event.button !== 0) return;
  compare.setPointerCapture(event.pointerId);
  comparePointer = true;
  setComparing();
});
for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
  compare.addEventListener(event, () => { comparePointer = false; setComparing(); });
}
document.addEventListener("keydown", event => {
  if (!ready || document.querySelector("dialog[open]") || event.target.matches("input, textarea, select")) return;
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z" && !event.shiftKey) {
    event.preventDefault();
    undo();
  } else if ((event.code === "Space" && (!event.target.closest("button") || event.target === compare))
      || (event.key === "Enter" && event.target === compare)) {
    event.preventDefault();
    compareKey = true;
    setComparing();
  }
});
document.addEventListener("keyup", event => {
  if (event.code === "Space" || event.key === "Enter") {
    compareKey = false;
    setComparing();
  }
});
window.addEventListener("blur", () => {
  compareKey = comparePointer = false;
  setComparing();
  if (active) {
    active = null;
    cursor.hidden = true;
    changed();
  }
});

for (const button of document.querySelectorAll("[data-tool]")) {
  button.addEventListener("click", () => {
    settings.tool = button.dataset.tool;
    updateTools();
    if (ready) status.textContent = settings.tool === "eraser" ? "在笔迹上拖动，可以擦回夏景。" : scene.hint;
  });
}
for (const key of ["diameter", "strength", "softness"]) {
  const slider = byId(key);
  const update = () => {
    settings[key] = Number(slider.value);
    const unit = key === "diameter" ? " px" : "%";
    byId(key + "-value").textContent = slider.value + unit;
    slider.setAttribute("aria-valuetext", slider.value + unit);
    slider.style.setProperty("--fill", (100 * (settings[key] - Number(slider.min)) / (Number(slider.max) - Number(slider.min))) + "%");
  };
  slider.addEventListener("input", update);
  update();
}

function redrawSheet() {
  if (!exportImages) return;
  mountSheet(printCanvas, exportImages, {
    scene: scene.name, format: exportFormat, title: byId("inscription").value.trim(),
    signature: byId("signature").value.trim(),
  });
}

function prepareExport(format) {
  exportFormat = format;
  exportImages = null;
  byId("inscription").value = titles[format];
  byId("download").disabled = true;
  byId("export-state").textContent = "正在装裱…";
  tip.textContent = format === "single" ? "装裱当前画面，保留每一笔季色。"
    : "在同一片笔迹上对照四季。画面为空时，装裱四幅完整季景。";
  worker.postMessage({ type: "export", epoch, requestId: ++exportRequest, format, strokes: history() });
}
byId("export-open").addEventListener("click", () => {
  titles.single = season().title;
  exportDialog.querySelector('[value="single"]').checked = true;
  exportDialog.showModal();
  prepareExport("single");
});
for (const radio of exportDialog.querySelectorAll('[name="format"]')) {
  radio.addEventListener("change", () => prepareExport(radio.value));
}
byId("inscription").addEventListener("input", () => {
  titles[exportFormat] = byId("inscription").value;
  redrawSheet();
});
byId("signature").addEventListener("input", redrawSheet);
byId("download").addEventListener("click", () => {
  if (!exportImages) return;
  const name = `${scene.name}-${exportFormat === "quad" ? "四季四联" : "画笺"}.png`;
  printCanvas.toBlob(blob => {
    if (!blob) {
      byId("export-state").textContent = "本次 PNG 编码失败，请再次下载。";
      return;
    }
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = name;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  }, "image/png");
});
exportDialog.addEventListener("close", () => {
  exportRequest++;
  exportImages = null;
});
byId("help-open").addEventListener("click", () => byId("help-dialog").showModal());
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.querySelector(".close-dialog").addEventListener("click", () => dialog.close());
}
byId("retry").addEventListener("click", () => scene ? chooseScene(scene) : location.reload());

async function start() {
  const response = await fetch(new URL("./scenes.json", import.meta.url));
  if (!response.ok) throw new Error("场景目录未能载入。");
  scenes = await response.json();
  for (const item of scenes) {
    const button = choiceButton(byId("scenes"), item.id, item.name);
    button.addEventListener("click", () => { if (item.id !== scene.id) chooseScene(item); });
  }
  for (const item of SEASONS) {
    const button = choiceButton(byId("seasons"), item.id, item.name);
    const sample = document.createElement("span");
    sample.className = "sample-art";
    const img = document.createElement("img");
    img.alt = "";
    sample.append(img);
    button.prepend(sample);
    button.style.setProperty("--swatch", item.color);
    button.addEventListener("click", () => {
      settings.season = item.id;
      settings.tool = "brush";
      updateTools();
      if (ready) status.textContent = scene.hint;
    });
  }
  updateTools();
  chooseScene(scenes[0]);
}
start().catch(error => showFailure(error.message));
