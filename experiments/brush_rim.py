"""Measure a direct-to-pyramid transition in the outer tenth of a brush footprint."""

import json
import math
import platform
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, features

from blend_figures import FIG, HERE, SCENES, decode_scene, label
from edge_alignment import HIGH, LOW, SIGMA, contour, neighbours


METHODS = ("direct", "current", "candidate")
COLORS = {"direct": "#637780", "current": "#316658", "candidate": "#ae5435"}


def read_painting(folder, name):
    return Image.frombytes(
        "RGBA", (768, 768), (folder / (name + ".rgba")).read_bytes()
    ).convert("RGB")


def structure(paintings, mask, box):
    # Detect on complete images so neither the brush mask nor the crop creates an edge.
    edges = {name: contour(art) for name, art in paintings.items()}
    near = {name: neighbours(edge, 2) > 0 for name, edge in edges.items()}
    left, top, right, bottom = box
    region = np.zeros(mask.shape, bool)
    region[top:bottom, left:right] = True
    region &= (mask > 0) & (mask < 0.1)
    common = region & (edges["summer"] > 0) & near["season"]
    distant = region & ~near["summer"] & ~near["season"]
    return dict(
        crop_xyxy=box,
        fringe_pixels=int(region.sum()),
        shared_summer_edges=int(common.sum()),
        methods={
            name: dict(
                shared_edges_retained=int((common & near[name]).sum()),
                output_edges=int(((edges[name] > 0) & region).sum()),
                edges_far_from_both_sources=int(((edges[name] > 0) & distant).sum()),
            )
            for name in METHODS
        },
    )


def bridge_profile(paintings, mask, box):
    left, top, right, bottom = box
    x = (left + right) // 2
    first = top + int(np.flatnonzero(mask[top:bottom, x] > 0)[0])
    if not (top <= first - 4 and first + 17 < bottom and mask[first - 1, x] == 0):
        raise ValueError(
            "The fixed crop no longer contains the full paper-to-brush profile."
        )
    columns = {key: np.asarray(im)[:, x].astype(float) for key, im in paintings.items()}
    rows = []
    for y in range(first - 4, first + 17):
        weight = (float(mask[y, x]) + float(mask[y + 1, x])) / 2
        reference = np.zeros(3)
        for key, coefficient in (("summer", 1 - weight), ("season", weight)):
            reference += coefficient * (columns[key][y + 1] - columns[key][y])
        errors = {
            key: float(
                np.sqrt(
                    np.mean((columns[key][y + 1] - columns[key][y] - reference) ** 2)
                )
            )
            for key in METHODS
        }
        rows.append(dict(y=y, offset=y - first, weight=float(mask[y, x]), rmse=errors))
    return dict(x=x, first_inside_y=first, pairs=rows)


def draw_figure(paintings, box, profile):
    paper, ink = "#faf7ee", "#2b4036"
    sheet = Image.new("RGB", (1180, 690), paper)
    draw = ImageDraw.Draw(sheet)
    label(draw, (24, 12), "溪桥树冠　最外圈的过渡", 34)
    label(
        draw,
        (24, 64),
        "同一笔秋染，柔和度 25%。上排取同一处 110 × 68 px 的树冠，按原像素放大三倍。",
        22,
    )
    current, candidate = (paintings[k].crop(box) for k in ("current", "candidate"))
    diff = np.max(
        np.abs(np.asarray(current, dtype=int) - np.asarray(candidate, dtype=int)),
        axis=2,
    )
    maximum = max(1, int(diff.max()))
    light, dark = np.array((246, 240, 219)), np.array((137, 54, 31))
    heat = Image.fromarray(
        np.rint(light + diff[..., None] / maximum * (dark - light)).astype(np.uint8)
    )
    for x, name, panel in (
        (26, "画室五层融合", current),
        (425, "外沿平滑过渡到直接覆盖", candidate),
        (824, "两者的最大通道差", heat),
    ):
        label(draw, (x, 111), name, 25)
        sheet.paste(panel.resize((330, 204), Image.Resampling.NEAREST), (x, 156))
    marker_x = 26 + (profile["x"] - box[0]) * 3 + 1
    for y, dy in ((152, -1), (362, 1)):
        draw.polygon(
            [(marker_x, y), (marker_x - 5, y + 6 * dy), (marker_x + 5, y + 6 * dy)],
            fill=ink,
        )
    label(draw, (26, 374), "上下标记之间为纵向取样列", 19)
    label(draw, (425, 374), "形状权重达到 0.1 后两幅画相同", 19)
    for k in range(134):
        color = tuple(np.rint(light + k / 133 * (dark - light)).astype(int).tolist())
        draw.line((852 + k, 382, 852 + k, 398), fill=color)
    label(draw, (825, 372), "0", 18)
    label(draw, (993, 372), f"{maximum} 色阶", 18)
    label(draw, (26, 417), "逐对像素的额外梯度 RMSE", 24)
    for x, method, title in (
        (516, "direct", "直接覆盖"),
        (706, "current", "画室五层"),
        (903, "candidate", "平滑过渡"),
    ):
        draw.line((x, 437, x + 33, 437), fill=COLORS[method], width=4)
        label(draw, (x + 43, 419), title, 21)
    left, top, right, bottom = 90, 469, 1125, 596
    rows = profile["pairs"]
    limit = max(1, math.ceil(max(max(row["rmse"].values()) for row in rows)))

    def xx(offset):
        return left + (offset - rows[0]["offset"]) * (right - left) / (len(rows) - 1)

    def yy(error):
        return bottom - error * (bottom - top) / limit

    for value in (0, limit / 2, limit):
        draw.line((left, yy(value), right, yy(value)), fill="#d3cdbd")
        label(draw, (left - 12, yy(value)), f"{value:g}", 17, anchor="rm")
    draw.line((xx(-1), top, xx(-1), bottom), fill="#9e9280", width=2)
    for method in METHODS:
        line = [(xx(row["offset"]), yy(row["rmse"][method])) for row in rows]
        draw.line(line, fill=COLORS[method], width=3)
        radius = {"direct": 4, "current": 3, "candidate": 2}[method]
        for x, y in line:
            draw.ellipse(
                (x - radius, y - radius, x + radius, y + radius), fill=COLORS[method]
            )
    for offset in (-4, -1, 0, 4, 8, 12, 16):
        label(draw, (xx(offset), bottom + 5), str(offset), 17, anchor="mt")
    label(
        draw,
        (26, 639),
        "横轴为像素对起点到首个有笔迹像素的纵向距离（px）。竖线处的一对像素横跨笔迹外沿。",
        20,
    )
    return sheet


