import {
  activeSeasons, applyStroke, blend, blendDirect, DEFAULT_LEVELS, laplacianPyramid,
  seasonalResiduals, strokeBounds, StrokeMasks, TARGETS,
} from "./blend.js?v=9";
import { SEASONS } from "./seasons.js?v=2";

function padded(rect, margin, step, size) {
  return {
    left: Math.max(0, Math.floor((rect.left - margin) / step) * step),
    top: Math.max(0, Math.floor((rect.top - margin) / step) * step),
    right: Math.min(size, Math.ceil((rect.right + margin) / step) * step),
    bottom: Math.min(size, Math.ceil((rect.bottom + margin) / step) * step),
  };
}

function union(a, b) {
  if (!a || !b) return a ?? b;
  return { left: Math.min(a.left, b.left), top: Math.min(a.top, b.top),
    right: Math.max(a.right, b.right), bottom: Math.max(a.bottom, b.bottom) };
}

function contains(outer, inner) {
  return outer && outer.left <= inner.left && outer.top <= inner.top
    && outer.right >= inner.right && outer.bottom >= inner.bottom;
}

function brushBounds(stroke, size) {
  return stroke.tool === "brush" && stroke.season !== "summer" && stroke.strength > 0 && stroke.points.length
    ? strokeBounds(stroke.points, stroke.diameter, size) : null;
}

function coverageBounds(coverage, size) {
  let left = size, top = size, right = 0, bottom = 0;
  for (let y = 0; y < size; y++) {
    const row = y * size;
    let start = 0, end = size;
    while (start < end && coverage[row + start] === 0) start++;
    if (start === end) continue;
    while (coverage[row + end - 1] === 0) end--;
    left = Math.min(left, start);
    right = Math.max(right, end);
    top = Math.min(top, y);
    bottom = y + 1;
  }
  return top < bottom ? { left, top, right, bottom } : null;
}

function crop(data, stride, rect, channels) {
  const width = rect.right - rect.left;
  const height = rect.bottom - rect.top;
  const row = width * channels;
  if (width === stride) return data.slice(rect.top * row, rect.bottom * row);
  const result = new data.constructor(row * height);
  for (let y = 0; y < height; y++) {
    const start = ((rect.top + y) * stride + rect.left) * channels;
    result.set(data.subarray(start, start + row), y * row);
  }
  return result;
}

function continues(previous, stroke) {
  return previous && previous.id === stroke.id && previous.season === stroke.season
    && previous.tool === stroke.tool && previous.strength === stroke.strength
    && previous.diameter === stroke.diameter && previous.softness === stroke.softness
    && previous.points.length <= stroke.points.length
    && previous.points.every(([x, y], i) => x === stroke.points[i][0] && y === stroke.points[i][1]
      && previous.widths?.[i] === stroke.widths?.[i]);
}

// render() borrows its frame so later pointer updates can reuse it.
export class SceneRenderer {
  constructor(images, size, levels = DEFAULT_LEVELS) {
    this.images = images;
    this.size = size;
    this.levels = levels;
    this.coarseStep = 2 ** (levels - 1);
    this.filterRadius = 4 * (this.coarseStep - 1);
    this.bounds = { left: 0, top: 0, right: size, bottom: size };
    this.masks = new StrokeMasks(size);
    this.material = null;
    this.committed = null;
    this.preview = null;
    this.displayed = null;
    this.displayedSupport = null;
    this.displayedWrites = null;
  }

  materialBands(rect, seasons) {
    // Keep the coarsest grid aligned with the artwork. The extra block lets a
    // neighbouring pointer move reuse the same Laplacian bands.
    if (!contains(this.material?.rect, rect)) {
      const block = 8 * this.coarseStep;
      const area = padded(union(this.material?.rect, rect), 0, block, this.size);
      this.material = { rect: area, differences: {}, base: null };
    }
    const material = this.material;
    const area = material.rect;
    const image = id => area.right - area.left === this.size && area.bottom - area.top === this.size
      ? this.images[id] : crop(this.images[id], this.size, area, 4);
    for (const id of seasons) {
      if (material.differences[id]) continue;
      material.base ??= laplacianPyramid(image("summer"), area.right - area.left,
        this.levels, area.bottom - area.top);
      material.differences[id] = seasonalResiduals(image(id), material.base);
    }
    if (TARGETS.every(id => material.differences[id])) material.base = null;
    return material;
  }

