// Stitches per-scene progressive comparison strips into experiments/traditional_synth/compare/.
// Unified output layout: 5 columns = [Original | Spring | Summer | Autumn | Winter], tileSize = 340.
// Supports mixing 4-col versions (v1-v4, where col 1 = original Summer) and 5-col versions (v5+).

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const DIR = path.dirname(fileURLToPath(import.meta.url));
const OUT_DIR = path.join(DIR, "compare");
fs.mkdirSync(OUT_DIR, { recursive: true });

const VERSIONS = process.argv.slice(2).length ? process.argv.slice(2) : ["v2", "v5"];
const SCENES = ["bridge", "temple", "pavilion"];
const CUSTOMS = [
  "01_ink_mountain",
  "02_real_valley",
  "03_courtyard",
  "06_autumn_creek",
  "07_winter_pavilion",
  "04_naiwa",
  "05_mono_ink",
];
const OUT_TILE = 340;
const GAP = 8;
const PAD = 12;

function readPngViaSips(pngPath) {
  const tmpBmp = path.join(os.tmpdir(), `ps_stitch_${process.pid}_${Math.random().toString(36).slice(2)}.bmp`);
  try {
    execFileSync("/usr/bin/sips", ["-s", "format", "bmp", pngPath, "--out", tmpBmp], { stdio: "ignore" });
    const buf = fs.readFileSync(tmpBmp);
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
        const di = (y * width + x) * 4;
        rgba[di] = buf[si + 2];
        rgba[di + 1] = buf[si + 1];
        rgba[di + 2] = buf[si];
        rgba[di + 3] = 255;
      }
    }
    return { width, height, data: rgba };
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
    const srcOff = y * width * 4;
    raw.set(rgba.subarray(srcOff, srcOff + width * 4), y * (width * 4 + 1) + 1);
  }
  const idat = zlib.deflateSync(raw, { level: 6 });
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  fs.writeFileSync(outPath, Buffer.concat([sig, pngChunk("IHDR", ihdr), pngChunk("IDAT", idat), pngChunk("IEND", Buffer.alloc(0))]));
}

function cropResizeTile(img, x0, y0, size, target) {
  const out = new Uint8ClampedArray(target * target * 4);
  const scale = size / target;
  for (let y = 0; y < target; y++) {
    const fy = y0 + (y + 0.5) * scale - 0.5;
    const sy0 = Math.max(0, Math.min(img.height - 1, Math.floor(fy)));
    const sy1 = Math.max(0, Math.min(img.height - 1, sy0 + 1));
    const wy = fy - sy0;
    for (let x = 0; x < target; x++) {
      const fx = x0 + (x + 0.5) * scale - 0.5;
      const sx0 = Math.max(0, Math.min(img.width - 1, Math.floor(fx)));
      const sx1 = Math.max(0, Math.min(img.width - 1, sx0 + 1));
      const wx = fx - sx0;
      const i00 = (sy0 * img.width + sx0) * 4, i10 = (sy0 * img.width + sx1) * 4;
      const i01 = (sy1 * img.width + sx0) * 4, i11 = (sy1 * img.width + sx1) * 4;
      const di = (y * target + x) * 4;
      for (let c = 0; c < 3; c++) {
        const top = img.data[i00 + c] * (1 - wx) + img.data[i10 + c] * wx;
        const bot = img.data[i01 + c] * (1 - wx) + img.data[i11 + c] * wx;
        out[di + c] = Math.round(top * (1 - wy) + bot * wy);
      }
      out[di + 3] = 255;
    }
  }
  return out;
}

function extractRowsAs5Col(img, isTwoRow) {
  // Detect whether figure is 4-col (tile=384, W=1584) or 5-col (tile=340, W=1756).
  const is5Col = img.width > 1650;
  const tile = is5Col ? 340 : 384;
  const nRows = isTwoRow ? 2 : 1;
  const rows = [];
  for (let r = 0; r < nRows; r++) {
    const y0 = PAD + r * (tile + GAP);
    const cols = [];
    const nCols = is5Col ? 5 : 4;
    for (let c = 0; c < nCols; c++) {
      cols.push(cropResizeTile(img, PAD + c * (tile + GAP), y0, tile, OUT_TILE));
    }
    // For 4-col [Spring, Summer(Orig), Autumn, Winter], prepend Summer(Orig) as col 0!
    rows.push(is5Col ? cols : [cols[1], cols[0], cols[1], cols[2], cols[3]]);
  }
  return rows;
}

function renderGrid(rows, bg = [244, 240, 228]) {
  const nRows = rows.length, nCols = rows[0].length;
  const W = PAD * 2 + nCols * OUT_TILE + (nCols - 1) * GAP;
  const H = PAD * 2 + nRows * OUT_TILE + (nRows - 1) * GAP;
  const data = new Uint8ClampedArray(W * H * 4);
  for (let p = 0; p < W * H; p++) {
    data[p * 4] = bg[0]; data[p * 4 + 1] = bg[1]; data[p * 4 + 2] = bg[2]; data[p * 4 + 3] = 255;
  }
  for (let r = 0; r < nRows; r++) {
    const oy = PAD + r * (OUT_TILE + GAP);
    for (let c = 0; c < nCols; c++) {
      const ox = PAD + c * (OUT_TILE + GAP);
      const tile = rows[r][c];
      for (let y = 0; y < OUT_TILE; y++) {
        data.set(tile.subarray(y * OUT_TILE * 4, (y + 1) * OUT_TILE * 4), ((oy + y) * W + ox) * 4);
      }
    }
  }
  return { width: W, height: H, data };
}

let count = 0;
for (const scene of SCENES) {
  const rows = [];
  let addedBase = false;
  for (const v of VERSIONS) {
    const p = path.join(DIR, v, "figures", `baseline_${scene}.png`);
    if (!fs.existsSync(p)) continue;
    const extracted = extractRowsAs5Col(readPngViaSips(p), true);
    if (!addedBase) { rows.push(extracted[0]); addedBase = true; }
    rows.push(extracted[1]);
  }
  if (rows.length) {
    const grid = renderGrid(rows);
    writePng(path.join(OUT_DIR, `${scene}.png`), grid.data, grid.width, grid.height);
    count++;
  }
}

for (const id of CUSTOMS) {
  const rows = [];
  for (const v of VERSIONS) {
    const p = path.join(DIR, v, "figures", `custom_${id}.png`);
    if (!fs.existsSync(p)) continue;
    rows.push(extractRowsAs5Col(readPngViaSips(p), false)[0]);
  }
  if (rows.length) {
    const grid = renderGrid(rows);
    writePng(path.join(OUT_DIR, `${id}.png`), grid.data, grid.width, grid.height);
    count++;
  }
}

console.log(`Stitched ${count} unified 5-column [Orig|Spr|Sum|Aut|Win] comparisons for [${VERSIONS.join(", ")}] into experiments/traditional_synth/compare/`);
