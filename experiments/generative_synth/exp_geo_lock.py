#!/usr/bin/env python3
"""
Training-free Geometric Consistency Ablation for FLUX.2-klein-4B:
  "Masked Rectified-Flow Latent Trajectory Anchoring" (zero extra VRAM, zero fine-tuning)

Mechanism:
  In Flux2KleinPipeline, target latents start from pure noise (sigma=1.0), forcing the DiT
  to re-synthesize rigid buildings/characters/blank backgrounds from scratch in 4 Euler steps.
  Because Flow Matching follows a straight line z_sigma = (1 - sigma) * z_0 + sigma * eps,
  using the exact same initial noise `eps` we can softly pull rigid/non-seasonal tokens back
  onto the original image's exact flow trajectory via `callback_on_step_end`:
      z_next <- w_step * ((1 - sigma_next) * z_0 + sigma_next * eps) + (1 - w_step) * z_pred

  Three fully automatic, image-derived lock channels (zero per-image hand-drawn masks):
    1. Cutout Transparent Background (PNG alpha < 0.05): locked across all 4 steps [1.0, 1.0, 1.0, 1.0]
       + Cutout Subject (alpha > 0.5): locked early [0.85, 0.75, 0.55, 0.0] so identity holds while
       seasonal light/snow can still kiss the character.
    2. Semantic Rigid Structures (SegFormer-B0 ADE20K: building, house, wall, bridge, sky, pillar,
       window, person): locked in steps 0-2 [0.95, 0.90, 0.80, 0.0] and released on final step 3
       so seasonal lighting & snow edges harmonize seamlessly.
       - Smart Snow-Melt Exclusion: for non-winter target seasons, bright snow pixels (L>200, S<0.15)
         are excluded from the rigid building mask so snow-covered roofs melt 100% cleanly!
    3. Style-Agnostic Edge Skeleton (Sobel edge density): mild early-step nudge [0.35, 0.22, 0.0, 0.0]
       so pure monochrome paintings (without ADE20K labels) still hold rock/branch geometry.
"""

import gc
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from diffusers import Flux2KleinPipeline
from PIL import Image, ImageDraw
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from eval_consistency import (
    CROPS,
    canny_edges,
    edge_f1,
    flow_displacement,
    green_magenta_falsecolor,
    load_font,
    load_square_rgb,
)
from run_flux2_klein import DEFAULT_MODEL, PROMPTS, TARGET_SIZE, load_square_pil, sync_and_clear

RAW_BEFORE_DIR = ROOT / "experiments/generative_synth/flux2_klein_4b/raw"
OUT_DIR = ROOT / "experiments/generative_synth/geo_lock_ablation"
OUT_RAW = OUT_DIR / "raw"
OUT_FIG = OUT_DIR / "figures"
OUT_RAW.mkdir(parents=True, exist_ok=True)
OUT_FIG.mkdir(parents=True, exist_ok=True)

# ADE20K rigid/non-foliage class IDs
RIGID_ADE_IDS = {
    0,    # wall
    1,    # building
    2,    # sky
    8,    # windowpane
    12,   # person
    14,   # door
    25,   # house
    32,   # fence
    42,   # column/pillar
    53,   # stairs
    61,   # bridge
    84,   # tower
    93,   # pole
    132,  # sculpture
}

ABLATION_CASES = [
    {
        "scene": "bridge",
        "season": "winter",
        "title": "江南溪桥 · 冬（桥洞与望柱微偏消融）",
        "path": ROOT / "web/art/bridge/summer.webp",
    },
    {
        "scene": "07_winter_pavilion",
        "season": "spring",
        "title": "07 冬雪山亭 · 春（消除窗前枯枝幻觉 + 保留屋顶融雪）",
        "path": ROOT / "test_inputs/07_冬雪山亭.jpg",
    },
    {
        "scene": "04_naiwa",
        "season": "autumn",
        "title": "04 奶龙 · 秋（锁住白底抠图背景 + 角色五官）",
        "path": ROOT / "test_inputs/04_奶蛙.png",
    },
    {
        "scene": "05_monochrome_ink",
        "season": "spring",
        "title": "05 纯黑白水墨 · 春（无语义掩码场景的边缘骨架锚定）",
        "path": ROOT / "test_inputs/05_纯黑白水墨.jpg",
    },
]


