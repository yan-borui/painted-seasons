#!/usr/bin/env python3
"""
v3 Semantic + Depth-Guided Seasonal Synthesis Evaluation.
Uses two lightweight non-T2I perception models (cached in ~/.cache/huggingface):
  1. nvidia/segformer-b0-finetuned-ade-512-512  (ADE20K semantic segmentation)
  2. depth-anything/Depth-Anything-V2-Small-hf  (monocular depth -> depth fog + surface normals)

Outputs into experiments/traditional_synth/v3/ with the exact same layout and metrics schema
as v1/v2 so stitch_compare.mjs can stack Baseline / v1 / v2 / v3 seamlessly.
"""

import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image
from scipy.ndimage import uniform_filter
from transformers import (
    AutoImageProcessor,
    AutoModelForDepthEstimation,
    SegformerForSemanticSegmentation,
)

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "experiments/traditional_synth/v3"
FIG_DIR = OUT_DIR / "figures"
MID_DIR = OUT_DIR / "intermediates"
FIG_DIR.mkdir(parents=True, exist_ok=True)
MID_DIR.mkdir(parents=True, exist_ok=True)

SEASONS = ["summer", "spring", "autumn", "winter"]
SCENES = ["bridge", "temple", "pavilion"]
CUSTOM_FILES = [
    ("01_ink_mountain", "01_青绿山水.jpg", "01 青绿山水"),
    ("02_real_valley", "02_实景山谷.jpg", "02 实景山谷"),
    ("03_courtyard", "03_园林古建.jpg", "03 园林古建"),
    ("04_naiwa", "04_奶蛙.png", "04 奶蛙"),
    ("05_mono_ink", "05_纯黑白水墨.jpg", "05 纯黑白水墨"),
]
MID_SAMPLES = {"bridge", "temple", "02_real_valley", "04_naiwa"}

# ADE20K class groups (0-indexed for nvidia/segformer-b0-finetuned-ade-512-512)
ADE_VEG = [4, 9, 17, 29, 66, 72]          # tree, grass, plant, field, flower, palm
ADE_SKY = [2]                              # sky
ADE_WATER = [21, 26, 60, 113, 128]         # water, sea, river, waterfall, lake
ADE_STRUCT = [0, 1, 13, 16, 25, 34, 53, 61, 68, 121]  # wall, building, earth, mountain, house, rock, stairs, bridge, hill, steps


def get_device():
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def load_square_rgb(path: Path, size: int = 768) -> np.ndarray:
    im = Image.open(path).convert("RGBA")
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    im = Image.alpha_composite(bg, im).convert("RGB")
    w, h = im.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    im = im.crop((left, top, left + side, top + side))
    if side != size:
        im = im.resize((size, size), Image.Resampling.BICUBIC)
    return np.asarray(im, dtype=np.uint8)


