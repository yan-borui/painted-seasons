import { artUrl, SEASONS } from "./seasons.js?protocol=2";
import { imageSurface, mountSheet } from "./sheet.js?protocol=2";
import { contourPath, selectedContours } from "./selection.js";

const byId = id => document.getElementById(id);
const canvas = byId("painting");
const ctx = canvas.getContext("2d");
const picture = byId("picture");
const guide = byId("selection-guide");
const cursor = byId("cursor");
const status = byId("status");
const exportDialog = byId("export-dialog");
const printCanvas = byId("print-preview");
const tip = byId("format-hint");
// The sources-based load message is incompatible with the older scene-ID worker.
const worker = new Worker(new URL("./worker.js?protocol=2", import.meta.url), { type: "module" });
const drafts = new Map();
const imports = new Map();
const importedSelect = byId("imports");
const settings = { season: "autumn", tool: "brush", diameter: 88, strength: 88, softness: 55 };
const titles = { single: "", quad: "山中四时" };
let scene, lastReadyScene;
let epoch = 0, nextStrokeId = 1, revision = 0, lastSent = -1;
let ready = false, busy = false, scheduled = false, active = null;
let exportRequest = 0, exportFormat = "single", exportImages = null;
let importRequest = 0;
let previewUrl = "";
let contours = [], swatchUrls = [], swatchRequest = 0, swatchesPending = false;
let comparePointer = false, compareKey = false;
const history = () => drafts.get(scene.id);
const season = () => SEASONS.find(item => item.id === settings.season);
const circleHint = "沿主体外缘拖一圈，松手闭合。";
const brushHint = "选一种季色，在想换色的地方落笔。";
const backgroundHint = "选季色，再点「给背景上色」，也可以只刷局部。";

function drawGuide() {
  guide.hidden = !ready || settings.tool !== "protect";
  if (guide.hidden) return;
  const overlay = guide.getContext("2d");
  overlay.clearRect(0, 0, guide.width, guide.height);
  const scale = guide.width / (canvas.getBoundingClientRect().width || guide.width);
  const paths = active?.stroke.tool === "protect" ? [...contours, active.stroke] : contours;
  for (const { points } of paths) {
    const path = contourPath(points, guide.width, guide.height);
    overlay.fillStyle = "rgba(233, 231, 188, .12)";
    overlay.fill(path, "evenodd");
    overlay.lineJoin = "round";
    overlay.strokeStyle = "#234348";
    overlay.lineWidth = 2.5 * scale;
    overlay.setLineDash([]);
    overlay.stroke(path);
    overlay.strokeStyle = "#fff1ca";
    overlay.lineWidth = 1.4 * scale;
    overlay.setLineDash([4 * scale, 3 * scale]);
    overlay.stroke(path);
  }
}

function setSamples(sources, temporaryUrls = []) {
  for (const button of byId("seasons").querySelectorAll("button")) {
    button.querySelector("img").src = sources[button.dataset.id];
  }
  for (const url of swatchUrls) URL.revokeObjectURL(url);
  swatchUrls = temporaryUrls;
}

function markSwatches() {
  byId("seasons").setAttribute("aria-busy", String(Boolean(previewUrl) || swatchesPending));
}

function refreshSelection() {
  contours = selectedContours(history());
  swatchRequest++;
  swatchesPending = contours.length > 0;
  markSwatches();
  if (!swatchesPending) setSamples(scene.sources);
  else if (ready) worker.postMessage({ type: "swatches", epoch, requestId: swatchRequest, strokes: history() });
  drawGuide();
}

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
  picture.classList.toggle("protecting", settings.tool === "protect");
  if (settings.tool === "protect") cursor.hidden = true;
  drawGuide();
}

function setComparing() {
  const show = ready && (comparePointer || compareKey);
  picture.classList.toggle("comparing", show);
  byId("compare").setAttribute("aria-pressed", String(show));
  if (show) cursor.hidden = true;
}

function updateButtons() {
  const canEdit = ready && !previewUrl;
  byId("compare").disabled = !canEdit;
  byId("undo").disabled = !canEdit || !history().length;
  byId("export-open").disabled = !canEdit;
  const count = history().filter(action => !["protect", "clear-protection"].includes(action.tool)).length;
  byId("stroke-count").textContent = count + " 笔";
  byId("protect").disabled = !canEdit;
  byId("fill-background").disabled = !canEdit || !contours.length;
  byId("clear-protection").hidden = !contours.length;
  byId("clear-protection").disabled = !canEdit;
  byId("protect-state").textContent = contours.length ? "已保护 " + contours.length + " 处" : "尚未圈选";
}