def load_alpha_mask(path: Path, size: int = TARGET_SIZE) -> np.ndarray | None:
    """Return float32 alpha in [0, 1] if image has meaningful transparency (>5% transparent)."""
    im = Image.open(path)
    if im.mode not in ("RGBA", "LA") and "transparency" not in im.info:
        return None
    im = im.convert("RGBA")
    w, h = im.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    im = im.crop((left, top, left + side, top + side))
    if side != size:
        im = im.resize((size, size), Image.Resampling.BICUBIC)
    alpha = np.asarray(im, dtype=np.float32)[..., 3] / 255.0
    if float((alpha < 0.05).mean()) < 0.05:
        return None
    return alpha


def build_auto_lock_schedule(
    orig_rgb: np.ndarray,
    alpha: np.ndarray | None,
    seg_map: np.ndarray,
    target_season: str,
) -> tuple[list[np.ndarray], np.ndarray]:
    """
    Build per-step pixel lock weight maps [w_step0, w_step1, w_step2, w_step3] in [0, 1]
    plus a single visualization mask (H, W) showing effective lock strength.
    """
    H, W = orig_rgb.shape[:2]

    # Case 1: Transparent cutout image (e.g. 04_奶蛙.png)
    if alpha is not None:
        bg_mask = np.clip((0.15 - alpha) / 0.15, 0.0, 1.0).astype(np.float32)
        bg_mask = cv2.GaussianBlur(bg_mask, (9, 9), 2.0)
        fg_mask = np.clip((alpha - 0.5) / 0.5, 0.0, 1.0).astype(np.float32)
        fg_mask = cv2.GaussianBlur(fg_mask, (9, 9), 2.0)
        # Lock transparent background all the way through; lock foreground early so identity holds
        step_weights = [
            np.clip(1.0 * bg_mask + 0.85 * fg_mask, 0.0, 1.0),
            np.clip(1.0 * bg_mask + 0.75 * fg_mask, 0.0, 1.0),
            np.clip(1.0 * bg_mask + 0.55 * fg_mask, 0.0, 1.0),
            np.clip(1.0 * bg_mask + 0.00 * fg_mask, 0.0, 1.0),
        ]
        vis = np.clip(1.0 * bg_mask + 0.65 * fg_mask, 0.0, 1.0)
        return step_weights, vis

    # Case 2: General scene (photos & paintings)
    rigid = np.isin(seg_map, list(RIGID_ADE_IDS)).astype(np.float32)

    # Smart Snow-Melt Exclusion: for spring/summer/autumn, exclude bright snow on roofs/ledges
    # so snow melts cleanly into wood shingles/grass while cabin walls & windows stay locked!
    if target_season != "winter":
        hsv = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2HSV).astype(np.float32)
        lum = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
        snow = ((lum > 188.0) & (hsv[..., 1] < 48.0)).astype(np.float32)
        # Keep sky intact (sky is also bright!), only subtract snow from non-sky rigid classes
        sky = (seg_map == 2).astype(np.float32)
        snow_non_sky = cv2.dilate(snow * (1.0 - sky), np.ones((15, 15), np.uint8))
        rigid = np.clip(rigid - snow_non_sky, 0.0, 1.0)

    # For winter, erode top edge of non-sky rigid structures slightly so snow caps can settle naturally
    if target_season == "winter":
        sky = (seg_map == 2).astype(np.float32)
        non_sky_rigid = rigid * (1.0 - sky)
        # Shift down 10px & intersect: frees only the top horizontal snow-catching edge!
        shifted_down = np.zeros_like(non_sky_rigid)
        shifted_down[10:, :] = non_sky_rigid[:-10, :]
        non_sky_interior = non_sky_rigid * shifted_down
        rigid = np.clip(np.maximum(sky, non_sky_interior), 0.0, 1.0)

    rigid_soft = cv2.GaussianBlur(rigid, (15, 15), 4.0)

    # Style-agnostic structural edge skeleton (especially helps pure monochrome ink paintings)
    gray = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    p95 = max(float(np.percentile(mag, 95)), 0.05)
    edge_density = np.clip(mag / p95, 0.0, 1.0)
    edge_density = cv2.GaussianBlur(edge_density, (21, 21), 6.0)
    edge_density = np.clip(edge_density * 1.4, 0.0, 1.0)

    # Combine: strong rigid anchor in steps 0-2 (released on step 3 for seamless lighting/snow),
    # plus mild edge-skeleton anchor in steps 0-1 (released on steps 2-3 for full seasonal color!)
    step_weights = [
        np.clip(np.maximum(0.95 * rigid_soft, 0.40 * edge_density), 0.0, 1.0),
        np.clip(np.maximum(0.90 * rigid_soft, 0.25 * edge_density), 0.0, 1.0),
        np.clip(np.maximum(0.80 * rigid_soft, 0.10 * edge_density), 0.0, 1.0),
        np.zeros((H, W), dtype=np.float32),
    ]
    vis = np.clip(np.maximum(rigid_soft, 0.45 * edge_density), 0.0, 1.0)
    return step_weights, vis