  renderArea(weights, mode, rect) {
    const { size } = this;
    const width = rect.right - rect.left, height = rect.bottom - rect.top;
    const whole = width === size && height === size;
    const image = id => whole ? this.images[id] : crop(this.images[id], size, rect, 4);
    const images = { summer: image("summer") };
    const seasons = activeSeasons(weights);
    if (!seasons.length) return images.summer;
    if (mode === "direct") {
      for (const id of seasons) images[id] = image(id);
      return blendDirect({ images }, weights, seasons);
    }
    const material = this.materialBands(rect, seasons);
    return blend({ images, width, height, count: this.levels, differences: material.differences,
      offsetX: rect.left - material.rect.left, offsetY: rect.top - material.rect.top }, weights, undefined, seasons);
  }

  renderLocal(weights, mode, area, active, savedAlpha) {
    // Only the requested output is copied. The surrounding input supplies
    // all samples needed for both the mask and the image pyramids.
    const input = mode === "direct" ? area : padded(area, this.filterRadius, this.coarseStep, this.size);
    if (contains(input, this.bounds) && !active) {
      return { rendered: this.renderArea(weights, mode, this.bounds), input };
    }
    const local = Object.fromEntries(Object.entries(weights).map(([id, plane]) => [
      id, crop(plane, this.size, input, 1),
    ]));
    if (active) applyStroke(local, active, this.size, input, savedAlpha);
    return { rendered: this.renderArea(local, mode, input), input };
  }

  // Sample a single dab against private copies of the current mask planes.
  // Do not touch the worker's active stroke, undo state or displayed frame.
  sample(stroke, mode) {
    const bounds = strokeBounds(stroke.points, stroke.diameter, this.size);
    const region = padded(bounds, mode === "direct" ? 0 : this.filterRadius, 1, this.size);
    const { rendered, input } = this.renderLocal(this.masks.masks, mode, region, stroke);
    const local = {
      left: region.left - input.left, right: region.right - input.left,
      top: region.top - input.top, bottom: region.bottom - input.top,
    };
    return { frames: [crop(rendered, input.right - input.left, local, 4)], region };
  }

  renderPatch(weights, mode, area, pixels, active, savedAlpha) {
    const { rendered, input } = this.renderLocal(weights, mode, area, active, savedAlpha);
    if (contains(input, this.bounds) && !active) return rendered;
    const width = input.right - input.left;
    const row = (area.right - area.left) * 4;
    const output = pixels ?? this.images.summer.slice();
    for (let y = area.top; y < area.bottom; y++) {
      const start = ((y - input.top) * width + area.left - input.left) * 4;
      output.set(rendered.subarray(start, start + row), (y * this.size + area.left) * 4);
    }
    // An extending drag writes directly into the last displayed buffer.
    if (output === this.displayed) this.displayedWrites = union(this.displayedWrites, area);
    return output;
  }

  copyForDrawing(pixels) {
    const copy = pixels.slice();
    // A writable copy still represents the same frame until renderPatch writes into it.
    if (this.displayed === pixels) this.displayed = copy;
    return copy;
  }

  render(strokes, active, mode = "pyramid") {
    // On pen-up the last exact preview can become the committed artwork. A
    // final point arriving with pointerup takes the same incremental path.
    const ids = this.masks.ids;
    const current = this.committed?.mode === mode && this.committed.revision === this.masks.revision;
    const append = current && strokes.length === ids.length + 1 && ids.every((id, i) => strokes[i].id === id);
    const removed = current && this.masks.undoLast(strokes);
    const stroke = append && strokes.at(-1);
    const promoted = append && this.renderActive(this.masks.masks, stroke, mode);
    const weights = this.masks.read(strokes, undefined, append ? this.preview?.alpha : undefined);
    if (this.committed?.revision !== this.masks.revision || this.committed.mode !== mode) {
      const support = append ? union(this.committed.support, brushBounds(stroke, this.size))
        : strokes.reduce((box, item) => union(box, brushBounds(item, this.size)), null);
      let pixels = this.images.summer;
      if (append) {
        pixels = promoted;
      } else if (support && removed) {
        const area = padded(removed, mode === "direct" ? 0 : this.filterRadius, 1, this.size);
        pixels = this.renderPatch(weights, mode, area, this.copyForDrawing(this.committed.pixels));
      } else if (support) {
        pixels = this.renderPatch(weights, mode, support);
      }
      this.committed = { revision: this.masks.revision, mode, support, pixels };
      this.preview = null;
    }
    return this.renderActive(weights, active, mode);
  }

