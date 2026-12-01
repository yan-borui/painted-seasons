import { SceneRenderer } from "./preview.js?v=14";
import { SEASONS, artUrl } from "./seasons.js?v=2";

const PROTOCOL = 3;
let epoch = 0;
let scene = null;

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
    if (sequence !== epoch || !scene) return;
    let result;
    if (type === "frame" && typeof scene.frame === "function") {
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
