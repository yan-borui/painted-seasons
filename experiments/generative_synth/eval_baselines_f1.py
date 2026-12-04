#!/usr/bin/env python3
"""
Apples-to-apples 0px & 2px Canny Edge F1 benchmark across ALL methods at 768x768:
  - Traditional v2 (pure browser JS pixel-locked, zero geometric warp)
  - Traditional v5 (SegFormer + Depth pixel-locked, zero geometric warp)
  - GPT ImageGen (captain's pre-baked web studio art: bridge / temple / pavilion)
  - ChordEdit SD-Turbo (failed generative baseline from experiments/metrics_edges.json)
  - FLUX.2-klein-4B (bare, zero registration)
  - FLUX.2-klein-4B + Latent Lock (training-free Masked Rectified-Flow anchoring)

All use the exact protocol from experiments/edge_alignment.py:
  768x768 -> Pillow L -> 5x5 GaussianBlur(sigma=1.4, REFLECT_101) -> Canny(40, 100, L2gradient=True)
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "experiments/traditional_synth"))

from eval_consistency import CROPS, SEASONS, TARGET_SIZE, canny_edges, edge_f1, load_square_rgb
from run_v5 import PerceptionModels, synthesize_v5

OUT_JSON = ROOT / "experiments/generative_synth/flux2_klein_4b/baselines_f1.json"


def run_v2_on_rgb(rgb_u8: np.ndarray) -> dict[str, np.ndarray]:
    """Invoke web/synthesize.js (v2) at exact 768x768 via Node using raw RGBA buffers."""
    h, w = rgb_u8.shape[:2]
    rgba = np.concatenate([rgb_u8, np.full((h, w, 1), 255, dtype=np.uint8)], axis=-1)
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        in_bin = td_p / "in.rgba"
        in_bin.write_bytes(rgba.tobytes())
        js = f"""