  renderActive(weights, active, mode) {
    if (!active?.points.length || active.strength <= 0) {
      this.preview = null;
      return this.committed.pixels;
    }

    const previous = this.preview?.stroke;
    const extending = continues(previous, active);
    if (extending && previous.points.length === active.points.length) return this.preview.pixels;
    const first = extending ? previous.points.length - 1 : 0;
    const sweep = strokeBounds(active.points, active.diameter, this.size, first);
    const strokeArea = extending ? union(this.preview.strokeArea, sweep) : sweep;
    const colorArea = active.tool === "brush" && active.season !== "summer" ? strokeArea : null;
    const support = union(this.committed.support, colorArea);
    if (!support) {
      this.preview = null;
      return this.committed.pixels;
    }
    const pixels = extending ? this.preview.pixels : this.copyForDrawing(this.committed.pixels);
    let alpha = extending ? this.preview.alpha : undefined;
    let changed = sweep;
    // A growing reach uses the normal crop. Inside the earlier sweep, compare
    // actual Float32 coverage before asking the pyramid to repaint any pixels.
    if (extending && this.masks.extendAlpha && (alpha || contains(this.preview.strokeArea, sweep))) {
      if (!alpha) {
        alpha = {};
        this.masks.extendAlpha(previous, alpha);
      }
      changed = this.masks.extendAlpha(active, alpha);
    }
    // An l-level reduction and expansion each reach 2*(2^l-1) original pixels.
    // The change can reach earlier painted pixels; calculating that output in
    // turn needs the filter's input context. Align the crop to the coarsest grid.
    if (changed) {
      const affected = padded(changed, mode === "direct" ? 0 : this.filterRadius, 1, this.size);
      affected.left = Math.max(affected.left, support.left);
      affected.top = Math.max(affected.top, support.top);
      affected.right = Math.min(affected.right, support.right);
      affected.bottom = Math.min(affected.bottom, support.bottom);
      if (affected.left < affected.right && affected.top < affected.bottom) {
        this.renderPatch(weights, mode, affected, pixels, active, alpha);
      }
    }
    this.preview = { pixels, support, strokeArea, alpha,
      stroke: { ...active, points: active.points.slice(), widths: active.widths?.slice() } };
    return pixels;
  }

  frame(strokes, active, mode, acceptsRegion) {
    const pixels = this.render(strokes, active, mode);
    const previous = this.displayed;
    const support = this.preview?.support ?? this.committed.support;
    // Replacing a frame can also remove colour (undo, cancellation or a mode
    // change). Outside both footprints the two paintings are the same summer image.
    const region = pixels === previous ? this.displayedWrites : union(this.displayedSupport, support);
    this.displayed = pixels;
    this.displayedSupport = support;
    this.displayedWrites = null;
    if (!acceptsRegion || !previous) return { frames: [pixels.slice()] };
    if (!region || region.left >= region.right || region.top >= region.bottom) return { frames: [] };
    if (contains(region, this.bounds)) return { frames: [pixels.slice()] };
    return { frames: [crop(pixels, this.size, region, 4)], region };
  }

  singleSheet(strokes, mode) {
    const pixels = this.render(strokes, null, mode);
    return { frames: [pixels.slice()], seasons: activeSeasons(this.masks.masks) };
  }

  quadSheet(strokes, mode = "pyramid", cropToPaint = true) {
    const masks = this.masks.read(strokes);
    // A summer brush counts as paint on the four panels. An eraser can remove it entirely.
    const support = coverageBounds(masks.coverage, this.size);
    if (!support || !cropToPaint || contains(support, this.bounds)) {
      const frames = SEASONS.map(({ id }) => {
        if (!support || id === "summer") return this.images[id].slice();
        return this.renderPatch({ [id]: masks.coverage, footprint: masks.coverageFootprint }, mode, support);
      });
      return { frames, region: null };
    }

    // Every painted panel has the same summer pixels outside the brush area.
    // The filter still reads its full halo; only the finished pixels are cropped.
    const input = mode === "direct" ? support : padded(support, this.filterRadius, this.coarseStep, this.size);
    const inputWidth = input.right - input.left;
    const read = plane => contains(input, this.bounds) ? plane : crop(plane, this.size, input, 1);
    const coverage = read(masks.coverage), footprint = read(masks.coverageFootprint);
    const inner = { left: support.left - input.left, top: support.top - input.top,
      right: support.right - input.left, bottom: support.bottom - input.top };
    const frames = SEASONS.map(({ id }) => {
      if (id === "summer") return this.images.summer.slice();
      const area = this.renderArea({ [id]: coverage, footprint }, mode, input);
      return contains(support, input) ? area : crop(area, inputWidth, inner, 4);
    });
    return { frames, region: support };
  }

  // Full-size four-season arrays are also available to offline callers.
  quad(strokes, mode = "pyramid") {
    return this.quadSheet(strokes, mode, false).frames;
  }
}
