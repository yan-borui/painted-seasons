#!/usr/bin/env python3
"""
Local AI studio server for 画中四时 (Painted Seasons).

Serves the static web studio (`web/`) AND provides an optional local AI synthesis API
powered by `black-forest-labs/FLUX.2-klein-4B` + Training-Free Masked Rectified-Flow
Latent Trajectory Anchoring (zero extra VRAM, automatic SegFormer/alpha/edge lock).

Usage:
  .venv/bin/python tools/studio_ai_server.py
  .venv/bin/python tools/studio_ai_server.py --port 8765 --no-browser
"""

import argparse
import base64
import gc
import io
import json
import os
import threading
import time
import uuid
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"
TARGET_SIZE = 768
SEASONS = ("spring", "summer", "autumn", "winter")
SEASON_CN = {"spring": "春景", "summer": "夏景", "autumn": "秋景", "winter": "冬景"}

MODELSCOPE_DEFAULT = Path.home() / ".cache/modelscope/hub/models/black-forest-labs/FLUX.2-klein-4B"
HF_REPO_ID = "black-forest-labs/FLUX.2-klein-4B"
SEGFORMER_ID = "nvidia/segformer-b0-finetuned-ade-512-512"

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

RIGID_ADE_IDS = {0, 1, 2, 8, 12, 14, 25, 32, 42, 53, 61, 84, 93, 132}


def resolve_model_source(cli_model: str | None = None) -> tuple[str, bool]:
    """Return (model_path_or_id, is_local_cache_found)."""
    candidate = cli_model or os.environ.get("FLUX2_KLEIN_MODEL")
    if candidate:
        p = Path(candidate).expanduser()
        return str(p if p.exists() else candidate), p.exists()
    if MODELSCOPE_DEFAULT.is_dir():
        return str(MODELSCOPE_DEFAULT), True
    hf_cache = Path.home() / ".cache/huggingface/hub/models--black-forest-labs--FLUX.2-klein-4B"
    return HF_REPO_ID, hf_cache.is_dir()


def decode_uploaded_image(data_url: str, size: int = TARGET_SIZE) -> tuple[Image.Image, np.ndarray, np.ndarray | None]:
    """Decode base64 data URL into square RGB PIL, uint8 numpy RGB, and optional float32 alpha mask."""
    if "," in data_url:
        _, b64 = data_url.split(",", 1)
    else:
        b64 = data_url
    raw_bytes = base64.b64decode(b64)
    im = Image.open(io.BytesIO(raw_bytes))
    has_alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
    rgba = im.convert("RGBA")
    w, h = rgba.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    rgba = rgba.crop((left, top, left + side, top + side))
    if side != size:
        rgba = rgba.resize((size, size), Image.Resampling.BICUBIC)

    alpha = None
    if has_alpha:
        a = np.asarray(rgba, dtype=np.float32)[..., 3] / 255.0
        if float((a < 0.05).mean()) >= 0.05:
            alpha = a

    bg = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    rgb_pil = Image.alpha_composite(bg, rgba).convert("RGB")
    rgb_np = np.asarray(rgb_pil, dtype=np.uint8)
    return rgb_pil, rgb_np, alpha


