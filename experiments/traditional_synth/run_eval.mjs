// Automated evaluation for pure-traditional seasonal synthesis (web/synthesize.js).
// Runs two test suites:
//   1. Built-in 3 scenes (bridge, temple, pavilion): Traditional Synth vs AI Baseline
//   2. 5 diverse custom images (test_inputs/): 4-season synthesis & stability metrics
// Zero external dependencies: uses Node built-ins + macOS `sips` for input decoding.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { synthesizeSeasons, rgbToLab, rgbToHsv } from "../../web/synthesize.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const tagIndex = process.argv.indexOf("--tag");
const TAG = tagIndex !== -1 && process.argv[tagIndex + 1] ? process.argv[tagIndex + 1] : "v2";
const OUT_DIR = path.join(ROOT, "experiments/traditional_synth", TAG);
const FIG_DIR = path.join(OUT_DIR, "figures");
fs.mkdirSync(FIG_DIR, { recursive: true });

const SEASONS = ["summer", "spring", "autumn", "winter"];
const SCENES = ["bridge", "temple", "pavilion"];
const CUSTOM_FILES = [
  { id: "01_ink_mountain", file: "01_青绿山水.jpg", label: "01 青绿山水" },
  { id: "02_real_valley", file: "02_实景山谷.jpg", label: "02 实景山谷" },
  { id: "03_courtyard", file: "03_园林古建.jpg", label: "03 园林古建" },
  { id: "04_naiwa", file: "04_奶蛙.png", label: "04 奶蛙" },
  { id: "05_mono_ink", file: "05_纯黑白水墨.jpg", label: "05 纯黑白水墨" },
];

// --- Minimal BMP decoder (24-bit BGR / 32-bit BGRA, compositing alpha over white) ---
function readBmp(bmpPath) {
  const buf = fs.readFileSync(bmpPath);
  if (buf[0] !== 0x42 || buf[1] !== 0x4d) throw new Error("Not a BMP file: " + bmpPath);
  const dataOffset = buf.readUInt32LE(10);
  const width = buf.readInt32LE(18);
  const rawHeight = buf.readInt32LE(22);
  const topDown = rawHeight < 0;
  const height = Math.abs(rawHeight);
  const bpp = buf.readUInt16LE(28);
  if (bpp !== 24 && bpp !== 32) throw new Error(`Unsupported BMP bpp=${bpp} in ${bmpPath}`);
  const bytesPerPixel = bpp / 8;
  const rowStride = Math.floor((bpp * width + 31) / 32) * 4;
  const rgba = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    const srcY = topDown ? y : height - 1 - y;
    const rowStart = dataOffset + srcY * rowStride;
    for (let x = 0; x < width; x++) {
      const si = rowStart + x * bytesPerPixel;
      const b = buf[si], g = buf[si + 1], r = buf[si + 2];
      const a = bytesPerPixel === 4 ? buf[si + 3] : 255;
      const di = (y * width + x) * 4;
      if (a === 255) {
        rgba[di] = r; rgba[di + 1] = g; rgba[di + 2] = b; rgba[di + 3] = 255;
      } else {
        const t = a / 255;
        rgba[di] = Math.round(r * t + 255 * (1 - t));
        rgba[di + 1] = Math.round(g * t + 255 * (1 - t));
        rgba[di + 2] = Math.round(b * t + 255 * (1 - t));
        rgba[di + 3] = 255;
      }
    }
  }
  return { width, height, data: rgba };
}

function loadImageSquare768(imgPath, targetSize = 768) {
  const tmpBmp = path.join(os.tmpdir(), `ps_eval_${process.pid}_${Math.random().toString(36).slice(2)}.bmp`);
  try {
    execFileSync("/usr/bin/sips", ["-s", "format", "bmp", imgPath, "--out", tmpBmp], { stdio: "ignore" });
    const img = readBmp(tmpBmp);
    if (img.width === targetSize && img.height === targetSize) return img.data;
    return cropAndResizeSquare(img.data, img.width, img.height, targetSize);
  } finally {
    if (fs.existsSync(tmpBmp)) fs.unlinkSync(tmpBmp);
  }
}

