import { SEASONS } from "./seasons.js";

// CIELAB under the sRGB D65 white point. Lookup tables keep gamma conversion
// out of the per-season inner loop.
const linear = Float64Array.from({ length: 256 }, (_, i) => {
  const x = i / 255;
  return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4;
});
const encoded = Uint8ClampedArray.from({ length: 8193 }, (_, i) => {
  const x = i / 8192;
  return 255 * (x <= .0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - .055);
});
const clamp = (x, min, max) => Math.max(min, Math.min(max, x));
const labCurve = x => x > 216 / 24389 ? Math.cbrt(x) : (24389 / 27 * x + 16) / 116;
const inverseCurve = x => x > 6 / 29 ? x ** 3 : (116 * x - 16) * 27 / 24389;
const encode = x => encoded[Math.round(clamp(x, 0, 1) * 8192)];

function labAt(pixels, i) {
  const r = linear[pixels[i]], g = linear[pixels[i + 1]], b = linear[pixels[i + 2]];
  const x = labCurve((.4124564 * r + .3575761 * g + .1804375 * b) / .95047);
  const y = labCurve(.2126729 * r + .7151522 * g + .0721750 * b);
  const z = labCurve((.0193339 * r + .1191920 * g + .9503041 * b) / 1.08883);
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
}

function writeLab(pixels, i, l, a, b) {
  const fy = (l + 16) / 116;
  const x = .95047 * inverseCurve(fy + a / 500);
  const y = inverseCurve(fy);
  const z = 1.08883 * inverseCurve(fy - b / 200);
  pixels[i] = encode(3.2404542 * x - 1.5371385 * y - .4985314 * z);
  pixels[i + 1] = encode(-.9692660 * x + 1.8760108 * y + .0415560 * z);
  pixels[i + 2] = encode(.0556434 * x - .2040259 * y + 1.0572252 * z);
}

function distance(p, q) {
  return (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2;
}

function nearest(point, centers) {
  let best = 0, bestDistance = Infinity;
  for (let i = 0; i < centers.length; i++) {
    const d = distance(point, centers[i]);
    if (d < bestDistance) { best = i; bestDistance = d; }
  }
  return best;
}

function mean(points) {
  const sum = [0, 0, 0];
  for (const point of points) for (let c = 0; c < 3; c++) sum[c] += point[c];
  return sum.map(value => value / points.length);
}

// Deterministic farthest-first seeds followed by Lloyd iterations. Flat artwork
// can naturally finish with fewer than six distinct colors.
function cluster(points) {
  const centers = [mean(points)];
  while (centers.length < 6) {
    let farthest, largest = 1;
    for (const point of points) {
      const d = distance(point, centers[nearest(point, centers)]);
      if (d > largest) { largest = d; farthest = point; }
    }
    if (!farthest) break;
    centers.push(farthest);
  }
  for (let step = 0; step < 10; step++) {
    const groups = centers.map(() => []);
    for (const point of points) groups[nearest(point, centers)].push(point);
    let shift = 0;
    for (let i = groups.length - 1; i >= 0; i--) {
      if (!groups[i].length) { centers.splice(i, 1); continue; }
      const updated = mean(groups[i]);
      shift += distance(updated, centers[i]);
      centers[i] = updated;
    }
    if (shift < .1) break;
  }
  return centers;
}

// Each stack holds four registered thumbnails of the same landscape. Within
// each summer-color group, favor the half that shows the most seasonal change:
// a patch of unchanged paper should not wash out a cluster of changing leaves.
export function referencePalette(stacks) {
  const samples = [];
  for (const stack of stacks) {
    for (let i = 0; i < stack.summer.length; i += 4) {
      if (!SEASONS.every(({ id }) => stack[id][i + 3] >= 128)) continue;
      const colors = Object.fromEntries(SEASONS.map(({ id }) => [id, labAt(stack[id], i)]));
      const change = Math.max(...SEASONS.map(({ id }) => distance(colors[id], colors.summer)));
      samples.push({ colors, change });
    }
  }
  if (!samples.length) throw new Error("内置画作缺少可以取色的区域。");
  const centers = cluster(samples.map(sample => sample.colors.summer));
  const groups = centers.map(() => []);
  for (const sample of samples) groups[nearest(sample.colors.summer, centers)].push(sample);
  return groups.filter(group => group.length).map(group => {
    group.sort((a, b) => b.change - a.change);
    const selected = group.slice(0, Math.ceil(group.length / 2));
    return Object.fromEntries(SEASONS.map(({ id }) => [id, mean(selected.map(sample => sample.colors[id]))]));
  });
}

function representativeColors({ width, height, data }) {
  const points = [];
  const dx = Math.max(1, Math.ceil(width / 80)), dy = Math.max(1, Math.ceil(height / 80));
  for (let y = Math.floor(dy / 2); y < height; y += dy) {
    for (let x = Math.floor(dx / 2); x < width; x += dx) {
      const i = 4 * (y * width + x);
      if (data[i + 3] >= 24) points.push(labAt(data, i));
    }
  }
  // Thin lines and translucent stickers can fall between all sample points.
  if (!points.length) {
    for (let i = 0; i < data.length && points.length < 6400; i += 4) {
      if (data[i + 3]) points.push(labAt(data, i));
    }
  }
  return points.length ? cluster(points) : [];
}

function colorShifts(centers, reference) {
  const summer = reference.map(group => group.summer);
  return centers.map(([l, a, b]) => {
    // The reference is pale ink. Compress chroma for matching a saturated
    // photo to a reference hue, then restore part of its chroma for the target.
    const chroma = Math.hypot(a, b);
    const matchScale = Math.min(1, 26 / Math.max(1, chroma));
    const group = reference[nearest([l, a * matchScale, b * matchScale], summer)];
    const base = group.summer;
    const gain = clamp((chroma + 16) / (Math.hypot(base[1], base[2]) + 16), .8, 2.5);
    return SEASONS.map(({ id }) => {
      const dest = group[id];
      return [
        clamp(.80 * (dest[0] - base[0]) + .08 * (base[0] - l), -14, 17),
        .76 * (gain * base[1] - a) + gain * (dest[1] - base[1]),
        .76 * (gain * base[2] - b) + gain * (dest[2] - base[2]),
      ];
    });
  });
}

export function seasonalColors(image, reference) {
  const centers = representativeColors(image);
  const pixels = SEASONS.map(() => image.data.slice());
  if (centers.length) {
    const shifts = colorShifts(centers, reference);
    const weights = new Float64Array(centers.length);
    for (let i = 0; i < image.data.length; i += 4) {
      if (!image.data[i + 3]) continue;
      const lab = labAt(image.data, i);
      const tone = clamp(Math.min(lab[0] / 14, (100 - lab[0]) / 14), 0, 1);
      if (tone < .001) continue;
      let total = 0;
      for (let j = 0; j < centers.length; j++) {
        const d = 90 + distance(lab, centers[j]);
        weights[j] = 1 / (d * d);
        total += weights[j];
      }
      for (let s = 0; s < pixels.length; s++) {
        let dl = 0, da = 0, db = 0;
        for (let j = 0; j < centers.length; j++) {
          const shift = shifts[j][s], w = weights[j];
          dl += w * shift[0]; da += w * shift[1]; db += w * shift[2];
        }
        const k = tone / total;
        writeLab(pixels[s], i, lab[0] + k * dl, lab[1] + k * da, lab[2] + k * db);
      }
    }
  }
  return Object.fromEntries(SEASONS.map(({ id }, index) => [id, pixels[index]]));
}
