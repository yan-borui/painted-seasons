// Generates intermediate visualization strips for v2 (web/synthesize.js):
// Columns (left -> right): Original | Vegetation Mask | Sky/Paper Mask | Pseudo-Depth | Winter Snow Mask

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { synthesizeSeasons } from "../../web/synthesize.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const OUT_DIR = path.join(ROOT, "experiments/traditional_synth/v2/intermediates");
fs.mkdirSync(OUT_DIR, { recursive: true });

const SAMPLES = [
  { id: "bridge", path: path.join(ROOT, "web/art/bridge/summer.webp") },
  { id: "temple", path: path.join(ROOT, "web/art/temple/summer.webp") },
  { id: "02_real_valley", path: path.join(ROOT, "test_inputs/02_实景山谷.jpg") },
  { id: "04_naiwa", path: path.join(ROOT, "test_inputs/04_奶蛙.png") },
];

function readBmp(bmpPath) {
  const buf = fs.readFileSync(bmpPath);
  const dataOffset = buf.readUInt32LE(10);
  const width = buf.readInt32LE(18);
  const rawHeight = buf.readInt32LE(22);
  const topDown = rawHeight < 0;
  const height = Math.abs(rawHeight);
  const bpp = buf.readUInt16LE(28);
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
      const t = a / 255;
      rgba[di] = Math.round(r * t + 255 * (1 - t));
      rgba[di + 1] = Math.round(g * t + 255 * (1 - t));
      rgba[di + 2] = Math.round(b * t + 255 * (1 - t));
      rgba[di + 3] = 255;
    }
  }
  return { width, height, data: rgba };
}

function cropResize(src, w, h, target) {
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

function loadSquare768(imgPath) {
  const tmpBmp = path.join(os.tmpdir(), `ps_mid_${process.pid}_${Math.random().toString(36).slice(2)}.bmp`);
  try {
    execFileSync("/usr/bin/sips", ["-s", "format", "bmp", imgPath, "--out", tmpBmp], { stdio: "ignore" });
    const img = readBmp(tmpBmp);
    return img.width === 768 && img.height === 768 ? img.data : cropResize(img.data, img.width, img.height, 768);
  } finally {
    if (fs.existsSync(tmpBmp)) fs.unlinkSync(tmpBmp);
  }
}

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
  ihdr.writeUInt32BE(width, 0); ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; ihdr[9] = 6;
  const raw = Buffer.alloc((width * 4 + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (width * 4 + 1)] = 0;
    const off = y * width * 4;
    raw.set(rgba.subarray(off, off + width * 4), y * (width * 4 + 1) + 1);
  }
  const idat = zlib.deflateSync(raw, { level: 6 });
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  fs.writeFileSync(outPath, Buffer.concat([sig, pngChunk("IHDR", ihdr), pngChunk("IDAT", idat), pngChunk("IEND", Buffer.alloc(0))]));
}

// Colorize scalar mask [0, 1] over dimmed grayscale context so boundaries are effortless to read.
function visualizeMask(baseRgba, mask, tint, size, bgDark = 0.25) {
  const out = new Uint8ClampedArray(size * size * 4);
  for (let p = 0; p < size * size; p++) {
    const i = p * 4;
    const gray = (0.299 * baseRgba[i] + 0.587 * baseRgba[i + 1] + 0.114 * baseRgba[i + 2]) * bgDark;
    const w = Math.max(0, Math.min(1, mask[p]));
    out[i] = Math.round(gray * (1 - w) + tint[0] * w);
    out[i + 1] = Math.round(gray * (1 - w) + tint[1] * w);
    out[i + 2] = Math.round(gray * (1 - w) + tint[2] * w);
    out[i + 3] = 255;
  }
  return out;
}

// Smooth warm-cool depth heatmap (near = deep indigo, mid = teal, far = bright ivory-gold).
function visualizeDepth(depth, size) {
  const out = new Uint8ClampedArray(size * size * 4);
  for (let p = 0; p < size * size; p++) {
    const d = Math.max(0, Math.min(1, depth[p]));
    let r, g, b;
    if (d < 0.5) {
      const t = d * 2;
      r = 24 + t * 28; g = 34 + t * 116; b = 78 + t * 92;
    } else {
      const t = (d - 0.5) * 2;
      r = 52 + t * 198; g = 150 + t * 92; b = 170 + t * 50;
    }
    const i = p * 4;
    out[i] = Math.round(r); out[i + 1] = Math.round(g); out[i + 2] = Math.round(b); out[i + 3] = 255;
  }
  return out;
}

function composeStrip(tiles, tileSize = 320, gap = 8, pad = 10) {
  const W = pad * 2 + tiles.length * tileSize + (tiles.length - 1) * gap;
  const H = pad * 2 + tileSize;
  const data = new Uint8ClampedArray(W * H * 4);
  for (let p = 0; p < W * H; p++) {
    data[p * 4] = 244; data[p * 4 + 1] = 240; data[p * 4 + 2] = 228; data[p * 4 + 3] = 255;
  }
  tiles.forEach((raw, idx) => {
    const tile = cropResize(raw, 768, 768, tileSize);
    const ox = pad + idx * (tileSize + gap);
    for (let y = 0; y < tileSize; y++) {
      data.set(tile.subarray(y * tileSize * 4, (y + 1) * tileSize * 4), ((pad + y) * W + ox) * 4);
    }
  });
  return { data, width: W, height: H };
}

for (const sample of SAMPLES) {
  const summer = loadSquare768(sample.path);
  const { debug } = synthesizeSeasons(summer, 768, 768, { returnDebug: true });
  const tiles = [
    summer,
    visualizeMask(summer, debug.veg, [90, 235, 110], 768, 0.28),
    visualizeMask(summer, debug.sky, [80, 195, 255], 768, 0.28),
    visualizeDepth(debug.depth, 768),
    visualizeMask(summer, debug.snow, [245, 250, 255], 768, 0.22),
  ];
  const strip = composeStrip(tiles, 300);
  writePng(path.join(OUT_DIR, `${sample.id}.png`), strip.data, strip.width, strip.height);
}

console.log("Generated v2 intermediate visualizations in experiments/traditional_synth/v2/intermediates/");
