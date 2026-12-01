"""Measure Canny contour overlap between the existing candidates and each summer scene."""

import json
import platform

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, features

from blend_figures import FIG, FONT
from material_control import resample_and_encode
from model_figures import ART, HERE, LANDMARKS, SEASONS


LOW, HIGH = 40, 100
SIGMA = 1.4
RADII = (0, 2)
BRIDGE_BOX = (435, 453, 579, 535)


def contour(image):
    gray = np.asarray(image.convert("L"))
    filtered = cv2.GaussianBlur(
        gray, (5, 5), SIGMA, sigmaY=SIGMA, borderType=cv2.BORDER_REFLECT_101
    )
    return cv2.Canny(filtered, LOW, HIGH, apertureSize=3, L2gradient=True)


def neighbours(edge, radius):
    if not radius:
        return edge
    y, x = np.ogrid[-radius : radius + 1, -radius : radius + 1]
    disk = (x * x + y * y <= radius * radius).astype(np.uint8)
    return cv2.dilate(edge, disk, borderType=cv2.BORDER_CONSTANT, borderValue=0)


def overlap(reference, candidate, regions):
    # Count centres inside each region. A match two pixels beyond the border
    # of a landmark window still refers to a real neighbouring image pixel.
    out = {}
    for name, region in regions.items():
        out[name] = dict(
            pixels=int(region.sum()),
            reference_edges=int(np.count_nonzero(reference[region])),
            candidate_edges=int(np.count_nonzero(candidate[region])),
            scores={},
        )
    for radius in RADII:
        hit_candidate = (candidate > 0) & (neighbours(reference, radius) > 0)
        hit_reference = (reference > 0) & (neighbours(candidate, radius) > 0)
        for name, region in regions.items():
            item = out[name]
            p_hits, r_hits = (
                int(hit_candidate[region].sum()),
                int(hit_reference[region].sum()),
            )
            p_total, r_total = item["candidate_edges"], item["reference_edges"]
            precision = p_hits / p_total if p_total else None
            recall = r_hits / r_total if r_total else None
            if p_total == r_total == 0:
                f1 = None
            elif not precision or not recall:
                f1 = 0.0
            else:
                f1 = 2 * precision * recall / (precision + recall)
            item["scores"][str(radius)] = dict(
                precision=precision,
                recall=recall,
                f1=f1,
                matched_candidate=p_hits,
                matched_reference=r_hits,
            )
    return out


def region_masks(scene, size):
    width, height = size
    windows = np.zeros((height, width), dtype=bool)
    for nx, ny in LANDMARKS[scene]:
        x, y = int(nx * width), int(ny * height)
        windows[y - 16 : y + 17, x - 16 : x + 17] = True
    regions = {"whole": np.ones_like(windows), "landmarks": windows}
    if scene == "bridge":
        left, top, right, bottom = BRIDGE_BOX
        detail = np.zeros_like(windows)
        detail[top:bottom, left:right] = True
        regions["bridge_crop"] = detail
    return regions


def figure(panels):
    paper, ink = "#fbf8ef", "#263b32"
    reference_color, candidate_color, both_color = (
        (40, 102, 133),
        (185, 89, 42),
        (37, 46, 43),
    )
    sheet = Image.new("RGB", (1480, 793), paper)
    draw = ImageDraw.Draw(sheet)

    def label(x, y, value, size=24, color=ink):
        draw.text((x, y), value, font=ImageFont.truetype(FONT, size), fill=color)

    label(35, 16, "同一段桥拱，哪些边线仍落在原处？", 37)
    label(
        35,
        73,
        "夏景为参考。每列取相同的 144 × 82 px 桥栏与拱顶，上排为原图裁切，下排为边缘叠图。",
        22,
    )
    left, top, right, bottom = BRIDGE_BOX
    for i, (source, name) in enumerate(
        [
            ("resize", "夏景仅缩放与压缩"),
            ("baseline", "ChordEdit 基线秋景"),
            ("ImageGen", "画室秋景"),
        ]
    ):
        image, ref_edge, edge, scores = panels[source]
        x = 35 + 486 * i
        label(x, 131, name, 27)
        sheet.paste(
            image.crop(BRIDGE_BOX).resize((432, 246), Image.Resampling.NEAREST),
            (x, 177),
        )
        ref = ref_edge[top:bottom, left:right] > 0
        other = edge[top:bottom, left:right] > 0
        overlay = np.full((*ref.shape, 3), (242, 237, 222), dtype=np.uint8)
        overlay[ref & ~other] = reference_color
        overlay[~ref & other] = candidate_color
        overlay[ref & other] = both_color
        sheet.paste(
            Image.fromarray(overlay).resize((432, 246), Image.Resampling.NEAREST),
            (x, 441),
        )
        label(
            x,
            698,
            f"框内 F1   同点 {scores['0']['f1']:.2f}     2 px 容差 {scores['2']['f1']:.2f}",
            21,
        )
    for x, name, color in [
        (35, "仅夏景边缘", reference_color),
        (326, "仅对照图边缘", candidate_color),
        (631, "同一像素重合", both_color),
    ]:
        draw.rectangle((x, 755, x + 24, 766), fill=color)
        label(x + 36, 744, name, 21)
    sheet.save(FIG / "edge_alignment_bridge.png")


def main():
    cv2.ocl.setUseOpenCL(False)
    cv2.setNumThreads(1)
    runs = {}
    for record in sorted((HERE / "chordedit_runs").glob("*/*/*/generation.json")):
        scene = record.parent.name
        runs.setdefault(scene, []).append((record.parents[2].name, record.parent))
    rows, panels = [], {}
    for scene in LANDMARKS:
        with Image.open(ART / scene / "summer.webp") as source:
            summer = source.convert("RGB")
        reference = contour(summer)
        regions = region_masks(scene, summer.size)

        def measure(kind, season, image):
            if image.size != summer.size:
                raise ValueError(
                    f"{scene}/{season} is not on the original artwork grid"
                )
            edges = contour(image)
            result = overlap(reference, edges, regions)
            rows.append(dict(scene=scene, season=season, source=kind, regions=result))
            if scene == "bridge" and (kind, season) in {
                ("resize", "summer"),
                ("baseline", "autumn"),
                ("ImageGen", "autumn"),
            }:
                panels[kind] = (
                    image.copy(),
                    reference,
                    edges,
                    result["bridge_crop"]["scores"],
                )

        for season in SEASONS:
            with Image.open(ART / scene / f"{season}.webp") as source:
                native = source.convert("RGB")
            measure("resize", season, resample_and_encode(native))
            if season == "summer":
                continue
            measure("ImageGen", season, native)
            for config, folder in runs[scene]:
                with Image.open(folder / f"{season}.webp") as source:
                    measure(config, season, source.convert("RGB"))
    record = dict(
        grid_px=768,
        gray="Pillow L from RGB",
        blur_ksize=5,
        sigma_px=SIGMA,
        border="reflect101",
        canny_low=LOW,
        canny_high=HIGH,
        sobel_ksize=3,
        l2gradient=True,
        tolerance_euclidean_px=list(RADII),
        landmark_window_px=33,
        landmarks_normalized=LANDMARKS,
        bridge_crop_xyxy=BRIDGE_BOX,
        python=platform.python_version(),
        opencv=cv2.__version__,
        numpy=np.__version__,
        pillow=Image.__version__,
        webp=features.version("webp"),
        rows=rows,
    )
    (HERE / "metrics_edges.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    figure(panels)


if __name__ == "__main__":
    main()
