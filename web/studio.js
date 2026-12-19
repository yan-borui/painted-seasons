import { artUrl, SEASONS } from "./seasons.js?v=2";
import { bindInkPreview, revealLandscape } from "./wash.js?v=1";
import { mountSheet, writeSheetCaption } from "./sheet.js?v=7";
import { createSealStudio } from "./seal.js?v=2";
import { paintControls } from "./ink-controls.js?v=1";
import { createGallery } from "./gallery.js?v=1";
import { trackNib } from "./nib.js?v=1";
import { createBrush, dipBrush } from "./brush.js?v=1";
import { turnLeaf, mountScroll } from "./folio.js?v=1";
import { readTabDraft, writeTabDraft, saveUploadedImage } from "./drafts.js?v=4";

const byId = id => document.getElementById(id);
const canvas = byId("painting");
const ctx = canvas.getContext("2d");
const picture = byId("picture");
const cursor = byId("cursor");
const brush = createBrush(cursor);
const pigments = { spring: "#df7e88", summer: "#42785d", autumn: "#c54a22", winter: "#e3eff5" };
const gallery = createGallery(pigments);
let lastTap, pendingView;
const trial = byId("trial");
const trialToggle = byId("trial-toggle");
const touchOnly = matchMedia("(hover: none) and (pointer: coarse)").matches;
let trialTimer, trialId = 0, trialPointer = null;
if (touchOnly) {
  trialToggle.textContent = "按住试色";
  trialToggle.setAttribute("aria-checked", "false");
}
const status = byId("status");
const exportDialog = byId("export-dialog");
const printCanvas = byId("print-preview");
const previewMat = byId("preview-mat");
const previewScale = byId("preview-scale");
const inscription = byId("inscription");
const titleHint = inscription.placeholder;
const tip = byId("format-hint");
const seals = createSealStudio(printCanvas, byId("seal-tools"), byId("signature"));
let finishScroll;
const PROTOCOL = 3;
let worker, mode = "pyramid";
let drafts = new Map();
const settings = { season: "autumn", tool: "brush", diameter: 88, strength: 88, softness: 55 };
const sliders = ["diameter", "strength", "softness"];
let scenes = [], scene, customScene = null;
const CUSTOM_SIZE = 768;
let customEngine = "fast";
let aiBackend = { available: false, device: null, model: null };
let activeAiJob = null; // { jobId, epoch, pollTimer, tickTimer, startedAt }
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
  const saved = writeTabDraft(drafts, scene.id, mode, settings, byId("signature").value, customScene?.imageId)
    && (!customScene || !!customScene.imageId);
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

function sceneButton(item) {
  const button = choiceButton(byId("scenes"), item.id, item.custom ? "自选画作" : item.name);
  const frame = document.createElement("span");
  frame.className = "scene-art";
  const image = new Image();
  image.alt = "";
  image.draggable = false;
  image.src = item.custom ? item.originalUrl : artUrl(item.id, "summer");
  frame.append(image);
  button.prepend(frame);
  bindInkPreview(button, image);
  return button;
}

function updatePressed(container, id) {
  for (const button of container.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.id === id));
  }
}

function loadBrush() {
  brush.set(pigments[settings.season], settings.diameter, settings.strength);
  paintControls(pigments[settings.season], settings.tool);
}

function updateTools() {
  clearTrial();
  loadBrush();
  if (settings.tool === "eraser") brush.hide();
  cursor.classList.toggle("eraser", settings.tool === "eraser");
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
  if (show) clearTrial();
  picture.classList.toggle("comparing", show);
  byId("compare").setAttribute("aria-pressed", String(show));
}

