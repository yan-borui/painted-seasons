"""Run the JS benchmark with Pillow decoding and assemble publication figures."""

import argparse
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

HERE = Path(__file__).resolve().parent
ART = HERE.parent / "web/art"
FIG = HERE / "figures"
FONT = os.environ.get("CJK_FONT", "C:/Windows/Fonts/msyh.ttc")
SCENES = {
    "bridge": ("江南溪桥 · 树冠", (453, 292)),
    "temple": ("山间古寺 · 飞檐", (553, 359)),
    "pavilion": ("湖畔小亭 · 水岸", (306, 550)),
}


def label(draw, xy, msg, size=22, *, fill="#273e35", anchor=None):
    draw.text(xy, msg, font=ImageFont.truetype(FONT, size), fill=fill, anchor=anchor)


def brush_layer_figure(rows, crop, output):
    """Show equivalent locations in the native single and four-panel downloads."""
    sheet = Image.new("RGB", (1350, 537), "#f8f5ec")
    draw = ImageDraw.Draw(sheet)
    label(draw, (20, 12), "同一处秋冬叠色，最后一笔刷夏荫或用橡皮", 32)
    headings = ("单幅画笺", "四联 · 春生", "四联 · 夏荫", "四联 · 秋染", "四联 · 冬雪")
    columns = (152, 420, 650, 880, 1110)
    for x, heading in zip(columns, headings):
        label(draw, (x + 102, 75), heading, 24, anchor="mt")
    for y, tool, title in ((117, "summer", "刷夏荫"), (293, "eraser", "用橡皮")):
        label(draw, (20, y + 64), title, 26)
        for x, panel in zip(columns, rows[tool]):
            bounds = tuple(v * panel.width // 768 for v in crop)
            detail = panel.crop(bounds).resize((204, 153), Image.Resampling.NEAREST)
            sheet.paste(detail, (x, y))
    label(
        draw,
        (20, 475),
        "溪桥树冠的同一位置。三笔的浓度均为 50%，笔径 88 px，边缘柔和度 55%。",
        22,
    )
    sheet.save(output)


def measure_band(folder, season, crop):
    """Compare paired RGB gradient errors for edges entirely inside each rectangle."""
    size = 768
    mask = memoryview((folder / "mask.f32").read_bytes()).cast("f")
    summer, target, direct, five = (
        (folder / name).read_bytes()
        for name in ("summer.rgba", season + ".rgba", "render0.rgba", "render5.rgba")
    )

    def inside(rect):
        left, top, right, bottom = rect
        pairs = lower = higher = 0
        direct_sum = five_sum = 0.0
        for y in range(top, bottom):
            for x in range(left, right):
                p = y * size + x
                if not 0.05 < mask[p] < 0.95:
                    continue
                for dx, dy in ((1, 0), (0, 1)):
                    if x + dx >= right or y + dy >= bottom:
                        continue
                    q = p + dx + dy * size
                    w = (mask[p] + mask[q]) / 2
                    direct_error = five_error = 0.0
                    for channel in range(3):
                        i, j = 4 * p + channel, 4 * q + channel
                        ref = (1 - w) * (summer[j] - summer[i]) + w * (
                            target[j] - target[i]
                        )
                        direct_error += (direct[j] - direct[i] - ref) ** 2
                        five_error += (five[j] - five[i] - ref) ** 2
                    pairs += 1
                    direct_sum += direct_error
                    five_sum += five_error
                    lower += five_error < direct_error - 1e-9
                    higher += five_error > direct_error + 1e-9
        return {
            "pairs": pairs,
            "direct_rmse": math.sqrt(direct_sum / (3 * pairs)),
            "five_rmse": math.sqrt(five_sum / (3 * pairs)),
            "five_lower": lower,
            "tied": pairs - lower - higher,
            "five_higher": higher,
        }

    return {
        "season": season,
        "crop_xyxy": list(crop),
        "crop": inside(crop),
        "whole_band": inside((0, 0, size, size)),
    }


def comparison(folder, scene, season):
    title, (cx, cy) = SCENES[scene]
    box = (cx - 55, cy - 34, cx + 55, cy + 34)
    measured = measure_band(folder, season, box)
    names = ["summer.rgba", "mask.gray", "render0.rgba", "render5.rgba"]
    sheet = Image.new("RGB", (1400, 690), "#f8f5ec")
    draw = ImageDraw.Draw(sheet)
    label(draw, (18, 10), title + "    柔和度 25%", 32)
    for i, (name, caption) in enumerate(
        zip(names, ["夏景原图", "笔迹权重", "直接覆盖", "五层金字塔"])
    ):
        img = Image.frombytes(
            "L" if i == 1 else "RGBA", (768, 768), (folder / name).read_bytes()
        )
        x = 12 + i * 348
        label(draw, (x, 62), caption)
        sheet.paste(img.resize((330, 330), Image.Resampling.LANCZOS), (x, 100))
        draw.rectangle(
            [
                x + box[0] * 330 / 768,
                100 + box[1] * 330 / 768,
                x + box[2] * 330 / 768,
                100 + box[3] * 330 / 768,
            ],
            outline="#b24f32",
            width=2,
        )
        sheet.paste(
            img.crop(box).resize((330, 204), Image.Resampling.NEAREST), (x, 446)
        )
    band = measured["crop"]
    label(
        draw,
        (12, 654),
        f"框内 110 × 68 px，放大 3 倍　　笔缘相邻像素对 {band['pairs']:,}　　"
        f"框内额外梯度 RMSE　直接 {band['direct_rmse']:.2f}　五层 {band['five_rmse']:.2f}",
        18,
    )
    sheet.save(FIG / f"ablation_{scene}.png")
    return measured


def decomposition(folder, stroke):
    size = 768
    cx, cy = SCENES["bridge"][1]
    box = (cx - 55, cy - 34, cx + 55, cy + 34)
    sheet = Image.new("RGB", (1280, 918), "#f8f5ec")
    draw = ImageDraw.Draw(sheet)
    label(draw, (18, 7), "江南溪桥　从粗到细重建一笔秋色", 34)
    label(draw, (18, 58), "原始素材", 22, fill="#54685d")
    for row, (name, title) in enumerate(
        (("summer", "夏景分解"), ("autumn", "秋景分解"))
    ):
        y = 99 + row * 153
        label(draw, (18, y), title, 24)
        original = Image.frombytes(
            "RGBA", (size, size), (folder / (name + ".rgba")).read_bytes()
        )
        locator = original.convert("RGB").resize((107, 107), Image.Resampling.LANCZOS)
        marker = [round(v * 107 / size) for v in box]
        ImageDraw.Draw(locator).rectangle(marker, outline="#913b26", width=2)
        sheet.paste(locator, (23, y + 37))
    label(draw, (18, 440), "笔迹权重", 25)
    label(draw, (18, 480), "黑 0　白 1", 22, fill="#54685d")
    draw.line((18, 558, 1255, 558), fill="#cfc9b9", width=2)
    label(draw, (18, 594), "累计季色差", 25)
    label(draw, (18, 633), "中灰为零", 22, fill="#54685d")
    label(draw, (18, 730), "加回夏景", 25)
    label(draw, (18, 769), "树冠局部", 22, fill="#54685d")
    reference = Image.frombytes(
        "RGBA", (size, size), (folder / "render5.rgba").read_bytes()
    )
    final_crop = reference.crop(box).convert("RGB")
    stages = []
    for col, k in enumerate(range(4, -1, -1)):
        n = size >> k
        x = 183 + col * 215
        label(draw, (x + 99, 59), f"{n} px", 25, anchor="mt")
        for row, key in enumerate(("summer", "autumn", "mask")):
            mode = "L" if key == "mask" else "RGB"
            native = Image.frombytes(
                mode, (n, n), (folder / f"{key}{k}.raw").read_bytes()
            )
            sheet.paste(
                native.resize((145, 145), Image.Resampling.BILINEAR),
                (x + 27, 99 + row * 153),
            )
        delta = Image.frombytes(
            "RGB", (size, size), (folder / f"delta{k}.rgb").read_bytes()
        ).crop(box)
        stage = Image.frombytes(
            "RGBA", (size, size), (folder / f"stage{k}.rgba").read_bytes()
        )
        crop = stage.crop(box).convert("RGB")
        sheet.paste(delta.resize((198, 122), Image.Resampling.NEAREST), (x, 571))
        sheet.paste(crop.resize((198, 122), Image.Resampling.NEAREST), (x, 706))
        diff = ImageChops.difference(crop, final_crop)
        rmse = math.sqrt(
            sum(ImageStat.Stat(diff).sum2) / (3 * crop.width * crop.height)
        )
        stages.append(
            {
                "native_side_px": n,
                "crop_rgb_rmse_to_final": rmse,
                "figure_panel_xywh": [x, 706, 198, 122],
            }
        )
    label(
        draw,
        (18, 841),
        "上两行的 48 px 列为低通底图，其余四列将带通残差放大 3 倍，中灰为零。",
        24,
    )
    label(
        draw,
        (18, 877),
        "下两行同取红框内 110 × 68 px。先看原幅度的季色差，再看按笔形收边、加回夏景的样子。",
        24,
    )
    record = {
        "scene": "bridge",
        "size_px": size,
        "stroke": stroke,
        "crop_xyxy_half_open": box,
        "method": "Capture each cumulative residual from one five-level blend. Expand to the original grid "
        "using the studio's interpolation, apply the original support and footprint gate, add to "
        "summer and quantize to 8-bit RGBA. Each RMSE compares all RGB channels in the same crop "
        "with the full five-level output. The raw-add comparison omits support and edge gating.",
        "display": "The coarsest source tiles use original RGB. Finer source residuals use 128 + 3 * residual. "
        "Cumulative residual crops use 128 + residual. Only these visualizations are biased; "
        "the numerical reconstruction uses unshifted floats.",
        "stages_coarse_to_fine": stages,
        **json.loads((folder / "reconstruction.json").read_text(encoding="utf-8")),
    }
    if (
        record["final_stage_vs_full_blend_changed_rgba_pixels"]
        or record["final_stage_vs_scene_renderer_changed_rgba_pixels"]
    ):
        raise ValueError(
            "Illustrated final pixels differ from the full blend or the studio renderer"
        )
    sheet.save(FIG / "pyramid_decomposition_bridge.png")
    (HERE / "blend_reconstruction.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )


def decode_scene(folder, scene, size):
    for src in (ART / scene).glob("*.webp"):
        with Image.open(src) as im:
            pixels = im.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
            (folder / (src.stem + ".rgba")).write_bytes(pixels.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--crops",
        action="store_true",
        help="Draw the three native-size comparisons and measure their crops without timing.",
    )
    mode.add_argument(
        "--decomposition",
        action="store_true",
        help="Reconstruct the five stages of the bridge stroke without rerunning the timing sweep.",
    )
    args = parser.parse_args()
    FIG.mkdir(exist_ok=True)
    rows = []
    crops = {}
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        if args.decomposition:
            decode_scene(folder, "bridge", 768)
            command = [
                "node",
                str(HERE / "run_blend_ablation.mjs"),
                temp,
                "bridge",
                "768",
                "--decomposition",
            ]
            row = json.loads(subprocess.check_output(command))[0]
            decomposition(folder, row["stroke"])
            return
        for scene in SCENES:
            for size in [768] if args.crops else [384, 768]:
                decode_scene(folder, scene, size)
                command = [
                    "node",
                    str(HERE / "run_blend_ablation.mjs"),
                    temp,
                    scene,
                    str(size),
                ]
                if args.crops:
                    command.append("--crops")
                scene_rows = json.loads(subprocess.check_output(command))
                rows.extend(scene_rows)
                if size == 768:
                    crops[scene] = comparison(
                        folder, scene, scene_rows[0]["stroke"]["season"]
                    )
                    if scene == "bridge" and not args.crops:
                        figure_row = next(
                            r
                            for r in scene_rows
                            if r["levels"] == 5 and r["softness"] == 0.25
                        )
                        decomposition(folder, figure_row["stroke"])
    record = {
        "size_px": 768,
        "diameter_fraction": 0.18,
        "strength": 1,
        "softness": 0.25,
        "crop_selection": "Fixed from the summer artwork and stroke geometry. Half-open original pixel coordinates.",
        "band": "Right and down pairs with both endpoints in the specified rectangle and first weight strictly between 0.05 and 0.95. Use original floating-point weights.",
        "comparison": "RMSE per RGB channel. Lower, tied and higher compare the three-channel sum of squared residuals per pair, with ties within 1e-9 squared code values.",
        "scenes": crops,
    }
    (HERE / "blend_crops.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    if args.crops:
        return
    (HERE / "metrics_blend.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "|场景|边长|层数（0 为直接覆盖）|柔和度|中位 ms|P95 ms|边界 RMSE|外区最大误差|",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            "|{scene}|{size}|{levels}|{softness}|{median:.2f}|{p95:.2f}|{boundaryRMSE:.2f}|{outsideMax}|".format(
                **r
            )
        )
    (HERE / "blend_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
