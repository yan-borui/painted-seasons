import { SEASONS } from "./seasons.js?v=2";

const key = "painted-seasons:draft:" + new URL(".", import.meta.url).pathname;
const uploadKey = key + ":image";

export function saveUploadedImage(image) {
  try {
    sessionStorage.setItem(uploadKey, JSON.stringify(image));
    return true;
  } catch {
    return false;
  }
}
const seasons = new Set(SEASONS.map(season => season.id));

function unit(value) {
  return Number.isFinite(value) && value >= 0 && value <= 1;
}

function usableStroke(stroke) {
  return (stroke?.tool === "brush" || stroke?.tool === "eraser") && seasons.has(stroke.season)
    && Number.isFinite(stroke.diameter) && stroke.diameter > 0
    && unit(stroke.strength) && unit(stroke.softness)
    && Array.isArray(stroke.points) && stroke.points.length > 0
    && stroke.points.every(point => Array.isArray(point) && point.length === 2 && point.every(Number.isFinite))
    && (stroke.widths === undefined || (Array.isArray(stroke.widths) && stroke.widths.length === stroke.points.length
      && stroke.widths.every(width => unit(width) && width > 0)));
}

export function readTabDraft(scenes) {
  let saved;
  try {
    saved = JSON.parse(sessionStorage.getItem(key));
  } catch {
    return null;
  }
  if (saved?.version !== 1 || !saved.drafts || typeof saved.drafts !== "object") return null;
  const drafts = new Map();
  let image = null;
  if (saved.imageId) {
    try {
      const asset = JSON.parse(sessionStorage.getItem(uploadKey));
      if (asset?.id === saved.imageId) image = asset;
    } catch { /* Built-in drafts can still be restored. */ }
  }
  let nextStrokeId = 1;
  for (const { id } of image ? [...scenes, { id: "custom" }] : scenes) {
    const draft = saved.drafts[id];
    if (!Array.isArray(draft?.strokes) || !draft.strokes.every(usableStroke)) continue;
    // Every worker is new after a reload. Give restored and subsequent strokes distinct identities.
    for (const stroke of draft.strokes) stroke.id = nextStrokeId++;
    const titles = {};
    for (const format of ["single", "quad"]) {
      if (typeof draft.titles?.[format] === "string") titles[format] = draft.titles[format];
    }
    drafts.set(id, { strokes: draft.strokes, titles });
  }
  const settings = saved.settings ?? {};
  return {
    drafts, nextStrokeId, image, scene: saved.scene, mode: saved.mode === "direct" ? "direct" : "pyramid",
    season: seasons.has(settings.season) ? settings.season : "autumn",
    tool: settings.tool === "eraser" ? "eraser" : "brush", settings,
    signature: typeof saved.signature === "string" ? saved.signature : "",
  };
}

export function writeTabDraft(drafts, scene, mode, settings, signature, imageId) {
  // Store strokes separately so brush edits never rewrite the image.
  const saved = Object.fromEntries(
    Array.from(drafts, ([id, { strokes, titles }]) => [id, { strokes, titles }]),
  );
  try {
    sessionStorage.setItem(key, JSON.stringify({ version: 1, drafts: saved, scene, imageId, mode, settings, signature }));
    return true;
  } catch {
    return false;
  }
}
