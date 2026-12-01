// Paired spatial measurements on the same decoded artwork and stroke history.
import fs from "node:fs";
import nodePath from "node:path";
import { blend, blendDirect, expand, gaussianPyramid, preparePainting, StrokeMasks } from "../web/blend.js";

const [folder, scene, sizeArg, study] = process.argv.slice(2);
const size = Number(sizeArg);
const read = id => new Uint8ClampedArray(fs.readFileSync(nodePath.join(folder, id + ".rgba")));
const images = Object.fromEntries(["summer", "spring", "autumn", "winter"].map(id => [id, read(id)]));
const source = images.summer;
const archived = JSON.parse(fs.readFileSync(new URL("./metrics_blend.json", import.meta.url)));
const standard = archived.filter(row => row.scene === scene && row.size === size && row.levels === 0);
const painting = preparePainting(images, size, 5);

function coarseSupport(mask) {
  const pyramid = gaussianPyramid(mask, size, size, 1, 5);
  let layer = pyramid.at(-1);
  for (let k = pyramid.length - 2; k >= 0; k--) {
    const { width, height } = pyramid[k];
    layer = { width, height, data: expand(layer, width, height, 1) };
  }
  return layer.data;
}

function applyGate(raw, mask, broad, relative) {
  const out = source.slice();
  for (let p = 0; p < mask.length; p++) {
    const w = mask[p];
    if (!w) continue;
    const gate = relative ? w / Math.max(w, broad[p]) : Math.min(1, 10 * w);
    for (let c = 0; c < 3; c++) out[4*p+c] += gate * raw[3*p+c];
  }
  return out;
}

function gradients(out, mask, target, { footprint, referenceMask = mask } = {}) {
  let allEnergy = 0, rimEnergy = 0, rimPairs = 0, bandEnergy = 0, bandPairs = 0;
  let fringeEnergy = 0, fringePairs = 0;
  let outsideMax = 0;
  function edge(p, q) {
    const a = mask[p], b = mask[q];
    const avg = (referenceMask[p] + referenceMask[q]) / 2;
    const band = a > .05 && a < .95;
    const rim = (a === 0) !== (b === 0);
    let energy = 0;
    for (let c = 0; c < 3; c++) {
      const i = p*4+c, j = q*4+c;
      const ref = (1-avg)*(source[j]-source[i]) + avg*(target[j]-target[i]);
      energy += (out[j]-out[i]-ref)**2;
    }
    allEnergy += energy;
    if (rim) { rimEnergy += energy; rimPairs++; }
    if (band) { bandEnergy += energy; bandPairs++; }
    if (footprint && a > 0 && b > 0 && Math.min(footprint[p], footprint[q]) < .1) {
      fringeEnergy += energy;
      fringePairs++;
    }
  }
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const p = y*size+x;
      if (mask[p] === 0) {
        for (let c = 0; c < 3; c++) {
          outsideMax = Math.max(outsideMax, Math.abs(out[4*p+c] - source[4*p+c]));
        }
      }
      if (x+1 < size) edge(p,p+1);
      if (y+1 < size) edge(p,p+size);
    }
  }
  const result = { whole: Math.sqrt(allEnergy/(6*size*(size-1))), rim: Math.sqrt(rimEnergy/(3*rimPairs)),
    band: bandPairs ? Math.sqrt(bandEnergy/(3*bandPairs)) : null, rimPairs, bandPairs, outsideMax };
  if (footprint) {
    result.innerFringe = fringePairs ? Math.sqrt(fringeEnergy / (3 * fringePairs)) : null;
    result.innerFringePairs = fringePairs;
  }
  return result;
}

