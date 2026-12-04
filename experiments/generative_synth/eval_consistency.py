#!/usr/bin/env python3
"""
Publication-grade geometric consistency evaluation & visualization for FLUX.2-klein-4B.
Uses the exact Canny F1 protocol from experiments/edge_alignment.py plus standard
MATLAB `imshowpair`-style Green-Magenta false-color alignment overlays on tight
architectural detail crops (roof eaves, bridge railings, cabin eaves):
  - Pure neutral gray = pixel-accurate geometric alignment
  - Green / Magenta double fringe = geometric shift (Green = original, Magenta = generated)
  - Left column shows the full original image with a crisp callout box marking the zoomed detail.
"""

import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
GEN_DIR = ROOT / "experiments/generative_synth/flux2_klein_4b"
RAW_DIR = GEN_DIR / "raw"
FIG_DIR = GEN_DIR / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

SEASONS = ["spring", "summer", "autumn", "winter"]
SEASON_CN = {"spring": "春", "summer": "夏", "autumn": "秋", "winter": "冬"}
TARGET_SIZE = 768

# Exact Canny parameters matching experiments/edge_alignment.py
LOW, HIGH, SIGMA = 40, 100, 1.4
RADII = (0, 2)
BRIDGE_LANDMARKS = [(0.49, 0.67), (0.66, 0.65), (0.79, 0.74)]

# Tight detail ROIs (x0, y0, x1, y1) focused on crisp architectural edges (eaves, railings, window frames)
CROPS = {
    "bridge": {
        "label": "江南溪桥 · 桥栏与拱顶细节",
        "orig": ROOT / "web/art/bridge/summer.webp",
        "metric_box": (435, 453, 579, 535),  # exact BRIDGE_BOX from edge_alignment.py
        "detail_box": (430, 444, 574, 552),  # tight 144x108 crop on stone railing + pillar + arch
    },
    "03_courtyard": {
        "label": "03 园林古建 · 翘角飞檐细节",
        "orig": ROOT / "test_inputs/03_园林古建.jpg",
        "metric_box": (175, 290, 565, 580),
        "detail_box": (170, 290, 314, 398),  # tight 144x108 crop on left upturned tiled eave + red pillar
    },
    "07_winter_pavilion": {
        "label": "07 冬雪山亭 · 木屋屋檐与窗框细节",
        "orig": ROOT / "test_inputs/07_冬雪山亭.jpg",
        "metric_box": (235, 315, 535, 540),
        "detail_box": (235, 325, 379, 433),  # tight 144x108 crop on cabin left eave + wooden window
    },
    "06_autumn_creek": {
        "label": "06 秋林溪谷 · 岸石轮廓细节",
        "orig": ROOT / "test_inputs/06_秋林溪谷.jpg",
        "metric_box": (40, 320, 440, 620),
        "detail_box": (58, 398, 202, 506),   # tight 144x108 crop on shoreline boulder + bank edge
    },
    "04_naiwa": {
        "label": "04 奶龙 · 面部五官轮廓细节",
        "orig": ROOT / "test_inputs/04_奶蛙.png",
        "metric_box": (150, 50, 620, 720),
        "detail_box": (312, 65, 456, 173),   # tight 144x108 crop on head, eyes, and mouth
    },
    "05_monochrome_ink": {
        "label": "05 纯黑白水墨 · 峭壁松枝细节",
        "orig": ROOT / "test_inputs/05_纯黑白水墨.jpg",
        "metric_box": (320, 40, 680, 580),
        "detail_box": (470, 385, 614, 493),  # tight 144x108 crop on right cliff edge + gnarled pine
    },
}


def load_font(size: int):
    for candidate in [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ]:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                pass
    return ImageFont.load_default()


def load_square_rgb(path: Path, size: int = TARGET_SIZE) -> np.ndarray:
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


def canny_edges(rgb: np.ndarray) -> np.ndarray:
    gray = np.asarray(Image.fromarray(rgb).convert("L"))
    filtered = cv2.GaussianBlur(gray, (5, 5), SIGMA, sigmaY=SIGMA, borderType=cv2.BORDER_REFLECT_101)
    return cv2.Canny(filtered, LOW, HIGH, apertureSize=3, L2gradient=True)


