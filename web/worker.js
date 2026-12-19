import { SceneRenderer } from "./preview.js?v=16";
import { SEASONS, artUrl } from "./seasons.js?v=2";
import { synthesizeSeasons } from "./synthesize.js?v=1";

const PROTOCOL = 3;
let epoch = 0;
let scene = null;
let playback = null;

async function loadScene(id, sequence) {
  epoch = sequence;
  scene = null;
  const images = {};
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
      const surface = new OffscreenCanvas(size, size);
      const ctx = surface.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(bitmap, 0, 0);
      images[season] = ctx.getImageData(0, 0, size, size).data;
    } finally {
      bitmap.close();
    }
  }));
  if (epoch !== sequence) return;
  scene = new SceneRenderer(images, size);
  self.postMessage({ type: "ready", protocol: PROTOCOL, epoch, size });
}

function downsamplePreview(rgba, size, target = 128) {
  const out = new Uint8ClampedArray(target * target * 4);
  const scale = size / target;
  for (let y = 0; y < target; y++) {
    const sy0 = Math.floor(y * scale);
    const sy1 = Math.max(sy0 + 1, Math.min(size, Math.floor((y + 1) * scale)));
    for (let x = 0; x < target; x++) {
      const sx0 = Math.floor(x * scale);
      const sx1 = Math.max(sx0 + 1, Math.min(size, Math.floor((x + 1) * scale)));
      let r = 0, g = 0, b = 0, a = 0, count = 0;
      for (let sy = sy0; sy < sy1; sy++) {
        for (let sx = sx0; sx < sx1; sx++) {
          const i = (sy * size + sx) * 4;
          r += rgba[i]; g += rgba[i + 1]; b += rgba[i + 2]; a += rgba[i + 3];
          count++;
        }
      }
      const o = (y * target + x) * 4;
      out[o] = r / count;
      out[o + 1] = g / count;
      out[o + 2] = b / count;
      out[o + 3] = a / count;
    }
  }
  return out;
}

function loadCustomScene(buffer, size, sequence) {
  epoch = sequence;
  scene = null;
  const summer = new Uint8ClampedArray(buffer);
  if (summer.length !== size * size * 4) {
    throw new Error("上传图片的数据尺寸异常，请重新选择图片。");
  }
  const t0 = performance.now();
  const images = synthesizeSeasons(summer, size, size);
  const synthMs = Math.round(performance.now() - t0);
  if (epoch !== sequence) return;
  scene = new SceneRenderer(images, size);
  const previewSize = 128;
  const previews = {};
  const transfer = [];
  for (const { id } of SEASONS) {
    const thumb = downsamplePreview(images[id], size, previewSize);
    previews[id] = thumb.buffer;
    transfer.push(thumb.buffer);
  }
  self.postMessage({ type: "ready", protocol: PROTOCOL, epoch, size, synthMs, engineLabel: "传统算法 v2", previewSize, previews }, transfer);
}

function loadCustomSeasons(rawImages, size, sequence, synthMs, engineLabel) {
  epoch = sequence;
  scene = null;
  const images = {};
  for (const { id } of SEASONS) {
    const arr = new Uint8ClampedArray(rawImages[id]);
    if (arr.length !== size * size * 4) {
      throw new Error("AI 返回的季节图尺寸异常，请重试。");
    }
    images[id] = arr;
  }
  if (epoch !== sequence) return;
  scene = new SceneRenderer(images, size);
  const previewSize = 128;
  const previews = {};
  const transfer = [];
  for (const { id } of SEASONS) {
    const thumb = downsamplePreview(images[id], size, previewSize);
    previews[id] = thumb.buffer;
    transfer.push(thumb.buffer);
  }
  self.postMessage({ type: "ready", protocol: PROTOCOL, epoch, size, synthMs, engineLabel: engineLabel || "AI（FLUX.2 + 几何锚定）", previewSize, previews }, transfer);
}

self.onmessage = async ({ data }) => {
  const { type, epoch: sequence, revision, requestId } = data;
  try {
    if (type === "load") {
      if (data.protocol !== PROTOCOL) {
        self.postMessage({ type: "error", epoch: sequence, message: "画室版本不一致，请强制刷新页面（Ctrl+F5）。" });
        return;
      }
      await loadScene(data.scene, sequence);
      return;
    }
    if (type === "loadCustom") {
      if (data.protocol !== PROTOCOL) {
        self.postMessage({ type: "error", epoch: sequence, message: "画室版本不一致，请强制刷新页面（Ctrl+F5）。" });
        return;
      }
      loadCustomScene(data.buffer, data.size, sequence);
      return;
    }
    if (type === "loadCustomSeasons") {
      if (data.protocol !== PROTOCOL) {
        self.postMessage({ type: "error", epoch: sequence, message: "画室版本不一致，请强制刷新页面（Ctrl+F5）。" });
        return;
      }
      loadCustomSeasons(data.images, data.size, sequence, data.synthMs, data.engineLabel);
      return;
    }
    if (sequence !== epoch || !scene) return;
    let result;
    if (type === "replayEnd") {
      playback = null;
      return;
    } else if (type === "replay") {
      // Share the scene images, but never move the studio's undo cursor or mutate its preview.
      if (data.strokes) {
        playback = { renderer: new SceneRenderer(scene.images, scene.size), strokes: data.strokes };
      }
      if (!playback) return;
      result = playback.renderer.frame(playback.strokes.slice(0, data.index), data.active, data.mode, true);
    } else if (type === "sample") {
      result = scene.sample(data.active, data.mode);
    } else if (type === "frame" && typeof scene.frame === "function") {
      result = scene.frame(data.strokes, data.active, data.mode, data.acceptsFrameRegion === true);
    } else if (data.format === "quad") {
      result = scene.quadSheet(data.strokes, data.mode, data.acceptsQuadRegion === true);
    } else if (type === "export" && typeof scene.singleSheet === "function") {
      result = scene.singleSheet(data.strokes, data.mode);
    } else {
      result = { frames: [scene.render(data.strokes, data.active, data.mode).slice()] };
    }
    const { frames, ...details } = result;
    const buffers = frames.map(frame => frame.buffer);
    self.postMessage({ type, epoch, revision, requestId, size: scene.size, buffers, ...details }, buffers);
  } catch (error) {
    if (sequence === epoch) {
      self.postMessage({ type: "error", operation: type, epoch, requestId, message: error.message });
    }
  }
};