function updateButtons() {
  byId("clear").disabled = !ready || !history().length;
  byId("mode").disabled = !ready;
  byId("compare").disabled = !ready;
  byId("undo").disabled = !ready || !history().length;
  byId("export-open").disabled = !ready;
  byId("appreciate").disabled = !ready;
  byId("replay").disabled = !ready || !history().length;
  byId("replay").title = history().length ? "逐笔回放作画过程" : "落笔后可回放";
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

let finishReveal, finishTurn;
function chooseScene(next) {
  gallery.close();
  lastTap = pendingView = null;
  finishReveal?.();
  finishTurn?.();
  clearTrial();
  releaseTrialPointer();
  brush.hide();
  if (scene && next.id !== scene.id && ready) {
    const index = item => item.custom ? scenes.length : scenes.indexOf(item);
    finishTurn = turnLeaf(picture, canvas, byId("original"), index(next) > index(scene) ? 1 : -1);
  }
  rememberPainting();
  epoch++;
  scene = next;
  if (!drafts.has(scene.id)) drafts.set(scene.id, { strokes: [], titles: {} });
  ready = busy = false;
  canvas.setAttribute("aria-busy", "true");
  hideAiOverlay();
  cancelActiveAiJob(true);
  active = null;
  comparePointer = compareKey = false;
  cursor.hidden = true;
  picture.classList.remove("ready");
  setComparing();
  byId("retry").hidden = true;
  byId("original").src = next.custom ? next.originalUrl : artUrl(scene.id, "summer");
  byId("original").alt = scene.name + (next.custom ? "原图" : "夏景原画");
  byId("scene-name").textContent = scene.name;
  if (epoch === 1 && !next.custom && !history().length) {
    finishReveal = revealLandscape(picture, byId("original"));
  }
  document.querySelector(".original-note").textContent = next.custom ? "上传原图" : "夏景原画";
  byId("titles").replaceChildren(...Object.values(scene.titles ?? {}).map(title => new Option(title)));
  revision = 0;
  lastSent = -1;
  paintedRevision = displaySavedPainting() ? revision : -1;
  const useAi = next.custom && customEngine === "ai" && aiBackend.available;
  if (paintedRevision === revision) status.textContent = "已显示" + scene.name + "的画稿，正在准备画笔…";
  else if (history().length) status.textContent = "正在还原" + scene.name + "的笔迹…";
  else if (useAi) status.textContent = "正在通过本地 AI（FLUX.2-klein-4B + 几何锚定）合成四季底图，请稍候…";
  else status.textContent = next.custom ? "正在用传统算法合成四季底图…" : "正在载入" + scene.name + "的四季图…";
  updatePressed(byId("scenes"), next.id);
  byId("seasons").style.setProperty("--subject", scene.focus);
  for (const button of byId("seasons").querySelectorAll("button")) {
    const sid = button.dataset.id;
    button.querySelector("img").src = next.custom
      ? (next.previewUrls?.[sid] ?? next.originalUrl)
      : artUrl(scene.id, sid);
  }
  updateButtons();
  worker?.terminate();
  worker = new Worker(new URL("./worker.js?v=20", import.meta.url), { type: "module" });
  worker.onmessage = receive;
  worker.onerror = () => showFailure("画笔未能启动，请强制刷新页面（Ctrl+F5）。");
  if (next.custom) {
    if (useAi) {
      if (next.aiBuffers) {
        postCustomSeasonsToWorker(next.aiBuffers, next.size, next.aiSynthMs ?? 0, "AI（FLUX.2-klein-4B + 几何锚定）");
      } else {
        runAiSynthesis(next, epoch);
      }
    } else {
      const copy = next.summerBuffer.slice();
      worker.postMessage({ type: "loadCustom", protocol: PROTOCOL, epoch, size: next.size, buffer: copy.buffer }, [copy.buffer]);
    }
  } else {
    worker.postMessage({ type: "load", protocol: PROTOCOL, epoch, scene: next.id });
  }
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
  pendingView = null;
  clearTrial();
  revision++;
  canvas.setAttribute("aria-busy", "true");
  scheduleFrame();
  updateButtons();
}

function showFailure(message) {
  gallery.close();
  pendingView = null;
  clearTrial();
  releaseTrialPointer();
  brush.hide();
  ready = busy = false;
  canvas.setAttribute("aria-busy", "false");
  active = null;
  picture.classList.remove("ready");
  cursor.hidden = true;
  status.textContent = message || "画面载入失败。";
  byId("retry").hidden = false;
  if (scene) updateButtons();
}

function previewDataUrl(buffer, size) {
  const c = document.createElement("canvas");
  c.width = c.height = size;
  c.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(buffer), size, size), 0, 0);
  return c.toDataURL("image/png");
}

function enablePainting(customHint) {
  ready = true;
  picture.classList.add("ready");
  status.textContent = history().length ? "已带回这个场景的笔迹。" : (customHint ?? brushHint(settings, scene.hint));
  updateButtons();
}

