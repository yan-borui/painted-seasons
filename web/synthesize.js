// Pure traditional image-processing seasonal synthesis v2 (zero backend, real-time in browser).
// Differentiated per-season pipeline grounded in classical image processing:
//   - Shared analysis: Lab/HSV extraction, Guided Filter (O(N) box-filter) mask refinement,
//     vegetation & sky/paper semantic soft masks, atmospheric pseudo-depth.
//   - Spring (柔润萌发): Localized tender yellow-green foliage + sunlit L lift + subtle blossom
//     clusters + forward Atmospheric Scattering Model depth mist (no global filter on sky/stone).
//   - Autumn (明净暖裂): Zero global color cast (sky/water/buildings locked) + multi-hue foliage
//     splitting (crimson / warm orange / ginkgo gold via smooth spatial noise + luminance) with
//     nonlinear chroma lift for pale-ink paintings + crisp local-contrast clarity.
//   - Winter (素淡留白): Withered desaturated foliage + slightly darkened sky/water contrast +
//     multi-scale Sobel upward-facing snow caps + snow-surface smoothing + dark-ink branch contrast
//     ("白雪映墨枝") + distant cold snow mist.

const SRGB_TO_LINEAR = Float32Array.from({ length: 256 }, (_, i) => {
  const x = i / 255;
  return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
});

const LINEAR_LUT_SIZE = 4096;
const LINEAR_TO_SRGB = Uint8ClampedArray.from({ length: LINEAR_LUT_SIZE + 1 }, (_, i) => {
  const x = i / LINEAR_LUT_SIZE;
  const v = x <= 0.0031308 ? 12.92 * x : 1.055 * (x ** (1 / 2.4)) - 0.055;
  return Math.round(Math.max(0, Math.min(1, v)) * 255);
});

const clamp = (x, lo, hi) => (x < lo ? lo : x > hi ? hi : x);
const lerp = (a, b, t) => a + (b - a) * t;

