// Separable binomial kernels. Each level retains its dimensions so odd image
// widths reconstruct on exactly the same pixel grid used by the decomposition.
const LEVELS = 5;
const TARGETS = ["spring", "autumn", "winter"];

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

function laplacianPyramid(rgba, size) {
  const rgb = new Float32Array(size * size * 3);
  for (let p = 0; p < size * size; p++) {
    rgb[p * 3] = rgba[p * 4];
    rgb[p * 3 + 1] = rgba[p * 4 + 1];
    rgb[p * 3 + 2] = rgba[p * 4 + 2];
  }
  const levels = gaussianPyramid(rgb, size, size, 3);
  for (let k = 0; k < levels.length - 1; k++) {
    const current = levels[k];
    const larger = expand(levels[k + 1], current.width, current.height, 3);
    for (let i = 0; i < larger.length; i++) current.data[i] -= larger[i];
  }
  return levels;
}

// Seasonal residuals are equivalent to a weighted mixture of the full image
// pyramids, with the remaining weight assigned to the original summer scene.
export function preparePainting(images, size) {
  const base = laplacianPyramid(images.summer, size);
  const differences = {};
  for (const season of TARGETS) {
    const levels = laplacianPyramid(images[season], size);
    for (let k = 0; k < levels.length; k++) {
      const layer = levels[k].data;
      for (let i = 0; i < layer.length; i++) layer[i] -= base[k].data[i];
    }
    differences[season] = levels;
  }
  return { images, size, differences };
}

export function emptyMasks(size) {
  const plane = () => new Float32Array(size * size);
  return { spring: plane(), autumn: plane(), winter: plane(), coverage: plane() };
}

function copyMasks(masks) {
  return Object.fromEntries(Object.entries(masks).map(([key, plane]) => [key, plane.slice()]));
}

// Accumulate distance to a continuous polyline. Taking the maximum within one
// stroke makes opacity independent of pointer event rate and self-overlaps.
function applyStroke(masks, stroke, size) {
  const { points, softness, strength, season, tool } = stroke;
  if (!points.length || strength <= 0) return;
  const radius = Math.max(0.5, stroke.diameter * size / 2);
  const feather = Math.min(radius, Math.max(0.6, softness * radius));
  const core = radius - feather;
  const alpha = new Float32Array(size * size);
  let xMin = size, xMax = -1, yMin = size, yMax = -1;
  let ax = points[0][0] * size, ay = points[0][1] * size;
  for (const point of points) {
    const bx = point[0] * size, by = point[1] * size;
    const dx = bx - ax, dy = by - ay;
    const length2 = dx * dx + dy * dy;
    const left = Math.max(0, Math.floor(Math.min(ax, bx) - radius));
    const right = Math.min(size - 1, Math.ceil(Math.max(ax, bx) + radius));
    const top = Math.max(0, Math.floor(Math.min(ay, by) - radius));
    const bottom = Math.min(size - 1, Math.ceil(Math.max(ay, by) + radius));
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
        const i = y * size + x;
        if (weight > alpha[i]) alpha[i] = weight;
      }
    }
    ax = bx; ay = by;
  }
  const painting = tool === "brush";
  for (let y = yMin; y <= yMax; y++) {
    for (let x = xMin; x <= xMax; x++) {
      const i = y * size + x;
      const a = alpha[i];
      if (!a) continue;
      const keep = 1 - a;
      masks.spring[i] = masks.spring[i] * keep + (painting && season === "spring" ? a : 0);
      masks.autumn[i] = masks.autumn[i] * keep + (painting && season === "autumn" ? a : 0);
      masks.winter[i] = masks.winter[i] * keep + (painting && season === "winter" ? a : 0);
      masks.coverage[i] = masks.coverage[i] * keep + (painting ? a : 0);
    }
  }
}

export class StrokeMasks {
  constructor(size) {
    this.size = size;
    this.ids = [];
    this.masks = emptyMasks(size);
  }

  read(strokes, active) {
    if (this.ids.length > strokes.length || this.ids.some((id, i) => strokes[i].id !== id)) {
      this.ids = [];
      this.masks = emptyMasks(this.size);
    }
    for (let i = this.ids.length; i < strokes.length; i++) {
      applyStroke(this.masks, strokes[i], this.size);
      this.ids.push(strokes[i].id);
    }
    if (!active) return this.masks;
    const preview = copyMasks(this.masks);
    applyStroke(preview, active, this.size);
    return preview;
  }
}

export function blend(painting, weights) {
  const { images, size, differences } = painting;
  const seasons = TARGETS.filter(season => weights[season]?.some(value => value > 0));
  if (!seasons.length) return images.summer.slice();
  const masks = seasons.map(season => gaussianPyramid(weights[season], size, size, 1));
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
  const output = images.summer.slice();
  const activeWeights = seasons.map(season => weights[season]);
  for (let p = 0; p < size * size; p++) {
    let support = 0;
    for (const plane of activeWeights) support += plane[p];
    if (support === 0) continue;
    // Fade the broad low-frequency residual at the outermost edge of a brush.
    const edge = Math.min(1, support * 10);
    const rgb = p * 3, rgba = p * 4;
    for (let c = 0; c < 3; c++) output[rgba + c] += edge * coarse.data[rgb + c];
  }
  return output;
}