function receive({ data }) {
  if (data.epoch !== epoch) return;
  if (data.type === "replay" || data.operation === "replay") return gallery.receive(data);
  if (data.type === "sample") {
    if (data.requestId === trialId && data.revision === revision && !active) showTrial(data);
    return;
  }
  if (data.type === "error") {
    if (data.operation === "sample") {
      if (data.requestId === trialId) {
        clearTrial();
        trialToggle.setAttribute("aria-checked", "false");
        status.textContent = "试色暂时不可用，仍可正常落笔。";
      }
      return;
    }
    if (data.operation === "export") {
      if (data.requestId === exportRequest) byId("export-state").textContent = data.message;
    } else showFailure(data.message);
    return;
  }
  if (data.type === "ready") {
    if (data.protocol !== PROTOCOL) return showFailure("画室版本不一致，请强制刷新页面（Ctrl+F5）。");
    originalSize = data.size;
    if (data.previews && scene?.custom) {
      scene.previewUrls = {};
      for (const { id } of SEASONS) {
        scene.previewUrls[id] = previewDataUrl(data.previews[id], data.previewSize);
      }
      for (const button of byId("seasons").querySelectorAll("button")) {
        button.querySelector("img").src = scene.previewUrls[button.dataset.id];
      }
      scene.lastSynthMs = data.synthMs;
      scene.lastEngineLabel = data.engineLabel || "传统算法 v2";
    }
    if (canvas.width !== data.size || canvas.height !== data.size) {
      canvas.width = canvas.height = data.size;
      paintedRevision = -1;
    }
    const formatDuration = ms => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`);
    const readyHint = scene?.custom && scene.lastSynthMs != null
      ? `已用${scene.lastEngineLabel || "传统算法"}合成四季底图（${formatDuration(scene.lastSynthMs)}），可直接落笔局部换季。`
      : undefined;
    if (paintedRevision === revision) enablePainting(readyHint);
    sendFrame();
  } else if (data.type === "frame") {
    busy = false;
    if (data.buffers.length) drawFrame(data);
    paintedRevision = data.revision;
    if (paintedRevision === revision) {
      const formatDuration = ms => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`);
      const readyHint = scene?.custom && scene.lastSynthMs != null
        ? `已用${scene.lastEngineLabel || "传统算法"}合成四季底图（${formatDuration(scene.lastSynthMs)}），可直接落笔局部换季。`
        : undefined;
      if (!ready) enablePainting(readyHint);
      canvas.setAttribute("aria-busy", "false");
      if (pendingView) showGallery(pendingView.play);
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
    seals.afterMount(scene.custom ? scene.sealId : scene.id, exportFormat);
    byId("export-state").textContent = "";
    byId("download").disabled = false;
    if (previewScale) previewScale.disabled = false;
    finishScroll = mountScroll(printCanvas);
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

function dab(point) {
  return {
    season: settings.season, tool: settings.tool, diameter: settings.diameter / originalSize,
    widths: settings.tool === "brush" ? [1] : undefined,
    strength: settings.strength / 100, softness: settings.softness / 100, points: [point],
  };
}

// An idle pointer gets one worker-rendered patch on a separate, disposable layer.
function clearTrial() {
  clearTimeout(trialTimer);
  trialId++;
  trial.hidden = true;
}

function queueTrial(event, bounds) {
  clearTrial();
  if (trialToggle.getAttribute("aria-checked") !== "true" || compareKey || comparePointer) return;
  if (trialPointer == null && (touchOnly || event.pointerType === "touch" || event.buttons)) return;
  const point = pointAt(event, bounds);
  const requestId = trialId;
  trialTimer = setTimeout(() => {
    if (!ready || active || busy || paintedRevision !== revision || cursor.hidden || document.querySelector("dialog[open]")) return;
    worker.postMessage({ type: "sample", requestId, mode, epoch, revision, active: dab(point) });
  }, trialPointer == null ? 240 : 55);
}

function showTrial({ buffers, size, region }) {
  const { left, top, right, bottom } = region;
  trial.width = right - left;
  trial.height = bottom - top;
  trial.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(buffers[0]), trial.width, trial.height), 0, 0);
  const percent = px => (100 * px / size) + "%";
  Object.assign(trial.style, { left: percent(left), top: percent(top), width: percent(trial.width), height: percent(trial.height) });
  trial.hidden = false;
}