// Change only the existing outer tenth of the footprint. Crossfade from the
// unrounded direct seasonal difference to the same reconstructed pyramid delta.
function measureRim(stroke) {
  const weights = new StrokeMasks(size).read([stroke]), mask = weights[stroke.season];
  const target = images[stroke.season];
  let raw;
  const current = blend(painting, weights, (level, plane) => { if (level === 0) raw = plane.data; });
  const direct = blendDirect(painting, weights);
  const candidate = current.slice();
  let eligible = 0, changed = 0, maxChange = 0;
  for (let p = 0; p < mask.length; p++) {
    const shape = weights.footprint[p];
    if (shape <= 0 || shape >= .1) continue;
    const t = 10 * shape, smooth = t * t * (3 - 2 * t);
    let error = 0;
    for (let c = 0; c < 3; c++) {
      const i = 4 * p + c;
      const directDelta = mask[p] * (target[i] - source[i]);
      candidate[i] = source[i] + directDelta + smooth * (raw[3*p+c] - directDelta);
      error = Math.max(error, Math.abs(candidate[i] - current[i]));
    }
    eligible++;
    if (error) changed++;
    maxChange = Math.max(maxChange, error);
  }
  const metrics = {};
  for (const [name, pixels] of Object.entries({ direct, current, candidate })) {
    metrics[name] = gradients(pixels, mask, target, { footprint: weights.footprint });
    if (size === 768 && stroke.softness === .25) {
      fs.writeFileSync(nodePath.join(folder, name + ".rgba"), pixels);
    }
  }
  if (size === 768 && stroke.softness === .25) fs.writeFileSync(nodePath.join(folder, "rim.f32"), mask);
  return { scene, size, stroke, eligible, changed, maxChange, metrics };
}

function render(stroke) {
  const weights = new StrokeMasks(size).read([stroke]);
  const mask = weights[stroke.season];
  let raw;
  const footprint = blend(painting, weights, (level, plane) => { if (level === 0) raw = plane.data; });
  const broad = coarseSupport(mask);
  const modes = {
    direct: blendDirect(painting, weights),
    absolute: applyGate(raw, mask, broad, false),
    relative: applyGate(raw, mask, broad, true),
    footprint,
  };
  return { mask, modes };
}

// Project the byte-valued colour change at low strength onto the same mode's
// full-strength change, in the unit-weight brush core. Exclude clipped endpoints.
function response(out, full, core) {
  let dot = 0, norm = 0;
  for (let p = 0; p < core.length; p++) {
    if (core[p] !== 1) continue;
    for (let c = 0; c < 3; c++) {
      const i = 4*p+c;
      if (full[i] === 0 || full[i] === 255) continue;
      const delta = full[i] - source[i];
      dot += (out[i]-source[i]) * delta;
      norm += delta*delta;
    }
  }
  return dot/norm;
}

// Unit-weight pixels share the same seasonal target, even for a 4 px brush.
function coreColor(output, mask, target) {
  let pixels = 0, referenceEnergy = 0, dot = 0, errorEnergy = 0;
  for (let p = 0; p < mask.length; p++) {
    if (mask[p] !== 1) continue;
    pixels++;
    for (let c = 0; c < 3; c++) {
      const i = 4 * p + c;
      const desired = target[i] - source[i];
      referenceEnergy += desired * desired;
      dot += (output[i] - source[i]) * desired;
      errorEnergy += (output[i] - target[i]) ** 2;
    }
  }
  return {
    pixels,
    targetChangeRms: pixels ? Math.sqrt(referenceEnergy / (3 * pixels)) : null,
    targetErrorRms: pixels ? Math.sqrt(errorEnergy / (3 * pixels)) : null,
    projectedChange: referenceEnergy ? dot / referenceEnergy : null,
  };
}

function matchCore(stroke, mask, target, five, projection) {
  function directAt(percent) {
    const weights = new StrokeMasks(size).read([{ ...stroke, strength: percent / 100 }]);
    const pixels = blendDirect(painting, weights);
    return { percent, pixels, reference: weights[stroke.season],
      projection: coreColor(pixels, mask, target).projectedChange };
  }
  // Direct core projection is monotone on the slider even after rounding RGB.
  // Bracket the desired projection using actual pixels, without looking at the band.
  let low = directAt(Math.max(1, Math.min(100, Math.round(100 * projection))));
  let high = low;
  while (low.projection > projection && low.percent > 1) {
    high = low;
    low = directAt(low.percent - 1);
  }
  while (high.projection < projection && high.percent < 100) {
    low = high;
    high = directAt(high.percent + 1);
  }
  const matched = Math.abs(low.projection - projection) <= Math.abs(high.projection - projection) ? low : high;
  // Keep the band on the original brush footprint. Both outputs use the same reference gradients.
  const options = { referenceMask: matched.reference };
  const directEdges = gradients(matched.pixels, mask, target, options);
  const fiveEdges = gradients(five, mask, target, options);
  return { direct: matched.pixels, metrics: {
    directStrengthPercent: matched.percent,
    directCoreProjection: matched.projection,
    bracketingControls: [low, high].map(({ percent, projection }) => ({ percent, projection })),
    coreDifferenceRms: coreColor(matched.pixels, mask, five).targetErrorRms,
    bandPairs: directEdges.bandPairs,
    directBandRms: directEdges.band,
    fiveBandRms: fiveEdges.band,
  } };
}

