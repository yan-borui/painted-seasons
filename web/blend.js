// Separable binomial kernels. Each level retains its dimensions so odd image
// widths reconstruct on exactly the same pixel grid used by the decomposition.
export const DEFAULT_LEVELS = 5;
export const TARGETS = ["spring", "autumn", "winter"];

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

export function expand(image, width, height, channels) {
  const rows = expandAxis(image.data, image.height, image.width, width, channels, false);
  return expandAxis(rows, width, image.height, height, channels, true);
}

export function gaussianPyramid(data, width, height, channels, count = DEFAULT_LEVELS) {
  const levels = [{ data, width, height }];
  while (levels.length < count) {
    levels.push(reduce(levels[levels.length - 1], channels));
  }
  return levels;
}

export function laplacianPyramid(rgba, width, count = DEFAULT_LEVELS, height = width) {
  const rgb = new Float32Array(width * height * 3);
  for (let p = 0; p < width * height; p++) {
    rgb[p * 3] = rgba[p * 4];
    rgb[p * 3 + 1] = rgba[p * 4 + 1];
    rgb[p * 3 + 2] = rgba[p * 4 + 2];
  }
  const levels = gaussianPyramid(rgb, width, height, 3, count);
  for (let k = 0; k < levels.length - 1; k++) {
    const current = levels[k];
    const larger = expand(levels[k + 1], current.width, current.height, 3);
    for (let i = 0; i < larger.length; i++) current.data[i] -= larger[i];
  }
  return levels;
}

// Seasonal residuals are equivalent to a weighted mixture of the full image
// pyramids, with the remaining weight assigned to the original summer scene.
export function seasonalResiduals(rgba, base) {
  const levels = laplacianPyramid(rgba, base[0].width, base.length, base[0].height);
  for (let k = 0; k < levels.length; k++) {
    const layer = levels[k].data;
    const original = base[k].data;
    for (let i = 0; i < layer.length; i++) layer[i] -= original[i];
  }
  return levels;
}

export function preparePainting(images, size, count = DEFAULT_LEVELS) {
  const base = laplacianPyramid(images.summer, size, count);
  const differences = {};
  for (const season of TARGETS) {
    differences[season] = seasonalResiduals(images[season], base);
  }
  return { images, size, differences, count };
}

export function emptyMasks(width, height = width) {
  const plane = () => new Float32Array(width * height);
  return {
    spring: plane(), autumn: plane(), winter: plane(), coverage: plane(),
    footprint: plane(), coverageFootprint: plane(),
  };
}

function copyMasks(masks) {
  return Object.fromEntries(Object.entries(masks).map(([key, plane]) => [key, plane.slice()]));
}

export function strokeBounds(points, diameter, size, first = 0) {
  const radius = Math.max(0.5, diameter * size / 2);
  let left = size, top = size, right = 0, bottom = 0;
  for (let i = first; i < points.length; i++) {
    const x = points[i][0] * size, y = points[i][1] * size;
    left = Math.min(left, x - radius); right = Math.max(right, x + radius);
    top = Math.min(top, y - radius); bottom = Math.max(bottom, y + radius);
  }
  return {
    left: Math.max(0, Math.floor(left)), top: Math.max(0, Math.floor(top)),
    right: Math.min(size, Math.ceil(right)), bottom: Math.min(size, Math.ceil(bottom)),
  };
}

// The advancing bundle comes to a point. A following segment covers its tip,
// so an interrupted stroke and a completed one have the same silhouette.
function nibCoverage(ex, ey, tx, ty, distance2, radius, softness) {
  if (distance2 >= radius * radius) return 0;
  const across = ey * tx - ex * ty;
  const along = ex * tx + ey * ty;
  const reach = Math.max(Math.sqrt(distance2), Math.abs(across) + along);
  if (reach >= radius) return 0;
  const feather = Math.min(radius, Math.max(.6, softness * radius));
  const u = Math.max(0, 1 - (radius - reach) / feather);
  let ink = 1 - u * u * (3 - 2 * u);
  // Split a few bundles at the shoulder. Their paths follow the tangent and
  // the changing spread, in image coordinates even when working on a crop.
  if (radius > 7 && Math.abs(across) > .46 * radius) {
    const slit = Math.min(Math.abs(across - .58 * radius), Math.abs(across + .67 * radius),
      Math.abs(across - .81 * radius));
    const gap = Math.min(1.8, radius * .04);
    ink *= Math.min(1, Math.max(0, slit / gap - .22));
  }
  return ink;
}

