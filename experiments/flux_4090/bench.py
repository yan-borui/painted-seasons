import json
import sys
import time
from pathlib import Path
import numpy as np
import torch
import diffusers
import transformers
from torch.nn.functional import interpolate
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
from diffusers import Flux2KleinPipeline

sys.path.insert(0, "experiments/generative_synth")
from run_flux2_klein import PROMPTS, load_square_pil, sync_and_clear
from exp_geo_lock import build_auto_lock_schedule, mask_to_latent_tokens

seasons = ("spring", "autumn", "winter")
scenes = ("bridge", "temple", "pavilion")
dtype = torch.bfloat16
model = "./model"
output = Path(sys.argv[1])
device = torch.device("cuda")
assert torch.cuda.device_count() == 1 and "4090" in torch.cuda.get_device_name()
meta = dict(
    device=torch.cuda.get_device_name(),
    torch=torch.__version__,
    cuda=torch.version.cuda,
    diffusers=diffusers.__version__,
    transformers=transformers.__version__,
    seed=42,
    size=768,
    steps=4,
    guidance=1.0,
    dtype=str(dtype),
    source="f29f257",
    timing="CUDA synchronized, per-image preparation through PIL output, excluding disk writes. A runs first, no warmup.",
    phases={},
    images=[],
)


def begin():
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    return time.perf_counter()


def end(start):
    torch.cuda.synchronize()
    return dict(
        seconds=time.perf_counter() - start,
        peak_allocated_bytes=torch.cuda.max_memory_allocated(),
        peak_reserved_bytes=torch.cuda.max_memory_reserved(),
    )


def generator():
    return torch.Generator(device="cpu").manual_seed(42)


def anchor(pipe, image, masks):
    pixels = pipe.image_processor.preprocess(
        image, height=768, width=768, resize_mode="crop"
    )
    latent = pipe._encode_vae_image(pixels.to(device, dtype), generator=generator())
    noise = torch.randn(
        latent.shape, generator=generator(), device="cpu", dtype=dtype
    ).to(device)
    clean, eps = pipe._pack_latents(latent), pipe._pack_latents(noise)
    tokens = [mask_to_latent_tokens(mask, device, dtype) for mask in masks]

    def callback(pipeline, index, timestep, kwargs):
        weight = tokens[index]
        if weight.max().item() > 0:
            sigma = pipeline.scheduler.sigmas[index + 1].item()
            reference = (1 - sigma) * clean + sigma * eps
            kwargs["latents"] = weight * reference + (1 - weight) * kwargs["latents"]
        return kwargs

    return dict(
        latents=noise,
        callback_on_step_end=callback,
        callback_on_step_end_tensor_inputs=["latents"],
    )


@torch.no_grad()
def main():
    images = {s: load_square_pil(Path("web/art") / s / "summer.webp") for s in scenes}
    start = begin()
    proc = SegformerImageProcessor.from_pretrained("./seg")
    seg = SegformerForSemanticSegmentation.from_pretrained("./seg").eval()
    schedules = {}
    for scene, image in images.items():
        logits = seg(**proc(images=image, return_tensors="pt")).logits
        labels = (
            interpolate(logits, size=(768, 768), mode="bilinear", align_corners=False)
            .argmax(1)[0]
            .numpy()
        )
        for season in seasons:
            schedules[scene, season] = build_auto_lock_schedule(
                np.asarray(image), None, labels, season
            )[0]
    del seg, proc
    meta["phases"]["cpu_masks"] = end(start)
    print("masks ready")
    start = begin()
    encoder = Flux2KleinPipeline.from_pretrained(
        model, transformer=None, vae=None, torch_dtype=dtype
    ).to(device)
    embeds = {
        s: encoder.encode_prompt(prompt=PROMPTS[s], device=device)[0].cpu()
        for s in seasons
    }
    del encoder
    sync_and_clear("cuda")
    meta["phases"]["prompts"] = end(start)
    print("prompts ready")
    start = begin()
    pipe = Flux2KleinPipeline.from_pretrained(
        model, text_encoder=None, tokenizer=None, torch_dtype=dtype
    ).to(device)
    pipe.set_progress_bar_config(disable=True)
    meta["phases"]["load"] = end(start)
    for group in ("A", "B"):
        for scene, image in images.items():
            folder = output / group / scene
            folder.mkdir(parents=True, exist_ok=True)
            for season in seasons:
                start = begin()
                options = (
                    dict(generator=generator())
                    if group == "A"
                    else anchor(pipe, image, schedules[scene, season])
                )
                result = pipe(
                    image=[image],
                    prompt_embeds=embeds[season].to(device, dtype),
                    height=768,
                    width=768,
                    num_inference_steps=4,
                    guidance_scale=1.0,
                    **options,
                ).images[0]
                row = dict(group=group, scene=scene, season=season, **end(start))
                assert result.size == (768, 768)
                result.save(folder / (season + ".png"))
                meta["images"].append(row)
                (output / "timings_4090.json").write_text(json.dumps(meta, indent=2))
                print(row)
                del options


main()
