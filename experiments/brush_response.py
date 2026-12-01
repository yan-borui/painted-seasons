"""Measure boundary energy and brush strength on the original three stroke paths."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from blend_figures import ART, FIG, FONT, HERE, SCENES, decode_scene


def preview_errors(folder, scene, panels):
    def pixels(file, size):
        return Image.frombytes("RGBA", (size, size), file.read_bytes()).convert("RGB")

    rows = []
    with Image.open(ART / scene / "summer.webp") as im:
        base = np.asarray(
            im.convert("RGB").resize((384, 384), Image.Resampling.LANCZOS), dtype=float
        )
    for width in (4, 16, 88, 240):
        large = pixels(folder / f"scale-768-{width}-5.rgba", 768)
        final = np.asarray(
            large.resize((384, 384), Image.Resampling.LANCZOS), dtype=float
        )
        mask = np.fromfile(folder / f"scale-768-{width}.mask", np.uint8).reshape(
            384, 2, 384, 2
        )
        active = mask.any(axis=(1, 3)) | np.fromfile(
            folder / f"scale-384-{width}.mask", np.uint8
        ).reshape(384, 384).astype(bool)
        signal = np.mean((final[active] - base[active]) ** 2)
        for levels in (4, 5):
            preview = np.asarray(
                pixels(folder / f"scale-384-{width}-{levels}.rgba", 384), dtype=float
            )
            mse = np.mean((preview[active] - final[active]) ** 2)
            rows.append(
                dict(
                    scene=scene,
                    diameter_px=width,
                    preview_levels=levels,
                    pixels=int(active.sum()),
                    rmse=float(np.sqrt(mse)),
                    relative_error=float(np.sqrt(mse / signal)),
                )
            )
            if scene == "bridge" and width == 88:
                crop = (34, 85, 246, 200)
                panels["art"] = Image.fromarray(final.astype(np.uint8)).crop(crop)
                error = np.sqrt(np.mean((preview - final) ** 2, axis=2))
                panels[levels] = heatmap(error).crop(crop)
    return rows


def heatmap(error):
    light = np.array([248, 244, 228])
    dark = np.array([120, 49, 38])
    amount = np.clip(error / 12, 0, 1)[..., None]
    return Image.fromarray(np.rint(light + amount * (dark - light)).astype(np.uint8))


def figure(rows, scales, panels):
    paper, ink, rust, green = "#fbf8ef", "#263b32", "#a15c42", "#326659"
    im = Image.new("RGB", (1480, 878), paper)
    draw = ImageDraw.Draw(im)

    def text(x, y, value, size=22, color=ink):
        draw.text((x, y), value, font=ImageFont.truetype(FONT, size), fill=color)

    text(36, 20, "江南溪桥    拖笔时的颜色离抬笔成画有多远？", 36)
    text(36, 73, "88 px 秋染笔，浓度 88%，柔和度 55%。三格为同一树冠裁切区域。", 22)
    for x, key, title in [
        (36, "art", "抬笔成画"),
        (533, 5, "五层预览的误差"),
        (1030, 4, "四层预览的误差"),
    ]:
        text(x, 127, title, 24)
        im.paste(panels[key].resize((424, 230), Image.Resampling.NEAREST), (x, 169))
    ramp = heatmap(np.linspace(0, 12, 176).reshape(1, -1)).resize((176, 16))
    text(533, 419, "每像素 RGB 均方根误差", 20)
    text(793, 419, "0", 20)
    im.paste(ramp, (819, 426))
    text(1003, 419, "12 及以上", 20)
    draw.line((36, 480, 1444, 480), fill="#d7ccaf", width=2)
    names = {"bridge": "溪桥", "temple": "古寺", "pavilion": "湖亭"}
    text(36, 507, "浓度设为 5% 时的笔芯响应", 27)
    text(755, 507, "默认笔刷的预览误差", 27)
    text(36, 551, "按同一笔满浓度的色差计，目标为 5%", 19)
    text(755, 551, "384 px 预览对齐到抬笔成画，越小越接近", 19)
    for i, (scene, name) in enumerate(names.items()):
        y = 610 + i * 68
        measured = {
            r["mode"]: 100 * r["measured"]
            for r in rows
            if r["scene"] == scene
            and r["size"] == 768
            and r["study"] == "strength"
            and r["strength"] == 0.05
        }
        errors = {
            r["preview_levels"]: r["rmse"]
            for r in scales
            if r["scene"] == scene and r["diameter_px"] == 88
        }
        for left, values, scale, unit in [
            (36, (measured["absolute"], measured["footprint"]), 81, "%"),
            (755, (errors[5], errors[4]), 81, ""),
        ]:
            text(left, y + 6, name, 22)
            for j, (value, color) in enumerate(zip(values, (rust, green))):
                y0, x0 = y + 26 * j, left + 75
                end = x0 + value * scale
                draw.rectangle((x0, y0 + 5, end, y0 + 19), fill=color)
                text(end + 10, y0 - 3, f"{value:.2f}{unit}", 19)
    text(36, 827, "赭色  原浓度收边       青色  按笔迹形状收边", 20)
    text(755, 827, "赭色  五层预览           青色  四层预览", 20)
    im.save(FIG / "brush_response.png")


def main():
    rows = []
    scales = []
    panels = {}
    with tempfile.TemporaryDirectory() as temp:
        for scene in SCENES:
            for size in (384, 768):
                decode_scene(Path(temp), scene, size)
                output = subprocess.check_output(
                    ["node", str(HERE / "brush_response.mjs"), temp, scene, str(size)]
                )
                rows.extend(json.loads(output))
            scales.extend(preview_errors(Path(temp), scene, panels))
    (HERE / "brush_response.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf-8"
    )
    (HERE / "preview_scale.json").write_text(
        json.dumps(scales, indent=2) + "\n", encoding="utf-8"
    )
    figure(rows, scales, panels)


def edge_figure(before, after):
    def captures(folder):
        record = json.loads((folder / "verify_studio.json").read_text(encoding="utf-8"))
        frames = []
        for name in ("held", "settled"):
            with Image.open(folder / "figures" / f"preview_{name}.png") as im:
                frames.append(im.convert("RGB"))
        return record, frames

    old, (half, old_final) = captures(before)
    new, (local, final) = captures(after)
    if any(frame.size != (768, 768) for frame in (half, old_final, local, final)):
        raise ValueError("The crop coordinates refer to 768 × 768 canvas captures.")
    if ImageChops.difference(old_final, final).getbbox():
        raise ValueError(
            "The settled canvases must match before comparing preview methods."
        )
    downloads = {}
    for name in ("single", "quad"):
        file = f"verify_{name}.png"
        with (
            Image.open(before / "figures" / file) as a,
            Image.open(after / "figures" / file) as b,
        ):
            identical = (
                a.size == b.size
                and not ImageChops.difference(
                    a.convert("RGB"), b.convert("RGB")
                ).getbbox()
            )
            downloads[name] = dict(size=b.size, identical_rgb=identical)
    comparison = dict(
        scene="bridge",
        diameter_px=88,
        strength=0.88,
        softness=0.55,
        far_corner_xyxy=[512, 512, 768, 768],
        half=old,
        region=new,
        first_stroke_settled_rgb_identical=True,
        paired_downloads=downloads,
    )
    paper, ink = "#fbf8ef", "#263b32"
    sheet = Image.new("RGB", (1500, 802), paper)
    draw = ImageDraw.Draw(sheet)

    def label(x, y, value, size=22, color=ink):
        draw.text((x, y), value, font=ImageFont.truetype(FONT, size), fill=color)

    label(26, 17, "拖笔与抬笔之间，哪些像素发生了变化？", 37)
    label(
        26, 72, "Edge 实际画布    江南溪桥秋染，笔径 88 px、浓度 88%、柔和度 55%。", 22
    )
    label(26, 133, "取样位置", 25)
    overview_width, overview_y = 374, 181
    sheet.paste(
        final.resize((overview_width, overview_width), Image.Resampling.LANCZOS),
        (26, overview_y),
    )
    boxes = [
        ((170, 239, 282, 309), "A", "#944732"),
        ((576, 533, 688, 603), "B", "#2f665a"),
    ]
    for box, letter, color in boxes:
        left, top, right, bottom = box
        scaled = (
            26 + left * overview_width / 768,
            overview_y + top * overview_width / 768,
            26 + right * overview_width / 768,
            overview_y + bottom * overview_width / 768,
        )
        draw.rectangle(scaled, outline=color, width=3)
        x, y = scaled[:2]
        draw.rectangle((x, y - 23, x + 23, y), fill=color)
        label(x + 4, y - 24, letter, 18, "#ffffff")
    label(26, 579, "A  已落笔的树冠", 21, boxes[0][2])
    label(26, 611, "B  未落笔的桥石与草叶", 21, boxes[1][2])
    columns = (
        ("half", "半分辨率预览", half, 428),
        ("region", "原尺寸局部预览", local, 784),
        ("settled", "抬笔成画", final, 1140),
    )
    for _, name, _, x in columns:
        label(x, 133, name, 25)
    display_crops = {}
    scale = 3
    for row, (box, letter, color) in enumerate(boxes):
        reference = np.asarray(final.crop(box))
        height, width = reference.shape[:2]
        pixels = width * height
        y = overview_y + 253 * row
        changed_pixels = {}
        panels = {}
        for method, _, frame, x in columns:
            patch = frame.crop(box)
            size = (width * scale, height * scale)
            panels[method] = [x, y, *size]
            sheet.paste(patch.resize(size, Image.Resampling.NEAREST), (x, y))
            if method != "settled":
                changed = int(
                    np.count_nonzero(np.any(np.asarray(patch) != reference, axis=2))
                )
                changed_pixels[method] = changed
                label(
                    x,
                    y + size[1] + 3,
                    f"{letter}  变化 {changed:,} / {pixels:,} 像素",
                    21,
                    color,
                )
        display_crops[letter] = dict(
            source_xyxy=box,
            pixels=pixels,
            changed_pixels=changed_pixels,
            figure_panels_xywh=panels,
        )
    comparison["display_crops"] = dict(
        figure="figures/preview_detail.png",
        nearest_scale=scale,
        regions=display_crops,
        criterion="Count a native pixel when any 8-bit RGB channel differs from the settled canvas at the same position.",
    )
    draw.line((26, 701, 1476, 701), fill="#d6ccb6", width=2)
    label(
        26,
        727,
        "每框取原画 112 × 70 像素，放大 3 倍。逐个比较拖笔与同点抬笔的像素，任一 RGB 通道有变化即计入。",
        21,
    )
    sheet.save(FIG / "preview_detail.png")
    (HERE / "verify_preview.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )


def region_study():
    rows = []
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for size in (384, 768):
            (folder / str(size)).mkdir()
        for scene in SCENES:
            for size in (384, 768):
                decode_scene(folder / str(size), scene, size)
            print(f"Rendering {scene}", flush=True)
            output = subprocess.check_output(
                ["node", str(HERE / "preview_region.mjs"), temp, scene]
            )
            rows.extend(json.loads(output))
    result = dict(
        node=subprocess.check_output(["node", "--version"], text=True).strip(),
        warmup_traces=1,
        measured_traces=10,
        rows=rows,
    )
    (HERE / "preview_region.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--region", action="store_true", help="Measure full-resolution regional drawing"
    )
    mode.add_argument(
        "--edge",
        nargs=2,
        type=Path,
        metavar=("BEFORE", "AFTER"),
        help="Compare the held and settled canvases of two recorded Edge runs",
    )
    args = parser.parse_args()
    if args.region:
        region_study()
    elif args.edge:
        edge_figure(*args.edge)
    else:
        main()