function releaseTrialPointer() {
  if (trialPointer == null) return;
  if (canvas.hasPointerCapture(trialPointer)) canvas.releasePointerCapture(trialPointer);
  trialPointer = null;
  trialToggle.setAttribute("aria-checked", "false");
  hideTool();
}

trialToggle.addEventListener("click", () => {
  clearTrial();
  const enabled = trialToggle.getAttribute("aria-checked") !== "true";
  trialToggle.setAttribute("aria-checked", String(enabled));
  if (touchOnly && ready) status.textContent = enabled ? "按住画面试色，松手后恢复作画。" : brushHint(settings, scene.hint);
});

function hideTool() {
  clearTrial();
  brush.hide();
  cursor.hidden = true;
}

function pointCursor(event, bounds) {
  const x = event.clientX - bounds.left;
  const y = event.clientY - bounds.top;
  if (!ready || (event.pointerType === "touch" && !active && trialPointer == null)
      || x < 0 || x > bounds.width || y < 0 || y > bounds.height) {
    hideTool();
    return;
  }
  const diameter = active?.stroke.diameter ?? settings.diameter / originalSize;
  cursor.style.setProperty("--diameter", diameter * bounds.width + "px");
  cursor.style.setProperty("--point", `translate(${x}px, ${y}px)`);
  cursor.hidden = false;
  brush.move(event, Boolean(active));
  if (!active) queueTrial(event, bounds);
}

canvas.addEventListener("pointerdown", event => {
  if (!ready || active || trialPointer != null || event.button !== 0 || comparePointer || compareKey) return;
  event.preventDefault();
  clearTrial();
  canvas.focus({ preventScroll: true });
  canvas.setPointerCapture(event.pointerId);
  const bounds = canvas.getBoundingClientRect();
  if (touchOnly && trialToggle.getAttribute("aria-checked") === "true") {
    trialPointer = event.pointerId;
    pointCursor(event, bounds);
    return;
  }
  const stroke = { id: nextStrokeId++, ...dab(pointAt(event, bounds)) };
  active = { pointer: event.pointerId, stroke, down: event, startRevision: revision,
    append: trackNib(stroke, event, originalSize) };
  pointCursor(event, bounds);
  changed();
});

document.addEventListener("pointermove", event => {
  if (trialPointer != null && event.pointerId !== trialPointer) return;
  const drawing = active?.pointer === event.pointerId;
  if (!drawing && (active || event.target !== canvas)) return;
  const bounds = canvas.getBoundingClientRect();
  pointCursor(event, bounds);
  if (!drawing) return;
  const samples = event.getCoalescedEvents?.() ?? [];
  for (const sample of samples) active.append(pointAt(sample, bounds), sample);
  active.append(pointAt(event, bounds), event);
  changed();
});

function endStroke(event, commit) {
  if (trialPointer === event.pointerId) {
    releaseTrialPointer();
    status.textContent = brushHint(settings, scene.hint);
    return;
  }
  if (active?.pointer !== event.pointerId) return;
  if (!commit || event.pointerType === "touch") hideTool();
  else brush.lift();
  let openView = false;
  if (commit) {
    const bounds = canvas.getBoundingClientRect();
    active.append(pointAt(event, bounds), event);
    const { down, stroke } = active;
    const [x, y] = stroke.points[0];
    const tolerance = event.pointerType === "touch" ? 10 : 4;
    const tap = event.timeStamp - down.timeStamp < 350 &&
      stroke.points.every(([u, v]) => Math.hypot(u - x, v - y) * bounds.width <= tolerance);
    // Only a matching pair of taps opens the gallery. Restore the state
    // before the first dab and wait for its frame before taking a snapshot.
    openView = tap && lastTap && lastTap.stroke === history().at(-1) && lastTap.revision === active.startRevision
      && stroke.tool === lastTap.stroke.tool && stroke.season === lastTap.stroke.season
      && lastTap.type === event.pointerType && down.timeStamp - lastTap.time < 350
      && Math.hypot(down.clientX - lastTap.x, down.clientY - lastTap.y) <= tolerance * 1.5;
    if (openView) history().pop();
    else history().push(stroke);
    lastTap = tap && !openView ? { x: down.clientX, y: down.clientY, type: event.pointerType,
      time: event.timeStamp, revision: revision + 1, stroke } : null;
    status.textContent = openView ? brushHint(settings, scene.hint)
      : brushHint(stroke, "可换个时令继续画，或按住看原图。");
  }
  active = null;
  if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
  if (commit || draftDirty) queueTabSave();
  changed();
  if (openView) showGallery(false);
}
// Edge may report the previous capture release during the next stroke. The
// pointer lifecycle still ends at pointerup/cancel, including outside canvas.
document.addEventListener("pointerup", event => endStroke(event, true));
document.addEventListener("pointercancel", event => endStroke(event, false));
canvas.addEventListener("pointerenter", event => {
  if (!active) pointCursor(event, canvas.getBoundingClientRect());
});
canvas.addEventListener("pointerleave", event => {
  if (!active || active.pointer === event.pointerId) hideTool();
});
window.addEventListener("scroll", hideTool, { passive: true });
window.addEventListener("resize", hideTool);

