#!/usr/bin/env python3
"""
Benchmark black-forest-labs/FLUX.2-klein-4B (Apache 2.0, 4B, 4-step distilled)
for season-agnostic 4-season image editing on local Apple Silicon (MPS) or CUDA.

Memory & Speed Optimization for 16 GB Unified Memory Macs:
  Phase 1: Load ONLY the Qwen3 text_encoder (~8 GB), pre-encode the 4 fixed season prompts once,
           then completely unload text_encoder to free ~8 GB RAM.
  Phase 2: Load ONLY the FLUX.2-klein-4B transformer + VAE (~8.1 GB) directly on MPS/CUDA
           with ZERO CPU-offload swap thrashing -> ~10x faster per image!

All outputs are isolated under experiments/generative_synth/flux2_klein_4b/:
  - figures/baseline_bridge.png        (2 rows x 5 cols: Baseline vs FLUX.2-klein-4B)
  - figures/custom_*.png               (1 row x 5 cols: Original | Spring | Summer | Autumn | Winter)
  - figures/overview.png               (compact multi-scene overview)
  - raw/{scene}_{season}.png           (full 768x768 individual generations)
  - metrics.json                       (exact phase timings, per-image timings, PSNR/dE/edgeCorr)
"""

import argparse
import gc
import json
import math
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
from diffusers import Flux2KleinPipeline
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "experiments/generative_synth/flux2_klein_4b"
FIG_DIR = OUT_DIR / "figures"
RAW_DIR = OUT_DIR / "raw"
FIG_DIR.mkdir(parents=True, exist_ok=True)
RAW_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_MODEL = str(Path.home() / ".cache/modelscope/hub/models/black-forest-labs/FLUX.2-klein-4B")
SEASONS = ["spring", "summer", "autumn", "winter"]
TARGET_SIZE = 768

# Style-agnostic prompts: NEVER mention "photographic" so ink paintings remain ink paintings
# and real photographs remain real photographs!
KEEP_STYLE = (
    "Strictly preserve the exact visual style, rendering medium, original color saturation level, "
    "paper or surface texture, brushwork, framing, camera angle, sky layout, architecture, bridges, "
    "mountains, tree trunks, and water layout of the input image. Do not add new mountains, buildings, "
    "or objects, and do not oversaturate or alter the artistic medium. Only change the season: "
)

PROMPTS = {
    "spring": (
        KEEP_STYLE
        + "transform the scene into early spring, replacing foliage with fresh tender light yellow-green "
        "new spring leaves (keeping natural green tones without turning the canopy pale white), "
        "completely melting all snow from the ground, trees, and rooftops into fresh spring grass and bare earth, "
        "with gentle natural spring daylight and matching reflections in any water."
    ),
    "summer": (
        KEEP_STYLE
        + "transform the scene into midsummer, making trees and vegetation full, lush, and natural deep forest green "
        "matching the original tonal contrast and saturation (never neon or overly bright green), "
        "completely melting any snow and replacing autumn leaves with natural green grass and bare ground "
        "including snow-free rooftops, with natural summer daylight and matching reflections in any water."
    ),
    "autumn": (
        KEEP_STYLE
        + "transform the scene into crisp autumn, turning deciduous tree leaves into natural multi-tone autumn crimson, "
        "warm rust-orange, and muted golden-yellow matching the original medium's saturation, "
        "turning grass or snow-covered ground into dry golden-ochre autumn grass while completely melting all snow "
        "from rooftops and ground, keeping tree trunks, buildings, stone bridges, and sky unchanged, "
        "with matching warm autumn reflections in any water."
    ),
    "winter": (
        KEEP_STYLE
        + "transform the scene into a serene snowy winter, making foliage wintry and dormant, settling crisp textured "
        "white snow naturally onto upward-facing tree canopies, roof eaves, mountain ridges, stone steps, and ground "
        "while keeping vertical walls, dark branches, and the original sky silhouette clearly preserved without adding "
        "new background mountains, with soft cool winter light and matching wintry reflections in any water."
    ),
}

DEFAULT_TASKS = [
    {"id": "bridge", "kind": "baseline", "label": "江南溪桥（国画 Baseline 对照）", "path": ROOT / "web/art/bridge/summer.webp"},
    {"id": "03_courtyard", "kind": "custom", "label": "03 园林古建（实景+倒影）", "path": ROOT / "test_inputs/03_园林古建.jpg"},
    {"id": "04_naiwa", "kind": "custom", "label": "04 奶龙（卡通角色压力测试）", "path": ROOT / "test_inputs/04_奶蛙.png"},
    {"id": "05_monochrome_ink", "kind": "custom", "label": "05 纯黑白水墨（无彩度水墨测试）", "path": ROOT / "test_inputs/05_纯黑白水墨.jpg"},
    {"id": "06_autumn_creek", "kind": "custom", "label": "06 秋林溪谷（秋景输入）", "path": ROOT / "test_inputs/06_秋林溪谷.jpg"},
    {"id": "07_winter_pavilion", "kind": "custom", "label": "07 冬雪山亭（厚雪冬景输入）", "path": ROOT / "test_inputs/07_冬雪山亭.jpg"},
]


