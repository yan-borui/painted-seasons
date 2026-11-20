import { blend, preparePainting, StrokeMasks } from "./blend.js";
import { SEASONS, artUrl } from "./seasons.js";

const PREVIEW_SIZE = 384;
let epoch = 0;
let scene = null;

async function loadScene(id, sequence) {
  epoch = sequence;
  scene = null;
  const full = {}, small = {};
  let size;
  await Promise.all(SEASONS.map(async ({ id: season }) => {
    const response = await fetch(artUrl(id, season));
    if (!response.ok) throw new Error("有一幅季节图尚未载入，请重试。");
    const bitmap = await createImageBitmap(await response.blob());
    try {
      if (bitmap.width !== bitmap.height || (size && size !== bitmap.width)) {
        throw new Error("同一场景的四张素材需要使用相同的方形画幅。");
      }
      size = bitmap.width;
      for (const [target, pixels] of [[full, size], [small, PREVIEW_SIZE]]) {
        const surface = new OffscreenCanvas(pixels, pixels);
        const ctx = surface.getContext("2d", { willReadFrequently: true });
        ctx.imageSmoothingQuality = "high";
        ctx.drawImage(bitmap, 0, 0, pixels, pixels);
        target[season] = ctx.getImageData(0, 0, pixels, pixels).data;
      }
    } finally {
      bitmap.close();
    }
  }));
  if (epoch !== sequence) return;
  scene = {
    full: { size, images: full, masks: new StrokeMasks(size) },
    small: { size: PREVIEW_SIZE, images: small, masks: new StrokeMasks(PREVIEW_SIZE) },
  };
  self.postMessage({ type: "ready", epoch, size });
}

function renderScene(strokes, active, format) {
  const source = active ? scene.small : scene.full;
  const masks = source.masks.read(strokes, active);
  const { images, size } = source;
  if (!masks.coverage.some(value => value > 0)) {
    const ids = format === "quad" ? SEASONS.map(season => season.id) : ["summer"];
    return { size, buffers: ids.map(id => images[id].slice().buffer) };
  }
  source.painting ??= preparePainting(images, size);
  if (format === "quad") {
    const buffers = SEASONS.map(({ id }) => id === "summer"
      ? images.summer.slice().buffer
      : blend(source.painting, { [id]: masks.coverage }).buffer);
    return { size, buffers };
  }
  return { size, buffers: [blend(source.painting, masks).buffer] };
}

self.onmessage = async ({ data }) => {
  const { type, epoch: sequence, revision, requestId } = data;
  try {
    if (type === "load") {
      await loadScene(data.scene, sequence);
      return;
    }
    if (sequence !== epoch || !scene) return;
    const result = renderScene(data.strokes, data.active ?? null, data.format);
    self.postMessage({ type, epoch, revision, requestId, ...result }, result.buffers);
  } catch (error) {
    if (sequence === epoch) {
      self.postMessage({ type: "error", operation: type, epoch, requestId, message: error.message });
    }
  }
};
