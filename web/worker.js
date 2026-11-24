import { blend, preparePainting, StrokeMasks } from "./blend.js?protocol=2";
import { referencePalette, seasonalColors } from "./palette.js";
import { sourceForDecode } from "./orientation.js";
import { keepOriginal, selectedContours } from "./selection.js";
import { SEASONS, artUrl } from "./seasons.js?protocol=2";

const PREVIEW_SIZE = 384;
const IMPORT_SIZE = 768;
let epoch = 0, latestImport = 0;
let scene = null, reference = null;

function fit(width, height, limit) {
  const scale = Math.min(1, limit / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

function raster(bitmap, { width, height }, orientation = 1) {
  const ctx = new OffscreenCanvas(width, height).getContext("2d", { willReadFrequently: true });
  ctx.imageSmoothingQuality = "high";
  const sideways = orientation >= 5;
  const w = sideways ? height : width, h = sideways ? width : height;
  switch (orientation) {
    case 2: ctx.setTransform(-1, 0, 0, 1, w, 0); break;
    case 3: ctx.setTransform(-1, 0, 0, -1, w, h); break;
    case 4: ctx.setTransform(1, 0, 0, -1, 0, h); break;
    case 5: ctx.setTransform(0, 1, 1, 0, 0, 0); break;
    case 6: ctx.setTransform(0, 1, -1, 0, h, 0); break;
    case 7: ctx.setTransform(0, -1, -1, 0, h, w); break;
    case 8: ctx.setTransform(0, -1, 1, 0, 0, w); break;
  }
  ctx.drawImage(bitmap, 0, 0, w, h);
  return ctx.getImageData(0, 0, width, height);
}

async function bitmapFrom(url, options = {}) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("有一幅画未能载入，请重试。");
  return createImageBitmap(await response.blob(), options);
}

async function readReference() {
  const response = await fetch(new URL("./scenes.json", import.meta.url));
  if (!response.ok) throw new Error("无法读取内置画作的色板。");
  const stacks = [];
  for (const entry of await response.json()) {
    const stack = {};
    for (const { id } of SEASONS) {
      const bitmap = await bitmapFrom(artUrl(entry.id, id), { resizeWidth: 64, resizeHeight: 64, resizeQuality: "high" });
      try { stack[id] = raster(bitmap, bitmap).data; }
      finally { bitmap.close(); }
    }
    stacks.push(stack);
  }
  return referencePalette(stacks);
}

async function readFile(file) {
  const { blob, orientation } = await sourceForDecode(file);
  let bitmap;
  try {
    bitmap = await createImageBitmap(blob, { imageOrientation: "from-image" });
    const dimensions = orientation >= 5 ? fit(bitmap.height, bitmap.width, IMPORT_SIZE)
      : fit(bitmap.width, bitmap.height, IMPORT_SIZE);
    return raster(bitmap, dimensions, orientation);
  } catch {
    throw new Error("无法读取这张图片，请重新选择或另存为 PNG。");
  } finally {
    bitmap?.close();
  }
}

async function prepareImport(file, requestId) {
  latestImport = requestId;
  const image = await readFile(file);
  if (latestImport !== requestId) return;
  const { width, height } = image;
  const surface = new OffscreenCanvas(width, height);
  const ctx = surface.getContext("2d");
  ctx.putImageData(image, 0, 0);
  const original = await surface.convertToBlob({ type: "image/png" });
  if (latestImport !== requestId) return;
  self.postMessage({ type: "import-preview", requestId, width, height, original });
  reference ??= readReference().catch(error => { reference = null; throw error; });
  const palette = await reference;
  if (latestImport !== requestId) return;
  const colors = seasonalColors(image, palette);
  const blobs = { original };
  for (const [id, pixels] of Object.entries(colors)) {
    ctx.putImageData(new ImageData(pixels, width, height), 0, 0);
    blobs[id] = await surface.convertToBlob({ type: "image/png" });
    if (latestImport !== requestId) return;
  }
  self.postMessage({ type: "imported", requestId, width, height, blobs });
}

async function loadScene(sources, sequence) {
  epoch = sequence;
  scene = null;
  const decoded = new Map();
  for (const url of new Set(Object.values(sources))) {
    const bitmap = await bitmapFrom(url);
    try {
      if (sequence !== epoch) return;
      const full = raster(bitmap, bitmap);
      const preview = fit(full.width, full.height, PREVIEW_SIZE);
      const small = Math.max(full.width, full.height) <= PREVIEW_SIZE ? full : raster(bitmap, preview);
      decoded.set(url, { full, small });
    } finally { bitmap.close(); }
  }
  function resolution(key) {
    const { width, height } = decoded.get(sources.original)[key];
    const images = {};
    for (const [id, url] of Object.entries(sources)) {
      const image = decoded.get(url)[key];
      if (image.width !== width || image.height !== height) throw new Error("同一场景的季节图需要相同尺寸。");
      images[id] = image.data;
    }
    return { width, height, images, masks: new StrokeMasks(width, height) };
  }
  const full = resolution("full");
  scene = { full, small: Math.max(full.width, full.height) <= PREVIEW_SIZE ? full : resolution("small") };
  self.postMessage({ type: "ready", epoch, width: full.width, height: full.height });
}

function renderScene(strokes, active, format) {
  const source = active && !selectedContours(strokes).length ? scene.small : scene.full;
  const masks = source.masks.read(strokes, active);
  const { images, width, height } = source;
  let buffers;
  if (!masks.coverage.some(value => value > 0)) {
    const ids = format === "quad" ? SEASONS.map(season => season.id) : ["original"];
    buffers = ids.map(id => keepOriginal(images[id], images.original, source.masks.protection).buffer);
  } else {
    source.painting ??= preparePainting(images, width, height);
    buffers = format === "quad"
      ? SEASONS.map(({ id }) => blend(source.painting, { [id]: masks.coverage }).buffer)
      : [blend(source.painting, masks).buffer];
  }
  return { width, height, buffers };
}

async function renderSwatches(strokes, sequence, requestId) {
  const { full } = scene;
  full.masks.read(strokes);
  const { width, height, images } = full;
  const protection = full.masks.protection;
  const surface = new OffscreenCanvas(width, height);
  const small = fit(width, height, 192);
  const thumb = new OffscreenCanvas(small.width, small.height);
  const ctx = thumb.getContext("2d");
  ctx.imageSmoothingQuality = "high";
  const blobs = {};
  for (const { id } of SEASONS) {
    const pixels = keepOriginal(images[id], images.original, protection);
    surface.getContext("2d").putImageData(new ImageData(pixels, width, height), 0, 0);
    ctx.clearRect(0, 0, thumb.width, thumb.height);
    ctx.drawImage(surface, 0, 0, thumb.width, thumb.height);
    blobs[id] = await thumb.convertToBlob({ type: "image/png" });
    if (sequence !== epoch) return;
  }
  self.postMessage({ type: "swatches", epoch: sequence, requestId, blobs });
}

self.onmessage = async ({ data }) => {
  const { type, epoch: sequence, revision, requestId } = data;
  try {
    if (type === "import") return await prepareImport(data.file, requestId);
    if (type === "load") return await loadScene(data.sources, sequence);
    if (sequence !== epoch || !scene) return;
    if (type === "swatches") return await renderSwatches(data.strokes, sequence, requestId);
    const result = renderScene(data.strokes, data.active ?? null, data.format);
    self.postMessage({ type, epoch, revision, requestId, ...result }, result.buffers);
  } catch (error) {
    if (type === "import" || sequence === epoch) {
      self.postMessage({ type: "error", operation: type, epoch: sequence, requestId, message: error.message });
    }
  }
};