def dilate_disk(edge: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return edge
    y, x = np.ogrid[-radius : radius + 1, -radius : radius + 1]
    disk = (x * x + y * y <= radius * radius).astype(np.uint8)
    return cv2.dilate(edge, disk, borderType=cv2.BORDER_CONSTANT, borderValue=0)


def edge_f1(ref_edge: np.ndarray, cand_edge: np.ndarray, mask: np.ndarray):
    res = {}
    r_tot = int(np.count_nonzero(ref_edge[mask]))
    c_tot = int(np.count_nonzero(cand_edge[mask]))
    for rad in RADII:
        hit_c = int(np.count_nonzero(((cand_edge > 0) & (dilate_disk(ref_edge, rad) > 0))[mask]))
        hit_r = int(np.count_nonzero(((ref_edge > 0) & (dilate_disk(cand_edge, rad) > 0))[mask]))
        p = hit_c / c_tot if c_tot else 0.0
        r = hit_r / r_tot if r_tot else 0.0
        f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
        res[f"{rad}px"] = {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}
    return res


def flow_displacement(orig_rgb: np.ndarray, cand_rgb: np.ndarray, box):
    g1 = cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2GRAY)
    g2 = cv2.cvtColor(cand_rgb, cv2.COLOR_RGB2GRAY)
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    flow = dis.calc(g1, g2, None)
    mag = np.hypot(flow[..., 0], flow[..., 1])
    x0, y0, x1, y1 = box
    crop_mag = mag[y0:y1, x0:x1]
    return {
        "wholeMeanPx": round(float(mag.mean()), 2),
        "wholeP90Px": round(float(np.percentile(mag, 90)), 2),
        "cropMeanPx": round(float(crop_mag.mean()), 2),
        "cropP90Px": round(float(np.percentile(crop_mag, 90)), 2),
        "cropMaxPx": round(float(crop_mag.max()), 2),
    }