function cropAndResizeSquare(src, w, h, target) {
  const side = Math.min(w, h);
  const sx0 = Math.floor((w - side) / 2);
  const sy0 = Math.floor((h - side) / 2);
  const out = new Uint8ClampedArray(target * target * 4);
  const scale = side / target;
  for (let y = 0; y < target; y++) {
    const fy = sy0 + (y + 0.5) * scale - 0.5;
    const y0 = Math.max(0, Math.min(h - 1, Math.floor(fy)));
    const y1 = Math.max(0, Math.min(h - 1, y0 + 1));
    const wy = fy - y0;
    for (let x = 0; x < target; x++) {
      const fx = sx0 + (x + 0.5) * scale - 0.5;
      const x0 = Math.max(0, Math.min(w - 1, Math.floor(fx)));
      const x1 = Math.max(0, Math.min(w - 1, x0 + 1));
      const wx = fx - x0;
      const i00 = (y0 * w + x0) * 4, i10 = (y0 * w + x1) * 4;
      const i01 = (y1 * w + x0) * 4, i11 = (y1 * w + x1) * 4;
      const di = (y * target + x) * 4;
      for (let c = 0; c < 3; c++) {
        const top = src[i00 + c] * (1 - wx) + src[i10 + c] * wx;
        const bot = src[i01 + c] * (1 - wx) + src[i11 + c] * wx;
        out[di + c] = Math.round(top * (1 - wy) + bot * wy);
      }
      out[di + 3] = 255;
    }
  }
  return out;
}

// --- Minimal PNG encoder (pure JS + zlib) ---
const CRC_TABLE = new Uint32Array(256);
for (let n = 0; n < 256; n++) {
  let c = n;
  for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
  CRC_TABLE[n] = c >>> 0;
}
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function pngChunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, "ascii");
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crc]);
}
function writePng(outPath, rgba, width, height) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  const raw = Buffer.alloc((width * 4 + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (width * 4 + 1)] = 0;
    const srcOff = y * width * 4;
    raw.set(rgba.subarray(srcOff, srcOff + width * 4), y * (width * 4 + 1) + 1);
  }
  const idat = zlib.deflateSync(raw, { level: 6 });
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  fs.writeFileSync(outPath, Buffer.concat([sig, pngChunk("IHDR", ihdr), pngChunk("IDAT", idat), pngChunk("IEND", Buffer.alloc(0))]));
}

function composeGrid(rows, tileSize, gap = 8, pad = 12, bg = [244, 240, 228]) {
  const nRows = rows.length;
  const nCols = rows[0].length;
  const W = pad * 2 + nCols * tileSize + (nCols - 1) * gap;
  const H = pad * 2 + nRows * tileSize + (nRows - 1) * gap;
  const canvas = new Uint8ClampedArray(W * H * 4);
  for (let p = 0; p < W * H; p++) {
    canvas[p * 4] = bg[0]; canvas[p * 4 + 1] = bg[1]; canvas[p * 4 + 2] = bg[2]; canvas[p * 4 + 3] = 255;
  }
  for (let r = 0; r < nRows; r++) {
    for (let c = 0; c < nCols; c++) {
      const tile = cropAndResizeSquare(rows[r][c], 768, 768, tileSize);
      const ox = pad + c * (tileSize + gap);
      const oy = pad + r * (tileSize + gap);
      for (let y = 0; y < tileSize; y++) {
        const srcOff = y * tileSize * 4;
        const dstOff = ((oy + y) * W + ox) * 4;
        canvas.set(tile.subarray(srcOff, srcOff + tileSize * 4), dstOff);
      }
    }
  }
  return { data: canvas, width: W, height: H };
}

// --- Quantitative Metrics ---
function sobelMag(rgba, size) {
  const lum = new Float32Array(size * size);
  for (let p = 0; p < size * size; p++) {
    const i = p * 4;
    lum[p] = 0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2];
  }
  const mag = new Float32Array(size * size);
  for (let y = 1; y < size - 1; y++) {
    for (let x = 1; x < size - 1; x++) {
      const gx = -lum[(y - 1) * size + x - 1] + lum[(y - 1) * size + x + 1]
        - 2 * lum[y * size + x - 1] + 2 * lum[y * size + x + 1]
        - lum[(y + 1) * size + x - 1] + lum[(y + 1) * size + x + 1];
      const gy = -lum[(y - 1) * size + x - 1] - 2 * lum[(y - 1) * size + x] - lum[(y - 1) * size + x + 1]
        + lum[(y + 1) * size + x - 1] + 2 * lum[(y + 1) * size + x] + lum[(y + 1) * size + x + 1];
      mag[y * size + x] = Math.hypot(gx, gy);
    }
  }
  return mag;
}