def load_square_pil(path: Path, size: int = TARGET_SIZE) -> Image.Image:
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
    return im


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


def sobel_mag(rgb_u8: np.ndarray) -> np.ndarray:
    lum = 0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]
    gy, gx = np.gradient(lum)
    return np.hypot(gx, gy)


def pearson(a: np.ndarray, b: np.ndarray) -> float:
    aa = a.ravel() - a.mean()
    bb = b.ravel() - b.mean()
    denom = float(np.sqrt((aa * aa).sum() * (bb * bb).sum()))
    return float((aa * bb).sum() / denom) if denom > 0 else 0.0


def compare_pair(pil_a: Image.Image, pil_b: Image.Image):
    a = np.asarray(pil_a, dtype=np.uint8)
    b = np.asarray(pil_b, dtype=np.uint8)
    diff = a.astype(np.float32) - b.astype(np.float32)
    mse = float(np.mean(diff * diff))
    psnr = 10.0 * math.log10((255.0 ** 2) / mse) if mse > 0 else 99.0
    la, aa, ba = srgb_to_lab(a)
    lb, ab, bb = srgb_to_lab(b)
    de = float(np.mean(np.sqrt((la - lb) ** 2 + (aa - ab) ** 2 + (ba - bb) ** 2)))
    edge_corr = pearson(sobel_mag(a), sobel_mag(b))
    return {"psnr": round(psnr, 2), "meanDeltaE": round(de, 2), "edgeCorr": round(edge_corr, 4)}


def compose_grid(rows, tile_size=340, gap=8, pad=12, bg=(244, 240, 228)):
    nr, nc = len(rows), len(rows[0])
    W = pad * 2 + nc * tile_size + (nc - 1) * gap
    H = pad * 2 + nr * tile_size + (nr - 1) * gap
    canvas = Image.new("RGB", (W, H), bg)
    for r in range(nr):
        for c in range(nc):
            tile = rows[r][c].resize((tile_size, tile_size), Image.Resampling.BICUBIC)
            canvas.paste(tile, (pad + c * (tile_size + gap), pad + r * (tile_size + gap)))
    return canvas