def green_magenta_falsecolor(orig_crop: np.ndarray, cand_crop: np.ndarray) -> np.ndarray:
    """
    Cross-season MATLAB imshowpair(..., 'falsecolor') alignment visualization:
      - Decompose both crops into low-frequency illumination/albedo base (sigma=6) + structural detail,
        then replace the generated crop's low-frequency base with the original's base.
      - This removes large flat seasonal brightness flips (e.g. white snow <-> dark wood roof)
        so they never turn into neon green/magenta color blocks, while keeping 100% of geometric
        edge shifts (1-8 px) as razor-sharp Green/Magenta anaglyph fringes on a legible grayscale base.
      - Green channel = Original, Red+Blue (Magenta) = Luminance-aligned Generated.
      - Neutral gray = pixel-aligned; Green/Magenta double fringe = geometric displacement.
    """
    g_ref = cv2.cvtColor(orig_crop, cv2.COLOR_RGB2GRAY).astype(np.float32)
    g_mov = cv2.cvtColor(cand_crop, cv2.COLOR_RGB2GRAY).astype(np.float32)

    # Map each crop to [24, 231] for consistent structural contrast without highlight/shadow clipping
    def norm_range(g: np.ndarray) -> np.ndarray:
        lo, hi = np.percentile(g, [2, 98])
        span = max(float(hi - lo), 25.0)
        return np.clip((g - lo) / span * 207.0 + 24.0, 12.0, 243.0)

    r_ref = norm_range(g_ref)
    r_mov = norm_range(g_mov)

    # Strip low-frequency seasonal albedo/exposure flips while preserving all geometric edges (1-10 px)
    base_ref = cv2.GaussianBlur(r_ref, (0, 0), 6.0, borderType=cv2.BORDER_REFLECT_101)
    base_mov = cv2.GaussianBlur(r_mov, (0, 0), 6.0, borderType=cv2.BORDER_REFLECT_101)
    detail_ref = r_ref - base_ref
    detail_mov = r_mov - base_mov

    # Mildly amplify detail mismatch (1.15x) around the shared base so subtle 1-2px edge shifts pop cleanly
    ch_ref = np.clip(base_ref + 1.15 * detail_ref, 0.0, 255.0)
    ch_mov = np.clip(base_ref + 1.15 * detail_mov, 0.0, 255.0)
    out = np.stack([ch_mov, ch_ref, ch_mov], axis=-1)
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def build_alignment_figure(
    title: str,
    orig_full: np.ndarray,
    detail_box: tuple,
    items: list,  # list of (col_label, cand_full_rgb, subtitle)
    out_path: Path,
):
    """
    Publication layout:
      - Left block: Full original image with red callout rectangle showing exact zoomed ROI.
      - Right columns (len(items)):
          Row 1: 3x magnified tight detail crop (RGB)
          Row 2: 3x magnified Green-Magenta false-color overlay (Neutral Gray = aligned, Green/Magenta = shift)
    """
    paper = (250, 247, 239)
    ink = (34, 48, 44)
    muted = (96, 108, 104)
    box_color = (220, 48, 42)

    x0, y0, x1, y1 = detail_box
    orig_crop = orig_full[y0:y1, x0:x1]

    tile_w = 288  # 2x upscaled from 144px with crisp detail
    tile_h = int(round(tile_w * (y1 - y0) / (x1 - x0)))  # 216px
    gap = 12
    pad = 24
    header_h = 74
    col_label_h = 28
    row_gap = 28
    footer_h = 34

    full_h = tile_h * 2 + row_gap
    full_w = full_h  # square full image matches exact height of the two detail rows!

    n_cols = len(items)
    W = pad * 2 + full_w + gap * 2 + n_cols * tile_w + (n_cols - 1) * gap
    H = header_h + col_label_h + full_h + footer_h + pad

    canvas = Image.new("RGB", (W, H), paper)
    draw = ImageDraw.Draw(canvas)
    f_title = load_font(22)
    f_sub = load_font(14)
    f_col = load_font(15)
    f_small = load_font(13)

    # Header
    draw.text((pad, 14), title, font=f_title, fill=ink)
    draw.text(
        (pad, 46),
        "上排：红框处局部放大原图/生成图   ｜   下排：绿/洋红假彩色叠图（纯灰=像素重合，绿边=原图位置，洋红边=生成图偏移位置）",
        font=f_sub,
        fill=muted,
    )

    # Left: Full image with crisp red ROI callout box
    full_y = header_h + col_label_h
    draw.text((pad, header_h + 4), "原图（红框为右侧放大细节）", font=f_col, fill=ink)
    full_im = Image.fromarray(orig_full).resize((full_w, full_h), Image.Resampling.BICUBIC)
    fdraw = ImageDraw.Draw(full_im)
    sx = full_w / TARGET_SIZE
    sy = full_h / TARGET_SIZE
    rx0, ry0, rx1, ry1 = int(round(x0 * sx)), int(round(y0 * sy)), int(round(x1 * sx)), int(round(y1 * sy))
    for t in range(3):
        fdraw.rectangle((rx0 - t, ry0 - t, rx1 + t, ry1 + t), outline=box_color)
    canvas.paste(full_im, (pad, full_y))

    # Right columns
    start_x = pad + full_w + gap * 2
    for idx, (col_label, cand_full, sub_text) in enumerate(items):
        cx = start_x + idx * (tile_w + gap)
        draw.text((cx, header_h + 4), col_label, font=f_col, fill=ink)

        cand_crop = cand_full[y0:y1, x0:x1]
        rgb_tile = Image.fromarray(cand_crop).resize((tile_w, tile_h), Image.Resampling.BICUBIC)
        # Thin border matching red callout box
        rdraw = ImageDraw.Draw(rgb_tile)
        rdraw.rectangle((0, 0, tile_w - 1, tile_h - 1), outline=(185, 178, 162))
        canvas.paste(rgb_tile, (cx, full_y))

        gm = green_magenta_falsecolor(orig_crop, cand_crop)
        gm_tile = Image.fromarray(gm).resize((tile_w, tile_h), Image.Resampling.BICUBIC)
        gdraw = ImageDraw.Draw(gm_tile)
        gdraw.rectangle((0, 0, tile_w - 1, tile_h - 1), outline=(185, 178, 162))
        canvas.paste(gm_tile, (cx, full_y + tile_h + row_gap))

        if sub_text:
            draw.text((cx, full_y + tile_h + 6), sub_text, font=f_small, fill=muted)

    # Legend bar at bottom
    ly = full_y + full_h + 12
    lx = start_x
    for color, text in [
        ((128, 128, 128), "中性灰：原图与生成图重合"),
        ((50, 200, 70), "绿色镶边：仅原图边缘"),
        ((215, 65, 205), "洋红镶边：仅生成图边缘（偏移/新增）"),
    ]:
        draw.rectangle((lx, ly + 3, lx + 14, ly + 15), fill=color)
        draw.text((lx + 20, ly), text, font=f_small, fill=ink)
        lx += 245

    canvas.save(out_path)


