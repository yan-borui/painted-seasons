import { artUrl, SEASONS } from "./seasons.js?v=2";
import { mountSheet, writeSheetCaption } from "./sheet.js?v=5";
import { readTabDraft, writeTabDraft } from "./drafts.js?v=1";

const byId = id => document.getElementById(id);
const canvas = byId("painting");
const ctx = canvas.getContext("2d");
const picture = byId("picture");
const cursor = byId("cursor");
const status = byId("status");
const exportDialog = byId("export-dialog");
const printCanvas = byId("print-preview");
const previewMat = byId("preview-mat");
const previewScale = byId("preview-scale");
const inscription = byId("inscription");
const titleHint = inscription.placeholder;
const tip = byId("format-hint");
const PROTOCOL = 3;
let worker, mode = "pyramid";
let drafts = new Map();
const settings = { season: "autumn", tool: "brush", diameter: 88, strength: 88, softness: 55 };
const sliders = ["diameter", "strength", "softness"];
let scenes = [], scene;
let epoch = 0, nextStrokeId = 1, revision = 0, lastSent = -1, paintedRevision = -1;
let ready = false, busy = false, scheduled = false, active = null;
let exportRequest = 0, exportFormat = "single", automaticTitle = "";
let originalSize = 768;
let comparePointer = false, compareKey = false;
let draftDirty = false, saveTimer = 0;
const currentDraft = () => drafts.get(scene.id);
const history = () => currentDraft().strokes;

function flushTabDraft() {
  clearTimeout(saveTimer);
  if (!draftDirty || !scene) return;
  const saved = writeTabDraft(drafts, scene.id, mode, settings, byId("signature").value);
  draftDirty = !saved;
  byId("draft-warning")?.toggleAttribute("hidden", saved);
}

function queueTabSave() {
  if (!scene) return;
  draftDirty = true;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => { if (!active) flushTabDraft(); }, 400);
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") flushTabDraft();
});
window.addEventListener("pagehide", flushTabDraft);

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

function brushHint(brush, fallback) {
  if (brush.tool === "eraser") return "橡皮按浓度擦淡季色，四联里这处笔迹也随之减淡。";
  if (brush.season === "summer") return "夏荫按浓度刷回夏色，这处笔迹仍能在四联里换季。";
  return fallback;
}

function setComparing() {
  const show = ready && (comparePointer || compareKey);
  picture.classList.toggle("comparing", show);
  byId("compare").setAttribute("aria-pressed", String(show));
  if (show) cursor.hidden = true;
}

function updateButtons() {
  byId("clear").disabled = !ready || !history().length;
  byId("mode").disabled = !ready;
  byId("compare").disabled = !ready;
  byId("undo").disabled = !ready || !history().length;
  byId("export-open").disabled = !ready;
  byId("stroke-count").textContent = history().length + " 笔";
}

function rememberPainting() {
  if (!scene || active || paintedRevision !== revision || !history().length) return;
  const surface = document.createElement("canvas");
  surface.width = canvas.width;
  surface.height = canvas.height;
  const paint = surface.getContext("2d");
  if (!paint) return;
  paint.drawImage(canvas, 0, 0);
  currentDraft().preview = { surface, mode };
}

function displaySavedPainting() {
  const draft = currentDraft();
  const saved = draft.preview;
  delete draft.preview;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!saved) return false;
  const matches = saved.mode === mode;
  if (matches) {
    if (canvas.width !== saved.surface.width) canvas.width = saved.surface.width;
    if (canvas.height !== saved.surface.height) canvas.height = saved.surface.height;
    ctx.drawImage(saved.surface, 0, 0);
  }
  saved.surface.width = saved.surface.height = 0;
  return matches;
}