function clearImportPreview() {
  if (!previewUrl) return;
  const preview = byId("import-preview");
  preview.hidden = true;
  preview.removeAttribute("src");
  URL.revokeObjectURL(previewUrl);
  previewUrl = "";
  picture.classList.remove("importing");
  markSwatches();
  picture.parentElement.style.setProperty("--art-ratio", canvas.width / canvas.height);
  updateButtons();
}

function previewImport({ original, width, height }) {
  if (exportDialog.open || active || compareKey || comparePointer) return;
  const preview = byId("import-preview");
  previewUrl = URL.createObjectURL(original);
  preview.src = previewUrl;
  preview.hidden = false;
  picture.classList.add("importing");
  markSwatches();
  picture.parentElement.style.setProperty("--art-ratio", width / height);
  updateButtons();
}

function chooseScene(next) {
  clearImportPreview();
  epoch++;
  importRequest++;
  scene = next;
  ready = busy = false;
  if (!drafts.has(scene.id)) {
    drafts.set(scene.id, []);
    if (scene.imported) settings.tool = "protect";
  }
  if (!scene.imported && settings.tool === "protect") settings.tool = "brush";
  byId("subject-panel").hidden = !scene.imported;
  canvas.setAttribute("aria-busy", "true");
  active = null;
  comparePointer = compareKey = false;
  cursor.hidden = true;
  picture.classList.remove("ready", "framed");
  setComparing();
  byId("retry").hidden = true;
  byId("import-state").textContent = "";
  importedSelect.value = scene.imported ? scene.id : "";
  picture.parentElement.style.setProperty("--art-ratio", (scene.width || 1) / (scene.height || 1));
  byId("original").src = scene.sources.original;
  byId("original").alt = scene.name + "原图";
  byId("scene-name").textContent = scene.name;
  status.textContent = "正在载入" + scene.name + "的四季图…";
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  updatePressed(byId("scenes"), next.id);
  byId("seasons").classList.toggle("imported-samples", Boolean(scene.imported));
  byId("seasons").style.setProperty("--subject", scene.focus);
  for (const button of byId("seasons").querySelectorAll("button")) {
    const item = SEASONS.find(candidate => candidate.id === button.dataset.id);
    button.querySelector(".choice-name").textContent = scene.imported ? item.tint : item.name;
  }
  refreshSelection();
  updateTools();
  updateButtons();
  revision = 0;
  lastSent = -1;
  worker.postMessage({ type: "load", epoch, sources: scene.sources });
}

byId("import-open").addEventListener("click", () => byId("import-file").click());
let importName = "";
byId("import-file").addEventListener("change", event => {
  const file = event.target.files[0];
  if (!file) return;
  clearImportPreview();
  event.target.value = "";
  importName = file.name.replace(/\.[^.]+$/, "") || "我的图片";
  byId("import-state").textContent = "正在为「" + importName + "」配色…";
  worker.postMessage({ type: "import", file, requestId: ++importRequest });
});
importedSelect.addEventListener("change", () => {
  const selected = imports.get(importedSelect.value);
  if (selected) chooseScene(selected);
});

function acceptImport({ blobs, width, height, requestId }) {
  const sources = Object.fromEntries(Object.entries(blobs).map(([id, blob]) => [id, URL.createObjectURL(blob)]));
  let name = importName;
  const names = new Set(Array.from(imports.values(), item => item.name));
  for (let n = 2; names.has(name); n++) name = importName + "（" + n + "）";
  const item = { id: "import-" + requestId, name, sources, width, height, imported: true, focus: "50% 50%",
    hint: "沿主体外缘拖一圈可保留原色，也可以直接选季色落笔。" };
  imports.set(item.id, item);
  importedSelect.add(new Option(name, item.id));
  importedSelect.hidden = false;
  if (exportDialog.open || active) byId("import-state").textContent = "配色完成，可在导入的画稿中选择「" + name + "」。";
  else chooseScene(item);
}