function undo() {
  if (!ready || active || !history().length) return;
  history().pop();
  queueTabSave();
  status.textContent = history().length ? "已撤销上一笔。" : brushHint(settings, scene.hint);
  changed();
}
function displayMode() {
  byId("mode").querySelector("span").textContent = mode === "direct" ? "直接覆盖" : "多尺度融合";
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
  releaseTrialPointer();
  hideTool();
  setComparing();
  if (active) {
    active = null;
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
  clearTrial();
  loadBrush();
  const unit = key === "diameter" ? " px" : "%";
  byId(key + "-value").textContent = slider.value + unit;
  slider.setAttribute("aria-valuetext", slider.value + unit);
}
for (const key of sliders) {
  byId(key).addEventListener("input", () => { updateSlider(key); queueTabSave(); });
  updateSlider(key);
}

function showGallery(play) {
  pendingView = null;
  if (!ready || active || document.querySelector("dialog[open]") || (play && !history().length)) return;
  if (paintedRevision !== revision || busy) {
    pendingView = { play };
    return;
  }
  lastTap = null;
  releaseTrialPointer();
  hideTool();
  finishReveal?.();
  finishTurn?.();
  comparePointer = compareKey = false;
  setComparing();
  const target = worker, sequence = epoch;
  gallery.open(canvas, scene.name, history(), data => target.postMessage({ ...data, mode, epoch: sequence }), play);
}
byId("appreciate").addEventListener("click", () => showGallery(false));
byId("replay").addEventListener("click", () => showGallery(true));
canvas.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.repeat) {
    event.preventDefault();
    showGallery(false);
  }
});

function sheetDetails() {
  return {
    scene: scene.name, format: exportFormat, title: (currentDraft().titles[exportFormat] ?? automaticTitle).trim(),
    signature: byId("signature").value.trim(),
  };
}

function updateCaption() {
  if (byId("download").disabled) return;
  seals.beforeCaption();
  writeSheetCaption(printCanvas, sheetDetails());
  seals.afterCaption();
}

printCanvas.addEventListener("sealcaption", event => {
  writeSheetCaption(printCanvas, sheetDetails(), event.detail.showDefaultSeal);
});

function suggestedSingleTitle(seasons) {
  if (!seasons || seasons.length > 1) return scene.titles?.mixed ?? scene.name;
  return scene.titles?.[seasons[0] ?? "summer"] ?? scene.name;
}

function inspectSheet(enabled, point) {
  finishScroll?.();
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
  if (event.defaultPrevented || seals.isPlacing() || !previewScale || previewScale.disabled || exportDialog.classList.contains("inspecting")) return;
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
  seals.beforeMount();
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
  hideTool();
  finishTurn?.();
  finishReveal?.();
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
  seals.close();
  exportRequest++;
  byId("download").disabled = true;
  if (previewScale) previewScale.disabled = true;
  inspectSheet(false);
  printCanvas.width = 0;
  printCanvas.height = 0;
});
byId("help-open").addEventListener("click", () => {
  hideTool();
  byId("help-dialog").showModal();
});
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.querySelector(".close-dialog").addEventListener("click", () => dialog.close());
}
function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("无法读取图片文件"));
    reader.readAsDataURL(file);
  });
}

async function dataUrlToRgba(dataUrl, size) {
  const res = await fetch(dataUrl);
  const blob = await res.blob();
  const bmp = await createImageBitmap(blob);
  try {
    const surface = document.createElement("canvas");
    surface.width = surface.height = size;
    const sctx = surface.getContext("2d", { willReadFrequently: true });
    sctx.drawImage(bmp, 0, 0, size, size);
    return sctx.getImageData(0, 0, size, size).data;
  } finally {
    bmp.close();
  }
}