const nominal = { ...standard[0].stroke, diameter:88/768, softness:.55 };
if (study === "--depth") {
  const three = preparePainting(images, size, 3);
  const settings = standard.map(({ stroke }) => ({ kind: "ablation", stroke }));
  if (size === 768) {
    for (const diameter of [4, 16, 88, 240]) {
      settings.push({ kind: "width", stroke: { ...nominal, diameter: diameter / size, strength: 1 } });
    }
  }
  const records = [];
  for (const {kind, stroke} of settings) {
    const weights = new StrokeMasks(size).read([stroke]);
    const mask = weights[stroke.season], target = images[stroke.season];
    const outputs = {
      direct: blendDirect(painting, weights),
      three: blend(three, weights),
      five: blend(painting, weights),
    };
    const methods = {};
    for (const [method, output] of Object.entries(outputs)) {
      methods[method] = { ...gradients(output, mask, target), core: coreColor(output, mask, target) };
    }
    const matched = matchCore(stroke, mask, target, outputs.five, methods.five.core.projectedChange);
    const diameter = stroke.diameter * size;
    if (kind === "width" && scene === "bridge" && (diameter === 4 || diameter === 88)) {
      for (const [method, output] of Object.entries({ ...outputs, matched: matched.direct })) {
        fs.writeFileSync(nodePath.join(folder, `depth-${diameter}-${method}.rgba`), output);
      }
    }
    records.push({ kind, scene, size, stroke, methods, matchedCore: matched.metrics });
  }
  fs.writeFileSync(1, JSON.stringify(records) + "\n");
  process.exit(0);
}

if (study === "--rim") {
  const measurements = standard.map(({ stroke }) => ({ setting: "ablation", ...measureRim(stroke) }));
  if (size === 768) measurements.push({ setting: "studio_default", ...measureRim({ ...nominal, strength: .88 }) });
  fs.writeFileSync(1, JSON.stringify(measurements) + "\n");
  process.exit(0);
}

const rows = [];
for (const { stroke } of standard) {
  const { mask, modes } = render(stroke);
  for (const [mode, out] of Object.entries(modes)) {
    rows.push({ scene, size, study:"edge", softness:stroke.softness, strength:1, mode,
      ...gradients(out, mask, images[stroke.season]) });
  }
}
const full = render({ ...nominal, strength:1 });
for (const strength of [.01,.05,.10,.25,.88]) {
  const { modes } = render({ ...nominal, strength });
  for (const [mode,out] of Object.entries(modes)) {
    rows.push({ scene, size, study:"strength", softness:nominal.softness, strength, mode,
      measured:response(out,full.modes[mode],full.mask) });
  }
}
// At half resolution one fewer reduction gives almost the same physical
// low-pass width on the 768px painting. Save matched renders before scoring.
const counts = size === 384 ? [4, 5] : [5];
for (const count of counts) {
  const variant = count === 5 ? painting : preparePainting(images, size, count);
  for (const diameter of [4, 16, 88, 240]) {
    const stroke = { ...nominal, diameter:diameter/768, strength:.88 };
    const weights = new StrokeMasks(size).read([stroke]);
    const stem = nodePath.join(folder, `scale-${size}-${diameter}`);
    const output = blend(variant, weights);
    fs.writeFileSync(stem+`-${count}.rgba`, output);
    if (count === 5) fs.writeFileSync(stem+".mask", Uint8Array.from(weights.coverage,v=>v>0?1:0));
  }
}
console.log(JSON.stringify(rows));