function scheduleFrame() {
  if (scheduled || busy || !ready || lastSent === revision) return;
  scheduled = true;
  requestAnimationFrame(() => {
    scheduled = false;
    if (busy || !ready || lastSent === revision) return;
    busy = true;
    lastSent = revision;
    const painting = active?.stroke.tool === "protect" ? null : active?.stroke;
    worker.postMessage({ type: "frame", epoch, revision, strokes: history(), active: painting });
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
  if (data.type === "import-preview" || data.type === "imported" || data.operation === "import") {
    if (data.requestId !== importRequest) return;
    if (data.type === "import-preview") return previewImport(data);
    clearImportPreview();
    if (data.type === "error") byId("import-state").textContent = data.message;
    else acceptImport(data);
    return;
  }
  if (data.epoch !== epoch) return;
  if (data.type === "error") {
    if (data.operation === "swatches") {
      if (data.requestId === swatchRequest) {
        status.textContent = "季色色样载入失败，可重新载入画稿。";
        byId("retry").hidden = false;
      }
    } else if (data.operation === "export") {
      if (data.requestId === exportRequest) byId("export-state").textContent = data.message;
    } else if (data.operation === "load" && scene.imported && lastReadyScene && lastReadyScene !== scene) {
      chooseScene(lastReadyScene);
      byId("import-state").textContent = "这张图片暂时未能展开，可重新选择。";
    } else showFailure(data.message);
    return;
  }
  if (data.type === "ready") {
    ready = true;
    lastReadyScene = scene;
    canvas.width = data.width;
    canvas.height = data.height;
    guide.width = data.width;
    guide.height = data.height;
    if (!previewUrl) picture.parentElement.style.setProperty("--art-ratio", data.width / data.height);
    picture.classList.add("ready");
    status.textContent = history().length ? "已带回这个场景的画稿。" : scene.hint;
    if (contours.length) refreshSelection();
    else drawGuide();
    updateButtons();
    scheduleFrame();
  } else if (data.type === "swatches" && data.requestId === swatchRequest) {
    const urls = Object.fromEntries(Object.entries(data.blobs).map(([id, blob]) => [id, URL.createObjectURL(blob)]));
    setSamples(urls, Object.values(urls));
    swatchesPending = false;
    markSwatches();
  } else if (data.type === "frame") {
    busy = false;
    const bitmap = new ImageData(new Uint8ClampedArray(data.buffers[0]), data.width, data.height);
    if (data.width === canvas.width && data.height === canvas.height) ctx.putImageData(bitmap, 0, 0);
    else {
      const scratch = previewScratch(data.width, data.height);
      scratch.getContext("2d").putImageData(bitmap, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(scratch, 0, 0, canvas.width, canvas.height);
    }
    picture.classList.add("framed");
    if (data.revision === revision) canvas.setAttribute("aria-busy", "false");
    scheduleFrame();
  } else if (data.type === "export" && data.requestId === exportRequest && exportDialog.open) {
    exportImages = data.buffers.map(buffer => imageSurface(buffer, data.width, data.height));
    byId("export-state").textContent = "";
    redrawSheet();
    byId("download").disabled = false;
  }
};
worker.onerror = () => {
  clearImportPreview();
  showFailure("画笔未能启动，请从本地静态服务打开画室。");
};
const scratchCanvas = document.createElement("canvas");
function previewScratch(width, height) {
  if (scratchCanvas.width !== width) scratchCanvas.width = width;
  if (scratchCanvas.height !== height) scratchCanvas.height = height;
  return scratchCanvas;
}

function pointAt(event, bounds) {
  const clamp = n => Math.min(1, Math.max(0, n));
  return [clamp((event.clientX - bounds.left) / bounds.width), clamp((event.clientY - bounds.top) / bounds.height)];
}

function pointCursor(event, bounds) {
  if (event.pointerType === "touch" || !ready || settings.tool === "protect" || comparePointer || compareKey) {
    cursor.hidden = true;
    return;
  }
  const diameter = settings.diameter * bounds.width / canvas.width;
  cursor.style.width = cursor.style.height = diameter + "px";
  cursor.style.left = event.clientX - bounds.left + "px";
  cursor.style.top = event.clientY - bounds.top + "px";
  cursor.hidden = false;
}

function appendPoint(stroke, point) {
  const previous = stroke.points.at(-1);
  if (!previous || Math.hypot((previous[0] - point[0]) * canvas.width, (previous[1] - point[1]) * canvas.height) >= 0.45) {
    stroke.points.push(point);
  }
}

canvas.addEventListener("pointerdown", event => {
  if (!ready || previewUrl || active || event.button !== 0 || comparePointer || compareKey) return;
  event.preventDefault();
  canvas.focus({ preventScroll: true });
  canvas.setPointerCapture(event.pointerId);
  const bounds = canvas.getBoundingClientRect();
  const stroke = {
    id: nextStrokeId++, season: settings.season, tool: settings.tool,
    diameter: settings.diameter / Math.max(canvas.width, canvas.height), strength: settings.strength / 100,
    softness: settings.softness / 100, points: [pointAt(event, bounds)],
  };
  active = { pointer: event.pointerId, stroke };
  pointCursor(event, bounds);
  if (stroke.tool === "protect") drawGuide();
  else changed();
});

window.addEventListener("pointermove", event => {
  const drawing = active?.pointer === event.pointerId;
  if (!drawing && event.target !== canvas) return;
  if (drawing && !(event.buttons & 1)) { endStroke(event, false); return; }
  const bounds = canvas.getBoundingClientRect();
  pointCursor(event, bounds);
  if (!drawing) return;
  const samples = event.getCoalescedEvents?.() ?? [];
  for (const sample of samples) appendPoint(active.stroke, pointAt(sample, bounds));
  appendPoint(active.stroke, pointAt(event, bounds));
  if (active.stroke.tool === "protect") drawGuide();
  else changed();
});

function enclosesArea(points) {
  let area = 0, last = points.at(-1);
  for (const point of points) {
    area += last[0] * point[1] - point[0] * last[1];
    last = point;
  }
  return Math.abs(area) * canvas.width * canvas.height >= 12;
}

function endStroke(event, commit) {
  if (active?.pointer !== event.pointerId) return;
  const { stroke } = active;
  active = null;
  if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
  if (commit) appendPoint(stroke, pointAt(event, canvas.getBoundingClientRect()));
  if (stroke.tool === "protect") {
    if (!commit || !enclosesArea(stroke.points)) {
      if (commit) status.textContent = circleHint;
      drawGuide();
      return;
    }
    history().push({ id: stroke.id, tool: stroke.tool, points: stroke.points });
    settings.tool = "brush";
    refreshSelection();
    updateTools();
    status.textContent = backgroundHint;
  } else if (commit) {
    history().push(stroke);
    status.textContent = stroke.tool === "eraser" ? "这一笔已擦回原图。" : "可换个时令继续画，或按住看原图。";
  }
  changed();
}
// Edge can release capture while the primary button is still down. Track the
// stroke until the pointer actually lifts or cancels, even outside the canvas.
window.addEventListener("pointerup", event => endStroke(event, true));
window.addEventListener("pointercancel", event => endStroke(event, false));
canvas.addEventListener("pointerleave", () => { cursor.hidden = true; });

function undo() {
  if (!ready || active || !history().length) return;
  const action = history().pop();
  if (action.tool === "protect" || action.tool === "clear-protection") refreshSelection();
  status.textContent = history().length ? "已撤销上一步。" : scene.hint;
  changed();
}
byId("undo").addEventListener("click", undo);
byId("clear-protection").addEventListener("click", () => {
  if (!ready || active || !contours.length) return;
  history().push({ id: nextStrokeId++, tool: "clear-protection" });
  refreshSelection();
  status.textContent = "已清除圈选，可以重新圈住主体。";
  changed();
});
byId("fill-background").addEventListener("click", () => {
  if (!ready || active || !contours.length) return;
  history().push({ id: nextStrokeId++, tool: "background", season: settings.season, strength: settings.strength / 100 });
  settings.tool = "brush";
  updateTools();
  status.textContent = "背景已染上" + season().tint + "。";
  changed();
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
  if (!ready || previewUrl || document.querySelector("dialog[open]") || event.target.matches("input, textarea, select")) return;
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
    drawGuide();
    changed();
  }
});

for (const button of document.querySelectorAll("[data-tool]")) {
  button.addEventListener("click", () => {
    settings.tool = button.dataset.tool;
    updateTools();
    if (ready) status.textContent = settings.tool === "protect" ? circleHint
      : settings.tool === "eraser" ? "在笔迹上拖动，可以擦回原图。" : scene.imported ? brushHint : scene.hint;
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
    signature: byId("signature").value.trim(), imported: scene.imported,
  });
}

function prepareExport(format) {
  exportFormat = format;
  exportImages = null;
  byId("inscription").value = titles[format];
  byId("download").disabled = true;
  byId("export-state").textContent = "正在装裱…";
  tip.textContent = format === "single" ? "装裱当前画面，保留每一笔季色。"
    : contours.length ? "圈内保留原色。四季共用笔迹范围，尚未上色时展示整个背景。"
    : "在同一片笔迹上对照四季。画面为空时，装裱四幅完整季景。";
  worker.postMessage({ type: "export", epoch, requestId: ++exportRequest, format, strokes: history() });
}
byId("export-open").addEventListener("click", () => {
  titles.single = scene.imported ? season().tint : season().title;
  titles.quad = scene.quadTitle ?? (scene.imported ? "四时留影" : "山中四时");
  exportDialog.querySelector('[value="single"]').checked = true;
  exportDialog.showModal();
  prepareExport("single");
});
for (const radio of exportDialog.querySelectorAll('[name="format"]')) {
  radio.addEventListener("change", () => prepareExport(radio.value));
}
byId("inscription").addEventListener("input", () => {
  titles[exportFormat] = byId("inscription").value;
  if (exportFormat === "quad") scene.quadTitle = titles.quad;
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
  const scenes = await response.json();
  for (const item of scenes) {
    item.sources = Object.fromEntries(SEASONS.map(({ id }) => [id, artUrl(item.id, id)]));
    item.sources.original = item.sources.summer;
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
      if (ready) status.textContent = contours.length ? backgroundHint : scene.imported ? brushHint : scene.hint;
    });
  }
  updateTools();
  chooseScene(scenes[0]);
  byId("import-open").disabled = false;
}
start().catch(error => showFailure(error.message));
