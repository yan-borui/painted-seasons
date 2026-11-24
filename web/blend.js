import { SEASONS } from "./seasons.js?protocol=2";
import { contourMask } from "./selection.js";

// Each level retains its dimensions so odd widths and heights reconstruct on
// exactly the same pixel grid used by the decomposition.
const LEVELS = 5;
const TARGETS = SEASONS.map(({ id }) => id);

function reduceAxis(input, lines, length, channels, vertical) {
  const reduced = Math.ceil(length / 2);
  const output = new Float32Array(lines * reduced * channels);
  const step = vertical ? lines * channels : channels;
  for (let p = 0; p < reduced; p++) {
    const middle = p * 2;
    const a = Math.max(0, middle - 2) * step;
    const b = Math.max(0, middle - 1) * step;
    const c = middle * step;
    const d = Math.min(length - 1, middle + 1) * step;
    const e = Math.min(length - 1, middle + 2) * step;
    for (let line = 0; line < lines; line++) {
      const offset = vertical ? line * channels : line * length * channels;
      const dest = (vertical ? p * lines + line : line * reduced + p) * channels;
      for (let k = 0; k < channels; k++) {
        const i = offset + k;
        output[dest + k] = (input[i + a] + 4 * input[i + b] + 6 * input[i + c]
          + 4 * input[i + d] + input[i + e]) / 16;
      }
    }
  }
  return output;
}

function reduce(image, channels) {
  const { data, width, height } = image;
  const halfWidth = Math.ceil(width / 2);
  const rows = reduceAxis(data, height, width, channels, false);
  return {
    width: halfWidth,
    height: Math.ceil(height / 2),
    data: reduceAxis(rows, halfWidth, height, channels, true),
  };
}

// Binomial interpolation after zero insertion. Even samples use [1,6,1]/8,
// odd samples use [1,1]/2; constants therefore survive either phase.
function expandAxis(input, lines, length, target, channels, vertical) {
  const output = new Float32Array(lines * target * channels);
  const step = vertical ? lines * channels : channels;
  for (let p = 0; p < target; p++) {
    const center = Math.floor(p / 2);
    const left = Math.max(0, center - 1) * step;
    const mid = center * step;
    const right = Math.min(length - 1, center + 1) * step;
    const odd = p % 2;
    for (let line = 0; line < lines; line++) {
      const offset = vertical ? line * channels : line * length * channels;
      const dest = (vertical ? p * lines + line : line * target + p) * channels;
      for (let k = 0; k < channels; k++) {
        const i = offset + k;
        output[dest + k] = odd
          ? (input[i + mid] + input[i + right]) * 0.5
          : (input[i + left] + 6 * input[i + mid] + input[i + right]) / 8;
      }
    }
  }
  return output;
}

function expand(image, width, height, channels) {
  const rows = expandAxis(image.data, image.height, image.width, width, channels, false);
  return expandAxis(rows, width, image.height, height, channels, true);
}

function gaussianPyramid(data, width, height, channels) {
  const levels = [{ data, width, height }];
  while (levels.length < LEVELS) {
    levels.push(reduce(levels[levels.length - 1], channels));
  }
  return levels;
}

function laplacianPyramid(rgba, width, height) {
  const rgb = new Float32Array(width * height * 3);
  for (let p = 0; p < width * height; p++) {
    rgb[p * 3] = rgba[p * 4];
    rgb[p * 3 + 1] = rgba[p * 4 + 1];
    rgb[p * 3 + 2] = rgba[p * 4 + 2];
  }
  const levels = gaussianPyramid(rgb, width, height, 3);
  for (let k = 0; k < levels.length - 1; k++) {
    const current = levels[k];
    const larger = expand(levels[k + 1], current.width, current.height, 3);
    for (let i = 0; i < larger.length; i++) current.data[i] -= larger[i];
  }
  return levels;
}

// Seasonal residuals are equivalent to a weighted mixture of the full image
// pyramids, with the remaining weight assigned to the untouched original.
export function preparePainting(images, width, height) {
  const base = laplacianPyramid(images.original, width, height);
  const differences = {};
  for (const season of TARGETS) {
    if (images[season] === images.original) continue;
    const levels = laplacianPyramid(images[season], width, height);
    for (let k = 0; k < levels.length; k++) {
      const layer = levels[k].data;
      for (let i = 0; i < layer.length; i++) layer[i] -= base[k].data[i];
    }
    differences[season] = levels;
  }
  return { original: images.original, width, height, differences };
}

function emptyMasks(width, height) {
  return Object.fromEntries([...TARGETS, "coverage"].map(key => [key, new Float32Array(width * height)]));
}

function copyMasks(masks) {
  return Object.fromEntries(Object.entries(masks).map(([key, plane]) => [key, plane.slice()]));
}

function applyColor(masks, i, amount, season) {
  if (!amount) return;
  const keep = 1 - amount;
  for (const id of TARGETS) masks[id][i] *= keep;
  if (season) masks[season][i] += amount;
  masks.coverage[i] = masks.coverage[i] * keep + (season ? amount : 0);
}