def main():
    cv2.ocl.setUseOpenCL(False)
    existing_edges = json.loads((ROOT / "experiments/metrics_edges.json").read_text(encoding="utf-8"))
    ref_table = {}
    for row in existing_edges["rows"]:
        if row["scene"] == "bridge" and row["source"] in ("ImageGen", "baseline"):
            src_name = "ChordEdit" if row["source"] == "baseline" else "ImageGen"
            ref_table.setdefault(src_name, {})[row["season"]] = {
                "whole": {f"{k}px": round(v["f1"], 4) for k, v in row["regions"]["whole"]["scores"].items()},
                "landmarks": {f"{k}px": round(v["f1"], 4) for k, v in row["regions"]["landmarks"]["scores"].items()},
                "bridge_crop": {f"{k}px": round(v["f1"], 4) for k, v in row["regions"]["bridge_crop"]["scores"].items()},
            }

    all_metrics = {"reference_bridge": ref_table, "flux2_klein_4b": {}}

    for scene, cfg in CROPS.items():
        orig = load_square_rgb(cfg["orig"])
        ref_e = canny_edges(orig)
        whole_mask = np.ones((TARGET_SIZE, TARGET_SIZE), dtype=bool)
        mx0, my0, mx1, my1 = cfg["metric_box"]
        crop_mask = np.zeros_like(whole_mask)
        crop_mask[my0:my1, mx0:mx1] = True

        landmark_mask = None
        if scene == "bridge":
            landmark_mask = np.zeros_like(whole_mask)
            for nx, ny in BRIDGE_LANDMARKS:
                cx, cy = int(nx * TARGET_SIZE), int(ny * TARGET_SIZE)
                landmark_mask[cy - 16 : cy + 17, cx - 16 : cx + 17] = True

        scene_m = {"label": cfg["label"], "rigidBox": list(cfg["metric_box"]), "detailBox": list(cfg["detail_box"]), "seasons": {}}
        items = []
        for s in SEASONS:
            cand = load_square_rgb(RAW_DIR / f"{scene}_{s}.png")
            cand_e = canny_edges(cand)
            entry = {
                "whole": edge_f1(ref_e, cand_e, whole_mask),
                "rigidCrop": edge_f1(ref_e, cand_e, crop_mask),
                "flow": flow_displacement(orig, cand, cfg["metric_box"]),
            }
            if landmark_mask is not None:
                entry["landmarks"] = edge_f1(ref_e, cand_e, landmark_mask)
            scene_m["seasons"][s] = entry
            f1_2 = entry["rigidCrop"]["2px"]["f1"]
            items.append((f"{SEASON_CN[s]}（生成图）", cand, f"绿/洋红叠图 · 2px F1={f1_2:.2f}"))

        all_metrics["flux2_klein_4b"][scene] = scene_m
        build_alignment_figure(
            f"{cfg['label']} — FLUX.2-klein-4B 四季局部对齐检查",
            orig,
            cfg["detail_box"],
            items,
            FIG_DIR / f"consistency_{scene}.png",
        )

        # Bridge head-to-head: ImageGen Autumn vs FLUX2 Autumn vs ImageGen Winter vs FLUX2 Winter
        if scene == "bridge":
            ig_aut = load_square_rgb(ROOT / "web/art/bridge/autumn.webp")
            ig_win = load_square_rgb(ROOT / "web/art/bridge/winter.webp")
            fx_aut = load_square_rgb(RAW_DIR / "bridge_autumn.png")
            fx_win = load_square_rgb(RAW_DIR / "bridge_winter.png")
            all_metrics["reference_bridge"]["ImageGen_flow"] = {
                "autumn": flow_displacement(orig, ig_aut, cfg["metric_box"]),
                "winter": flow_displacement(orig, ig_win, cfg["metric_box"]),
            }
            cmp_items = [
                ("ImageGen 秋（画室现役）", ig_aut, f"2px F1={ref_table['ImageGen']['autumn']['bridge_crop']['2px']:.2f}"),
                ("FLUX2 秋（裸奔无配准）", fx_aut, f"2px F1={scene_m['seasons']['autumn']['rigidCrop']['2px']['f1']:.2f}"),
                ("ImageGen 冬（画室现役）", ig_win, f"2px F1={ref_table['ImageGen']['winter']['bridge_crop']['2px']:.2f}"),
                ("FLUX2 冬（裸奔无配准）", fx_win, f"2px F1={scene_m['seasons']['winter']['rigidCrop']['2px']['f1']:.2f}"),
            ]
            build_alignment_figure(
                "江南溪桥 · 桥栏细节对齐对照（ImageGen 预制 vs FLUX.2-klein-4B）",
                orig,
                cfg["detail_box"],
                cmp_items,
                FIG_DIR / "consistency_bridge_vs_base.png",
            )

    (GEN_DIR / "consistency.json").write_text(json.dumps(all_metrics, indent=2, ensure_ascii=False))
    print("Generated publication-grade Green-Magenta detail alignment figures in", FIG_DIR)


if __name__ == "__main__":
    main()