// Accumulate distance to a continuous polyline. Taking the maximum within one
// stroke makes opacity independent of pointer event rate and self-overlaps.
function rasterizeAlpha(stroke, size, region, alpha, first = 0, changed) {
  const { points, softness, strength } = stroke;
  const widths = stroke.tool === "brush" ? stroke.widths : undefined;
  const radius = Math.max(0.5, stroke.diameter * size / 2);
  const feather = Math.min(radius, Math.max(0.6, softness * radius));
  const core = radius - feather;
  const stride = region.right - region.left;
  const previous = points[Math.max(0, first - 1)];
  let ax = previous[0] * size, ay = previous[1] * size;
  for (let j = first; j < points.length; j++) {
    const point = points[j];
    const bx = point[0] * size, by = point[1] * size;
    const dx = bx - ax, dy = by - ay;
    const length2 = dx * dx + dy * dy;
    const length = Math.sqrt(length2);
    // A stationary dab follows the inclination of the bamboo shaft.
    const tx = length ? dx / length : -.588, ty = length ? dy / length : .809;
    const start = widths ? widths[Math.max(0, j - 1)] : 1;
    const spread = widths ? widths[j] - start : 0;
    const left = Math.max(region.left, Math.floor(Math.min(ax, bx) - radius));
    const right = Math.min(region.right, Math.ceil(Math.max(ax, bx) + radius));
    const top = Math.max(region.top, Math.floor(Math.min(ay, by) - radius));
    const bottom = Math.min(region.bottom, Math.ceil(Math.max(ay, by) + radius));
    for (let y = top; y < bottom; y++) {
      let firstX = right, lastX = -1;
      for (let x = left; x < right; x++) {
        const px = x + 0.5 - ax, py = y + 0.5 - ay;
        const t = length2 ? Math.max(0, Math.min(1, (px * dx + py * dy) / length2)) : 0;
        const ex = px - t * dx, ey = py - t * dy;
        const distance2 = ex * ex + ey * ey;
        if (distance2 >= radius * radius) continue;
        let weight;
        if (widths) {
          const r = Math.max(.5, radius * (start + spread * t));
          weight = strength * nibCoverage(ex, ey, tx, ty, distance2, r, softness);
        } else {
          const u = Math.max(0, (Math.sqrt(distance2) - core) / feather);
          weight = strength * (1 - u * u * (3 - 2 * u));
        }
        const i = (y - region.top) * stride + x - region.left;
        const old = alpha[i];
        if (!(weight > old)) continue;
        alpha[i] = weight;
        if (changed && alpha[i] !== old) { firstX = Math.min(firstX, x); lastX = x; }
      }
      if (lastX !== -1) {
        changed.left = Math.min(changed.left, firstX);
        changed.right = Math.max(changed.right, lastX + 1);
        changed.top = Math.min(changed.top, y);
        changed.bottom = Math.max(changed.bottom, y + 1);
      }
    }
    ax = bx; ay = by;
  }
}

export function applyStroke(masks, stroke, size, region = { left: 0, top: 0, right: size, bottom: size }, savedAlpha) {
  const { points, strength, season, tool } = stroke;
  if (!points.length || strength <= 0) return;
  const bounds = strokeBounds(points, stroke.diameter, size);
  const xMin = Math.max(region.left, bounds.left), xMax = Math.min(region.right, bounds.right);
  const yMin = Math.max(region.top, bounds.top), yMax = Math.min(region.bottom, bounds.bottom);
  if (xMin >= xMax || yMin >= yMax) return;
  const saved = savedAlpha?.count === points.length;
  const alphaLeft = saved ? 0 : xMin, alphaTop = saved ? 0 : yMin;
  const stride = saved ? size : xMax - xMin;
  const alpha = saved ? savedAlpha.data : new Float32Array(stride * (yMax - yMin));
  if (!saved) rasterizeAlpha(stroke, size, { left: xMin, top: yMin, right: xMax, bottom: yMax }, alpha);
  const painting = tool === "brush";
  const addsColor = painting && season !== "summer";
  for (let y = yMin; y < yMax; y++) {
    for (let x = xMin; x < xMax; x++) {
      const i = (y - region.top) * (region.right - region.left) + x - region.left;
      const a = alpha[(y - alphaTop) * stride + x - alphaLeft];
      if (!a) continue;
      const keep = 1 - a;
      masks.spring[i] = masks.spring[i] * keep + (painting && season === "spring" ? a : 0);
      masks.autumn[i] = masks.autumn[i] * keep + (painting && season === "autumn" ? a : 0);
      masks.winter[i] = masks.winter[i] * keep + (painting && season === "winter" ? a : 0);
      masks.coverage[i] = masks.coverage[i] * keep + (painting ? a : 0);
      // Keep the brush outline independent of pigment strength. Painting summer
      // removes seasonal colour but still marks a location on the four-panel sheet.
      const shape = Math.min(1, a / strength);
      masks.footprint[i] = addsColor
        ? shape + (1 - shape) * masks.footprint[i] : keep * masks.footprint[i];
      masks.coverageFootprint[i] = painting
        ? shape + (1 - shape) * masks.coverageFootprint[i] : keep * masks.coverageFootprint[i];
    }
  }
}

export class StrokeMasks {
  constructor(size) {
    this.size = size;
    this.ids = [];
    this.revision = 0;
    this.masks = emptyMasks(size);
    this.lastBounds = null;
  }

  rememberLast(strokes) {
    const last = strokes.at(-1);
    this.lastBounds = last?.points.length ? strokeBounds(last.points, last.diameter, this.size) : null;
  }