# --- Color Space Helpers (vectorized numpy) ---
def srgb_to_lab(rgb_u8: np.ndarray):
    x = rgb_u8.astype(np.float32) / 255.0
    lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    Y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    Z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883
    f = lambda t: np.where(t > 0.008856451679, np.cbrt(np.maximum(t, 0.0)), 7.787037037 * t + 16.0 / 116.0)
    fx, fy, fz = f(X), f(Y), f(Z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return L, a, b_ch


def lab_to_srgb(L: np.ndarray, a: np.ndarray, b_ch: np.ndarray) -> np.ndarray:
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b_ch / 200.0
    inv = lambda t: np.where(t > 0.2068965517, t ** 3, (t - 16.0 / 116.0) / 7.787037037)
    X = 0.95047 * inv(fx)
    Y = inv(fy)
    Z = 1.08883 * inv(fz)
    r = 3.2404542 * X - 1.5371385 * Y - 0.4985314 * Z
    g = -0.9692660 * X + 1.8760108 * Y + 0.0415560 * Z
    b = 0.0556434 * X - 0.2040259 * Y + 1.0572252 * Z
    lin = np.clip(np.stack([r, g, b], axis=-1), 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * (lin ** (1.0 / 2.4)) - 0.055)
    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


def rgb_to_hsv(rgb_u8: np.ndarray):
    rgb = rgb_u8.astype(np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    d = mx - mn
    h = np.zeros_like(mx)
    mask = d > 1e-6
    rm = mask & (mx == r)
    gm = mask & (mx == g) & ~rm
    bm = mask & ~rm & ~gm
    h[rm] = 60.0 * (((g[rm] - b[rm]) / d[rm]) % 6.0)
    h[gm] = 60.0 * ((b[gm] - r[gm]) / d[gm] + 2.0)
    h[bm] = 60.0 * ((r[bm] - g[bm]) / d[bm] + 4.0)
    h = np.where(h < 0, h + 360.0, h)
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0.0)
    return h, s, mx


def smoothstep(e0: float, e1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def guided_filter_gray(guide: np.ndarray, p: np.ndarray, radius: int = 5, eps: float = 0.015) -> np.ndarray:
    k = 2 * radius + 1
    mean_i = uniform_filter(guide, size=k, mode="nearest")
    mean_p = uniform_filter(p, size=k, mode="nearest")
    mean_ii = uniform_filter(guide * guide, size=k, mode="nearest")
    mean_ip = uniform_filter(guide * p, size=k, mode="nearest")
    var_i = np.maximum(0.0, mean_ii - mean_i * mean_i)
    cov_ip = mean_ip - mean_i * mean_p
    a = cov_ip / (var_i + eps)
    b = mean_p - a * mean_i
    mean_a = uniform_filter(a, size=k, mode="nearest")
    mean_b = uniform_filter(b, size=k, mode="nearest")
    return np.clip(mean_a * guide + mean_b, 0.0, 1.0)


def smooth_noise_2d(h: int, w: int, period: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    gh = max(4, int(math.ceil(h / period)) + 2)
    gw = max(4, int(math.ceil(w / period)) + 2)
    grid = rng.random((gh, gw), dtype=np.float32)
    gy = np.linspace(0, gh - 2, h, dtype=np.float32)
    gx = np.linspace(0, gw - 2, w, dtype=np.float32)
    y0 = np.floor(gy).astype(np.int32)[:, None]
    x0 = np.floor(gx).astype(np.int32)[None, :]
    fy = (gy - y0[:, 0])[:, None]
    fx = (gx - x0[0, :])[None, :]
    uy = fy * fy * (3.0 - 2.0 * fy)
    ux = fx * fx * (3.0 - 2.0 * fx)
    v00 = grid[y0, x0]
    v10 = grid[y0, x0 + 1]
    v01 = grid[y0 + 1, x0]
    v11 = grid[y0 + 1, x0 + 1]
    return (v00 * (1 - ux) + v10 * ux) * (1 - uy) + (v01 * (1 - ux) + v11 * ux) * uy


class PerceptionModels:
    def __init__(self):
        self.device = get_device()
        print(f"Loading SegFormer-B0 and Depth-Anything-V2-Small on {self.device}...")
        t0 = time.perf_counter()
        self.seg_proc = AutoImageProcessor.from_pretrained("nvidia/segformer-b0-finetuned-ade-512-512")
        self.seg_model = SegformerForSemanticSegmentation.from_pretrained(
            "nvidia/segformer-b0-finetuned-ade-512-512"
        ).to(self.device).eval()

        self.depth_proc = AutoImageProcessor.from_pretrained("depth-anything/Depth-Anything-V2-Small-hf")
        self.depth_model = AutoModelForDepthEstimation.from_pretrained(
            "depth-anything/Depth-Anything-V2-Small-hf"
        ).to(self.device).eval()
        print(f"Models loaded in {time.perf_counter() - t0:.2f}s")

    @torch.no_grad()
    def infer(self, rgb_u8: np.ndarray):
        h, w = rgb_u8.shape[:2]
        pil = Image.fromarray(rgb_u8)

        # 1) SegFormer-B0 soft class probabilities
        seg_in = self.seg_proc(images=pil, return_tensors="pt").to(self.device)
        logits = self.seg_model(**seg_in).logits
        logits_up = F.interpolate(logits, size=(h, w), mode="bilinear", align_corners=False)
        probs = F.softmax(logits_up, dim=1)[0]  # [150, H, W]
        seg_id = logits_up.argmax(dim=1)[0].cpu().numpy().astype(np.int32)

        m_veg_nn = probs[ADE_VEG].sum(dim=0).cpu().numpy().astype(np.float32)
        m_sky_nn = probs[ADE_SKY].sum(dim=0).cpu().numpy().astype(np.float32)
        m_water_nn = probs[ADE_WATER].sum(dim=0).cpu().numpy().astype(np.float32)
        m_struct_nn = probs[ADE_STRUCT].sum(dim=0).cpu().numpy().astype(np.float32)

        # 2) Depth Anything V2 Small (relative inverse depth: higher = closer)
        d_in = self.depth_proc(images=pil, return_tensors="pt").to(self.device)
        pred_disp = self.depth_model(**d_in).predicted_depth
        disp_up = F.interpolate(pred_disp.unsqueeze(1), size=(h, w), mode="bilinear", align_corners=False)[0, 0]
        disp = disp_up.cpu().numpy().astype(np.float32)
        p2, p98 = np.percentile(disp, [2, 98])
        disp_norm = np.clip((disp - p2) / max(p98 - p2, 1e-5), 0.0, 1.0)
        depth_far = 1.0 - disp_norm  # 0 = nearest foreground, 1 = farthest background/sky

        return {
            "seg_id": seg_id,
            "veg_nn": m_veg_nn,
            "sky_nn": m_sky_nn,
            "water_nn": m_water_nn,
            "struct_nn": m_struct_nn,
            "depth_far": depth_far,
        }


def synthesize_v3(rgb_u8: np.ndarray, models: PerceptionModels):
    t0 = time.perf_counter()
    h, w = rgb_u8.shape[:2]
    L, A, B = srgb_to_lab(rgb_u8)
    H, S, V = rgb_to_hsv(rgb_u8)
    norm_l = L / 100.0
    chroma0 = np.hypot(A, B)

    perc = models.infer(rgb_u8)

    # --- Guided-filter refined semantic masks ---
    # Bright ivory paper / blank sky helper (only where not vegetation/structure)
    paper_sky = smoothstep(82.0, 93.0, L) * (1.0 - smoothstep(0.10, 0.24, S))
    sky_raw = np.clip(np.maximum(perc["sky_nn"], paper_sky * (1.0 - perc["veg_nn"])), 0.0, 1.0)
    m_sky = guided_filter_gray(norm_l, sky_raw, radius=5, eps=0.015)
    m_water = guided_filter_gray(norm_l, perc["water_nn"], radius=5, eps=0.015)
    m_struct = guided_filter_gray(norm_l, perc["struct_nn"], radius=5, eps=0.02)

    # Pure semantic vegetation mask refined by Guided Filter.
    # For ink paintings where SegFormer labels pale-ink pine trees partly as mountain/hill,
    # allow a conservative green-axis assist ONLY inside mountain/hill/rock (never on objects/animals/sky/water!).
    ink_green_assist = (
        smoothstep(48.0, 70.0, H) * (1.0 - smoothstep(155.0, 182.0, H))
        * smoothstep(-1.0, -5.0, A) * smoothstep(14.0, 30.0, L) * (1.0 - smoothstep(85.0, 95.0, L))
        * m_struct
    )
    veg_raw = np.clip(np.maximum(perc["veg_nn"], ink_green_assist * 0.75), 0.0, 1.0)
    m_veg = guided_filter_gray(norm_l, veg_raw, radius=5, eps=0.012)
    m_veg = np.clip(m_veg * (1.0 - m_sky * 0.90) * (1.0 - m_water * 0.85), 0.0, 1.0)

    # --- Depth & Surface Normal (N_up from Depth Anything V2) ---
    depth_far = guided_filter_gray(norm_l, perc["depth_far"], radius=6, eps=0.02)
    depth_smooth = uniform_filter(depth_far, size=9, mode="nearest")
    # Moving down (+y) on an upward-facing roof/slope/canopy gets closer => d(depth_far)/dy < 0 => ny > 0.
    dz_dy, dz_dx = np.gradient(depth_smooth)
    # Scale gradients relative to image size so normals are well-conditioned.
    scale_g = w * 0.22
    nx = -dz_dx * scale_g
    ny = -dz_dy * scale_g
    nz = np.ones_like(nx)
    n_len = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    n_up = np.clip(ny / n_len, 0.0, 1.0)
    # Enhance upward-facing normal contrast (steep vertical cliffs -> ~0; upward slopes/roofs/tops -> 0.4..1.0)
    n_up_mask = smoothstep(0.08, 0.48, n_up) * (1.0 - m_sky) * (1.0 - m_water)

    # --- Multi-scale Sobel upward luminance gradient (complements depth normal on fine eaves/steps/branches) ---
    l_macro = uniform_filter(L, size=9, mode="nearest")
    l_fine = uniform_filter(L, size=3, mode="nearest")
    # Upward edge: top brighter than bottom => dL/dy < 0
    gy_macro = np.gradient(l_macro, axis=0)
    gy_fine = np.gradient(l_fine, axis=0)
    sobel_up = np.clip(smoothstep(0.6, 4.2, -gy_macro) * 0.85 + smoothstep(2.0, 9.5, -gy_fine) * 0.35, 0.0, 1.0)
    sobel_up *= smoothstep(14.0, 32.0, L) * (1.0 - smoothstep(82.0, 94.0, L)) * (1.0 - m_sky) * (1.0 - m_water)

    # Downward snow drape along vertical axis
    snow_seed = np.clip(n_up_mask * 0.72 + sobel_up * 0.65 + (n_up_mask * sobel_up) * 0.45, 0.0, 1.0)
    # Higher snow accumulation affinity on canopy tops & roofs/stairs/ridges
    surface_affinity = np.clip(0.35 + 0.65 * np.maximum(m_veg, m_struct), 0.0, 1.0)
    snow_seed *= surface_affinity
    drape = np.zeros_like(snow_seed)
    decay = math.exp(-1.0 / max(4.0, h / 95.0))
    carry = np.zeros(w, dtype=np.float32)
    for y in range(h):
        step_f = np.where((l_fine[y] > 86.0) | (l_fine[y] < 18.0), 0.30, decay)
        carry = np.maximum(snow_seed[y], carry * step_f)
        drape[y] = carry
    m_snow = guided_filter_gray(norm_l, drape, radius=4, eps=0.02)
    grain = smooth_noise_2d(h, w, 4.0, seed=7)
    snow_cluster = smooth_noise_2d(h, w, w / 26.0, seed=11)
    canopy_snow = m_veg * smoothstep(38.0, 70.0, L) * smoothstep(0.35, 0.75, snow_cluster) * 0.65
    m_snow = np.clip((m_snow * 1.15 + canopy_snow) * (0.85 + 0.25 * grain) * smoothstep(15.0, 32.0, L), 0.0, 1.0)
    m_snow *= (1.0 - m_sky * 0.95) * (1.0 - m_water * 0.92)

    # --- Shared spatial cues ---
    ink_to_photo = np.clip(np.power(np.clip(chroma0 / 30.0, 0.28, 1.25), 0.48), 0.54, 1.15)
    ink_protect = smoothstep(9.0, 24.0, L)
    l_smooth = uniform_filter(L, size=11, mode="nearest")
    l_snow_smooth = uniform_filter(L, size=5, mode="nearest")

    # ================================================================
    # 1. SPRING (柔润萌发): Vivid sunlit tender yellow-green + blossoms + true-depth warm mist
    # ================================================================
    sp_L, sp_A, sp_B = L.copy(), A.copy(), B.copy()
    sp_target_A = -21.0 * ink_to_photo
    sp_target_B = 44.0 * ink_to_photo
    sp_mix = m_veg * 0.85 * ink_protect
    sp_A = sp_A * (1.0 - sp_mix) + sp_target_A * sp_mix
    sp_B = sp_B * (1.0 - sp_mix) + sp_target_B * sp_mix
    # Stronger sunlit young-leaf lift so Spring visibly pops vs Summer!
    sp_lift = m_veg * 15.0 * smoothstep(20.0, 68.0, L) * (1.0 - smoothstep(78.0, 93.0, L))
    sp_L = np.clip(sp_L + sp_lift, 0.0, 97.0)

    # Subtle spring blossom clusters (warm ivory / pale peach) on bright upper canopy tips
    blossom_n1 = smooth_noise_2d(h, w, w / 34.0, seed=19)
    blossom_n2 = smooth_noise_2d(h, w, w / 85.0, seed=23)
    blossom = m_veg * smoothstep(44.0, 72.0, L) * smoothstep(0.62, 0.85, 0.65 * blossom_n1 + 0.35 * blossom_n2) * 0.72
    sp_L = sp_L * (1.0 - blossom) + np.maximum(sp_L, 88.0) * blossom
    sp_A = sp_A * (1.0 - blossom) + 9.0 * blossom
    sp_B = sp_B * (1.0 - blossom) + 4.0 * blossom

    # True-depth Atmospheric Scattering Model: warm ivory mist strictly on distant background!
    sp_fog = smoothstep(0.42, 0.94, depth_far) * (1.0 - m_sky * 0.75)
    sp_trans = np.exp(-0.34 * sp_fog)
    sp_L = 92.0 * (1.0 - sp_trans) + sp_L * sp_trans
    sp_A = 0.8 * (1.0 - sp_trans) + sp_A * sp_trans
    sp_B = 4.2 * (1.0 - sp_trans) + sp_B * sp_trans
    spring = lab_to_srgb(sp_L, sp_A, sp_B)

    # ================================================================
    # 2. AUTUMN (明净暖裂): Semantic vegetation-only multi-hue splitting + crisp clarity
    # ================================================================
    au_L, au_A, au_B = L.copy(), A.copy(), B.copy()
    n_macro = smooth_noise_2d(h, w, w / 12.0, seed=31)
    n_med = smooth_noise_2d(h, w, w / 36.0, seed=37)
    lum_norm = np.clip((L - 22.0) / 52.0, 0.0, 1.0)
    u = np.clip(0.48 * n_macro + 0.24 * n_med + 0.28 * lum_norm, 0.0, 1.0)

    t_low = np.clip(u / 0.48, 0.0, 1.0)
    t_high = np.clip((u - 0.48) / 0.52, 0.0, 1.0)
    au_tA = np.where(u < 0.48, 43.0 * (1 - t_low) + 31.0 * t_low, 31.0 * (1 - t_high) + 8.0 * t_high) * ink_to_photo
    au_tB = np.where(u < 0.48, 25.0 * (1 - t_low) + 41.0 * t_low, 41.0 * (1 - t_high) + 54.0 * t_high) * ink_to_photo

    au_mix = m_veg * 0.93 * ink_protect
    au_A = au_A * (1.0 - au_mix) + au_tA * au_mix
    au_B = au_B * (1.0 - au_mix) + au_tB * au_mix
    au_L = np.clip(au_L + m_veg * (u - 0.30) * 6.0 * smoothstep(26.0, 72.0, L), 0.0, 97.0)
    # Crisp autumn clarity on non-sky regions
    au_L = np.clip(au_L + (L - l_smooth) * 0.16 * (1.0 - m_sky) * ink_protect, 0.0, 98.0)
    autumn = lab_to_srgb(au_L, au_A, au_B)

    # ================================================================
    # 3. WINTER (素淡留白): Withered foliage + darkened sky/water + depth-normal thick snow
    # ================================================================
    wi_L, wi_A, wi_B = L.copy(), A.copy(), B.copy()
    # Drain vegetation greenness into withered ink-grey/brown
    wi_A = wi_A * (1.0 - m_veg * 0.90) + 0.6 * (m_veg * 0.90)
    wi_B = wi_B * (1.0 - m_veg * 0.82) + 2.8 * (m_veg * 0.82)
    # Cool restrained tone on non-snow areas
    non_snow_prot = smoothstep(8.0, 22.0, L) * (1.0 - smoothstep(86.0, 97.0, L))
    wi_A = wi_A * (1.0 - non_snow_prot * 0.65) + (wi_A * 0.50 - 0.7) * (non_snow_prot * 0.65)
    wi_B = wi_B * (1.0 - non_snow_prot * 0.65) + (wi_B * 0.50 - 2.8) * (non_snow_prot * 0.65)

    # Slightly darken sky & water to set off bright snow caps
    sky_water = np.clip(np.maximum(m_sky, m_water), 0.0, 1.0)
    wi_L = np.clip(wi_L - sky_water * 5.0 * (1.0 - smoothstep(93.0, 99.0, L)), 0.0, 99.0)

    # Apply thick snow caps + snow-surface smoothing + crisp dark ink branches beneath
    base_snow_L = wi_L * (1.0 - m_snow * 0.70) + l_snow_smooth * (m_snow * 0.70)
    target_snow_L = np.maximum(base_snow_L, 91.5 + 5.5 * grain)
    wi_L = base_snow_L * (1.0 - m_snow * 0.92) + target_snow_L * (m_snow * 0.92)
    wi_A = wi_A * (1.0 - m_snow * 0.90) + (-0.5) * (m_snow * 0.90)
    wi_B = wi_B * (1.0 - m_snow * 0.90) + (-2.3) * (m_snow * 0.90)

    # Deepen dark ink branches/trunks outside snow caps ("白雪映墨枝")
    ink_dark = (1.0 - m_snow) * smoothstep(42.0, 18.0, L) * smoothstep(6.0, 14.0, L) * (1.0 - sky_water)
    wi_L = np.clip(wi_L - 4.5 * ink_dark, 4.0, 98.0)

    # Distant cold snow mist via true depth
    wi_fog = smoothstep(0.46, 0.95, depth_far) * (1.0 - m_sky * 0.75)
    wi_trans = np.exp(-0.28 * wi_fog)
    wi_L = 90.5 * (1.0 - wi_trans) + wi_L * wi_trans
    wi_A = -0.6 * (1.0 - wi_trans) + wi_A * wi_trans
    wi_B = -2.4 * (1.0 - wi_trans) + wi_B * wi_trans
    winter = lab_to_srgb(wi_L, wi_A, wi_B)

    ms = round((time.perf_counter() - t0) * 1000)
    return {
        "summer": rgb_u8,
        "spring": spring,
        "autumn": autumn,
        "winter": winter,
        "ms": ms,
        "debug": {
            "seg_id": perc["seg_id"],
            "m_veg": m_veg,
            "m_sky": m_sky,
            "m_water": m_water,
            "m_struct": m_struct,
            "depth_far": depth_far,
            "n_up": n_up_mask,
            "m_snow": m_snow,
        },
    }


# --- Metrics & Figure Helpers (matching v1/v2 layout exactly) ---
def sobel_mag(rgb_u8: np.ndarray) -> np.ndarray:
    lum = 0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]
    gy, gx = np.gradient(lum)
    return np.hypot(gx, gy)


def pearson(a: np.ndarray, b: np.ndarray) -> float:
    aa = a.ravel() - a.mean()
    bb = b.ravel() - b.mean()
    denom = float(np.sqrt((aa * aa).sum() * (bb * bb).sum()))
    return float((aa * bb).sum() / denom) if denom > 0 else 0.0


def compare_pair(img_a: np.ndarray, img_b: np.ndarray):
    diff = img_a.astype(np.float32) - img_b.astype(np.float32)
    mse = float(np.mean(diff * diff))
    rmse = math.sqrt(mse)
    psnr = 10.0 * math.log10((255.0 ** 2) / mse) if mse > 0 else 99.0
    la, aa, ba = srgb_to_lab(img_a)
    lb, ab, bb = srgb_to_lab(img_b)
    dl, da, db = la - lb, aa - ab, ba - bb
    de = float(np.mean(np.sqrt(dl * dl + da * da + db * db)))
    l_rmse = float(np.sqrt(np.mean(dl * dl)))
    return {"psnr": round(psnr, 2), "rgbRmse": round(rmse, 2), "meanDeltaE": round(de, 2), "lRmse": round(l_rmse, 2)}


def image_stats(summer: np.ndarray, synth: dict):
    H, S, V = rgb_to_hsv(summer)
    veg_px = (H >= 55) & (H <= 175) & (S >= 0.10) & (V >= 0.15) & (V <= 0.94)
    ls, as_, bs = srgb_to_lab(summer)
    lw, aw, bw = srgb_to_lab(synth["winter"])
    snow_px = (lw - ls) >= 12.0
    bg_px = ls >= 88.0
    bg_drift = None
    if bg_px.any():
        lsp, asp, bsp = srgb_to_lab(synth["spring"])
        lau, aau, bau = srgb_to_lab(synth["autumn"])
        de = lambda l1, a1, b1: round(float(np.mean(np.sqrt((l1[bg_px] - ls[bg_px])**2 + (a1[bg_px] - as_[bg_px])**2 + (b1[bg_px] - bs[bg_px])**2))), 2)
        bg_drift = {"spring": de(lsp, asp, bsp), "autumn": de(lau, aau, bau), "winter": de(lw, aw, bw)}
    return {
        "vegRatioPct": round(float(100.0 * veg_px.mean()), 2),
        "snowLiftRatioPct": round(float(100.0 * snow_px.mean()), 2),
        "brightBgRatioPct": round(float(100.0 * bg_px.mean()), 2),
        "brightBgDriftDeltaE": bg_drift,
    }


def compose_grid(rows, tile_size=384, gap=8, pad=12, bg=(244, 240, 228)):
    nr, nc = len(rows), len(rows[0])
    W = pad * 2 + nc * tile_size + (nc - 1) * gap
    H = pad * 2 + nr * tile_size + (nr - 1) * gap
    canvas = Image.new("RGB", (W, H), bg)
    for r in range(nr):
        for c in range(nc):
            tile = Image.fromarray(rows[r][c]).resize((tile_size, tile_size), Image.Resampling.BICUBIC)
            canvas.paste(tile, (pad + c * (tile_size + gap), pad + r * (tile_size + gap)))
    return canvas


def colorize_semantic(rgb_u8: np.ndarray, dbg: dict) -> np.ndarray:
    gray = (0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]) * 0.25
    out = np.stack([gray, gray, gray], axis=-1)
    # Layer semantic classes: struct=warm tan, water=deep blue, sky=cyan, veg=bright green
    layers = [
        (dbg["m_struct"], np.array([210, 150, 95], dtype=np.float32), 0.70),
        (dbg["m_water"], np.array([65, 130, 240], dtype=np.float32), 0.85),
        (dbg["m_sky"], np.array([95, 215, 255], dtype=np.float32), 0.85),
        (dbg["m_veg"], np.array([85, 235, 105], dtype=np.float32), 0.92),
    ]
    for mask, color, alpha in layers:
        w = (mask * alpha)[..., None]
        out = out * (1.0 - w) + color[None, None, :] * w
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def colorize_depth(depth_far: np.ndarray) -> np.ndarray:
    d = np.clip(depth_far, 0.0, 1.0)
    t1 = np.clip(d * 2.0, 0.0, 1.0)
    t2 = np.clip((d - 0.5) * 2.0, 0.0, 1.0)
    r = np.where(d < 0.5, 24 + t1 * 28, 52 + t2 * 198)
    g = np.where(d < 0.5, 34 + t1 * 116, 150 + t2 * 92)
    b = np.where(d < 0.5, 78 + t1 * 92, 170 + t2 * 50)
    return np.clip(np.round(np.stack([r, g, b], axis=-1)), 0, 255).astype(np.uint8)


def colorize_scalar(rgb_u8: np.ndarray, mask: np.ndarray, tint, bg_dark=0.22) -> np.ndarray:
    gray = (0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]) * bg_dark
    w = np.clip(mask, 0.0, 1.0)[..., None]
    out = np.stack([gray, gray, gray], axis=-1) * (1.0 - w) + np.array(tint, dtype=np.float32)[None, None, :] * w
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def save_intermediate_strip(sample_id: str, summer: np.ndarray, dbg: dict):
    tiles = [
        summer,
        colorize_semantic(summer, dbg),
        colorize_depth(dbg["depth_far"]),
        colorize_scalar(summer, dbg["n_up"], [255, 195, 85], 0.22),
        colorize_scalar(summer, dbg["m_snow"], [245, 250, 255], 0.22),
    ]
    compose_grid([tiles], tile_size=300, gap=8, pad=10).save(MID_DIR / f"{sample_id}.png")


