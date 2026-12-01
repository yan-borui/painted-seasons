// A paired CPU study on the same three artwork paths used in the brush ablation.
import fs from "node:fs";
import nodePath from "node:path";
import { performance } from "node:perf_hooks";
import { blend, preparePainting, StrokeMasks } from "../web/blend.js";
import { SceneRenderer } from "../web/preview.js";

const [folder, scene] = process.argv.slice(2);
const records = JSON.parse(fs.readFileSync(new URL("./metrics_blend.json", import.meta.url)));
const standard = records.find(r => r.scene === scene && r.size === 768 && r.levels === 0);
const seasons = ["summer", "spring", "autumn", "winter"];
const images = size => Object.fromEntries(seasons.map(id => [
  id, new Uint8ClampedArray(fs.readFileSync(nodePath.join(folder, String(size), id + ".rgba"))),
]));
const fullImages = images(768), halfImages = images(384);
const full = preparePainting(fullImages, 768, 5), half = preparePainting(halfImages, 384, 4);
const fullMasks = new StrokeMasks(768), halfMasks = new StrokeMasks(384);
const renderer = new SceneRenderer(fullImages, 768);
const points = [standard.stroke.points[0]];
for (let s = 1; s < standard.stroke.points.length; s++) {
  const [x, y] = standard.stroke.points[s - 1], [endX, endY] = standard.stroke.points[s];
  for (let j = 1; j <= 4; j++) points.push([x + (endX - x) * j / 4, y + (endY - y) * j / 4]);
}

function compare(a, b) {
  let changed = 0, largest = 0;
  for (let i = 0; i < a.length; i += 4) {
    const difference = Math.max(Math.abs(a[i] - b[i]), Math.abs(a[i+1] - b[i+1]),
      Math.abs(a[i+2] - b[i+2]), Math.abs(a[i+3] - b[i+3]));
    if (difference) changed++;
    largest = Math.max(largest, difference);
  }
  return { changed, largest };
}

function summarize(samples) {
  const sorted = [...samples].sort((a, b) => a - b);
  const n = sorted.length;
  return { frames: n, median_ms: (sorted[Math.floor((n - 1)/2)] + sorted[Math.floor(n/2)]) / 2,
    p95_ms: sorted[Math.ceil(.95 * n) - 1], samples_ms: samples };
}

const rows = [];
const methods = ["half", "full", "region"];
let sequence = 0;
for (const historyName of ["empty", "overpaint"]) {
  const history = historyName === "empty" ? [] : [{
    ...standard.stroke, id: ++sequence, strength: .5, diameter: 88/768, softness: .55,
    season: standard.stroke.season === "spring" ? "autumn" : "spring",
  }];
  // The background is already settled before measuring a drawing gesture.
  renderer.render(history, null);
  fullMasks.read(history);
  halfMasks.read(history);
  for (const width of [4,16,88,240]) {
    const samples = { half: [], full: [], region: [] };
    const differences = [];
    for (let trial = -1; trial < 10; trial++) {
      const stroke = { ...standard.stroke, id: ++sequence, strength: .88, softness: .55, diameter: width/768 };
      for (let n = 1; n <= points.length; n++) {
        const active = { ...stroke, points: points.slice(0,n) };
        const measured = {};
        for (let j = 0; j < methods.length; j++) {
          const method = methods[(j + trial + 1 + n) % methods.length];
          const start = performance.now();
          if (method === "half") measured.half = blend(half, halfMasks.read(history, active));
          if (method === "full") measured.full = blend(full, fullMasks.read(history, active));
          if (method === "region") measured.region = renderer.render(history, active).slice();
          const elapsed = performance.now() - start;
          if (trial >= 0) samples[method].push(elapsed);
        }
        if (trial === 0) differences.push(compare(measured.region, measured.full));
      }
    }
    rows.push({ scene, history: historyName, diameter_px: width, trace_points: points.length,
      reference_comparisons: differences, timing: Object.fromEntries(methods.map(k => [k, summarize(samples[k])])) });
  }
}
console.log(JSON.stringify(rows));