function postCustomSeasonsToWorker(buffersMap, size, synthMs, engineLabel) {
  const images = {};
  const transfer = [];
  for (const { id } of SEASONS) {
    const copy = buffersMap[id].slice();
    images[id] = copy.buffer;
    transfer.push(copy.buffer);
  }
  worker.postMessage(
    { type: "loadCustomSeasons", protocol: PROTOCOL, epoch, size, images, synthMs, engineLabel },
    transfer,
  );
}

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function showAiOverlay(message, progress = 0.04) {
  const overlay = byId("ai-overlay");
  if (!overlay) return;
  overlay.hidden = false;
  byId("ai-overlay-msg").textContent = message;
  byId("ai-progress-bar").style.width = `${Math.max(4, Math.min(100, Math.round(progress * 100)))}%`;
}

function hideAiOverlay() {
  const overlay = byId("ai-overlay");
  if (overlay) overlay.hidden = true;
}

function updateAiMeta(elapsedSec) {
  const el = byId("ai-overlay-meta");
  if (!el) return;
  const speedHint = aiBackend.device === "cuda"
    ? "独显约 10–15 秒"
    : "16G Mac 约需 2–4 分钟，独显约 10 秒";
  el.textContent = `已等待 ${formatClock(elapsedSec)} · ${speedHint}（首次需加载模型）`;
}

function cancelActiveAiJob(silent = false) {
  if (!activeAiJob) return;
  const { jobId, pollTimer, tickTimer } = activeAiJob;
  clearTimeout(pollTimer);
  clearInterval(tickTimer);
  activeAiJob = null;
  if (jobId) {
    fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" }).catch(() => {});
  }
  hideAiOverlay();
  if (!silent) {
    status.textContent = "已取消本地 AI 合成，可随时切换引擎重试。";
  }
}

async function runAiSynthesis(targetScene, jobEpoch) {
  const startedAt = Date.now();
  showAiOverlay("正在提交图片到本地 AI 引擎（FLUX.2-klein-4B + 几何锚定）…", 0.04);
  updateAiMeta(0);
  const tickTimer = setInterval(() => {
    if (!activeAiJob || activeAiJob.epoch !== jobEpoch) return;
    updateAiMeta((Date.now() - startedAt) / 1000);
  }, 1000);
  activeAiJob = { jobId: null, epoch: jobEpoch, pollTimer: 0, tickTimer, startedAt };

  try {
    const res = await fetch("/api/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image: targetScene.rawDataUrl || targetScene.originalUrl, geoLock: true, seed: 42 }),
    });
    if (!res.ok) throw new Error(`本地 AI 服务返回异常（${res.status}）`);
    const { jobId } = await res.json();
    if (!activeAiJob || activeAiJob.epoch !== jobEpoch || epoch !== jobEpoch) {
      fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" }).catch(() => {});
      return;
    }
    activeAiJob.jobId = jobId;

    const poll = async () => {
      if (!activeAiJob || activeAiJob.epoch !== jobEpoch || epoch !== jobEpoch) return;
      try {
        const jr = await fetch(`/api/jobs/${jobId}`, { cache: "no-store" });
        if (!jr.ok) throw new Error(`查询生成进度失败（${jr.status}）`);
        const job = await jr.json();
        if (!activeAiJob || activeAiJob.epoch !== jobEpoch || epoch !== jobEpoch) return;

        showAiOverlay(job.message || "正在生成四季底图…", job.progress ?? 0.1);
        status.textContent = job.message || status.textContent;

        if (job.status === "done" && job.images) {
          clearInterval(activeAiJob.tickTimer);
          activeAiJob = null;
          showAiOverlay("正在载入四季高清画心到画布…", 0.98);
          const aiBuffers = {};
          for (const { id } of SEASONS) {
            aiBuffers[id] = await dataUrlToRgba(job.images[id], targetScene.size);
          }
          if (epoch !== jobEpoch) return;
          targetScene.aiBuffers = aiBuffers;
          targetScene.aiSynthMs = Math.round((job.elapsedSec ?? ((Date.now() - startedAt) / 1000)) * 1000);
          hideAiOverlay();
          postCustomSeasonsToWorker(aiBuffers, targetScene.size, targetScene.aiSynthMs, "AI（FLUX.2-klein-4B + 几何锚定）");
          return;
        }
        if (job.status === "cancelled") {
          clearInterval(activeAiJob.tickTimer);
          activeAiJob = null;
          hideAiOverlay();
          return;
        }
        if (job.status === "error") {
          throw new Error(job.error || job.message || "AI 合成失败");
        }
        activeAiJob.pollTimer = setTimeout(poll, 1200);
      } catch (err) {
        if (!activeAiJob || activeAiJob.epoch !== jobEpoch) return;
        clearInterval(activeAiJob.tickTimer);
        activeAiJob = null;
        hideAiOverlay();
        showFailure(err.message + "（可点「前端极速」立即离线合成）");
      }
    };
    activeAiJob.pollTimer = setTimeout(poll, 700);
  } catch (err) {
    if (!activeAiJob || activeAiJob.epoch !== jobEpoch) return;
    clearInterval(activeAiJob.tickTimer);
    activeAiJob = null;
    hideAiOverlay();
    showFailure(err.message + "（请确认已运行 tools/studio_ai_server.py，或切回「前端极速」）");
  }
}

