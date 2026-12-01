"""Compare three and five pyramid levels on identical brush strokes and fully covered pixels."""

import argparse
import json
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, features

from blend_figures import HERE, SCENES, decode_scene, label


LEVELS = {"direct": 0, "three": 3, "five": 5}
WIDTHS = (4, 16, 88, 240)


def check_archive(row, archive):
    largest_delta = 0.0
    for name, levels in LEVELS.items():
        old = archive[row["scene"], row["size"], row["stroke"]["softness"], levels]
        current = row["methods"][name]
        delta = abs(old["boundaryRMSE"] - current["band"])
        if (
            old["stroke"] != row["stroke"]
            or old["samples"] != current["bandPairs"] * 3
            or old["outsideMax"] != current["outsideMax"]
            or delta > 1e-10
        ):
            raise ValueError(
                f"Stroke, support or boundary measurement differs from the archive: {old['scene']}/{levels}"
            )
        if (
            len(old["ms"]) != 10
            or statistics.median(old["ms"]) != old["median"]
            or max(old["ms"]) != old["p95"]
        ):
            raise ValueError("Archived timing summaries differ from their ten samples")
        current["archived_median_ms"] = old["median"]
        current["archived_p95_ms"] = old["p95"]
        largest_delta = max(largest_delta, delta)
    return largest_delta


def brush_figure(folder, rows):
    widths = {
        round(row["stroke"]["diameter"] * 768): row
        for row in rows
        if row["kind"] == "width"
    }
    x, y = (round(v * 768) for v in widths[4]["stroke"]["points"][1])
    box = (x - 40, y - 22, x + 40, y + 22)
    paper, ink = "#faf7ee", "#28473a"
    sheet = Image.new("RGB", (1220, 666), paper)
    draw = ImageDraw.Draw(sheet)
    label(draw, (24, 15), "同一处树冠，细笔和宽笔留下的秋色", 36)
    label(
        draw,
        (24, 72),
        "笔径取 4 和 88 px。每格是轨迹第二个顶点附近同一块 80 × 44 px 原画，放大四倍。",
        22,
    )
    panels = (
        (135, "direct", "直接覆盖"),
        (510, "three", "三层融合"),
        (885, "five", "五层融合"),
    )
    for left, _, title in panels:
        label(draw, (left + 160, 114), title, 24, anchor="mt")
    for top, diameter in ((153, 4), (389, 88)):
        label(draw, (24, top + 57), "笔径", 23)
        label(draw, (24, top + 92), f"{diameter} px", 26)
        for left, name, _ in panels:
            data = (folder / f"depth-{diameter}-{name}.rgba").read_bytes()
            native = Image.frombytes("RGBA", (768, 768), data).convert("RGB")
            sheet.paste(
                native.crop(box).resize((320, 176), Image.Resampling.NEAREST),
                (left, top),
            )
            error = widths[diameter]["methods"][name]["core"]["targetErrorRms"]
            label(
                draw,
                (left + 160, top + 185),
                f"笔芯误差 {error:.2f} 色阶",
                20,
                anchor="mt",
            )
    draw.line((24, 611, 1195, 611), fill="#c9cbbf")
    label(
        draw,
        (24, 623),
        "浓度 100%，柔和度 55%。笔芯误差为整条笔迹内权重等于 1 的像素与对应秋景的 RGB 均方根差。",
        20,
        fill=ink,
    )
    return sheet, box


def count_lower(rows, metric):
    return sum(
        row["methods"]["five"][metric] < row["methods"]["three"][metric] for row in rows
    )