def main():
    models = PerceptionModels()
    baseline_results = {}
    all_base_rows = []

    for scene in SCENES:
        base = {s: load_square_rgb(ROOT / "web/art" / scene / f"{s}.webp") for s in SEASONS}
        synth = synthesize_v3(base["summer"], models)
        edge_sum = sobel_mag(base["summer"])
        seasons_m = {}
        for s in ["spring", "autumn", "winter"]:
            seasons_m[s] = {
                "vsBaseline": compare_pair(synth[s], base[s]),
                "synthVsSummer": {**compare_pair(synth[s], base["summer"]), "edgeCorr": round(pearson(edge_sum, sobel_mag(synth[s])), 4)},
                "baselineVsSummer": {**compare_pair(base[s], base["summer"]), "edgeCorr": round(pearson(edge_sum, sobel_mag(base[s])), 4)},
            }
        baseline_results[scene] = {"synthMs": synth["ms"], "stats": image_stats(base["summer"], synth), "seasons": seasons_m}
        base_row = [base[s] for s in SEASONS]
        synth_row = [synth[s] for s in SEASONS]
        compose_grid([base_row, synth_row], tile_size=384).save(FIG_DIR / f"baseline_{scene}.png")
        all_base_rows.extend([base_row, synth_row])
        if scene in MID_SAMPLES:
            save_intermediate_strip(scene, base["summer"], synth["debug"])
        print(f"  [baseline/{scene}] {synth['ms']} ms | autumn dE={seasons_m['autumn']['vsBaseline']['meanDeltaE']} | winter dE={seasons_m['winter']['vsBaseline']['meanDeltaE']}")

    compose_grid(all_base_rows, tile_size=256, gap=6, pad=10).save(FIG_DIR / "baseline_all.png")

    custom_results = {}
    all_custom_rows = []
    for cid, fname, label in CUSTOM_FILES:
        summer = load_square_rgb(ROOT / "test_inputs" / fname)
        synth = synthesize_v3(summer, models)
        edge_sum = sobel_mag(summer)
        seasons_m = {
            s: {**compare_pair(synth[s], summer), "edgeCorr": round(pearson(edge_sum, sobel_mag(synth[s])), 4)}
            for s in ["spring", "autumn", "winter"]
        }
        stats = image_stats(summer, synth)
        custom_results[cid] = {"label": label, "file": fname, "synthMs": synth["ms"], "stats": stats, "seasons": seasons_m}
        row = [synth[s] for s in SEASONS]
        compose_grid([row], tile_size=384).save(FIG_DIR / f"custom_{cid}.png")
        all_custom_rows.append(row)
        if cid in MID_SAMPLES:
            save_intermediate_strip(cid, summer, synth["debug"])
        print(f"  [custom/{cid}] {synth['ms']} ms | bgDrift={stats['brightBgDriftDeltaE']}")

    compose_grid(all_custom_rows, tile_size=256, gap=6, pad=10).save(FIG_DIR / "custom_all.png")

    report = {
        "tag": "v3",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "algorithm": "v3: SegFormer-B0 (ADE20K) + Depth-Anything-V2-Small (depth fog & surface normals) + Differentiated 4-Season Pipeline",
        "resolution": "768x768",
        "baseline": baseline_results,
        "custom": custom_results,
    }
    (OUT_DIR / "metrics.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"Saved v3 metrics to {OUT_DIR / 'metrics.json'}")


if __name__ == "__main__":
    main()