function updateEngineUI() {
  const engine = customEngine === "ai" && aiBackend.available ? "AI 精细" : "前端极速";
  byId("engine-open").title = "图片合成方式 · " + engine;
  byId("engine-open").setAttribute("aria-label", "选择图片合成方式，当前为" + engine);
  for (const btn of document.querySelectorAll(".engine-switch button")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.engine === customEngine));
  }
  const badge = byId("ai-badge");
  const hint = byId("ai-hint");
  if (badge) {
    badge.classList.toggle("online", aiBackend.available);
    badge.textContent = aiBackend.available
      ? `本地 AI 就绪 (${(aiBackend.device || "cpu").toUpperCase()})`
      : "仅前端极速";
  }
  if (hint) {
    if (customEngine === "ai" && !aiBackend.available) {
      hint.hidden = false;
      hint.innerHTML = "本地 AI 未连接，上传时会使用前端极速。启动 <code>tools/studio_ai_server.py</code> 后，请在新打开的画室使用 AI 精细。";
    } else if (customEngine === "ai" && aiBackend.available) {
      hint.hidden = false;
      hint.textContent = "已启用 FLUX.2-klein-4B + 几何轨迹锚定；生成四季耗时较长，画面会显示进度与等待提示。";
    } else {
      hint.hidden = true;
    }
  }
}

async function probeAiBackend() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 1500);
  try {
    const res = await fetch("/api/health", { signal: ctrl.signal, cache: "no-store" });
    if (res.ok) {
      const info = await res.json();
      if (info?.ok) {
        aiBackend = { available: true, device: info.device, model: info.model };
        customEngine = "ai";
      }
    }
  } catch {
    aiBackend = { available: false, device: null, model: null };
  } finally {
    clearTimeout(timer);
    updateEngineUI();
  }
}

for (const btn of document.querySelectorAll(".engine-switch button")) {
  btn.addEventListener("click", () => {
    const nextEngine = btn.dataset.engine;
    if (nextEngine === customEngine) return;
    customEngine = nextEngine;
    updateEngineUI();
    if (scene?.custom) {
      chooseScene(customScene);
    }
  });
}
byId("ai-fallback-fast")?.addEventListener("click", () => {
  cancelActiveAiJob(true);
  customEngine = "fast";
  updateEngineUI();
  if (customScene) chooseScene(customScene);
});
byId("ai-cancel")?.addEventListener("click", () => {
  cancelActiveAiJob(false);
});