def encode_png_data_url(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def build_auto_lock_schedule(
    orig_rgb: np.ndarray,
    alpha: np.ndarray | None,
    seg_map: np.ndarray | None,
    target_season: str,
) -> list[np.ndarray]:
    """Build 4 per-step latent trajectory lock masks in [0, 1]."""
    H, W = orig_rgb.shape[:2]

    if alpha is not None:
        bg_mask = cv2.GaussianBlur(np.clip((0.15 - alpha) / 0.15, 0.0, 1.0).astype(np.float32), (9, 9), 2.0)
        fg_mask = cv2.GaussianBlur(np.clip((alpha - 0.5) / 0.5, 0.0, 1.0).astype(np.float32), (9, 9), 2.0)
        return [
            np.clip(1.0 * bg_mask + 0.85 * fg_mask, 0.0, 1.0),
            np.clip(1.0 * bg_mask + 0.75 * fg_mask, 0.0, 1.0),
            np.clip(1.0 * bg_mask + 0.55 * fg_mask, 0.0, 1.0),
            np.clip(1.0 * bg_mask + 0.00 * fg_mask, 0.0, 1.0),
        ]

    if seg_map is not None:
        rigid = np.isin(seg_map, list(RIGID_ADE_IDS)).astype(np.float32)
        sky = (seg_map == 2).astype(np.float32)
    else:
        rigid = np.zeros((H, W), dtype=np.float32)
        sky = np.zeros((H, W), dtype=np.float32)

    if target_season != "winter":
        hsv = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2HSV).astype(np.float32)
        lum = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
        snow = ((lum > 188.0) & (hsv[..., 1] < 48.0)).astype(np.float32)
        snow_non_sky = cv2.dilate(snow * (1.0 - sky), np.ones((15, 15), np.uint8))
        rigid = np.clip(rigid - snow_non_sky, 0.0, 1.0)
    else:
        non_sky_rigid = rigid * (1.0 - sky)
        shifted_down = np.zeros_like(non_sky_rigid)
        shifted_down[10:, :] = non_sky_rigid[:-10, :]
        rigid = np.clip(np.maximum(sky, non_sky_rigid * shifted_down), 0.0, 1.0)

    rigid_soft = cv2.GaussianBlur(rigid, (15, 15), 4.0)

    gray = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    mag = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
    p95 = max(float(np.percentile(mag, 95)), 0.05)
    edge_density = cv2.GaussianBlur(np.clip(mag / p95, 0.0, 1.0), (21, 21), 6.0)
    edge_density = np.clip(edge_density * 1.4, 0.0, 1.0)

    return [
        np.clip(np.maximum(0.95 * rigid_soft, 0.40 * edge_density), 0.0, 1.0),
        np.clip(np.maximum(0.90 * rigid_soft, 0.25 * edge_density), 0.0, 1.0),
        np.clip(np.maximum(0.80 * rigid_soft, 0.10 * edge_density), 0.0, 1.0),
        np.zeros((H, W), dtype=np.float32),
    ]