def mask_to_latent_tokens(mask_hw: np.ndarray, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
    """Average-pool (768, 768) mask to (1, 48*48, 1) matching Flux2 _pack_latents row-major order."""
    t = torch.from_numpy(mask_hw).unsqueeze(0).unsqueeze(0).float()  # (1, 1, 768, 768)
    pooled = F.avg_pool2d(t, kernel_size=16, stride=16)  # (1, 1, 48, 48)
    tokens = pooled.reshape(1, 1, -1).permute(0, 2, 1)  # (1, 2304, 1)
    return tokens.to(device=device, dtype=dtype)


def render_mask_overlay(orig_rgb: np.ndarray, vis_mask: np.ndarray) -> np.ndarray:
    """Visualize auto-generated lock mask cleanly: cyan-blue tint over dimmed grayscale original."""
    gray = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    base = np.stack([gray, gray, gray], axis=-1) * 0.65
    tint = np.zeros_like(base)
    tint[..., 0] = 35.0
    tint[..., 1] = 175.0
    tint[..., 2] = 220.0
    a = (vis_mask[..., None] * 0.72).astype(np.float32)
    out = base * (1.0 - a) + tint * a
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def build_ablation_figure(
    title: str,
    orig_rgb: np.ndarray,
    vis_mask: np.ndarray,
    before_rgb: np.ndarray,
    after_rgb: np.ndarray,
    detail_box: tuple,
    f1_before: float,
    f1_after: float,
    out_path: Path,
):
    """
    2-row x 4-column human-readable Before vs After comparison:
      Row 1 (Full Scene): Original (Red ROI) | Auto Lock Mask | Bare FLUX.2 (Before) | Latent-Locked (After)
      Row 2 (Tight Detail): Before RGB Detail | Before Green-Magenta | After RGB Detail | After Green-Magenta
    """
    paper = (250, 247, 239)
    ink = (34, 48, 44)
    muted = (96, 108, 104)
    box_color = (220, 48, 42)
    border = (185, 178, 162)

    x0, y0, x1, y1 = detail_box
    tile_w = 320
    row1_h = 320  # square full images
    row2_h = int(round(tile_w * (y1 - y0) / (x1 - x0)))  # 240px for 144x108 detail
    gap = 14
    pad = 24
    header_h = 74
    lbl_h = 26
    row_gap = 28
    footer_h = 34

    W = pad * 2 + 4 * tile_w + 3 * gap
    H = header_h + lbl_h + row1_h + row_gap + lbl_h + row2_h + footer_h + pad

    canvas = Image.new("RGB", (W, H), paper)
    draw = ImageDraw.Draw(canvas)
    f_title = load_font(22)
    f_sub = load_font(14)
    f_col = load_font(15)
    f_small = load_font(13)

    draw.text((pad, 14), title, font=f_title, fill=ink)
    draw.text(
        (pad, 46),
        "上排：全图效果与自动锁定掩码（青色=早期潜空间轨迹锚定区）  ｜  下排：红框细部放大与绿/洋红对齐叠图（纯灰=重合，绿/洋红=偏移或幻觉）",
        font=f_sub,
        fill=muted,
    )

    # Row 1: Full images
    y_r1_lbl = header_h
    y_r1 = y_r1_lbl + lbl_h

    orig_full_im = Image.fromarray(orig_rgb).resize((tile_w, row1_h), Image.Resampling.BICUBIC)
    odraw = ImageDraw.Draw(orig_full_im)
    s = tile_w / TARGET_SIZE
    rx0, ry0, rx1, ry1 = int(round(x0 * s)), int(round(y0 * s)), int(round(x1 * s)), int(round(y1 * s))
    for t in range(3):
        odraw.rectangle((rx0 - t, ry0 - t, rx1 + t, ry1 + t), outline=box_color)

    mask_im = Image.fromarray(render_mask_overlay(orig_rgb, vis_mask)).resize((tile_w, row1_h), Image.Resampling.BICUBIC)
    bef_full_im = Image.fromarray(before_rgb).resize((tile_w, row1_h), Image.Resampling.BICUBIC)
    aft_full_im = Image.fromarray(after_rgb).resize((tile_w, row1_h), Image.Resampling.BICUBIC)

    r1_items = [
        ("原图（红框为下排放大细部）", orig_full_im),
        ("自动锁定掩码 M_lock（无需手画）", mask_im),
        ("改进前：FLUX.2 裸奔无约束", bef_full_im),
        ("改进后：Latent 轨迹锚定（零额外显存）", aft_full_im),
    ]
    for i, (lbl, im) in enumerate(r1_items):
        cx = pad + i * (tile_w + gap)
        draw.text((cx, y_r1_lbl + 2), lbl, font=f_col, fill=ink)
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, tile_w - 1, row1_h - 1), outline=border)
        canvas.paste(im, (cx, y_r1))

    # Row 2: Tight detail + Green-Magenta overlay
    y_r2_lbl = y_r1 + row1_h + row_gap
    y_r2 = y_r2_lbl + lbl_h

    orig_crop = orig_rgb[y0:y1, x0:x1]
    bef_crop = before_rgb[y0:y1, x0:x1]
    aft_crop = after_rgb[y0:y1, x0:x1]

    bef_rgb_tile = Image.fromarray(bef_crop).resize((tile_w, row2_h), Image.Resampling.BICUBIC)
    bef_gm_tile = Image.fromarray(green_magenta_falsecolor(orig_crop, bef_crop)).resize((tile_w, row2_h), Image.Resampling.BICUBIC)
    aft_rgb_tile = Image.fromarray(aft_crop).resize((tile_w, row2_h), Image.Resampling.BICUBIC)
    aft_gm_tile = Image.fromarray(green_magenta_falsecolor(orig_crop, aft_crop)).resize((tile_w, row2_h), Image.Resampling.BICUBIC)

    delta = f1_after - f1_before
    sign = "+" if delta >= 0 else ""
    r2_items = [
        ("细部放大 · 改进前（裸奔）", bef_rgb_tile),
        (f"绿/洋红叠图 · 改进前（2px F1={f1_before:.2f}）", bef_gm_tile),
        ("细部放大 · 改进后（Latent 锚定）", aft_rgb_tile),
        (f"绿/洋红叠图 · 改进后（2px F1={f1_after:.2f}, {sign}{delta:.2f}）", aft_gm_tile),
    ]
    for i, (lbl, im) in enumerate(r2_items):
        cx = pad + i * (tile_w + gap)
        draw.text((cx, y_r2_lbl + 2), lbl, font=f_col, fill=ink)
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, tile_w - 1, row2_h - 1), outline=border)
        canvas.paste(im, (cx, y_r2))

    # Legend
    ly = y_r2 + row2_h + 12
    lx = pad
    for color, text in [
        ((35, 175, 220), "青色掩码：自动锁定刚性区/透明背景"),
        ((128, 128, 128), "中性灰：原图与生成图重合"),
        ((50, 200, 70), "绿色镶边：仅原图边缘"),
        ((215, 65, 205), "洋红镶边：仅生成图边缘（偏移/幻觉/新雪）"),
    ]:
        draw.rectangle((lx, ly + 3, lx + 14, ly + 15), fill=color)
        draw.text((lx + 20, ly), text, font=f_small, fill=ink)
        lx += 315

    canvas.save(out_path)