// Accumulate distance to a continuous polyline. Taking the maximum within one
// stroke makes opacity independent of pointer event rate and self-overlaps.
function applyStroke(masks, stroke, width, height, protection) {
  const { points, softness, strength, season, tool } = stroke;
  if (!points.length || strength <= 0) return;
  const radius = Math.max(0.5, stroke.diameter * Math.max(width, height) / 2);
  const feather = Math.min(radius, Math.max(0.6, softness * radius));
  const core = radius - feather;
  const alpha = new Float32Array(width * height);
  let xMin = width, xMax = -1, yMin = height, yMax = -1;
  let ax = points[0][0] * width, ay = points[0][1] * height;
  for (const point of points) {
    const bx = point[0] * width, by = point[1] * height;
    const dx = bx - ax, dy = by - ay;
    const length2 = dx * dx + dy * dy;
    const left = Math.max(0, Math.floor(Math.min(ax, bx) - radius));
    const right = Math.min(width - 1, Math.ceil(Math.max(ax, bx) + radius));
    const top = Math.max(0, Math.floor(Math.min(ay, by) - radius));
    const bottom = Math.min(height - 1, Math.ceil(Math.max(ay, by) + radius));
    xMin = Math.min(xMin, left); xMax = Math.max(xMax, right);
    yMin = Math.min(yMin, top); yMax = Math.max(yMax, bottom);
    for (let y = top; y <= bottom; y++) {
      for (let x = left; x <= right; x++) {
        const px = x + 0.5 - ax, py = y + 0.5 - ay;
        const t = length2 ? Math.max(0, Math.min(1, (px * dx + py * dy) / length2)) : 0;
        const ex = px - t * dx, ey = py - t * dy;
        const distance2 = ex * ex + ey * ey;
        if (distance2 >= radius * radius) continue;
        const u = Math.max(0, (Math.sqrt(distance2) - core) / feather);
        const weight = strength * (1 - u * u * (3 - 2 * u));
        const i = y * width + x;
        if (weight > alpha[i]) alpha[i] = weight;
      }
    }
    ax = bx; ay = by;
  }
  for (let y = yMin; y <= yMax; y++) {
    for (let x = xMin; x <= xMax; x++) {
      const i = y * width + x;
      const amount = protection ? alpha[i] * (1 - protection[i] / 255) : alpha[i];
      applyColor(masks, i, amount, tool === "brush" ? season : null);
    }
  }
}

export class StrokeMasks {
  constructor(width, height) {
    this.width = width;
    this.height = height;
    this.ids = [];
    this.masks = emptyMasks(width, height);
    this.protection = null;
  }

  protect(points) {
    const next = contourMask(points, this.width, this.height);
    const previous = this.protection;
    const planes = Object.values(this.masks);
    for (let i = 0; i < next.length; i++) {
      const old = previous ? previous[i] : 0;
      if (next[i] <= old) {
        next[i] = old;
        continue;
      }
      // Restore earlier paint under the new contour, including its soft edge.
      const keep = (255 - next[i]) / (255 - old);
      for (const plane of planes) plane[i] *= keep;
    }
    this.protection = next;
  }

  apply(action) {
    if (action.tool === "protect") this.protect(action.points);
    else if (action.tool === "clear-protection") this.protection = null;
    else if (action.tool === "background") {
      for (let i = 0; i < this.masks.coverage.length; i++) {
        const allowed = this.protection ? 1 - this.protection[i] / 255 : 1;
        applyColor(this.masks, i, allowed * action.strength, action.season);
      }
    } else applyStroke(this.masks, action, this.width, this.height, this.protection);
  }

  read(strokes, active) {
    if (this.ids.length > strokes.length || this.ids.some((id, i) => strokes[i].id !== id)) {
      this.ids = [];
      this.masks = emptyMasks(this.width, this.height);
      this.protection = null;
    }
    for (let i = this.ids.length; i < strokes.length; i++) {
      this.apply(strokes[i]);
      this.ids.push(strokes[i].id);
    }
    if (!active) return this.masks;
    const preview = copyMasks(this.masks);
    applyStroke(preview, active, this.width, this.height, this.protection);
    return preview;
  }
}

export function blend(painting, weights) {
  const { original, width, height, differences } = painting;
  const seasons = Object.keys(differences).filter(season => weights[season]?.some(value => value > 0));
  if (!seasons.length) return original.slice();
  const masks = seasons.map(season => gaussianPyramid(weights[season], width, height, 1));
  let coarse = null;
  for (let k = LEVELS - 1; k >= 0; k--) {
    const { width, height } = masks[0][k];
    const data = coarse ? expand(coarse, width, height, 3) : new Float32Array(width * height * 3);
    seasons.forEach((season, index) => {
      const mask = masks[index][k].data;
      const delta = differences[season][k].data;
      for (let p = 0; p < mask.length; p++) {
        const weight = mask[p];
        if (weight === 0) continue;
        const i = p * 3;
        data[i] += delta[i] * weight;
        data[i + 1] += delta[i + 1] * weight;
        data[i + 2] += delta[i + 2] * weight;
      }
    });
    coarse = { data, width, height };
  }
  const output = original.slice();
  const activeWeights = seasons.map(season => weights[season]);
  for (let p = 0; p < width * height; p++) {
    let support = 0;
    for (const plane of activeWeights) support += plane[p];
    if (support === 0 || original[4 * p + 3] === 0) continue;
    // Fade the broad low-frequency residual at the outermost edge of a brush.
    const edge = Math.min(1, support * 10);
    const rgb = p * 3, rgba = p * 4;
    for (let c = 0; c < 3; c++) output[rgba + c] += edge * coarse.data[rgb + c];
  }
  return output;
}