class SynthesisEngine:
    """Lazy-loaded two-phase FLUX.2-klein-4B engine with Latent Trajectory Anchoring."""

    def __init__(self, model_source: str, model_found: bool):
        self.model_source = model_source
        self.model_found = model_found
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.pipe = None
        self.cached_embeds = None
        self.device_str = "cpu"
        self.loading = False
        self.busy = False
        self._detect_device()

    def _detect_device(self):
        try:
            import torch
            if torch.cuda.is_available():
                self.device_str = "cuda"
            elif torch.backends.mps.is_available():
                self.device_str = "mps"
            else:
                self.device_str = "cpu"
        except Exception:
            self.device_str = "cpu"

    def health(self) -> dict:
        return {
            "ok": True,
            "model": "FLUX.2-klein-4B + Latent 轨迹锚定",
            "modelSource": self.model_source,
            "modelCached": self.model_found,
            "device": self.device_str,
            "ready": self.pipe is not None,
            "loading": self.loading,
            "busy": self.busy,
        }

    def _ensure_loaded(self, job: dict):
        if self.pipe is not None and self.cached_embeds is not None:
            return
        import torch
        from diffusers import Flux2KleinPipeline

        self.loading = True
        try:
            device = torch.device(self.device_str)
            dtype = torch.bfloat16 if self.device_str in ("cuda", "mps") else torch.float32

            job["stage"] = "loading_prompts"
            job["message"] = "首次启动：正在预编码四季提示词（完成后将释放文本编码器内存）…"
            job["progress"] = 0.04
            enc_pipe = Flux2KleinPipeline.from_pretrained(
                self.model_source, transformer=None, vae=None, torch_dtype=dtype
            )
            enc_pipe.to(device)
            embeds = {}
            with torch.no_grad():
                for s in SEASONS:
                    emb, _ = enc_pipe.encode_prompt(prompt=PROMPTS[s], device=device)
                    embeds[s] = emb.detach().cpu()
            del enc_pipe
            if self.device_str == "mps":
                torch.mps.synchronize()
                torch.mps.empty_cache()
            elif self.device_str == "cuda":
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
            gc.collect()
            self.cached_embeds = embeds

            job["stage"] = "loading_model"
            job["message"] = f"首次启动：正在将 FLUX.2-klein-4B 载入 {self.device_str.upper()}…"
            job["progress"] = 0.10
            pipe = Flux2KleinPipeline.from_pretrained(
                self.model_source, text_encoder=None, tokenizer=None, torch_dtype=dtype
            )
            pipe.to(device)
            self.pipe = pipe
            self.model_found = True
        finally:
            self.loading = False

    def _compute_seg_map(self, orig_pil: Image.Image) -> np.ndarray | None:
        try:
            import torch
            import torch.nn.functional as F
            from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor

            proc = SegformerImageProcessor.from_pretrained(SEGFORMER_ID)
            model = SegformerForSemanticSegmentation.from_pretrained(SEGFORMER_ID).eval()
            with torch.no_grad():
                inp = proc(images=orig_pil, return_tensors="pt")
                logits = model(**inp).logits
                seg = (
                    F.interpolate(logits, size=(TARGET_SIZE, TARGET_SIZE), mode="bilinear", align_corners=False)
                    .argmax(1)[0]
                    .numpy()
                )
            del model, proc
            gc.collect()
            return seg
        except Exception as exc:
            print(f"[studio_ai_server] SegFormer skipped ({exc}); falling back to edge-skeleton lock.", flush=True)
            return None

    def start_job(self, data_url: str, geo_lock: bool = True, seed: int = 42) -> str:
        job_id = uuid.uuid4().hex[:12]
        job = {
            "jobId": job_id,
            "status": "queued",
            "stage": "queued",
            "message": "任务已提交，正在排队等待推理引擎…",
            "progress": 0.01,
            "completedSeasons": 0,
            "totalSeasons": 4,
            "currentSeason": None,
            "startedAt": time.time(),
            "elapsedSec": 0.0,
            "images": None,
            "error": None,
            "cancelled": False,
        }
        self.jobs[job_id] = job
        t = threading.Thread(target=self._run_job, args=(job, data_url, geo_lock, seed), daemon=True)
        t.start()
        return job_id

    def get_job(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        if not job:
            return None
        out = dict(job)
        if out["status"] in ("queued", "running"):
            out["elapsedSec"] = round(time.time() - out["startedAt"], 1)
        out.pop("startedAt", None)
        out.pop("cancelled", None)
        return out

    def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False
        job["cancelled"] = True
        if job["status"] == "queued":
            job["status"] = "cancelled"
            job["message"] = "已取消生成。"
        return True

    def _run_job(self, job: dict, data_url: str, geo_lock: bool, seed: int):
        with self.lock:
            if job["cancelled"]:
                job["status"] = "cancelled"
                job["message"] = "已取消生成。"
                return
            self.busy = True
            job["status"] = "running"
            try:
                import torch
                import torch.nn.functional as F

                job["stage"] = "preprocess"
                job["message"] = "正在裁切 768×768 方形画心并分析刚性建筑/前景掩码…"
                job["progress"] = 0.03
                orig_pil, orig_rgb, alpha = decode_uploaded_image(data_url, TARGET_SIZE)

                seg_map = None
                if geo_lock and alpha is None:
                    seg_map = self._compute_seg_map(orig_pil)
                if job["cancelled"]:
                    job["status"] = "cancelled"
                    job["message"] = "已取消生成。"
                    return

                self._ensure_loaded(job)
                if job["cancelled"]:
                    job["status"] = "cancelled"
                    job["message"] = "已取消生成。"
                    return

                device = torch.device(self.device_str)
                dtype = torch.bfloat16 if self.device_str in ("cuda", "mps") else torch.float32
                pipe = self.pipe

                preproc = pipe.image_processor.preprocess(
                    orig_pil, height=TARGET_SIZE, width=TARGET_SIZE, resize_mode="crop"
                )
                with torch.no_grad():
                    gen_init = torch.Generator(device="cpu").manual_seed(seed)
                    z0_4d = pipe._encode_vae_image(preproc.to(device=device, dtype=dtype), generator=gen_init)
                    z0_packed = pipe._pack_latents(z0_4d)

                def mask_to_tokens(m_hw: np.ndarray) -> torch.Tensor:
                    t = torch.from_numpy(m_hw).unsqueeze(0).unsqueeze(0).float()
                    pooled = F.avg_pool2d(t, kernel_size=16, stride=16)
                    return pooled.reshape(1, 1, -1).permute(0, 2, 1).to(device=device, dtype=dtype)

                out_urls = {}
                for idx, season in enumerate(SEASONS):
                    if job["cancelled"]:
                        job["status"] = "cancelled"
                        job["message"] = "已取消生成。"
                        return
                    job["stage"] = f"season_{season}"
                    job["currentSeason"] = season
                    base_prog = 0.12 + idx * 0.21
                    job["progress"] = round(base_prog, 3)
                    job["message"] = f"正在生成{SEASON_CN[season]}（{idx + 1}/4）· 步骤 1/4…"

                    eps_gen = torch.Generator(device="cpu").manual_seed(seed)
                    eps_4d = torch.randn(z0_4d.shape, generator=eps_gen, device="cpu", dtype=dtype).to(device)
                    eps_packed = pipe._pack_latents(eps_4d)

                    if geo_lock:
                        step_masks = build_auto_lock_schedule(orig_rgb, alpha, seg_map, season)
                        mask_tokens = [mask_to_tokens(m) for m in step_masks]
                    else:
                        mask_tokens = None

                    def make_cb(z0_p, eps_p, m_toks, s_idx, s_name, b_prog):
                        def on_step_end(p, step_i, timestep, kwargs):
                            if job["cancelled"]:
                                p._interrupt = True
                                return kwargs
                            if m_toks is not None:
                                w = m_toks[step_i]
                                if float(w.max().item()) > 0.0:
                                    sigma_next = float(p.scheduler.sigmas[step_i + 1].item())
                                    z_orig_next = (1.0 - sigma_next) * z0_p + sigma_next * eps_p
                                    kwargs["latents"] = w * z_orig_next + (1.0 - w) * kwargs["latents"]
                            step_frac = (step_i + 1) / 4.0
                            job["progress"] = round(min(0.96, b_prog + step_frac * 0.20), 3)
                            job["message"] = f"正在生成{SEASON_CN[s_name]}（{s_idx + 1}/4）· 步骤 {step_i + 1}/4…"
                            return kwargs

                        return on_step_end

                    res = pipe(
                        image=[orig_pil],
                        prompt_embeds=self.cached_embeds[season].to(device=device, dtype=dtype),
                        height=TARGET_SIZE,
                        width=TARGET_SIZE,
                        num_inference_steps=4,
                        guidance_scale=1.0,
                        latents=eps_4d,
                        callback_on_step_end=make_cb(z0_packed, eps_packed, mask_tokens, idx, season, base_prog),
                        callback_on_step_end_tensor_inputs=["latents"],
                    ).images[0]

                    if job["cancelled"]:
                        job["status"] = "cancelled"
                        job["message"] = "已取消生成。"
                        return

                    if self.device_str == "mps":
                        torch.mps.synchronize()
                        torch.mps.empty_cache()
                    elif self.device_str == "cuda":
                        torch.cuda.synchronize()
                        torch.cuda.empty_cache()

                    out_urls[season] = encode_png_data_url(res)
                    job["completedSeasons"] = idx + 1

                job["images"] = out_urls
                job["progress"] = 1.0
                job["elapsedSec"] = round(time.time() - job["startedAt"], 1)
                job["status"] = "done"
                job["stage"] = "done"
                job["message"] = f"AI 四季底图合成完成（共 {job['elapsedSec']} s）。"
            except Exception as exc:
                job["status"] = "error"
                job["stage"] = "error"
                job["error"] = str(exc)
                job["elapsedSec"] = round(time.time() - job["startedAt"], 1)
                job["message"] = f"AI 合成失败：{exc}"
                print(f"[studio_ai_server] Job {job['jobId']} failed: {exc}", flush=True)
            finally:
                self.busy = False


def make_handler(engine: SynthesisEngine):
    class StudioAIHandler(SimpleHTTPRequestHandler):
        extensions_map = {
            **SimpleHTTPRequestHandler.extensions_map,
            ".js": "text/javascript",
            ".mjs": "text/javascript",
        }

        def log_request(self, code="-", size="-"):
            pass

        def _send_json(self, payload: dict, status: int = HTTPStatus.OK):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/api/health":
                return self._send_json(engine.health())
            if self.path.startswith("/api/jobs/"):
                job_id = self.path.split("/api/jobs/", 1)[1].split("?", 1)[0].strip("/")
                job = engine.get_job(job_id)
                if job is None:
                    return self._send_json({"error": "job not found"}, HTTPStatus.NOT_FOUND)
                return self._send_json(job)
            return super().do_GET()

        def do_POST(self):
            if self.path == "/api/synthesize":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length)
                    payload = json.loads(raw.decode("utf-8"))
                    data_url = payload.get("image")
                    if not data_url:
                        return self._send_json({"error": "missing image field"}, HTTPStatus.BAD_REQUEST)
                    geo_lock = bool(payload.get("geoLock", True))
                    seed = int(payload.get("seed", 42))
                    job_id = engine.start_job(data_url, geo_lock=geo_lock, seed=seed)
                    return self._send_json({"jobId": job_id}, HTTPStatus.ACCEPTED)
                except Exception as exc:
                    return self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

            if self.path.startswith("/api/jobs/") and self.path.endswith("/cancel"):
                job_id = self.path[len("/api/jobs/") : -len("/cancel")].strip("/")
                ok = engine.cancel_job(job_id)
                return self._send_json({"ok": ok}, HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND)

            return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return partial(StudioAIHandler, directory=str(WEB_DIR))


def main():
    parser = argparse.ArgumentParser(description="画中四时本地 AI 画室服务器（FLUX.2-klein-4B + Latent 轨迹锚定）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model", default=None, help="FLUX.2-klein-4B 本地目录或 HuggingFace 仓库名")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    if not (WEB_DIR / "index.html").is_file():
        raise SystemExit("未找到 web/index.html，请在仓库根目录运行。")

    model_source, found = resolve_model_source(args.model)
    engine = SynthesisEngine(model_source, found)
    handler = make_handler(engine)

    with ThreadingHTTPServer((args.host, args.port), handler) as server:
        url = f"http://{args.host}:{server.server_port}/"
        print(f"画中四时（AI 增强画室） {url}", flush=True)
        print(f"设备：{engine.device_str} ｜ 模型：{model_source}（{'本地已缓存' if found else '首次请求将自动下载'}）", flush=True)
        print("前端极速模式（v2）与 AI 精细模式（FLUX.2-klein-4B + 几何锚定）均可切换。按 Ctrl+C 结束。", flush=True)
        if not args.no_browser:
            threading.Thread(target=webbrowser.open_new_tab, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