def draw_matched_core(folder, rows, box):
    sheet = Image.new("RGB", (1210, 638), "#faf7ee")
    draw = ImageDraw.Draw(sheet)
    label(draw, (24, 16), "溪桥树冠，笔芯秋色相近时的笔缘", 34)
    label(draw, (24, 65), "同一条秋染笔迹，柔和度 55%。红框处按原像素放大四倍。", 22)
    summer = Image.frombytes("RGBA", (768, 768), (folder / "summer.rgba").read_bytes())
    left, top, side = 24, 159, 288
    sheet.paste(
        summer.convert("RGB").resize((side, side), Image.Resampling.LANCZOS),
        (left, top),
    )
    x0, y0, x1, y1 = box
    draw.rectangle(
        (
            left + x0 * side / 768,
            top + y0 * side / 768,
            left + x1 * side / 768,
            top + y1 * side / 768,
        ),
        outline="#ad523c",
        width=3,
    )
    label(draw, (left, 458), "夏景原图 · 取样位置", 20)
    for col, name in ((446, "直接覆盖"), (838, "五层融合")):
        label(draw, (col + 160, 109), name, 25, anchor="mt")
    widths = {
        round(row["stroke"]["diameter"] * 768): row
        for row in rows
        if row["kind"] == "width"
    }
    for y, diameter in ((151, 4), (374, 88)):
        result = widths[diameter]["matchedCore"]
        label(draw, (329, y + 65), f"{diameter} px", 24)
        for x, method, percent, error in (
            (446, "matched", result["directStrengthPercent"], result["directBandRms"]),
            (838, "five", 100, result["fiveBandRms"]),
        ):
            raw = (folder / f"depth-{diameter}-{method}.rgba").read_bytes()
            painting = Image.frombytes("RGBA", (768, 768), raw).convert("RGB")
            sheet.paste(
                painting.crop(box).resize((320, 176), Image.Resampling.NEAREST), (x, y)
            )
            label(
                draw,
                (x + 160, y + 182),
                f"浓度 {percent}%  ·  笔缘 RMSE {error:.2f}",
                20,
                anchor="mt",
            )
    draw.line((24, 590, 1186, 590), fill="#c9cbbf")
    label(
        draw,
        (24, 600),
        "直接覆盖按笔芯显色选浓度。两幅用该浓度的参考梯度计算整条笔缘的 RMSE，单位为每像素的通道色阶。",
        20,
    )
    return sheet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=HERE,
        help="Destination for the record and figures directory.",
    )
    output = parser.parse_args().output_dir
    baseline = json.loads((HERE / "metrics_blend.json").read_text(encoding="utf-8"))
    archive = {(r["scene"], r["size"], r["softness"], r["levels"]): r for r in baseline}
    rows, max_delta = [], 0.0
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        for scene in SCENES:
            for size in (384, 768):
                decode_scene(folder, scene, size)
                command = [
                    "node",
                    str(HERE / "brush_response.mjs"),
                    temporary,
                    scene,
                    str(size),
                    "--depth",
                ]
                batch = json.loads(subprocess.check_output(command))
                for row in batch:
                    direct = row["methods"]["direct"]["core"]
                    if direct["projectedChange"] != 1 or direct["targetErrorRms"] != 0:
                        raise ValueError(
                            "The fully covered direct reference differs from the seasonal painting"
                        )
                    if row["kind"] == "ablation":
                        max_delta = max(max_delta, check_archive(row, archive))
                rows.extend(batch)
                if scene == "bridge" and size == 768:
                    illustration, crop = brush_figure(folder, batch)
                    matched_illustration = draw_matched_core(folder, batch, crop)

    ablation = [row for row in rows if row["kind"] == "ablation"]
    width_rows = [row for row in rows if row["kind"] == "width"]
    observed = {
        (r["scene"], r["size"], r["stroke"]["softness"], levels)
        for r in ablation
        for levels in LEVELS.values()
    }
    observed_widths = {
        (r["scene"], r["size"], round(r["stroke"]["diameter"] * r["size"]))
        for r in width_rows
    }
    if (
        len(ablation) * 3 != len(baseline)
        or observed != set(archive)
        or len(width_rows) != len(SCENES) * len(WIDTHS)
        or observed_widths != {(s, 768, w) for s in SCENES for w in WIDTHS}
    ):
        raise ValueError(
            "The result does not cover every archived condition and native brush width"
        )
    record = dict(
        method="Render direct, three and five levels with the studio's blend functions and the same stroke and masks. "
        "Compare the archived full-strength ablation, then set full strength and 55% softness at four native brush widths. "
        "Colour is measured on byte-valued RGB output. No new timing samples are taken.",
        gradients="RGB channel RMSE of the difference from the average-weight seasonal and summer gradients. "
        "Measure right/down pairs on the whole image, pairs crossing from zero to positive weight (rim), "
        "and pairs starting at 0.05 < w < 0.95 (band). OutsideMax compares to summer at w=0.",
        matched_core_method="For each full-strength five-level stroke, fit the direct slider on w=1 RGB pixels. "
        "Choose the closest actual 8-bit core projection from the bracketing integer percentages, preferring the lower on ties. "
        "Both outputs use the original 0.05 < w < 0.95 pair selection and the same reference gradients, "
        "weighted by the midpoint of the fitted direct mask. coreDifferenceRms is the RGB RMSE between the two outputs on w=1.",
        core="Core pixels have seasonal weight exactly one in a single full-strength stroke. targetErrorRms is RGB RMSE "
        "against the seasonal image. targetChangeRms is seasonal versus summer. projectedChange is the dot product "
        "of (output-summer) with (season-summer) divided by the squared norm of (season-summer), across all core RGB channels.",
        timing_source="metrics_blend.json, ten full-frame render samples per configuration; P95 is the largest of ten.",
        environment=dict(
            os=platform.platform(),
            python=platform.python_version(),
            pillow=Image.__version__,
            webp=features.version("webp"),
            node=subprocess.check_output(["node", "--version"], text=True).strip(),
        ),
        figure=dict(
            scene="bridge",
            centre="second archived stroke vertex",
            crop_xyxy=crop,
            nearest_neighbour_zoom=4,
        ),
        archive_rows=len(baseline),
        maximum_archived_band_difference=max_delta,
        ablation_five_lower_than_three={
            m: count_lower(ablation, m)
            for m in ("band", "rim", "whole", "archived_median_ms")
        },
        native_widths=dict(
            conditions=len(width_rows),
            five_lower_band=count_lower(width_rows, "band"),
            five_further_from_target_in_core=sum(
                r["methods"]["five"]["core"]["targetErrorRms"]
                > r["methods"]["three"]["core"]["targetErrorRms"]
                for r in width_rows
            ),
        ),
        rows=rows,
    )
    figures = output / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    (output / "blend_depth.json").write_text(
        json.dumps(record, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    illustration.save(figures / "blend_depth.png")
    matched_illustration.save(figures / "matched_core.png")


if __name__ == "__main__":
    main()