import fs from 'node:fs';
import {{ synthesizeSeasons }} from {json.dumps(str(ROOT / "web/synthesize.js"))};
const buf = fs.readFileSync({json.dumps(str(in_bin))});
const src = new Uint8ClampedArray(buf.buffer, buf.byteOffset, buf.byteLength);
const out = synthesizeSeasons(src, {w}, {h});
for (const s of ['spring', 'summer', 'autumn', 'winter']) {{
  fs.writeFileSync({json.dumps(str(td_p))} + '/' + s + '.rgba', Buffer.from(out[s].buffer, out[s].byteOffset, out[s].byteLength));
}}
"""
        subprocess.run(["node", "--input-type=module", "-e", js], check=True, cwd=str(ROOT))
        res = {}
        for s in SEASONS:
            raw = np.frombuffer((td_p / f"{s}.rgba").read_bytes(), dtype=np.uint8).reshape(h, w, 4)
            res[s] = raw[..., :3].copy()
        return res


def main():
    # 1. Extract GPT ImageGen & ChordEdit across all 3 built-in scenes from metrics_edges.json
    me = json.loads((ROOT / "experiments/metrics_edges.json").read_text(encoding="utf-8"))
    gpt_all = {}
    chord_all = {}
    for row in me["rows"]:
        src = row["source"]
        if src not in ("ImageGen", "baseline"):
            continue
        target = gpt_all if src == "ImageGen" else chord_all
        sc = row["scene"]
        sn = row["season"]
        entry = {}
        for reg_name, reg_val in row["regions"].items():
            entry[reg_name] = {
                "0px": round(reg_val["scores"]["0"]["f1"], 4),
                "2px": round(reg_val["scores"]["2"]["f1"], 4),
            }
        target.setdefault(sc, {})[sn] = entry

    # 2. Evaluate v2 and v5 on all 6 scenes at exact 768x768
    v5_models = PerceptionModels()
    v2_res = {}
    v5_res = {}

    whole_mask = np.ones((TARGET_SIZE, TARGET_SIZE), dtype=bool)
    for scene, cfg in CROPS.items():
        orig = load_square_rgb(cfg["orig"], TARGET_SIZE)
        ref_e = canny_edges(orig)
        mx0, my0, mx1, my1 = cfg["metric_box"]
        crop_mask = np.zeros_like(whole_mask)
        crop_mask[my0:my1, mx0:mx1] = True

        out_v2 = run_v2_on_rgb(orig)
        out_v5 = synthesize_v5(orig, v5_models)

        v2_res[scene] = {}
        v5_res[scene] = {}
        for s in SEASONS:
            e2 = canny_edges(out_v2[s])
            e5 = canny_edges(out_v5[s])
            v2_res[scene][s] = {
                "whole": {k: v["f1"] for k, v in edge_f1(ref_e, e2, whole_mask).items()},
                "rigidCrop": {k: v["f1"] for k, v in edge_f1(ref_e, e2, crop_mask).items()},
            }
            v5_res[scene][s] = {
                "whole": {k: v["f1"] for k, v in edge_f1(ref_e, e5, whole_mask).items()},
                "rigidCrop": {k: v["f1"] for k, v in edge_f1(ref_e, e5, crop_mask).items()},
            }

    # 3. Load FLUX.2-klein-4B bare & locked metrics
    flux_bare = json.loads((ROOT / "experiments/generative_synth/flux2_klein_4b/consistency.json").read_text(encoding="utf-8"))["flux2_klein_4b"]
    flux_lock = json.loads((ROOT / "experiments/generative_synth/geo_lock_ablation/metrics.json").read_text(encoding="utf-8"))

    out = {
        "gpt_imagegen_builtin3": gpt_all,
        "chordedit_builtin3": chord_all,
        "trad_v2": v2_res,
        "trad_v5": v5_res,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2, ensure_ascii=False))

    # Print concise summary tables
    print("\n=== 1. Built-in 3 Scenes: GPT ImageGen vs ChordEdit (landmarks / bridge_crop / whole) ===")
    for sc in ("bridge", "temple", "pavilion"):
        for sn in ("spring", "autumn", "winter"):
            g = gpt_all[sc][sn]
            c = chord_all[sc][sn]
            reg = "bridge_crop" if sc == "bridge" else "landmarks"
            print(
                f"  {sc:8s}/{sn:6s} | GPT {reg}: {g[reg]['0px']:.2f}/{g[reg]['2px']:.2f} (whole {g['whole']['2px']:.2f}) "
                f"| ChordEdit {reg}: {c[reg]['0px']:.2f}/{c[reg]['2px']:.2f} (whole {c['whole']['2px']:.2f})"
            )

    print("\n=== 2. Bridge (exact 144x82 stone arch box): ALL 6 METHODS (0px / 2px F1) ===")
    for sn in ("spring", "autumn", "winter"):
        g = gpt_all["bridge"][sn]["bridge_crop"]
        c = chord_all["bridge"][sn]["bridge_crop"]
        m2 = v2_res["bridge"][sn]["rigidCrop"]
        m5 = v5_res["bridge"][sn]["rigidCrop"]
        fb = flux_bare["bridge"]["seasons"][sn]["rigidCrop"]
        fl_str = ""
        if f"bridge_{sn}" in flux_lock:
            fl = flux_lock[f"bridge_{sn}"]["after"]["rigidCrop"]
            fl_str = f" | FLUX2+Lock: {fl['0px']['f1']:.2f}/{fl['2px']['f1']:.2f}"
        print(
            f"  bridge/{sn:6s} | v2: {m2['0px']:.2f}/{m2['2px']:.2f} | v5: {m5['0px']:.2f}/{m5['2px']:.2f} "
            f"| GPT: {g['0px']:.2f}/{g['2px']:.2f} | ChordEdit: {c['0px']:.2f}/{c['2px']:.2f} "
            f"| FLUX2裸: {fb['0px']['f1']:.2f}/{fb['2px']['f1']:.2f}{fl_str}"
        )

    print("\n=== 3. Custom Scenes (rigidCrop 0px / 2px F1): v2 vs v5 vs FLUX2 Bare vs FLUX2+Lock ===")
    for sc in ("03_courtyard", "06_autumn_creek", "07_winter_pavilion", "04_naiwa", "05_monochrome_ink"):
        for sn in SEASONS:
            m2 = v2_res[sc][sn]["rigidCrop"]
            m5 = v5_res[sc][sn]["rigidCrop"]
            fb = flux_bare[sc]["seasons"][sn]["rigidCrop"]
            fl_str = ""
            k = f"{sc}_{sn}"
            if k in flux_lock:
                fl = flux_lock[k]["after"]["rigidCrop"]
                fl_str = f" | +Lock: {fl['0px']['f1']:.2f}/{fl['2px']['f1']:.2f}"
            print(
                f"  {sc:18s}/{sn:6s} | v2: {m2['0px']:.2f}/{m2['2px']:.2f} | v5: {m5['0px']:.2f}/{m5['2px']:.2f} "
                f"| FLUX2裸: {fb['0px']['f1']:.2f}/{fb['2px']['f1']:.2f}{fl_str}"
            )


if __name__ == "__main__":
    main()