function chooseScene(next) {
  rememberPainting();
  epoch++;
  scene = next;
  if (!drafts.has(scene.id)) drafts.set(scene.id, { strokes: [], titles: {} });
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
  byId("titles").replaceChildren(...Object.values(scene.titles ?? {}).map(title => new Option(title)));
  revision = 0;
  lastSent = -1;
  paintedRevision = displaySavedPainting() ? revision : -1;
  if (paintedRevision === revision) status.textContent = "已显示" + scene.name + "的画稿，正在准备画笔…";
  else if (history().length) status.textContent = "正在还原" + scene.name + "的笔迹…";
  else status.textContent = "正在载入" + scene.name + "的四季图…";
  updatePressed(byId("scenes"), next.id);
  byId("seasons").style.setProperty("--subject", scene.focus);
  for (const button of byId("seasons").querySelectorAll("button")) {
    button.querySelector("img").src = artUrl(scene.id, button.dataset.id);
  }
  updateButtons();
  worker?.terminate();
  worker = new Worker(new URL("./worker.js?v=14", import.meta.url), { type: "module" });
  worker.onmessage = receive;
  worker.onerror = () => showFailure("画笔未能启动，请强制刷新页面（Ctrl+F5）。");
  worker.postMessage({ type: "load", protocol: PROTOCOL, epoch, scene: next.id });
}

function sendFrame() {
  busy = true;
  lastSent = revision;
  worker.postMessage({ type: "frame", epoch, revision, mode, strokes: history(), active: active?.stroke,
    acceptsFrameRegion: true });
}

