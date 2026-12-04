#!/usr/bin/env python3
"""
v5 Season-Agnostic Semantic + Depth-Normal Seasonal Synthesis (5-Column: Original | Spring | Summer | Autumn | Winter).
Key upgrades over v4:
  1. No assumption that input == Summer: actively synthesizes all 4 seasons (Spring / Summer / Autumn / Winter)
     and displays [Original | Spring | Summer | Autumn | Winter] so arbitrary Spring/Summer/Autumn/Winter inputs work.
  2. Trunk protection inside M_tree: combines SegFormer semantic region with pixel-level bark/trunk exclusion
     (keeps brown/dark trunks natural like v2 while preserving SegFormer's semantic isolation like v4).
  3. Simple, robust water reflection coupling: inside M_water, releases foliage-colored reflections (excluding blue lakes)
     to follow shore trees at ~65% softened strength.
  4. Textured winter snow without spikes: preserves original high-frequency luminance residual (L - blur(L)) on snow
     and lets dark branch gaps peek through inside tree canopies (M_tree).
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
from scipy.ndimage import maximum_filter, uniform_filter
from transformers import (
    AutoImageProcessor,
    AutoModelForDepthEstimation,
    SegformerForSemanticSegmentation,
)

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "experiments/traditional_synth/v5"
FIG_DIR = OUT_DIR / "figures"
MID_DIR = OUT_DIR / "intermediates"
FIG_DIR.mkdir(parents=True, exist_ok=True)
MID_DIR.mkdir(parents=True, exist_ok=True)

SEASONS_4 = ["spring", "summer", "autumn", "winter"]
SCENES = ["bridge", "temple", "pavilion"]
CUSTOM_FILES = [
    ("01_ink_mountain", "01_青绿山水.jpg", "01 青绿山水（国画）"),
    ("02_real_valley", "02_实景山谷.jpg", "02 实景山谷（春夏实景）"),
    ("03_courtyard", "03_园林古建.jpg", "03 园林古建（带倒影）"),
    ("06_autumn_creek", "06_秋林溪谷.jpg", "06 秋林溪谷（秋景输入）"),
    ("07_winter_pavilion", "07_冬雪山亭.jpg", "07 冬雪山亭（冬景输入）"),
    ("04_naiwa", "04_奶蛙.png", "04 奶蛙（非风景对照）"),
    ("05_mono_ink", "05_纯黑白水墨.jpg", "05 纯黑白水墨（无色对照）"),
]
MID_SAMPLES = {"bridge", "03_courtyard", "06_autumn_creek", "07_winter_pavilion", "04_naiwa"}

# ADE20K classes (0-indexed)
ADE_TREE = [4, 17, 66, 72]                 # tree, plant, flower, palm
ADE_GRASS = [9, 29]                        # grass, field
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


def srgb_to_lab(rgb_u8: np.ndarray):
    x = rgb_u8.astype(np.float32) / 255.0
    lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    Y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    Z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883
    f = lambda t: np.where(t > 0.008856451679, np.cbrt(np.maximum(t, 0.0)), 7.787037037 * t + 16.0 / 116.0)
    fx, fy, fz = f(X), f(Y), f(Z)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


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


def smooth_noise_2d(h: int, w: int, period: float, seed: int = 31) -> np.ndarray:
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
        t0 = time.perf_counter()
        self.seg_proc = AutoImageProcessor.from_pretrained("nvidia/segformer-b0-finetuned-ade-512-512")
        self.seg_model = SegformerForSemanticSegmentation.from_pretrained(
            "nvidia/segformer-b0-finetuned-ade-512-512"
        ).to(self.device).eval()

        self.depth_proc = AutoImageProcessor.from_pretrained("depth-anything/Depth-Anything-V2-Small-hf")
        self.depth_model = AutoModelForDepthEstimation.from_pretrained(
            "depth-anything/Depth-Anything-V2-Small-hf"
        ).to(self.device).eval()
        print(f"Models loaded on {self.device} in {time.perf_counter() - t0:.2f}s")

    @torch.no_grad()
    def infer(self, rgb_u8: np.ndarray):
        h, w = rgb_u8.shape[:2]
        pil = Image.fromarray(rgb_u8)

        seg_in = self.seg_proc(images=pil, return_tensors="pt").to(self.device)
        logits = self.seg_model(**seg_in).logits
        logits_up = F.interpolate(logits, size=(h, w), mode="bilinear", align_corners=False)
        probs = F.softmax(logits_up, dim=1)[0]

        m_tree_nn = probs[ADE_TREE].sum(dim=0).cpu().numpy().astype(np.float32)
        m_grass_nn = probs[ADE_GRASS].sum(dim=0).cpu().numpy().astype(np.float32)
        m_sky_nn = probs[ADE_SKY].sum(dim=0).cpu().numpy().astype(np.float32)
        m_water_nn = probs[ADE_WATER].sum(dim=0).cpu().numpy().astype(np.float32)
        m_struct_nn = probs[ADE_STRUCT].sum(dim=0).cpu().numpy().astype(np.float32)

        d_in = self.depth_proc(images=pil, return_tensors="pt").to(self.device)
        pred_disp = self.depth_model(**d_in).predicted_depth
        disp_up = F.interpolate(pred_disp.unsqueeze(1), size=(h, w), mode="bilinear", align_corners=False)[0, 0]
        disp = disp_up.cpu().numpy().astype(np.float32)
        p2, p98 = np.percentile(disp, [2, 98])
        depth_far = 1.0 - np.clip((disp - p2) / max(p98 - p2, 1e-5), 0.0, 1.0)

        return {
            "tree_nn": m_tree_nn,
            "grass_nn": m_grass_nn,
            "sky_nn": m_sky_nn,
            "water_nn": m_water_nn,
            "struct_nn": m_struct_nn,
            "depth_far": depth_far,
        }


def synthesize_v5(rgb_u8: np.ndarray, models: PerceptionModels):
    t0 = time.perf_counter()
    h, w = rgb_u8.shape[:2]
    L, A, B = srgb_to_lab(rgb_u8)
    H, S, _ = rgb_to_hsv(rgb_u8)
    norm_l = L / 100.0
    chroma0 = np.hypot(A, B)

    perc = models.infer(rgb_u8)

    # 1) Coarse semantic regions refined with Guided Filter
    veg_nn_total = np.clip(perc["tree_nn"] + perc["grass_nn"], 0.0, 1.0)
    paper_sky = smoothstep(84.0, 94.0, L) * (1.0 - smoothstep(0.09, 0.20, S))
    m_sky = guided_filter_gray(norm_l, np.clip(np.maximum(perc["sky_nn"], paper_sky * (1.0 - veg_nn_total)), 0.0, 1.0), radius=5, eps=0.015)
    m_water = guided_filter_gray(norm_l, perc["water_nn"], radius=5, eps=0.015)
    m_struct = guided_filter_gray(norm_l, perc["struct_nn"], radius=5, eps=0.02)

    # Inspect dominant appearance of SegFormer's tree region to adapt trunk-vs-foliage & reflection cues
    tree_core = perc["tree_nn"] > 0.45
    if tree_core.sum() > 200:
        med_A = float(np.median(A[tree_core]))
        med_B = float(np.median(B[tree_core]))
        med_L = float(np.median(L[tree_core]))
        med_C = float(np.median(chroma0[tree_core]))
    else:
        med_A, med_B, med_L, med_C = -5.0, 10.0, 50.0, 12.0

    is_autumn_in = (med_A > 2.5) and (med_B > 10.0)
    is_winter_in = (med_L > 58.0) and (med_C < 13.0) and (not is_autumn_in)

    # 2) Semantic Tree + Pixel-level Trunk Protection + Local Twig Halo Rescue
    # Rescue thin twigs around SegFormer-detected trees matching the scene's foliage cue
    if is_autumn_in:
        foliage_cue = smoothstep(2.0, 10.0, A) * smoothstep(8.0, 18.0, B) * smoothstep(18.0, 34.0, L)
    elif is_winter_in:
        foliage_cue = smoothstep(50.0, 72.0, L) * (1.0 - smoothstep(10.0, 20.0, chroma0))
    else:
        foliage_cue = (
            smoothstep(48.0, 68.0, H) * (1.0 - smoothstep(155.0, 180.0, H))
            * smoothstep(-1.0, -4.5, A) * smoothstep(12.0, 28.0, L) * (1.0 - smoothstep(84.0, 94.0, L))
        )

    tree_halo = maximum_filter(perc["tree_nn"], size=27)
    tree_raw = np.clip(np.maximum(perc["tree_nn"], foliage_cue * np.maximum(tree_halo, m_struct * 0.65)), 0.0, 1.0)
    grass_raw = perc["grass_nn"]

    m_tree_region = guided_filter_gray(norm_l, tree_raw * (1.0 - grass_raw * 0.75), radius=5, eps=0.012)
    m_grass = guided_filter_gray(norm_l, grass_raw, radius=5, eps=0.012)
    non_bg = (1.0 - m_sky * 0.92) * (1.0 - m_water * 0.92)
    m_tree_region = np.clip(m_tree_region * non_bg, 0.0, 1.0)
    m_grass = np.clip(m_grass * non_bg * (1.0 - m_tree_region * 0.70), 0.0, 1.0)

    # Pixel-level trunk / bark protection inside M_tree_region (fixes v4 tinting tree trunks!)
    dark_bark = 1.0 - smoothstep(14.0, 27.0, L)
    if is_autumn_in:
        # In autumn photos, trunks are dark low-chroma grey/brown while leaves are warm & bright
        trunk_mask = np.clip(np.maximum(dark_bark, (1.0 - smoothstep(8.0, 18.0, chroma0)) * (1.0 - smoothstep(32.0, 50.0, L))), 0.0, 1.0)
    elif is_winter_in:
        # In winter photos, trunks are dark low-chroma wood while snow/canopy is brighter
        trunk_mask = np.clip(np.maximum(dark_bark, (1.0 - smoothstep(8.0, 18.0, chroma0)) * (1.0 - smoothstep(26.0, 42.0, L))), 0.0, 1.0)
    else:
        # In green-foliage scenes (paintings & photos), brown trunks have Lab a > +0.5 (not green!)
        brown_bark = smoothstep(0.3, 3.8, A) * (1.0 - smoothstep(52.0, 70.0, L))
        neutral_bark = smoothstep(-0.6, 1.2, A) * (1.0 - smoothstep(4.0, 10.0, chroma0)) * (1.0 - smoothstep(38.0, 56.0, L))
        trunk_mask = np.clip(np.maximum(dark_bark, np.maximum(brown_bark, neutral_bark)), 0.0, 1.0)

    trunk_mask = guided_filter_gray(norm_l, trunk_mask, radius=2, eps=0.01)
    m_foliage = np.clip(m_tree_region * (1.0 - trunk_mask * 0.90), 0.0, 1.0)
    m_veg = np.clip(m_foliage + m_grass, 0.0, 1.0)

    # 3) Simple, Robust Water Reflection Coupling (NO mirror raytracing!)
    # Inside M_water, release pixels that match foliage reflection color (excluding blue lakes where b < -2).
    not_blue_water = smoothstep(-3.0, 0.5, B) * (1.0 - smoothstep(182.0, 202.0, H) * (1.0 - smoothstep(245.0, 265.0, H)))
    if is_autumn_in:
        refl_color = smoothstep(1.0, 6.0, A) * smoothstep(5.0, 14.0, B) * (1.0 - smoothstep(72.0, 86.0, L))
    elif is_winter_in:
        refl_color = np.zeros_like(L)
    else:
        refl_color = smoothstep(-0.8, -3.5, A) * not_blue_water * smoothstep(10.0, 26.0, L) * (1.0 - smoothstep(74.0, 88.0, L))
    m_refl = guided_filter_gray(norm_l, np.clip(m_water * refl_color, 0.0, 1.0), radius=3, eps=0.015)

    # 4) Depth-Anything-V2 Upward Surface Normal N_up for Winter Snow + High-Frequency Texture Retention
    depth_far = guided_filter_gray(norm_l, perc["depth_far"], radius=6, eps=0.02)
    depth_smooth = uniform_filter(depth_far, size=13, mode="nearest")
    dz_dy, dz_dx = np.gradient(depth_smooth)
    scale_g = w * 0.25
    nx = -dz_dx * scale_g
    ny = -dz_dy * scale_g
    nz = np.ones_like(nx)
    n_up_raw = np.clip(ny / (np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6), 0.0, 1.0)
    n_up = guided_filter_gray(norm_l, n_up_raw, radius=6, eps=0.015)

    non_sky_water = (1.0 - m_sky * 0.95) * (1.0 - m_water * 0.95)
    base_snow = smoothstep(0.22, 0.54, n_up) * non_sky_water * smoothstep(14.0, 30.0, L)
    # Inside tree canopies, let dark branch/leaf gaps peek through instead of a flat white blanket!
    canopy_leaf_top = smoothstep(26.0, 60.0, L)
    canopy_mod = 1.0 - m_tree_region * (1.0 - canopy_leaf_top) * 0.85
    m_snow = np.clip(base_snow * canopy_mod, 0.0, 1.0)

    # High-frequency luminance residual for keeping roof tiles, stone & paper texture visible through snow
    l_blur7 = uniform_filter(L, size=7, mode="nearest")
    hf_detail = np.clip(L - l_blur7, -24.0, 24.0)

    # Detect snow already present in a winter input so Spring/Summer/Autumn can de-snow foliage & ground cleanly
    existing_snow_in = (
        smoothstep(64.0, 82.0, L) * (1.0 - smoothstep(7.0, 16.0, chroma0)) * (1.0 - m_sky) * (1.0 - m_water)
    ) if is_winter_in else np.zeros_like(L)

    # Scale chroma gently across pale-ink paintings vs vivid photos (floor higher when de-snowing winter inputs)
    base_chroma_ref = np.maximum(chroma0, existing_snow_in * 26.0)
    ink_to_photo = np.clip(np.power(np.clip(base_chroma_ref / 30.0, 0.28, 1.20), 0.48), 0.52, 1.12)
    ink_protect = smoothstep(10.0, 24.0, L)

    # ================================================================
    # 1. SPRING (春 — 浅、嫩、明快鹅黄绿): Clearly lighter & yellower-green than Summer!
    # ================================================================
    sp_L, sp_A, sp_B = L.copy(), A.copy(), B.copy()
    if is_winter_in:
        # De-snow winter trees/ground into bright spring luminance while keeping fine texture
        desnow_w = np.clip(m_veg * existing_snow_in, 0.0, 1.0)
        sp_L = sp_L * (1.0 - desnow_w * 0.78) + np.clip(62.0 + 0.55 * hf_detail, 35.0, 82.0) * (desnow_w * 0.78)
    sp_tA = -14.5 * ink_to_photo
    sp_tB = 34.0 * ink_to_photo
    sp_mix = m_veg * 0.80 * ink_protect
    sp_A = sp_A * (1.0 - sp_mix) + sp_tA * sp_mix
    sp_B = sp_B * (1.0 - sp_mix) + sp_tB * sp_mix
    # Gentle sunlit young-leaf lift (keeps Spring clearly lighter/airier than Summer)
    sp_lift = (m_foliage * 8.5 + m_grass * 5.5) * smoothstep(20.0, 56.0, L) * (1.0 - smoothstep(68.0, 88.0, L)) * (1.0 - existing_snow_in)
    sp_L = np.clip(sp_L + sp_lift, 0.0, 96.0)
    # Soft water reflection sync
    sp_r = m_refl * 0.62
    sp_A = sp_A * (1.0 - sp_r) + (-12.0 * ink_to_photo) * sp_r
    sp_B = sp_B * (1.0 - sp_r) + (28.0 * ink_to_photo) * sp_r
    spring = lab_to_srgb(sp_L, sp_A, sp_B)

    # ================================================================
    # 2. SUMMER (夏 — 深、浓、苍翠饱满): Actively synthesized for ALL inputs!
    #    Deeper emerald green (-a stronger, +b cooler) + denser canopy shade than Spring.
    # ================================================================
    su_L, su_A, su_B = L.copy(), A.copy(), B.copy()
    if is_winter_in:
        desnow_w = np.clip(m_veg * existing_snow_in, 0.0, 1.0)
        su_L = su_L * (1.0 - desnow_w * 0.85) + np.clip(46.0 + 0.60 * hf_detail, 24.0, 70.0) * (desnow_w * 0.85)
    su_tA = -23.0 * ink_to_photo
    su_tB = 20.0 * ink_to_photo
    # Strong shift when converting from Autumn/Winter; clean deepening when input is already green
    su_strength = 0.88 if (is_autumn_in or is_winter_in) else 0.58
    su_mix = m_veg * su_strength * ink_protect
    su_A = su_A * (1.0 - su_mix) + su_tA * su_mix
    su_B = su_B * (1.0 - su_mix) + su_tB * su_mix
    # Deepen mid-canopy luminance slightly to give lush, dense summer shade & contrast
    su_shade = (m_foliage * 5.5 + m_grass * 3.0) * smoothstep(24.0, 68.0, L) * (1.0 - existing_snow_in)
    su_L = np.clip(su_L - su_shade, 6.0, 96.0)
    # Water reflection sync (deep emerald reflections)
    su_r = m_refl * (0.72 if is_autumn_in else 0.45)
    su_A = su_A * (1.0 - su_r) + (-18.0 * ink_to_photo) * su_r
    su_B = su_B * (1.0 - su_r) + (16.0 * ink_to_photo) * su_r
    summer = lab_to_srgb(su_L, su_A, su_B)

    # ================================================================
    # 3. AUTUMN (秋 — 树叶红橙金黄、树干不动、草地枯黄干草、池塘倒影同步)
    # ================================================================
    au_L, au_A, au_B = L.copy(), A.copy(), B.copy()
    if is_winter_in:
        desnow_w = np.clip(m_veg * existing_snow_in, 0.0, 1.0)
        au_L = au_L * (1.0 - desnow_w * 0.82) + np.clip(52.0 + 0.55 * hf_detail, 28.0, 76.0) * (desnow_w * 0.82)

    n_macro = smooth_noise_2d(h, w, w / 11.0, seed=31)
    lum_norm = np.clip((au_L - 22.0) / 52.0, 0.0, 1.0)
    u = np.clip(0.65 * n_macro + 0.35 * lum_norm, 0.0, 1.0)
    t_low = np.clip(u / 0.48, 0.0, 1.0)
    t_high = np.clip((u - 0.48) / 0.52, 0.0, 1.0)
    tree_tA = np.where(u < 0.48, 40.0 * (1 - t_low) + 28.0 * t_low, 28.0 * (1 - t_high) + 8.0 * t_high) * ink_to_photo
    tree_tB = np.where(u < 0.48, 24.0 * (1 - t_low) + 39.0 * t_low, 39.0 * (1 - t_high) + 50.0 * t_high) * ink_to_photo

    # If input is already autumn, gently preserve & harmonize rather than over-cooking
    au_tree_strength = 0.25 if is_autumn_in else 0.90
    tree_mix = m_foliage * au_tree_strength * ink_protect
    au_A = au_A * (1.0 - tree_mix) + tree_tA * tree_mix
    au_B = au_B * (1.0 - tree_mix) + tree_tB * tree_mix
    if not is_autumn_in:
        au_L = np.clip(au_L + m_foliage * (u - 0.35) * 4.5 * smoothstep(28.0, 70.0, L) * (1.0 - existing_snow_in), 0.0, 96.0)

    # Grass: dry golden-ochre / straw khaki (NEVER orange-red!)
    grass_tA = (2.5 + 3.0 * n_macro) * ink_to_photo
    grass_tB = (24.0 + 10.0 * n_macro) * ink_to_photo
    grass_mix = m_grass * (0.25 if is_autumn_in else 0.85) * ink_protect
    au_A = au_A * (1.0 - grass_mix) + grass_tA * grass_mix
    au_B = au_B * (1.0 - grass_mix) + grass_tB * grass_mix

    # Water reflection sync: pond green reflections smoothly warm into autumn gold/russet!
    if not is_autumn_in:
        refl_mix = m_refl * 0.68
        refl_tA = (18.0 * (1 - u) + 8.0 * u) * ink_to_photo
        refl_tB = (24.0 * (1 - u) + 34.0 * u) * ink_to_photo
        au_A = au_A * (1.0 - refl_mix) + refl_tA * refl_mix
        au_B = au_B * (1.0 - refl_mix) + refl_tB * refl_mix
    autumn = lab_to_srgb(au_L, au_A, au_B)

    # ================================================================
    # 4. WINTER (冬 — 植被与倒影褪绿 + 法线积雪保留高频底纹与树冠叶缝)
    # ================================================================
    wi_L, wi_A, wi_B = L.copy(), A.copy(), B.copy()
    if not is_winter_in:
        # Drain foliage, grass, and pond reflections into quiet withered ink-grey/taupe
        drain = np.clip(m_veg * 0.88 + m_refl * 0.72, 0.0, 1.0)
        wi_A = wi_A * (1.0 - drain) + 0.5 * drain
        wi_B = wi_B * (1.0 - drain) + 2.5 * drain
        non_snow_prot = smoothstep(8.0, 22.0, L) * (1.0 - smoothstep(86.0, 97.0, L)) * (1.0 - m_sky) * (1.0 - m_water)
        wi_A = wi_A * (1.0 - non_snow_prot * 0.45) + (wi_A * 0.55 - 0.5) * (non_snow_prot * 0.45)
        wi_B = wi_B * (1.0 - non_snow_prot * 0.45) + (wi_B * 0.55 - 2.0) * (non_snow_prot * 0.45)

        # Textured snow blanket: lift toward snow white while retaining 48% of original high-frequency detail!
        snow_target_L = np.clip(91.5 + 0.48 * hf_detail, 70.0, 97.5)
        wi_L = wi_L * (1.0 - m_snow * 0.86) + np.maximum(wi_L, snow_target_L) * (m_snow * 0.86)
        wi_A = wi_A * (1.0 - m_snow * 0.90) + (-0.5) * (m_snow * 0.90)
        wi_B = wi_B * (1.0 - m_snow * 0.90) + (-2.0) * (m_snow * 0.90)
    else:
        # Input is already winter: keep natural snow & crisp cool tone without over-blasting
        wi_A = wi_A * 0.85 - 0.3
        wi_B = wi_B * 0.85 - 1.0
    winter = lab_to_srgb(wi_L, wi_A, wi_B)

    ms = round((time.perf_counter() - t0) * 1000)
    return {
        "original": rgb_u8,
        "spring": spring,
        "summer": summer,
        "autumn": autumn,
        "winter": winter,
        "ms": ms,
        "regime": "winter" if is_winter_in else ("autumn" if is_autumn_in else "green"),
        "debug": {
            "m_foliage": m_foliage,
            "m_trunk": m_tree_region * trunk_mask,
            "m_grass": m_grass,
            "m_refl": m_refl,
            "m_sky": m_sky,
            "m_water": m_water,
            "depth_far": depth_far,
            "n_up": n_up,
            "m_snow": m_snow,
        },
    }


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


def image_stats(orig: np.ndarray, synth: dict):
    ls, as_, bs = srgb_to_lab(orig)
    lw, aw, bw = srgb_to_lab(synth["winter"])
    snow_px = (lw - ls) >= 12.0
    bg_px = ls >= 88.0
    bg_drift = None
    if bg_px.any():
        de = lambda img: round(float(np.mean(np.sqrt(
            (srgb_to_lab(img)[0][bg_px] - ls[bg_px])**2
            + (srgb_to_lab(img)[1][bg_px] - as_[bg_px])**2
            + (srgb_to_lab(img)[2][bg_px] - bs[bg_px])**2
        ))), 2)
        bg_drift = {s: de(synth[s]) for s in SEASONS_4}
    return {
        "detectedInputRegime": synth["regime"],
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


def colorize_semantic_v5(rgb_u8: np.ndarray, dbg: dict) -> np.ndarray:
    gray = (0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]) * 0.25
    out = np.stack([gray, gray, gray], axis=-1)
    # Colors: water=blue, sky=cyan, reflection=magenta/violet, trunk=warm brown, grass=yellow-green, foliage=emerald green
    layers = [
        (dbg["m_water"], np.array([60, 125, 240], dtype=np.float32), 0.75),
        (dbg["m_sky"], np.array([95, 215, 255], dtype=np.float32), 0.80),
        (dbg["m_grass"], np.array([225, 220, 75], dtype=np.float32), 0.88),
        (dbg["m_foliage"], np.array([55, 225, 105], dtype=np.float32), 0.90),
        (dbg["m_trunk"], np.array([185, 110, 65], dtype=np.float32), 0.95),
        (dbg["m_refl"], np.array([230, 110, 215], dtype=np.float32), 0.92),
    ]
    for mask, color, alpha in layers:
        w = (mask * alpha)[..., None]
        out = out * (1.0 - w) + color[None, None, :] * w
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def colorize_scalar(rgb_u8: np.ndarray, mask: np.ndarray, tint, bg_dark=0.22) -> np.ndarray:
    gray = (0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]) * bg_dark
    w = np.clip(mask, 0.0, 1.0)[..., None]
    out = np.stack([gray, gray, gray], axis=-1) * (1.0 - w) + np.array(tint, dtype=np.float32)[None, None, :] * w
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def save_intermediate_strip(sample_id: str, orig: np.ndarray, dbg: dict):
    tiles = [
        orig,
        colorize_semantic_v5(orig, dbg),
        colorize_scalar(orig, dbg["m_refl"], [235, 110, 220], 0.25),
        colorize_scalar(orig, dbg["n_up"], [255, 195, 85], 0.22),
        colorize_scalar(orig, dbg["m_snow"], [245, 250, 255], 0.22),
    ]
    compose_grid([tiles], tile_size=300, gap=8, pad=10).save(MID_DIR / f"{sample_id}.png")


def main():
    models = PerceptionModels()
    baseline_results = {}
    all_base_rows = []

    for scene in SCENES:
        base = {s: load_square_rgb(ROOT / "web/art" / scene / f"{s}.webp") for s in SEASONS_4}
        synth = synthesize_v5(base["summer"], models)
        edge_orig = sobel_mag(base["summer"])
        seasons_m = {}
        for s in SEASONS_4:
            seasons_m[s] = {
                "vsBaseline": compare_pair(synth[s], base[s]),
                "synthVsOriginal": {**compare_pair(synth[s], base["summer"]), "edgeCorr": round(pearson(edge_orig, sobel_mag(synth[s])), 4)},
            }
        baseline_results[scene] = {"synthMs": synth["ms"], "stats": image_stats(base["summer"], synth), "seasons": seasons_m}
        # 5-column layout: [Original, Spring, Summer, Autumn, Winter]
        base_row = [base["summer"]] + [base[s] for s in SEASONS_4]
        synth_row = [synth["original"]] + [synth[s] for s in SEASONS_4]
        compose_grid([base_row, synth_row], tile_size=340).save(FIG_DIR / f"baseline_{scene}.png")
        all_base_rows.extend([base_row, synth_row])
        if scene in MID_SAMPLES:
            save_intermediate_strip(scene, base["summer"], synth["debug"])
        print(f"  [baseline/{scene}] {synth['ms']} ms ({synth['regime']}) | spr={seasons_m['spring']['vsBaseline']['meanDeltaE']} sum={seasons_m['summer']['vsBaseline']['meanDeltaE']} aut={seasons_m['autumn']['vsBaseline']['meanDeltaE']} win={seasons_m['winter']['vsBaseline']['meanDeltaE']}")

    compose_grid(all_base_rows, tile_size=220, gap=6, pad=10).save(FIG_DIR / "baseline_all.png")

    custom_results = {}
    all_custom_rows = []
    for cid, fname, label in CUSTOM_FILES:
        img_path = ROOT / "test_inputs" / fname
        if not img_path.exists():
            print(f"  [SKIP] {img_path} not found")
            continue
        orig = load_square_rgb(img_path)
        synth = synthesize_v5(orig, models)
        edge_orig = sobel_mag(orig)
        seasons_m = {
            s: {**compare_pair(synth[s], orig), "edgeCorr": round(pearson(edge_orig, sobel_mag(synth[s])), 4)}
            for s in SEASONS_4
        }
        stats = image_stats(orig, synth)
        custom_results[cid] = {"label": label, "file": fname, "synthMs": synth["ms"], "stats": stats, "seasons": seasons_m}
        row = [synth["original"]] + [synth[s] for s in SEASONS_4]
        compose_grid([row], tile_size=340).save(FIG_DIR / f"custom_{cid}.png")
        all_custom_rows.append(row)
        if cid in MID_SAMPLES:
            save_intermediate_strip(cid, orig, synth["debug"])
        print(f"  [custom/{cid}] {synth['ms']} ms ({synth['regime']}) | bgDrift={stats['brightBgDriftDeltaE']}")

    compose_grid(all_custom_rows, tile_size=220, gap=6, pad=10).save(FIG_DIR / "custom_all.png")

    report = {
        "tag": "v5",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "algorithm": "v5: Season-Agnostic 5-Col (Original|Spr|Sum|Aut|Win) + SegFormer Tree/Grass/Trunk + Water Reflection + Textured N_up Snow",
        "resolution": "768x768",
        "baseline": baseline_results,
        "custom": custom_results,
    }
    (OUT_DIR / "metrics.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"Saved v5 metrics to {OUT_DIR / 'metrics.json'}")


if __name__ == "__main__":
    main()