function pearson(a, b) {
  let sa = 0, sb = 0, n = a.length;
  for (let i = 0; i < n; i++) { sa += a[i]; sb += b[i]; }
  const ma = sa / n, mb = sb / n;
  let num = 0, da = 0, db = 0;
  for (let i = 0; i < n; i++) {
    const x = a[i] - ma, y = b[i] - mb;
    num += x * y; da += x * x; db += y * y;
  }
  return da > 0 && db > 0 ? num / Math.sqrt(da * db) : 0;
}

function comparePair(imgA, imgB, size) {
  const n = size * size;
  let sqRgb = 0, sumDe = 0, sqL = 0;
  for (let p = 0; p < n; p++) {
    const i = p * 4;
    const dr = imgA[i] - imgB[i], dg = imgA[i + 1] - imgB[i + 1], db = imgA[i + 2] - imgB[i + 2];
    sqRgb += (dr * dr + dg * dg + db * db) / 3;
    const labA = rgbToLab(imgA[i], imgA[i + 1], imgA[i + 2]);
    const labB = rgbToLab(imgB[i], imgB[i + 1], imgB[i + 2]);
    const dl = labA[0] - labB[0], da = labA[1] - labB[1], dbb = labA[2] - labB[2];
    sqL += dl * dl;
    sumDe += Math.hypot(dl, da, dbb);
  }
  const mse = sqRgb / n;
  const rmse = Math.sqrt(mse);
  const psnr = mse > 0 ? 10 * Math.log10((255 * 255) / mse) : 99;
  const meanDeltaE = sumDe / n;
  const lRmse = Math.sqrt(sqL / n);
  return {
    psnr: Number(psnr.toFixed(2)),
    rgbRmse: Number(rmse.toFixed(2)),
    meanDeltaE: Number(meanDeltaE.toFixed(2)),
    lRmse: Number(lRmse.toFixed(2)),
  };
}

function imageStats(summer, synth, size) {
  const n = size * size;
  let vegPixels = 0, snowPixels = 0, paperPixels = 0;
  let paperDeSpring = 0, paperDeAutumn = 0, paperDeWinter = 0;
  for (let p = 0; p < n; p++) {
    const i = p * 4;
    const [h, s, v] = rgbToHsv(summer[i], summer[i + 1], summer[i + 2]);
    if (h >= 55 && h <= 175 && s >= 0.10 && v >= 0.15 && v <= 0.94) vegPixels++;
    const labSum = rgbToLab(summer[i], summer[i + 1], summer[i + 2]);
    const labWin = rgbToLab(synth.winter[i], synth.winter[i + 1], synth.winter[i + 2]);
    if (labWin[0] - labSum[0] >= 12) snowPixels++;
    if (labSum[0] >= 88) {
      paperPixels++;
      const labSpr = rgbToLab(synth.spring[i], synth.spring[i + 1], synth.spring[i + 2]);
      const labAut = rgbToLab(synth.autumn[i], synth.autumn[i + 1], synth.autumn[i + 2]);
      paperDeSpring += Math.hypot(labSpr[0] - labSum[0], labSpr[1] - labSum[1], labSpr[2] - labSum[2]);
      paperDeAutumn += Math.hypot(labAut[0] - labSum[0], labAut[1] - labSum[1], labAut[2] - labSum[2]);
      paperDeWinter += Math.hypot(labWin[0] - labSum[0], labWin[1] - labSum[1], labWin[2] - labSum[2]);
    }
  }
  return {
    vegRatioPct: Number((100 * vegPixels / n).toFixed(2)),
    snowLiftRatioPct: Number((100 * snowPixels / n).toFixed(2)),
    brightBgRatioPct: Number((100 * paperPixels / n).toFixed(2)),
    brightBgDriftDeltaE: paperPixels ? {
      spring: Number((paperDeSpring / paperPixels).toFixed(2)),
      autumn: Number((paperDeAutumn / paperPixels).toFixed(2)),
      winter: Number((paperDeWinter / paperPixels).toFixed(2)),
    } : null,
  };
}

// === Run Suite 1: Built-in 3 Scenes vs AI Baselines ===
const baselineResults = {};
const allBaselineRows = [];