function smoothstep(edge0, edge1, x) {
  const t = clamp((x - edge0) / (edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

function labF(t) {
  return t > 0.008856451679 ? Math.cbrt(t) : 7.787037037 * t + 16 / 116;
}

function labInvF(t) {
  return t > 0.2068965517 ? t * t * t : (t - 16 / 116) / 7.787037037;
}

function encodeLinear(x) {
  return LINEAR_TO_SRGB[Math.round(clamp(x, 0, 1) * LINEAR_LUT_SIZE)];
}

export function rgbToLab(r8, g8, b8) {
  const r = SRGB_TO_LINEAR[r8];
  const g = SRGB_TO_LINEAR[g8];
  const b = SRGB_TO_LINEAR[b8];
  const x = labF((0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047);
  const y = labF(0.2126729 * r + 0.7151522 * g + 0.0721750 * b);
  const z = labF((0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883);
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
}

export function labToRgb(L, a, b, out, offset) {
  const fy = (L + 16) / 116;
  const x = 0.95047 * labInvF(fy + a / 500);
  const y = labInvF(fy);
  const z = 1.08883 * labInvF(fy - b / 200);
  out[offset] = encodeLinear(3.2404542 * x - 1.5371385 * y - 0.4985314 * z);
  out[offset + 1] = encodeLinear(-0.9692660 * x + 1.8760108 * y + 0.0415560 * z);
  out[offset + 2] = encodeLinear(0.0556434 * x - 0.2040259 * y + 1.0572252 * z);
}

export function rgbToHsv(r8, g8, b8) {
  const r = r8 / 255, g = g8 / 255, b = b8 / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const delta = max - min;
  let h = 0;
  if (delta > 1e-6) {
    if (max === r) h = 60 * (((g - b) / delta) % 6);
    else if (max === g) h = 60 * ((b - r) / delta + 2);
    else h = 60 * ((r - g) / delta + 4);
    if (h < 0) h += 360;
  }
  const s = max > 1e-6 ? delta / max : 0;
  return [h, s, max];
}

export function hsvToRgb(h, s, v) {
  const hh = ((h % 360) + 360) % 360;
  const c = v * s;
  const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
  const m = v - c;
  let r = 0, g = 0, b = 0;
  if (hh < 60) [r, g, b] = [c, x, 0];
  else if (hh < 120) [r, g, b] = [x, c, 0];
  else if (hh < 180) [r, g, b] = [0, c, x];
  else if (hh < 240) [r, g, b] = [0, x, c];
  else if (hh < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  return [
    Math.round(clamp(r + m, 0, 1) * 255),
    Math.round(clamp(g + m, 0, 1) * 255),
    Math.round(clamp(b + m, 0, 1) * 255),
  ];
}

// --- O(N) Separable Box Filter & Guided Filter (He et al., Lecture 8) ---
function boxFilter(src, width, height, radius) {
  const n = width * height;
  const tmp = new Float32Array(n);
  const dst = new Float32Array(n);
  const r = Math.max(1, radius | 0);
  // Horizontal pass
  for (let y = 0; y < height; y++) {
    const row = y * width;
    let sum = 0;
    for (let dx = -r; dx <= r; dx++) sum += src[row + clamp(dx, 0, width - 1)];
    const inv = 1 / (2 * r + 1);
    for (let x = 0; x < width; x++) {
      tmp[row + x] = sum * inv;
      const xAdd = x + r + 1 < width ? x + r + 1 : width - 1;
      const xSub = x - r > 0 ? x - r : 0;
      sum += src[row + xAdd] - src[row + xSub];
    }
  }
  // Vertical pass
  const inv = 1 / (2 * r + 1);
  for (let x = 0; x < width; x++) {
    let sum = 0;
    for (let dy = -r; dy <= r; dy++) sum += tmp[clamp(dy, 0, height - 1) * width + x];
    for (let y = 0; y < height; y++) {
      dst[y * width + x] = sum * inv;
      const yAdd = y + r + 1 < height ? y + r + 1 : height - 1;
      const ySub = y - r > 0 ? y - r : 0;
      sum += tmp[yAdd * width + x] - tmp[ySub * width + x];
    }
  }
  return dst;
}

export function guidedFilterGray(guide, p, width, height, radius = 4, eps = 0.015) {
  const n = width * height;
  const meanI = boxFilter(guide, width, height, radius);
  const meanP = boxFilter(p, width, height, radius);
  const II = new Float32Array(n);
  const IP = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    II[i] = guide[i] * guide[i];
    IP[i] = guide[i] * p[i];
  }
  const meanII = boxFilter(II, width, height, radius);
  const meanIP = boxFilter(IP, width, height, radius);
  const a = new Float32Array(n);
  const b = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const varI = Math.max(0, meanII[i] - meanI[i] * meanI[i]);
    const covIP = meanIP[i] - meanI[i] * meanP[i];
    a[i] = covIP / (varI + eps);
    b[i] = meanP[i] - a[i] * meanI[i];
  }
  const meanA = boxFilter(a, width, height, radius);
  const meanB = boxFilter(b, width, height, radius);
  const q = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    q[i] = clamp(meanA[i] * guide[i] + meanB[i], 0, 1);
  }
  return q;
}

// --- Smooth Deterministic 2D Value Noise (for natural multi-tone autumn foliage & snow grain) ---
function hash2d(ix, iy) {
  let n = Math.imul(ix, 374761393) + Math.imul(iy, 668265263);
  n = Math.imul(n ^ (n >>> 13), 1274126177);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967295;
}

function smoothNoise2d(x, y, period) {
  const gx = x / period;
  const gy = y / period;
  const x0 = Math.floor(gx), y0 = Math.floor(gy);
  const fx = gx - x0, fy = gy - y0;
  const ux = fx * fx * (3 - 2 * fx);
  const uy = fy * fy * (3 - 2 * fy);
  const v00 = hash2d(x0, y0);
  const v10 = hash2d(x0 + 1, y0);
  const v01 = hash2d(x0, y0 + 1);
  const v11 = hash2d(x0 + 1, y0 + 1);
  return lerp(lerp(v00, v10, ux), lerp(v01, v11, ux), uy);
}

// Combined Lab (-a greenness) + HSV green/olive-green vegetation detector.
// Captures both pale-ink Chinese painting foliage (low S, negative Lab a) and vivid photos,
// while excluding sky blues, warm rocks, red pillars, grey tiles, and ivory xuan paper.
function rawVegetationWeight(h, s, v, l, a, b) {
  const hueMask = smoothstep(46, 68, h) * (1 - smoothstep(156, 186, h));
  if (hueMask <= 0) return 0;
  // Require negative Lab 'a' (actual greenness) so warm beige paper/brown stone are rejected.
  const greenLab = smoothstep(-0.5, -4.5, a);
  const satMask = smoothstep(0.05, 0.16, s);
  const valMask = smoothstep(0.10, 0.24, v) * (1 - smoothstep(0.88, 0.96, v));
  // Reject cool blue-cyan sky/water where b is strongly negative.
  const notBlue = 1 - smoothstep(-2, -10, b);
  return hueMask * Math.max(greenLab, satMask * smoothstep(-0.2, -2.0, a)) * valMask * notBlue;
}

// Sky / bright xuan paper soft mask (used to keep skies clean in Autumn and subtly darken in Winter).
function skyOrWaterMask(h, s, l) {
  const blueSky = smoothstep(185, 205, h) * (1 - smoothstep(245, 265, h)) * smoothstep(0.08, 0.25, s) * smoothstep(32, 55, l);
  const brightSky = smoothstep(80, 92, l) * (1 - smoothstep(0.12, 0.28, s));
  return clamp(Math.max(blueSky, brightSky), 0, 1);
}

// Multi-scale Sobel vertical gradient upward-facing snow accumulation mask.
// Macro scale finds cohesive snow caps on canopy tops, roof eaves, and mountain ridges;
// fine scale preserves delicate snow lines on twigs/steps without spraying uniform grey dust.
export function sobelVerticalSnowMask(L, veg, width, height) {
  const n = width * height;
  const fineL = boxFilter(L, width, height, 1);
  const macroL = boxFilter(L, width, height, Math.max(3, Math.round(width / 150)));

  const rawRidge = new Float32Array(n);
  for (let y = 0; y < height; y++) {
    const ym = y > 0 ? y - 1 : 0;
    const yp = y + 1 < height ? y + 1 : height - 1;
    const row = y * width, rowM = ym * width, rowP = yp * width;
    for (let x = 0; x < width; x++) {
      const xm = x > 0 ? x - 1 : 0;
      const xp = x + 1 < width ? x + 1 : width - 1;

      const macroUp = Math.max(0,
        (macroL[rowM + xm] + 2 * macroL[rowM + x] + macroL[rowM + xp])
        - (macroL[rowP + xm] + 2 * macroL[rowP + x] + macroL[rowP + xp]),
      );
      const fineUp = Math.max(0,
        (fineL[rowM + xm] + 2 * fineL[rowM + x] + fineL[rowM + xp])
        - (fineL[rowP + xm] + 2 * fineL[rowP + x] + fineL[rowP + xp]),
      );

      // Emphasize macro upward contours (ridges/eaves/canopy tops) over noisy single-leaf edges.
      const macroScore = smoothstep(4.5, 26.0, macroUp);
      const fineScore = smoothstep(12.0, 48.0, fineUp) * 0.45;
      const l = L[row + x];
      const lumGate = smoothstep(14, 34, l) * (1 - smoothstep(82, 94, l));
      rawRidge[row + x] = clamp(macroScore * 0.90 + fineScore, 0, 1) * lumGate;
    }
  }

  // Downward snow drape: snow sits on top of upward-facing edges and drapes downward a few pixels.
  const accum = new Float32Array(n);
  const decay = Math.exp(-1 / Math.max(3.0, height / 115));
  for (let x = 0; x < width; x++) {
    let carry = 0;
    for (let y = 0; y < height; y++) {
      const idx = y * width + x;
      const l = fineL[idx];
      // Stop carrying snow if hitting pure bright sky or deep ink shadow underside.
      const stepFactor = (l > 86 || l < 22) ? 0.25 : decay;
      carry = Math.max(rawRidge[idx], carry * stepFactor);
      accum[idx] = carry;
    }
  }

  // Soften and refine with Guided Filter so snow caps hug contours cleanly.
  const normL = new Float32Array(n);
  for (let i = 0; i < n; i++) normL[i] = L[i] / 100;
  const refined = guidedFilterGray(normL, accum, width, height, 3, 0.02);

  const mask = new Float32Array(n);
  for (let y = 0; y < height; y++) {
    const row = y * width;
    for (let x = 0; x < width; x++) {
      const idx = row + x;
      const l = L[idx];
      // Canopy-top snow patches: clustered by macro noise on upper-lit foliage only (not uniform frost).
      const cluster = smoothNoise2d(x, y, Math.max(16, width / 32));
      const canopyCap = veg[idx] * smoothstep(44, 74, l) * smoothstep(0.42, 0.78, cluster) * 0.55;
      const grain = 0.85 + 0.26 * smoothNoise2d(x, y, 4);
      const inkProtect = smoothstep(18, 34, l);
      mask[idx] = clamp((refined[idx] * 1.15 + canopyCap) * grain * inkProtect, 0, 1);
    }
  }
  return mask;
}

// Estimate atmospheric pseudo-depth in [0, 1] (far=1, near=0) for Spring/Winter depth mist.
// Combines vertical elevation prior with low-local-contrast atmospheric perspective cue.
function estimatePseudoDepth(L, width, height) {
  const n = width * height;
  const normL = new Float32Array(n);
  for (let i = 0; i < n; i++) normL[i] = L[i] / 100;
  const blurL = boxFilter(normL, width, height, Math.max(6, Math.round(width / 64)));
  const diff = new Float32Array(n);
  for (let i = 0; i < n; i++) diff[i] = Math.abs(normL[i] - blurL[i]);
  const localContrast = boxFilter(diff, width, height, Math.max(8, Math.round(width / 48)));

  const rawDepth = new Float32Array(n);
  for (let y = 0; y < height; y++) {
    const elev = 1 - y / height; // upper part of landscape tends to be farther
    const row = y * width;
    for (let x = 0; x < width; x++) {
      const idx = row + x;
      const lowContrastCue = 1 - smoothstep(0.015, 0.11, localContrast[idx]);
      const brightHazeCue = smoothstep(0.45, 0.88, blurL[idx]);
      rawDepth[idx] = clamp(0.45 * elev + 0.35 * lowContrastCue * elev + 0.20 * brightHazeCue * elev, 0, 1);
    }
  }
  return guidedFilterGray(normL, rawDepth, width, height, 6, 0.03);
}

export function synthesizeSeasons(rgba, width, height, options = {}) {
  const n = width * height;
  const summer = rgba instanceof Uint8ClampedArray ? rgba.slice() : new Uint8ClampedArray(rgba);
  const spring = new Uint8ClampedArray(n * 4);
  const autumn = new Uint8ClampedArray(n * 4);
  const winter = new Uint8ClampedArray(n * 4);

  const L = new Float32Array(n);
  const A = new Float32Array(n);
  const B = new Float32Array(n);
  const H = new Float32Array(n);
  const S = new Float32Array(n);
  const V = new Float32Array(n);
  const rawVeg = new Float32Array(n);
  const skyMask = new Float32Array(n);
  const normL = new Float32Array(n);

  // Pass 1: Extract Lab, HSV, and raw semantic masks.
  for (let p = 0; p < n; p++) {
    const i = p * 4;
    const r = summer[i], g = summer[i + 1], b = summer[i + 2], alpha = summer[i + 3];
    spring[i + 3] = autumn[i + 3] = winter[i + 3] = alpha;

    const lab = rgbToLab(r, g, b);
    L[p] = lab[0];
    A[p] = lab[1];
    B[p] = lab[2];
    normL[p] = lab[0] / 100;

    const hsv = rgbToHsv(r, g, b);
    H[p] = hsv[0];
    S[p] = hsv[1];
    V[p] = hsv[2];

    if (alpha >= 24) {
      rawVeg[p] = rawVegetationWeight(hsv[0], hsv[1], hsv[2], lab[0], lab[1], lab[2]);
      skyMask[p] = skyOrWaterMask(hsv[0], hsv[1], lab[0]);
    }
  }

  // Pass 2: Guided-filter refined vegetation mask, smooth L (for autumn clarity & winter snow smoothing),
  // pseudo-depth (for Spring/Winter Atmospheric Scattering mist), and multi-scale Sobel snow mask.
  const veg = guidedFilterGray(normL, rawVeg, width, height, 4, 0.015);
  const smoothL = boxFilter(L, width, height, Math.max(4, Math.round(width / 128)));
  const snowSmoothL = boxFilter(L, width, height, Math.max(2, Math.round(width / 256)));
  const depth = estimatePseudoDepth(L, width, height);
  const snowMask = sobelVerticalSnowMask(L, veg, width, height);

  const macroPeriod = Math.max(28, width / 14);
  const medPeriod = Math.max(12, width / 38);

  // Pass 3: Differentiated per-season pixel synthesis.
  for (let y = 0; y < height; y++) {
    const row = y * width;
    for (let x = 0; x < width; x++) {
      const p = row + x;
      const i = p * 4;
      if (summer[i + 3] === 0) continue;

      const l0 = L[p], a0 = A[p], b0 = B[p];
      const h0 = H[p], s0 = S[p];
      const vw = clamp(veg[p] * (1 - skyMask[p] * 0.85), 0, 1);
      const sk = skyMask[p];
      const d = depth[p];
      const chroma0 = Math.hypot(a0, b0);

      // Nonlinear chroma factor: ensures pale-ink Chinese paintings (low chroma ~8..18)
      // still achieve rich seasonal foliage without oversaturating vivid photographs.
      const inkToPhotoScale = clamp(Math.pow(clamp(chroma0 / 32, 0.25, 1.25), 0.52), 0.48, 1.15);
      const inkProtect = smoothstep(10, 26, l0);

      // ================================================================
      // 1. SPRING (柔润萌发): Bright tender yellow-green foliage + subtle
      //    blossom highlights + gentle warm depth mist. Sky/stone locked.
      // ================================================================
      let spL = l0, spA = a0, spB = b0;
      if (vw > 0.002) {
        // Pull foliage clearly toward fresh luminous sprout yellow-green.
        const targetSpA = -18.0 * inkToPhotoScale;
        const targetSpB = 38.0 * inkToPhotoScale;
        spA = lerp(a0, targetSpA, vw * 0.78);
        spB = lerp(b0, targetSpB, vw * 0.78);
        // Sunlit new-leaf luminance lift (keeps dark ink branches crisp).
        const lift = vw * 10.5 * smoothstep(24, 68, l0) * (1 - smoothstep(78, 92, l0));
        spL = clamp(l0 + lift, 0, 97);

        // Delicate pale-peach / warm-white blossom clusters on upper-lit canopy tips.
        const blossomNoise = smoothNoise2d(x + 137, y + 89, medPeriod * 0.75);
        const blossom = vw * smoothstep(50, 74, l0) * smoothstep(0.68, 0.88, blossomNoise) * 0.55;
        if (blossom > 0.01) {
          spL = lerp(spL, Math.max(spL, 86), blossom);
          spA = lerp(spA, 7.5, blossom);
          spB = lerp(spB, 4.5, blossom);
        }
      }
      // Forward Atmospheric Scattering Model: subtle warm-ivory spring mist on distant background only.
      const spFogFactor = smoothstep(0.38, 0.92, d) * (1 - sk * 0.65);
      const spTrans = Math.exp(-0.24 * spFogFactor);
      spL = lerp(91.5, spL, spTrans);
      spA = lerp(0.5, spA, spTrans);
      spB = lerp(4.0, spB, spTrans);
      labToRgb(spL, spA, spB, spring, i);

      // ================================================================
      // 2. AUTUMN (明净暖裂): ZERO global filter on sky/paper/stone!
      //    Multi-hue foliage splitting (maple red / orange / ginkgo gold)
      //    + crisp local-contrast clarity.
      // ================================================================
      let auL = l0, auA = a0, auB = b0;
      if (vw > 0.002) {
        const nMacro = smoothNoise2d(x, y, macroPeriod);
        const nMed = smoothNoise2d(x + 53, y + 97, medPeriod);
        const lumNorm = clamp((l0 - 25) / 50, 0, 1);
        const hueNorm = clamp((h0 - 55) / 95, 0, 1);
        // Split selector u in [0, 1]: 0 -> deep maple vermilion, 0.5 -> warm orange, 1 -> ginkgo gold.
        const u = clamp(0.46 * nMacro + 0.24 * nMed + 0.20 * lumNorm + 0.10 * (1 - hueNorm), 0, 1);

        let targetAuA, targetAuB;
        if (u < 0.48) {
          const t = u / 0.48;
          // Deep vermilion maple red -> fiery orange-red
          targetAuA = lerp(38.0, 29.0, t) * inkToPhotoScale;
          targetAuB = lerp(24.0, 38.0, t) * inkToPhotoScale;
        } else {
          const t = (u - 0.48) / 0.52;
          // Fiery orange -> golden ginkgo amber
          targetAuA = lerp(29.0, 7.5, t) * inkToPhotoScale;
          targetAuB = lerp(38.0, 50.0, t) * inkToPhotoScale;
        }
        const mix = vw * 0.90 * inkProtect;
        auA = lerp(a0, targetAuA, mix);
        auB = lerp(b0, targetAuB, mix);
        // Subtle sunlit warmth on bright golden leaves, keeping dark ink intact.
        auL = clamp(l0 + vw * (u - 0.35) * 4.5 * smoothstep(32, 72, l0), 0, 97);
      }
      // Crisp autumn clarity (gentle local-contrast unsharp mask, never touching sky/paper).
      const detail = (l0 - smoothL[p]) * 0.14 * (1 - sk) * inkProtect;
      auL = clamp(auL + detail, 0, 98);
      labToRgb(auL, auA, auB, autumn, i);

      // ================================================================
      // 3. WINTER (素淡留白): Withered foliage + slightly darker cool sky
      //    + multi-scale Sobel snow caps + smooth snow slope + crisp dark ink.
      // ================================================================
      let wiL = l0, wiA = a0, wiB = b0;

      // 3a) Drain vegetation greenness into withered ink-grey / pale dry brown.
      if (vw > 0.002) {
        wiA = lerp(wiA, 0.8, vw * 0.88);
        wiB = lerp(wiB, 3.2, vw * 0.78);
      }
      // 3b) Restrained cool winter tone on non-snow regions; slightly darken bright sky/water to set off snow.
      const nonSnowProtect = smoothstep(8, 22, l0) * (1 - smoothstep(86, 97, l0));
      wiA = lerp(wiA, wiA * 0.55 - 0.6, nonSnowProtect * 0.65);
      wiB = lerp(wiB, wiB * 0.55 - 2.6, nonSnowProtect * 0.65);
      if (sk > 0.05) {
        // Slightly cool & darken sky/water so bright snow caps pop cleanly.
        wiL = clamp(wiL - sk * 4.0 * (1 - smoothstep(92, 99, l0)), 0, 99);
      }

      // 3c) Multi-scale Sobel snow caps + smooth snow surface + dark-ink branch contrast ("白雪映墨枝").
      const snow = snowMask[p];
      if (snow > 0.002) {
        const grain = smoothNoise2d(x, y, 3.5);
        // Blend toward smoothed L on snowy slopes for low-frequency snow blanket feel.
        const baseSnowL = lerp(wiL, snowSmoothL[p], snow * 0.65);
        const targetSnowL = Math.max(baseSnowL, 90.0 + 6.0 * grain);
        wiL = lerp(baseSnowL, targetSnowL, snow * 0.90);
        wiA = lerp(wiA, -0.5, snow * 0.88);
        wiB = lerp(wiB, -2.2, snow * 0.88);
      } else if (l0 < 40 && l0 > 8) {
        // Preserve & slightly deepen dark ink trunks/branches beneath snow caps.
        wiL = clamp(wiL - 3.5 * smoothstep(40, 20, l0) * (1 - sk), 4, 98);
      }

      // 3d) Distant cold snow mist via Atmospheric Scattering Model.
      const wiFogFactor = smoothstep(0.45, 0.95, d) * (1 - sk * 0.7);
      const wiTrans = Math.exp(-0.22 * wiFogFactor);
      wiL = lerp(90.0, wiL, wiTrans);
      wiA = lerp(-0.6, wiA, wiTrans);
      wiB = lerp(-2.4, wiB, wiTrans);

      labToRgb(wiL, wiA, wiB, winter, i);
    }
  }

  if (options?.returnDebug) {
    return {
      summer, spring, autumn, winter,
      debug: { veg, sky: skyMask, depth, snow: snowMask },
    };
  }
  return { summer, spring, autumn, winter };
}
