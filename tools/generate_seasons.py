"""Generate a separate candidate art set using the upstream ChordEdit pipeline."""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "web" / "art"
EDITS = {
    "spring": "Early spring: give the same deciduous crowns tender yellow-green leaves and a few pale pink and white blossoms.",
    "autumn": "Autumn: turn the same deciduous foliage vermilion, ochre and muted gold, leaving the water and masonry tranquil.",
    "winter": "Early winter: add settled snow on these exact branches, rooftops and ridgelines, with delicate blue-gray shadows.",
}
COMPOSITION = "Preserve the ink linework, architectural silhouettes, shoreline, framing and paper texture of the original album leaf."
CONFIG = {
    "noise_samples": 1,
    "n_steps": 1,
    "t_start": 0.90,
    "t_end": 0.30,
    "t_delta": 0.15,
    "step_scale": 1.0,
    "cleanup": True,
}


def main():
    scenes = json.loads((ROOT / "web" / "scenes.json").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--upstream", type=Path, required=True, help="Local ChordEdit checkout"
    )
    parser.add_argument(
        "--model-root", type=Path, required=True, help="Local SD-Turbo model directory"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "generated",
        help="Parent for a new run directory",
    )
    parser.add_argument(
        "--scene",
        choices=[scene["id"] for scene in scenes],
        help="Default: generate all scenes",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--t-start", type=float, default=CONFIG["t_start"])
    parser.add_argument("--step-scale", type=float, default=CONFIG["step_scale"])
    args = parser.parse_args()
    config = dict(CONFIG, t_start=args.t_start, step_scale=args.step_scale)
    started = time.perf_counter()
    upstream = args.upstream.resolve()
    if not (upstream / "pipeline_chord.py").is_file():
        parser.error("--upstream must contain the official pipeline_chord.py")

    components = {}
    for component in ("unet", "scheduler", "text_encoder", "tokenizer", "vae"):
        folder = args.model_root.resolve() / component
        if not folder.is_dir():
            parser.error(f"Missing SD-Turbo component: {folder}")
        components[f"{component}_path"] = str(folder)

    import torch
    from PIL import Image

    if not torch.cuda.is_available():
        parser.error(
            "This optional generator requires a CUDA device. The web studio uses the bundled artwork."
        )
    sys.path.insert(0, str(upstream))
    from pipeline_chord import ChordEditPipeline

    pipeline = ChordEditPipeline.from_local_weights(
        component_paths=components,
        default_edit_config=config,
        device="cuda",
        torch_dtype=torch.float32,
        compute_dtype=torch.float32,
        image_size=512,
    )
    revision = subprocess.run(
        ["git", "-C", str(upstream), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    args.output.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix="chordedit-", dir=args.output))
    print(f"Writing candidates to {destination}", flush=True)
    with torch.inference_mode():
        for scene in scenes:
            if args.scene and args.scene != scene["id"]:
                continue
            folder = destination / ("." + scene["id"] + "-pending")
            folder.mkdir()
            summer = SOURCE / scene["id"] / "summer.webp"
            with Image.open(summer) as source:
                original = source.convert("RGB")
            (folder / "summer.webp").write_bytes(summer.read_bytes())
            prompts = {}
            measurements = {}
            composition = scene["compositionPrompt"]
            source_prompt = (
                composition
                + " In summer the deciduous canopy is lush with layers of pale and deep green leaves."
            )
            for season, edit in EDITS.items():
                target = f"{composition} {edit} {COMPOSITION}"
                torch.cuda.synchronize()
                torch.cuda.reset_peak_memory_stats()
                before = time.perf_counter()
                result = pipeline(
                    image=original,
                    source_prompt=source_prompt,
                    target_prompt=target,
                    seed=args.seed,
                    edit_config=config,
                ).images[0]
                torch.cuda.synchronize()
                measurements[season] = dict(
                    seconds=time.perf_counter() - before,
                    peak_allocated_mib=torch.cuda.max_memory_allocated() / 2**20,
                    peak_reserved_mib=torch.cuda.max_memory_reserved() / 2**20,
                )
                result.resize(original.size, Image.Resampling.LANCZOS).save(
                    folder / f"{season}.webp",
                    format="WEBP",
                    quality=95,
                    method=6,
                )
                prompts[season] = target
                print(f"{scene['id']}/{season}.webp", flush=True)
            record = {
                "method": "ChordEdit",
                "upstream_revision": revision or None,
                "model": "stabilityai/sd-turbo",
                "seed": args.seed,
                "parameters": config,
                "measurements": measurements,
                "inference_size": 512,
                "output_size": list(original.size),
                "source_prompt": source_prompt,
                "target_prompts": prompts,
            }
            (folder / "generation.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            folder.rename(destination / scene["id"])
    (destination / "timing.json").write_text(
        json.dumps({"wall_seconds": time.perf_counter() - started}) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