  // The renderer owns this plane only while the same brush gesture continues.
  extendAlpha(stroke, saved) {
    const size = this.size;
    const changed = saved.data ? { left: size, top: size, right: 0, bottom: 0 } : undefined;
    saved.data ??= new Float32Array(size * size);
    rasterizeAlpha(stroke, size, { left: 0, top: 0, right: size, bottom: size }, saved.data, saved.count ?? 0, changed);
    saved.count = stroke.points.length;
    return changed && changed.top < changed.bottom ? changed : null;
  }

  // The renderer owns these planes. A single pop can change their values
  // only inside the removed stroke, even when that stroke erased opaque paint.
  undoLast(strokes) {
    const area = this.lastBounds;
    if (!area || strokes.length + 1 !== this.ids.length || !strokes.every((s, i) => s.id === this.ids[i])) return null;
    const width = area.right - area.left, height = area.bottom - area.top;
    if (width <= 0 || height <= 0) return null;
    const patch = emptyMasks(width, height);
    for (const stroke of strokes) applyStroke(patch, stroke, this.size, area);
    for (const [name, plane] of Object.entries(patch)) {
      for (let y = 0; y < height; y++) {
        const offset = (area.top + y) * this.size + area.left;
        this.masks[name].set(plane.subarray(y * width, (y + 1) * width), offset);
      }
    }
    this.ids.pop();
    this.revision++;
    this.rememberLast(strokes);
    return area;
  }

  read(strokes, active, lastAlpha) {
    const revision = this.revision;
    if (this.ids.length > strokes.length || this.ids.some((id, i) => strokes[i].id !== id)) {
      this.ids = [];
      this.masks = emptyMasks(this.size);
      this.revision++;
    }
    for (let i = this.ids.length; i < strokes.length; i++) {
      applyStroke(this.masks, strokes[i], this.size, undefined, i === strokes.length - 1 ? lastAlpha : undefined);
      this.ids.push(strokes[i].id);
      this.revision++;
    }
    if (this.revision !== revision) this.rememberLast(strokes);
    if (!active) return this.masks;
    const preview = copyMasks(this.masks);
    applyStroke(preview, active, this.size);
    return preview;
  }
}

export function hasPaint(plane) {
  if (!plane) return false;
  for (let i = 0; i < plane.length; i++) {
    if (plane[i] > 0) return true;
  }
  return false;
}

export function activeSeasons(weights) {
  return TARGETS.filter(id => hasPaint(weights[id]));
}

export function blendDirect({ images }, weights, seasons = activeSeasons(weights)) {
  const output = images.summer.slice();
  const planes = seasons.map(id => [images[id], weights[id]]);
  if (!planes.length) return output;
  for (let p = 0; p < output.length / 4; p++) {
    const i = 4 * p;
    const r = images.summer[i], g = images.summer[i+1], b = images.summer[i+2];
    let dr = 0, dg = 0, db = 0;
    for (let k = 0; k < planes.length; k++) {
      const image = planes[k][0], w = planes[k][1][p];
      if (w === 0) continue;
      dr += w * (image[i] - r);
      dg += w * (image[i+1] - g);
      db += w * (image[i+2] - b);
    }
    output[i] = r + dr;
    output[i+1] = g + dg;
    output[i+2] = b + db;
  }
  return output;
}

export function blend(painting, weights, visitLayer, seasons = activeSeasons(weights)) {
  const { images, size, width = size, height = size, differences, offsetX = 0, offsetY = 0 } = painting;
  if (!seasons.length) return images.summer.slice();
  const masks = seasons.map(season => gaussianPyramid(weights[season], width, height, 1, painting.count));
  let coarse = null;
  for (let k = painting.count - 1; k >= 0; k--) {
    const { width, height } = masks[0][k];
    const data = coarse ? expand(coarse, width, height, 3) : new Float32Array(width * height * 3);
    seasons.forEach((season, index) => {
      const mask = masks[index][k].data;
      const layer = differences[season][k];
      const scale = 2 ** k;
      const start = (offsetY / scale * layer.width + offsetX / scale) * 3;
      const delta = layer.data;
      for (let y = 0; y < height; y++) {
        let j = start + y * layer.width * 3;
        for (let x = 0, p = y * width; x < width; x++, p++, j += 3) {
          const weight = mask[p];
          if (weight === 0) continue;
          const i = p * 3;
          data[i] += delta[j] * weight;
          data[i + 1] += delta[j + 1] * weight;
          data[i + 2] += delta[j + 2] * weight;
        }
      }
    });
    coarse = { data, width, height };
    visitLayer?.(k, coarse);
  }
  const output = images.summer.slice();
  const activeWeights = seasons.map(season => weights[season]);
  for (let p = 0; p < width * height; p++) {
    let support = 0;
    for (const plane of activeWeights) support += plane[p];
    if (support === 0) continue;
    // Fade the broad low-frequency residual at the outermost edge of a brush.
    const edge = Math.min(1, 10 * (weights.footprint?.[p] ?? support));
    const rgb = p * 3, rgba = p * 4;
    for (let c = 0; c < 3; c++) output[rgba + c] += edge * coarse.data[rgb + c];
  }
  return output;
}