def sync_and_clear(device_str: str):
    if device_str == "mps" and torch.backends.mps.is_available():
        torch.mps.synchronize()
        torch.mps.empty_cache()
    elif device_str == "cuda" and torch.cuda.is_available():
        torch.cuda.synchronize()
        torch.cuda.empty_cache()
    gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    parser.add_argument("--steps", type=int, default=4)
    parser.add_argument("--guidance", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--size", type=int, default=TARGET_SIZE)
    parser.add_argument("--only", nargs="*", help="Optional subset of task IDs")
    args = parser.parse_args()

    device_str = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
    device = torch.device(device_str)
    dtype = torch.bfloat16 if device_str in ("cuda", "mps") else torch.float32
    print(f"Device: {device_str} | dtype: {dtype} | steps: {args.steps} | guidance: {args.guidance} | size: {args.size}", flush=True)

    # Phase 1: Pre-encode the 4 fixed season prompts ONCE, then unload the 8GB text encoder!
    t_enc0 = time.perf_counter()
    enc_pipe = Flux2KleinPipeline.from_pretrained(args.model, transformer=None, vae=None, torch_dtype=dtype)
    enc_pipe.to(device)
    cached_embeds = {}
    with torch.no_grad():
        for season in SEASONS:
            embeds, _ = enc_pipe.encode_prompt(prompt=PROMPTS[season], device=device)
            cached_embeds[season] = embeds.detach().cpu()
    del enc_pipe
    sync_and_clear(device_str)
    prompt_encode_sec = round(time.perf_counter() - t_enc0, 2)
    print(f"Phase 1: Pre-encoded 4 season prompts & freed text_encoder in {prompt_encode_sec:.2f}s", flush=True)

    # Phase 2: Load ONLY transformer + VAE (~8.1 GB) directly onto MPS/CUDA (no swap thrashing!)
    t_load0 = time.perf_counter()
    pipe = Flux2KleinPipeline.from_pretrained(args.model, text_encoder=None, tokenizer=None, torch_dtype=dtype)
    pipe.to(device)
    load_sec = round(time.perf_counter() - t_load0, 2)
    print(f"Phase 2: Loaded transformer+VAE on {device_str} in {load_sec:.2f}s", flush=True)

    tasks = [t for t in DEFAULT_TASKS if not args.only or t["id"] in args.only]
    metrics_path = OUT_DIR / "metrics.json"
    existing_results = {}
    if args.only and metrics_path.exists():
        try:
            existing_results = json.loads(metrics_path.read_text(encoding="utf-8")).get("results", {})
        except Exception:
            existing_results = {}
    results = dict(existing_results)

    for task in tasks:
        tid = task["id"]
        orig = load_square_pil(task["path"], args.size)
        gen_imgs = {}
        timings = {}
        metrics_per_season = {}

        base_imgs = None
        if task["kind"] == "baseline":
            base_imgs = {s: load_square_pil(ROOT / "web/art" / tid / f"{s}.webp", args.size) for s in SEASONS}

        for season in SEASONS:
            t0 = time.perf_counter()
            gen = torch.Generator(device="cpu").manual_seed(args.seed)
            out = pipe(
                image=[orig],
                prompt_embeds=cached_embeds[season].to(device=device, dtype=dtype),
                height=args.size,
                width=args.size,
                num_inference_steps=args.steps,
                guidance_scale=args.guidance,
                generator=gen,
            ).images[0]
            if device_str == "mps":
                torch.mps.synchronize()
            elif device_str == "cuda":
                torch.cuda.synchronize()
            sec = round(time.perf_counter() - t0, 2)
            gen_imgs[season] = out
            timings[season] = sec
            out.save(RAW_DIR / f"{tid}_{season}.png")

            entry = {"timeSec": sec, "vsOriginal": compare_pair(out, orig)}
            if base_imgs is not None:
                entry["vsBaseline"] = compare_pair(out, base_imgs[season])
            metrics_per_season[season] = entry
            extra = f" | vsBase dE={entry['vsBaseline']['meanDeltaE']}" if base_imgs else ""
            print(f"  [{tid}/{season}] {sec:.2f}s | edgeCorr(vsOrig)={entry['vsOriginal']['edgeCorr']}{extra}", flush=True)
            if device_str == "mps":
                torch.mps.empty_cache()

        synth_row = [orig] + [gen_imgs[s] for s in SEASONS]
        if base_imgs is not None:
            base_row = [orig] + [base_imgs[s] for s in SEASONS]
            compose_grid([base_row, synth_row], tile_size=340).save(FIG_DIR / f"baseline_{tid}.png")
        else:
            compose_grid([synth_row], tile_size=340).save(FIG_DIR / f"custom_{tid}.png")

        results[tid] = {
            "label": task["label"],
            "kind": task["kind"],
            "totalSec": round(sum(timings.values()), 2),
            "avgPerSeasonSec": round(sum(timings.values()) / len(SEASONS), 2),
            "seasons": metrics_per_season,
        }

    # Rebuild full overview from all scenes in DEFAULT_TASKS whose raw outputs exist
    overview_rows = []
    for task in DEFAULT_TASKS:
        tid = task["id"]
        if all((RAW_DIR / f"{tid}_{s}.png").exists() for s in SEASONS):
            orig = load_square_pil(task["path"], args.size)
            gens = [Image.open(RAW_DIR / f"{tid}_{s}.png").convert("RGB") for s in SEASONS]
            if task["kind"] == "baseline":
                bases = [load_square_pil(ROOT / "web/art" / tid / f"{s}.webp", args.size) for s in SEASONS]
                overview_rows.append([orig] + bases)
            overview_rows.append([orig] + gens)
    if overview_rows:
        compose_grid(overview_rows, tile_size=240, gap=6, pad=10).save(FIG_DIR / "overview.png")

    all_secs = [m["timeSec"] for r in results.values() for m in r["seasons"].values()]
    steady_secs = all_secs[1:] if len(all_secs) > 1 else all_secs
    summary = {
        "model": "black-forest-labs/FLUX.2-klein-4B",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "hardware": f"{platform.machine()} / {device_str} ({dtype})",
        "optimization": "Two-phase prompt pre-encoding (free 8GB text_encoder before loading 8GB transformer+VAE on MPS)",
        "config": {"size": args.size, "steps": args.steps, "guidanceScale": args.guidance, "seed": args.seed},
        "promptEncodeOnceSec": prompt_encode_sec,
        "loadTransformerSec": load_sec,
        "overallAvgSecPerImage": round(sum(all_secs) / len(all_secs), 2) if all_secs else 0,
        "steadyAvgSecPerImage": round(sum(steady_secs) / len(steady_secs), 2) if steady_secs else 0,
        "results": results,
    }
    (OUT_DIR / "metrics.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"Done! Steady avg {summary['steadyAvgSecPerImage']}s/img. Saved to {OUT_DIR / 'metrics.json'}", flush=True)


if __name__ == "__main__":
    main()