function scheduleFrame() {
  if (scheduled || busy || !ready || lastSent === revision) return;
  scheduled = true;
  requestAnimationFrame(() => {
    scheduled = false;
    if (busy || !ready || lastSent === revision) return;
    sendFrame();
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

function enablePainting() {
  ready = true;
  picture.classList.add("ready");
  status.textContent = history().length ? "已带回这个场景的笔迹。" : brushHint(settings, scene.hint);
  updateButtons();
}

function receive({ data }) {
  if (data.epoch !== epoch) return;
  if (data.type === "error") {
    if (data.operation === "export") {
      if (data.requestId === exportRequest) byId("export-state").textContent = data.message;
    } else showFailure(data.message);
    return;
  }
  if (data.type === "ready") {
    if (data.protocol !== PROTOCOL) return showFailure("画室版本不一致，请强制刷新页面（Ctrl+F5）。");
    originalSize = data.size;
    if (canvas.width !== data.size || canvas.height !== data.size) {
      canvas.width = canvas.height = data.size;
      paintedRevision = -1;
    }
    if (paintedRevision === revision) enablePainting();
    sendFrame();
  } else if (data.type === "frame") {
    busy = false;
    if (data.buffers.length) drawFrame(data);
    paintedRevision = data.revision;
    if (paintedRevision === revision) {
      if (!ready) enablePainting();
      canvas.setAttribute("aria-busy", "false");
    }
    scheduleFrame();
  } else if (data.type === "export" && data.requestId === exportRequest && exportDialog.open) {
    if (exportFormat === "single") {
      automaticTitle = suggestedSingleTitle(data.seasons);
      if (currentDraft().titles.single == null) {
        // The writer may already have placed the caret or begun composing Chinese.
        if (document.activeElement === inscription) inscription.placeholder = automaticTitle;
        else inscription.value = automaticTitle;
      }
    }
    mountSheet(printCanvas, data.buffers, sheetDetails(), data.size, data.region);
    byId("export-state").textContent = "";
    byId("download").disabled = false;
    if (previewScale) previewScale.disabled = false;
  }
}
const scratchCanvas = document.createElement("canvas");
function drawFrame({ buffers, size, region }) {
  const { left, top, right, bottom } = region ?? { left: 0, top: 0, right: size, bottom: size };
  const bitmap = new ImageData(new Uint8ClampedArray(buffers[0]), right - left, bottom - top);
  if (size === canvas.width) {
    ctx.putImageData(bitmap, left, top);
  } else {
    if (scratchCanvas.width !== size) scratchCanvas.width = scratchCanvas.height = size;
    scratchCanvas.getContext("2d").putImageData(bitmap, left, top);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(scratchCanvas, 0, 0, canvas.width, canvas.height);
  }
}

function pointAt(event, bounds) {
  // The rasterizer clips the brush footprint. Its centre can be outside the paper.
  return [(event.clientX - bounds.left) / bounds.width, (event.clientY - bounds.top) / bounds.height];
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

document.addEventListener("pointermove", event => {
  const drawing = active?.pointer === event.pointerId;
  if (!drawing && event.target !== canvas) return;
  const bounds = canvas.getBoundingClientRect();
  pointCursor(event, bounds);
  if (!drawing) return;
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
    status.textContent = brushHint(active.stroke, "可换个时令继续画，或按住看原图。");
  }
  active = null;
  if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
  if (commit || draftDirty) queueTabSave();
  changed();
}
// Edge may report the previous capture release during the next stroke. The
// pointer lifecycle still ends at pointerup/cancel, including outside canvas.
document.addEventListener("pointerup", event => endStroke(event, true));
document.addEventListener("pointercancel", event => endStroke(event, false));
canvas.addEventListener("pointerleave", () => { cursor.hidden = true; });

function undo() {
  if (!ready || active || !history().length) return;
  history().pop();
  queueTabSave();
  status.textContent = history().length ? "已撤销上一笔。" : brushHint(settings, scene.hint);
  changed();
}
function displayMode() {
  byId("mode").textContent = mode === "direct" ? "直接覆盖" : "多尺度融合";
  byId("mode").setAttribute("aria-pressed", String(mode === "direct"));
}
byId("mode").addEventListener("click", () => {
  mode = mode === "pyramid" ? "direct" : "pyramid";
  displayMode();
  queueTabSave();
  changed();
});
byId("clear").addEventListener("click", () => {
  if (!active && confirm("清空「" + scene.name + "」的全部笔迹？")) {
    history().length = 0;
    queueTabSave();
    changed();
  }
});
byId("undo").addEventListener("click", undo);
// A pointer choice returns to painting. A button reached with Tab keeps its native Space action.
document.querySelector(".workbench").addEventListener("click", event => {
  if (event.detail > 0 && event.target.closest("#scenes button, #seasons button, [data-tool], #mode, #undo, #clear")) {
    canvas.focus({ preventScroll: true });
  }
});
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
  if (!ready || event.isComposing || event.keyCode === 229 || exportDialog.open
      || document.querySelector("dialog[open]") || event.target.closest("input:not([type=range]), textarea, select, [contenteditable=true]")) return;
  if ((event.ctrlKey || event.metaKey) && (event.code === "KeyZ" || event.key.toLowerCase() === "z") && !event.shiftKey) {
    event.preventDefault();
    if (!event.repeat) undo();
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
    queueTabSave();
    if (ready) status.textContent = brushHint(settings, scene.hint);
  });
}
function updateSlider(key) {
  const slider = byId(key);
  settings[key] = Number(slider.value);
  const unit = key === "diameter" ? " px" : "%";
  byId(key + "-value").textContent = slider.value + unit;
  slider.setAttribute("aria-valuetext", slider.value + unit);
  slider.style.setProperty("--fill", (100 * (settings[key] - Number(slider.min)) / (Number(slider.max) - Number(slider.min))) + "%");
}
for (const key of sliders) {
  byId(key).addEventListener("input", () => { updateSlider(key); queueTabSave(); });
  updateSlider(key);
}

function sheetDetails() {
  return {
    scene: scene.name, format: exportFormat, title: (currentDraft().titles[exportFormat] ?? automaticTitle).trim(),
    signature: byId("signature").value.trim(),
  };
}

function updateCaption() {
  if (!byId("download").disabled) writeSheetCaption(printCanvas, sheetDetails());
}

function suggestedSingleTitle(seasons) {
  if (!seasons || seasons.length > 1) return scene.titles?.mixed ?? scene.name;
  return scene.titles?.[seasons[0] ?? "summer"] ?? scene.name;
}

function inspectSheet(enabled, point) {
  if (!previewScale || exportDialog.classList.contains("inspecting") === enabled) return;
  exportDialog.classList.toggle("inspecting", enabled);
  previewScale.textContent = enabled ? "看全幅" : "看原尺寸";
  previewMat.scrollTo(0, 0);
  if (!enabled) {
    previewMat.removeAttribute("tabindex");
    return;
  }
  previewMat.tabIndex = 0;
  previewMat.focus({ preventScroll: true });
  if (point) {
    // Keep the tapped spot in view when a four-panel sheet grows past the window.
    const sheet = printCanvas.getBoundingClientRect(), mat = previewMat.getBoundingClientRect();
    previewMat.scrollBy(sheet.left + point.x * sheet.width - mat.left - previewMat.clientWidth / 2,
      sheet.top + point.y * sheet.height - mat.top - previewMat.clientHeight / 2);
  }
}
previewScale?.addEventListener("click", () => inspectSheet(!exportDialog.classList.contains("inspecting")));
printCanvas.addEventListener("click", event => {
  if (!previewScale || previewScale.disabled || exportDialog.classList.contains("inspecting")) return;
  const sheet = printCanvas.getBoundingClientRect();
  inspectSheet(true, { x: (event.clientX - sheet.left) / sheet.width, y: (event.clientY - sheet.top) / sheet.height });
});
exportDialog.addEventListener("cancel", event => {
  if (!exportDialog.classList.contains("inspecting")) return;
  event.preventDefault();
  inspectSheet(false);
  previewScale.focus({ preventScroll: true });
});

function prepareExport(format) {
  inspectSheet(false);
  if (previewScale) previewScale.disabled = true;
  exportFormat = format;
  automaticTitle = format === "quad" ? scene.titles?.quad ?? "山中四时" : "";
  inscription.value = currentDraft().titles[format] ?? automaticTitle;
  inscription.placeholder = titleHint;
  byId("download").disabled = true;
  byId("export-state").textContent = "正在装裱…";
  tip.textContent = format === "single" ? "装裱当前画面，保留每一笔季色。"
    : "按剩余笔迹对照四季。未落笔或已全部擦净时，装裱四幅完整季景。";
  worker.postMessage({ type: "export", mode, epoch, requestId: ++exportRequest,
    format, strokes: history(), acceptsQuadRegion: true });
}
byId("export-open").addEventListener("click", () => {
  exportDialog.querySelector('[value="single"]').checked = true;
  exportDialog.showModal();
  prepareExport("single");
});
for (const radio of exportDialog.querySelectorAll('[name="format"]')) {
  radio.addEventListener("change", () => prepareExport(radio.value));
}
inscription.addEventListener("input", () => {
  currentDraft().titles[exportFormat] = inscription.value;
  inscription.placeholder = titleHint;
  queueTabSave();
  updateCaption();
});
inscription.addEventListener("blur", () => {
  if (currentDraft().titles[exportFormat] == null) inscription.value = automaticTitle;
});
byId("signature").addEventListener("input", () => { queueTabSave(); updateCaption(); });
byId("download").addEventListener("click", () => {
  if (byId("download").disabled) return;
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
  if (exportDialog.open) return;
  exportRequest++;
  byId("download").disabled = true;
  if (previewScale) previewScale.disabled = true;
  inspectSheet(false);
  printCanvas.width = 0;
  printCanvas.height = 0;
});
byId("help-open").addEventListener("click", () => byId("help-dialog").showModal());
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.querySelector(".close-dialog").addEventListener("click", () => dialog.close());
}
byId("retry").addEventListener("click", () => scene ? chooseScene(scene) : location.reload());

async function start() {
  const response = await fetch(new URL("./scenes.json?v=3", import.meta.url));
  if (!response.ok) throw new Error("场景目录未能载入。");
  scenes = await response.json();
  const saved = readTabDraft(scenes);
  if (saved) {
    drafts = saved.drafts;
    nextStrokeId = saved.nextStrokeId;
    mode = saved.mode;
    displayMode();
    settings.season = saved.season;
    settings.tool = saved.tool;
    for (const key of sliders) {
      if (Number.isFinite(saved.settings[key])) byId(key).value = saved.settings[key];
      updateSlider(key);
    }
    byId("signature").value = saved.signature;
  }
  for (const item of scenes) {
    const button = choiceButton(byId("scenes"), item.id, item.name);
    button.addEventListener("click", () => {
      if (item.id === scene.id) return;
      chooseScene(item);
      queueTabSave();
    });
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
      queueTabSave();
      if (ready) status.textContent = brushHint(settings, scene.hint);
    });
  }
  updateTools();
  chooseScene(scenes.find(item => item.id === saved?.scene) ?? scenes[0]);
}
start().catch(error => showFailure(error.message));