def main():
    cv2.ocl.setUseOpenCL(False)
    cv2.setNumThreads(1)
    archive = json.loads((HERE / "brush_response.json").read_text(encoding="utf-8"))
    existing = {
        (r["scene"], r["size"], r["softness"], r["mode"]): r
        for r in archive
        if r["study"] == "edge"
    }
    crops = json.loads((HERE / "blend_crops.json").read_text(encoding="utf-8"))[
        "scenes"
    ]
    rows, structures = [], {}
    outer_fraction = 0.5 - math.sin(
        math.asin(0.8) / 3
    )  # h²(3−2h) = 0.1, measured inward.
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        for scene in SCENES:
            for size in (384, 768):
                decode_scene(folder, scene, size)
                output = subprocess.check_output(
                    [
                        "node",
                        str(HERE / "brush_response.mjs"),
                        temporary,
                        scene,
                        str(size),
                        "--rim",
                    ]
                )
                for row in json.loads(output):
                    stroke = row["stroke"]
                    if row["setting"] == "ablation":
                        for name, old in (
                            ("direct", "direct"),
                            ("current", "footprint"),
                        ):
                            prior = existing[scene, size, stroke["softness"], old]
                            if any(
                                row["metrics"][name][k] != prior[k]
                                for k in (
                                    "rim",
                                    "band",
                                    "whole",
                                    "rimPairs",
                                    "bandPairs",
                                    "outsideMax",
                                )
                            ):
                                raise ValueError(
                                    f"Baseline differs from the archived {scene}/{size}/{name} measurement"
                                )
                    radius = max(0.5, stroke["diameter"] * size / 2)
                    row["feather_px"] = min(
                        radius, max(0.6, radius * stroke["softness"])
                    )
                    row["outer_tenth_width_px"] = outer_fraction * row["feather_px"]
                    rows.append(row)
            box = crops[scene]["crop_xyxy"]
            paintings = {
                key: read_painting(folder, key) for key in (*METHODS, "summer")
            }
            paintings["season"] = read_painting(folder, crops[scene]["season"])
            mask = np.fromfile(folder / "rim.f32", dtype="<f4").reshape(768, 768)
            structures[scene] = structure(paintings, mask, box)
            if scene == "bridge":
                profile = bridge_profile(paintings, mask, box)
                illustration = draw_figure(paintings, box, profile)
    record = dict(
        method="Use archived full-strength strokes and the studio's native 88 px, 88% strength, "
        "55% softness brush on the same three paths. Use identical five-level reconstruction. "
        "For 0 < footprint F < 0.1, t = 10F, h = t*t*(3-2*t). Candidate RGB = summer + "
        "(1-h)*unrounded_direct_delta + h*raw_pyramid_delta. Production RGB = summer + t*raw_pyramid_delta. "
        "Quantize once on writeback. Both use the same painting outside that shape interval.",
        gradient="RGB channel RMSE per adjacent right/down pair using the average-weight gradient reference. "
        "Rim crosses zero weight. Inner fringe has both weights positive and the smaller shape footprint below 0.1. "
        "Band starts at weight strictly inside (0.05,0.95). Whole includes every pair.",
        contours=dict(
            blur_ksize=5,
            sigma=SIGMA,
            thresholds=[LOW, HIGH],
            radius_px=2,
            description="Use the archived fixed full-resolution crops at 25% softness. Count centres at "
            "0 < weight < 0.1. Shared reference = summer Canny edge within 2 px of a seasonal edge. "
            "Retained = matching output edge within 2 px. Detect and search on each whole image.",
        ),
        outer_tenth_fraction_of_feather=outer_fraction,
        environment=dict(
            python=platform.python_version(),
            node=subprocess.check_output(["node", "--version"], text=True).strip(),
            numpy=np.__version__,
            opencv=cv2.__version__,
            pillow=Image.__version__,
            webp=features.version("webp"),
        ),
        rows=rows,
        crop_contours=structures,
        bridge_profile=profile,
    )
    (HERE / "brush_rim.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    illustration.save(FIG / "brush_rim.png")


if __name__ == "__main__":
    main()