def main():
    device_str = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
    device = torch.device(device_str)
    dtype = torch.bfloat16 if device_str in ("cuda", "mps") else torch.float32
    print(f"Geo-Lock Ablation | device={device_str} dtype={dtype}", flush=True)

    # Phase 0: Pre-compute SegFormer masks on CPU and immediately unload SegFormer
    t0 = time.perf_counter()
    seg_proc = SegformerImageProcessor.from_pretrained("nvidia/segformer-b0-finetuned-ade-512-512")
    seg_model = SegformerForSemanticSegmentation.from_pretrained("nvidia/segformer-b0-finetuned-ade-512-512").eval()
    prepared = []
    for case in ABLATION_CASES:
        orig_pil = load_square_pil(case["path"], TARGET_SIZE)
        orig_rgb = np.asarray(orig_pil, dtype=np.uint8)
        alpha = load_alpha_mask(case["path"], TARGET_SIZE)
        with torch.no_grad():
            inp = seg_proc(images=orig_pil, return_tensors="pt")
            logits = seg_model(**inp).logits
            seg_map = (
                F.interpolate(logits, size=(TARGET_SIZE, TARGET_SIZE), mode="bilinear", align_corners=False)
                .argmax(1)[0]
                .numpy()
            )
        step_masks, vis_mask = build_auto_lock_schedule(orig_rgb, alpha, seg_map, case["season"])
        prepared.append({**case, "orig_pil": orig_pil, "orig_rgb": orig_rgb, "alpha": alpha, "step_masks": step_masks, "vis_mask": vis_mask})
    del seg_model, seg_proc
    gc.collect()
    print(f"Phase 0: Computed auto lock masks via SegFormer-B0 in {time.perf_counter() - t0:.2f}s", flush=True)

    # Phase 1: Pre-encode unique needed season prompts & free Qwen3 text_encoder
    needed_seasons = sorted({c["season"] for c in ABLATION_CASES})
    t1 = time.perf_counter()
    enc_pipe = Flux2KleinPipeline.from_pretrained(DEFAULT_MODEL, transformer=None, vae=None, torch_dtype=dtype)
    enc_pipe.to(device)
    cached_embeds = {}
    with torch.no_grad():
        for s in needed_seasons:
            emb, _ = enc_pipe.encode_prompt(prompt=PROMPTS[s], device=device)
            cached_embeds[s] = emb.detach().cpu()
    del enc_pipe
    sync_and_clear(device_str)
    print(f"Phase 1: Pre-encoded prompts {needed_seasons} in {time.perf_counter() - t1:.2f}s", flush=True)

    # Phase 2: Load FLUX.2-klein transformer + VAE on MPS
    t2 = time.perf_counter()
    pipe = Flux2KleinPipeline.from_pretrained(DEFAULT_MODEL, text_encoder=None, tokenizer=None, torch_dtype=dtype)
    pipe.to(device)
    print(f"Phase 2: Loaded FLUX.2 transformer+VAE in {time.perf_counter() - t2:.2f}s", flush=True)

    metrics = {}
    num_steps = 4
    seed = 42

    for item in prepared:
        scene = item["scene"]
        season = item["season"]
        key = f"{scene}_{season}"
        orig_pil = item["orig_pil"]
        orig_rgb = item["orig_rgb"]

        # Encode original clean latent z_0 in the exact same normalized/packed space as pipe
        t_run = time.perf_counter()
        gen_init = torch.Generator(device="cpu").manual_seed(seed)
        preproc = pipe.image_processor.preprocess(orig_pil, height=TARGET_SIZE, width=TARGET_SIZE, resize_mode="crop")
        with torch.no_grad():
            z0_4d = pipe._encode_vae_image(preproc.to(device=device, dtype=dtype), generator=gen_init)
            z0_packed = pipe._pack_latents(z0_4d)  # (1, 2304, 128)

            # Sample exact initial noise eps_4d (1, 128, 48, 48) and its packed form
            eps_gen = torch.Generator(device="cpu").manual_seed(seed)
            eps_4d = torch.randn(z0_4d.shape, generator=eps_gen, device="cpu", dtype=dtype).to(device)
            eps_packed = pipe._pack_latents(eps_4d)  # (1, 2304, 128)

            mask_tokens = [mask_to_latent_tokens(m, device=device, dtype=dtype) for m in item["step_masks"]]

        def make_callback(z0_p, eps_p, m_toks):
            def on_step_end(p, step_idx, timestep, callback_kwargs):
                w = m_toks[step_idx]
                if float(w.max().item()) > 0.0:
                    sigma_next = float(p.scheduler.sigmas[step_idx + 1].item())
                    z_orig_next = (1.0 - sigma_next) * z0_p + sigma_next * eps_p
                    callback_kwargs["latents"] = w * z_orig_next + (1.0 - w) * callback_kwargs["latents"]
                return callback_kwargs

            return on_step_end

        out_pil = pipe(
            image=[orig_pil],
            prompt_embeds=cached_embeds[season].to(device=device, dtype=dtype),
            height=TARGET_SIZE,
            width=TARGET_SIZE,
            num_inference_steps=num_steps,
            guidance_scale=1.0,
            latents=eps_4d,
            callback_on_step_end=make_callback(z0_packed, eps_packed, mask_tokens),
            callback_on_step_end_tensor_inputs=["latents"],
        ).images[0]

        if device_str == "mps":
            torch.mps.synchronize()
        sec = round(time.perf_counter() - t_run, 2)
        out_pil.save(OUT_RAW / f"{key}_locked.png")
        after_rgb = np.asarray(out_pil, dtype=np.uint8)
        before_rgb = load_square_rgb(RAW_BEFORE_DIR / f"{key}.png")

        # Evaluate exact same Canny F1 & optical flow before vs after
        cfg = CROPS[scene]
        mx0, my0, mx1, my1 = cfg["metric_box"]
        whole_mask = np.ones((TARGET_SIZE, TARGET_SIZE), dtype=bool)
        crop_mask = np.zeros_like(whole_mask)
        crop_mask[my0:my1, mx0:mx1] = True

        ref_e = canny_edges(orig_rgb)
        bef_e = canny_edges(before_rgb)
        aft_e = canny_edges(after_rgb)

        m_bef_whole = edge_f1(ref_e, bef_e, whole_mask)
        m_aft_whole = edge_f1(ref_e, aft_e, whole_mask)
        m_bef_crop = edge_f1(ref_e, bef_e, crop_mask)
        m_aft_crop = edge_f1(ref_e, aft_e, crop_mask)
        flow_bef = flow_displacement(orig_rgb, before_rgb, cfg["metric_box"])
        flow_aft = flow_displacement(orig_rgb, after_rgb, cfg["metric_box"])

        metrics[key] = {
            "title": item["title"],
            "timeSec": sec,
            "before": {"whole": m_bef_whole, "rigidCrop": m_bef_crop, "flow": flow_bef},
            "after": {"whole": m_aft_whole, "rigidCrop": m_aft_crop, "flow": flow_aft},
        }
        f1_b = m_bef_crop["2px"]["f1"]
        f1_a = m_aft_crop["2px"]["f1"]
        print(
            f"  [{key}] {sec:.2f}s | rigid 0px F1: {m_bef_crop['0px']['f1']:.3f} -> {m_aft_crop['0px']['f1']:.3f} "
            f"| rigid 2px F1: {f1_b:.3f} -> {f1_a:.3f} | whole 2px F1: {m_bef_whole['2px']['f1']:.3f} -> {m_aft_whole['2px']['f1']:.3f}",
            flush=True,
        )

        build_ablation_figure(
            item["title"],
            orig_rgb,
            item["vis_mask"],
            before_rgb,
            after_rgb,
            cfg["detail_box"],
            f1_b,
            f1_a,
            OUT_FIG / f"ablation_{key}.png",
        )
        if device_str == "mps":
            torch.mps.empty_cache()

    (OUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False))
    print("Saved ablation results & figures to", OUT_DIR, flush=True)


if __name__ == "__main__":
    main()