async function loadUploadedFile(file, restoredImage = null, select = true) {
  if (!file || !file.type.startsWith("image/")) {
    status.textContent = "请选择 PNG、JPG 或 WebP 格式的图片文件。";
    return;
  }
  status.textContent = "正在读取图片并裁切为方形画心…";
  let bitmap;
  try {
    const rawDataUrl = restoredImage?.url ?? await fileToDataUrl(file);
    bitmap = await createImageBitmap(file);
    const side = Math.min(bitmap.width, bitmap.height);
    const sx = Math.floor((bitmap.width - side) / 2);
    const sy = Math.floor((bitmap.height - side) / 2);
    const surface = document.createElement("canvas");
    surface.width = surface.height = CUSTOM_SIZE;
    const sctx = surface.getContext("2d", { willReadFrequently: true });
    sctx.fillStyle = "#ffffff";
    sctx.fillRect(0, 0, CUSTOM_SIZE, CUSTOM_SIZE);
    sctx.imageSmoothingQuality = "high";
    sctx.drawImage(bitmap, sx, sy, side, side, 0, 0, CUSTOM_SIZE, CUSTOM_SIZE);
    const summerBuffer = sctx.getImageData(0, 0, CUSTOM_SIZE, CUSTOM_SIZE).data;
    const originalUrl = surface.toDataURL("image/png");
    const stem = (file.name || "").replace(/\.[^.]+$/, "").trim();
    const label = stem ? stem.slice(0, 6) : "自选画作";
    customScene = {
      id: "custom",
      name: label,
      hint: "四季底图已就绪，直接落笔即可局部换季。",
      titles: {
        spring: label + "春色",
        summer: label + "清夏",
        autumn: label + "秋韵",
        winter: label + "初雪",
        mixed: label + "小景",
        quad: label + "四时",
      },
      focus: "50% 50%",
      custom: true,
      size: CUSTOM_SIZE,
      summerBuffer,
      originalUrl,
      rawDataUrl,
      aiBuffers: null,
      aiSynthMs: null,
      previewUrls: null,
      lastSynthMs: null,
      lastEngineLabel: null,
    };
    if (restoredImage) {
      customScene.sealId = restoredImage.id;
      customScene.imageId = restoredImage.id;
    } else {
      const id = crypto.getRandomValues(new Uint32Array(4)).join("-");
      customScene.sealId = id;
      const asset = { id, name: file.name, url: rawDataUrl };
      if (saveUploadedImage(asset) || saveUploadedImage({ ...asset, url: originalUrl })) customScene.imageId = id;
      drafts.set("custom", { strokes: [], titles: {} });
    }
    let button = byId("scenes").querySelector('button[data-id="custom"]');
    if (!button) {
      button = sceneButton(customScene);
      button.addEventListener("click", () => {
        if (!customScene || scene?.id === "custom") return;
        chooseScene(customScene);
        queueTabSave();
      });
    } else {
      button.querySelector("img").src = customScene.originalUrl;
    }
    if (select) {
      chooseScene(customScene);
      queueTabSave();
    }
  } catch {
    showFailure("无法解码这张图片，请换一张 PNG 或 JPG 重试。");
  } finally {
    bitmap?.close();
  }
}

const uploadInput = byId("custom-upload");
byId("upload-trigger")?.addEventListener("click", () => uploadInput?.click());
uploadInput?.addEventListener("change", () => {
  const file = uploadInput.files?.[0];
  uploadInput.value = "";
  if (file) loadUploadedFile(file);
});
picture.addEventListener("dragover", event => {
  if (event.dataTransfer?.types?.includes("Files")) {
    event.preventDefault();
    picture.classList.add("drag-over");
  }
});
picture.addEventListener("dragleave", () => picture.classList.remove("drag-over"));
picture.addEventListener("drop", event => {
  event.preventDefault();
  picture.classList.remove("drag-over");
  const file = event.dataTransfer?.files?.[0];
  if (file) loadUploadedFile(file);
});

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
    const button = sceneButton(item);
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
    const pool = document.createElement("span");
    pool.className = "ink-pool";
    const img = document.createElement("img");
    img.alt = "";
    img.draggable = false;
    pool.append(img);
    sample.append(pool);
    button.prepend(sample);
    button.style.setProperty("--swatch", pigments[item.id]);
    button.addEventListener("click", () => {
      dipBrush(sample, pigments[item.id]);
      settings.season = item.id;
      settings.tool = "brush";
      updateTools();
      queueTabSave();
      if (ready) status.textContent = brushHint(settings, scene.hint);
    });
  }
  updateTools();
  probeAiBackend();
  if (saved?.image) {
    const blob = await (await fetch(saved.image.url)).blob();
    const file = new File([blob], saved.image.name, { type: blob.type });
    await loadUploadedFile(file, saved.image, saved.scene === "custom");
  }
  if (!scene) chooseScene(scenes.find(item => item.id === saved?.scene) ?? scenes[0]);
}
start().catch(error => showFailure(error.message));