for (const scene of SCENES) {
  const base = {};
  for (const s of SEASONS) {
    base[s] = loadImageSquare768(path.join(ROOT, "web/art", scene, `${s}.webp`));
  }
  const t0 = performance.now();
  const synth = synthesizeSeasons(base.summer, 768, 768);
  const synthMs = Math.round(performance.now() - t0);

  const edgeSum = sobelMag(base.summer, 768);
  const seasonsMetrics = {};
  for (const s of ["spring", "autumn", "winter"]) {
    const vsBase = comparePair(synth[s], base[s], 768);
    const synthVsSummer = comparePair(synth[s], base.summer, 768);
    const baseVsSummer = comparePair(base[s], base.summer, 768);
    const edgeCorrSynth = Number(pearson(edgeSum, sobelMag(synth[s], 768)).toFixed(4));
    const edgeCorrBase = Number(pearson(edgeSum, sobelMag(base[s], 768)).toFixed(4));
    seasonsMetrics[s] = {
      vsBaseline: vsBase,
      synthVsSummer: { ...synthVsSummer, edgeCorr: edgeCorrSynth },
      baselineVsSummer: { ...baseVsSummer, edgeCorr: edgeCorrBase },
    };
  }
  baselineResults[scene] = {
    synthMs,
    stats: imageStats(base.summer, synth, 768),
    seasons: seasonsMetrics,
  };

  const baseRow = SEASONS.map(s => base[s]);
  const synthRow = SEASONS.map(s => synth[s]);
  const grid = composeGrid([baseRow, synthRow], 384);
  writePng(path.join(FIG_DIR, `baseline_${scene}.png`), grid.data, grid.width, grid.height);
  allBaselineRows.push(baseRow, synthRow);
}

const allBaseGrid = composeGrid(allBaselineRows, 256, 6, 10);
writePng(path.join(FIG_DIR, "baseline_all.png"), allBaseGrid.data, allBaseGrid.width, allBaseGrid.height);

// === Run Suite 2: 5 Diverse Custom Images ===
const customResults = {};
const allCustomRows = [];

for (const item of CUSTOM_FILES) {
  const summer = loadImageSquare768(path.join(ROOT, "test_inputs", item.file));
  const t0 = performance.now();
  const synth = synthesizeSeasons(summer, 768, 768);
  const synthMs = Math.round(performance.now() - t0);

  const edgeSum = sobelMag(summer, 768);
  const seasonsMetrics = {};
  for (const s of ["spring", "autumn", "winter"]) {
    const diff = comparePair(synth[s], summer, 768);
    const edgeCorr = Number(pearson(edgeSum, sobelMag(synth[s], 768)).toFixed(4));
    seasonsMetrics[s] = { ...diff, edgeCorr };
  }
  customResults[item.id] = {
    label: item.label,
    file: item.file,
    synthMs,
    stats: imageStats(summer, synth, 768),
    seasons: seasonsMetrics,
  };

  const row = SEASONS.map(s => synth[s]);
  const grid = composeGrid([row], 384);
  writePng(path.join(FIG_DIR, `custom_${item.id}.png`), grid.data, grid.width, grid.height);
  allCustomRows.push(row);
}

const allCustomGrid = composeGrid(allCustomRows, 256, 6, 10);
writePng(path.join(FIG_DIR, "custom_all.png"), allCustomGrid.data, allCustomGrid.width, allCustomGrid.height);

const reportJson = {
  tag: TAG,
  generatedAt: new Date().toISOString(),
  algorithm: "web/synthesize.js (v2: Guided Filter + Semantic Masks + Multi-Hue Autumn + Atmospheric Mist + Multi-Scale Snow)",
  resolution: "768x768",
  baseline: baselineResults,
  custom: customResults,
};
fs.writeFileSync(path.join(OUT_DIR, "metrics.json"), JSON.stringify(reportJson, null, 2));
console.log(`Evaluation complete (${TAG}). Metrics saved to experiments/traditional_synth/${TAG}/metrics.json`);
console.log(JSON.stringify({
  baseline: Object.fromEntries(SCENES.map(s => [s, {
    ms: baselineResults[s].synthMs,
    vegPct: baselineResults[s].stats.vegRatioPct,
    snowPct: baselineResults[s].stats.snowLiftRatioPct,
    psnr: Object.fromEntries(["spring", "autumn", "winter"].map(k => [k, baselineResults[s].seasons[k].vsBaseline.psnr])),
    deltaE: Object.fromEntries(["spring", "autumn", "winter"].map(k => [k, baselineResults[s].seasons[k].vsBaseline.meanDeltaE])),
  }])),
  custom: Object.fromEntries(CUSTOM_FILES.map(c => [c.id, {
    ms: customResults[c.id].synthMs,
    vegPct: customResults[c.id].stats.vegRatioPct,
    snowPct: customResults[c.id].stats.snowLiftRatioPct,
    bgDrift: customResults[c.id].stats.brightBgDriftDeltaE,
  }])),
}, null, 2));
