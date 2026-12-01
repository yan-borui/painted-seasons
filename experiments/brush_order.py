"""Measure the effect of swapping two intersecting strokes in real Edge downloads."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from blend_figures import ART, FIG, HERE, label


ORDERS = ("autumn_winter", "winter_autumn")
CROP = (128, 188, 384, 444)
PAPER, OVERLAP, ONE_STROKE = "#f8f5ec", "#ac5134", "#347286"


def rgb(file):
    with Image.open(file) as image:
        return np.asarray(image.convert("RGB"))


def local_alpha(stroke, size):
    """Use pixel centres and distances to the recorded line segments, at source resolution."""
    yy, xx = np.ogrid[:size, :size]
    xx, yy = xx + 0.5, yy + 0.5
    points = np.array(stroke["points"]) * size
    distance2 = (xx - points[0, 0]) ** 2 + (yy - points[0, 1]) ** 2
    for start, end in zip(points, points[1:]):
        px, py = xx - start[0], yy - start[1]
        dx, dy = end - start
        length2 = dx * dx + dy * dy
        along = np.clip((px * dx + py * dy) / length2, 0, 1) if length2 else 0
        distance2 = np.minimum(
            distance2, (px - along * dx) ** 2 + (py - along * dy) ** 2
        )
    radius = stroke["diameter"] * size / 2
    feather = min(radius, max(0.6, stroke["softness"] * radius))
    inward = np.clip((radius - np.sqrt(distance2)) / feather, 0, 1)
    return stroke["strength"] * inward**2 * (3 - 2 * inward)


def region_stats(diff, mask):
    values = np.abs(diff[mask])
    maximum = values.max(axis=1)
    return dict(
        pixels=int(values.shape[0]),
        different=int(np.count_nonzero(maximum)),
        max_channel=int(maximum.max()),
        rgb_rmse=float(np.sqrt(np.mean(values.astype(float) ** 2))),
        at_least_3_levels=int(np.count_nonzero(maximum >= 3)),
    )


def reduce_half(field):
    for axis in (1, 0):
        n = field.shape[axis]
        centres = np.arange(0, n, 2)
        field = (
            sum(
                weight * np.take(field, (centres + shift).clip(0, n - 1), axis=axis)
                for shift, weight in zip(range(-2, 3), (1, 4, 6, 4, 1))
            )
            / 16
        )
    return field


def expand_to(field, shape):
    for axis in (1, 0):
        positions = np.arange(shape[axis])
        centre = positions // 2
        left = np.take(field, np.maximum(0, centre - 1), axis=axis)
        mid = np.take(field, centre, axis=axis)
        right = np.take(field, np.minimum(field.shape[axis] - 1, centre + 1), axis=axis)
        dims = [1] * field.ndim
        dims[axis] = -1
        odd = (positions % 2).reshape(dims)
        field = np.where(odd, (mid + right) / 2, (left + 6 * mid + right) / 8)
    return field


def five_level_difference(target_difference, product, footprint):
    # Linearity lets one decompose winter minus autumn directly in float64.
    colours, masks = [target_difference], [product]
    for _ in range(4):
        colours.append(reduce_half(colours[-1]))
        masks.append(reduce_half(masks[-1]))
    difference = masks[-1][:, :, None] * colours[-1]
    for i in reversed(range(4)):
        shape = colours[i].shape
        band = colours[i] - expand_to(colours[i + 1], shape)
        difference = expand_to(difference, shape) + masks[i][:, :, None] * band
    return difference * np.minimum(1, 10 * footprint)[:, :, None]


def influence_radius(overlap, changed):
    # One 3x3 dilation is one native pixel in Chebyshev distance.
    reached = Image.fromarray(overlap.astype(np.uint8))
    radius = 0
    while np.any(changed & (np.asarray(reached) == 0)):
        reached = reached.filter(ImageFilter.MaxFilter(3))
        radius += 1
    return radius


def comparison_figure(rows, target):
    sheet = Image.new("RGB", (1032, 685), PAPER)
    draw = ImageDraw.Draw(sheet)
    label(draw, (22, 12), "溪桥树冠上的秋冬叠色", 30)
    columns = (125, 434, 743)
    for x, title in zip(columns, ("先秋后冬", "先冬后秋", "交换后有变化的像素")):
        label(draw, (x + 128, 60), title, 21, anchor="mt")
    for y, (method, pictures) in zip((95, 363), rows):
        label(draw, (18, y + 125), method, 22, anchor="lm")
        for x, view in zip(columns, pictures):
            sheet.paste(Image.fromarray(view).crop(CROP), (x, y))
    for x, color, title in (
        (126, OVERLAP, "两笔都经过"),
        (347, ONE_STROKE, "只经过一笔"),
    ):
        draw.rectangle((x, 645, x + 17, 662), fill=color)
        label(draw, (x + 27, 653), title, 18, anchor="lm")
    label(draw, (590, 653), "右栏按 8 位 RGB 至少一通道变化着色", 18, anchor="lm")
    sheet.save(target)


def analyse(session):
    log = json.loads((session / "brush_layers.json").read_text(encoding="utf-8"))
    if log["errors"]:
        raise ValueError(log["errors"])
    raw = session / "brush_layers_raw"
    summer = rgb(raw / "original.png")
    strokes = [
        [
            {k: v for k, v in stroke.items() if k != "id"}
            for stroke in log["crossing_strokes"][order]
        ]
        for order in ORDERS
    ]
    if strokes[0] != list(reversed(strokes[1])) or [
        s["season"] for s in strokes[0]
    ] != ["autumn", "winter"]:
        raise ValueError(
            "Both orders must use the same two captured trajectories and brush settings."
        )
    autumn, winter = (local_alpha(s, summer.shape[0]) for s in strokes[0])
    overlap = (autumn > 0) & (winter > 0)
    if not np.any(overlap):
        raise ValueError("The two archived strokes must intersect.")
    single = (autumn > 0) ^ (winter > 0)
    outside = ~(overlap | single)
    targets = rgb(ART / "bridge/winter.webp").astype(float) - rgb(
        ART / "bridge/autumn.webp"
    )
    product = autumn * winter
    fa, fw = autumn / strokes[0][0]["strength"], winter / strokes[0][1]["strength"]
    predictions = {
        "direct": product[:, :, None] * targets,
        "pyramid": five_level_difference(targets, product, fa + (1 - fa) * fw),
    }
    result = {
        k: log[k]
        for k in ("scene", "studio", "browser", "os", "viewport_css_px", "source_size")
    }
    result.update(strokes=log["crossing_strokes"], crop_xyxy=CROP, modes={})
    rows = []
    for mode, name in (("direct", "直接覆盖"), ("pyramid", "五层融合")):
        folders = [raw / order / mode for order in ORDERS]
        sheets = [rgb(folder / "江南溪桥-画笺.png") for folder in folders]
        if any(sheet.shape != (964, 880, 3) for sheet in sheets):
            raise ValueError(
                "The single sheet layout differs from the measured 768 px painting."
            )
        first, second = (sheet[56:824, 56:824] for sheet in sheets)
        diff = first.astype(np.int16) - second
        quad1, quad2 = (folder / "江南溪桥-四季四联.png" for folder in folders)
        quad = rgb(quad1)
        if quad.shape != (685, 2010, 3):
            raise ValueError("Unexpected quadriptych size")
        data = result["modes"][mode] = dict(
            overlap=region_stats(diff, overlap),
            one_stroke=region_stats(diff, single),
            untouched=region_stats(diff, outside),
            untouched_differs_from_summer=[
                int(np.any(p[outside] != summer[outside], axis=1).sum())
                for p in (first, second)
            ],
            quad_different_pixels=int(np.any(quad != rgb(quad2), axis=2).sum()),
            quad_bytes_equal=quad1.read_bytes() == quad2.read_bytes(),
        )
        err = np.abs(diff - predictions[mode])
        interior = (first > 0) & (first < 255) & (second > 0) & (second < 255)
        data["float64_prediction_error"] = dict(
            total_channels=int(err.size),
            max_abs_error=float(err.max()),
            over_one_level_plus_1e_5=int((err > 1.00001).sum()),
            interior_channels=int(interior.sum()),
            interior_max_abs_error=float(err[interior].max()),
            interior_over_one_level_plus_1e_5=int((err[interior] > 1.00001).sum()),
        )
        changed = np.any(diff != 0, axis=2)
        data["max_distance_from_overlap_linf_px"] = influence_radius(overlap, changed)
        x0, y0, x1, y1 = CROP
        data["changed_outside_figure_crop"] = int(
            changed.sum() - changed[y0:y1, x0:x1].sum()
        )
        region_image = Image.new("RGB", (summer.shape[1], summer.shape[0]), PAPER)
        region_image.paste(OVERLAP, mask=Image.fromarray(changed & overlap))
        region_image.paste(ONE_STROKE, mask=Image.fromarray(changed & single))
        rows.append((name, (first, second, np.asarray(region_image))))
    comparison_figure(rows, FIG / "brush_order.png")
    (HERE / "brush_order.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "session", type=Path, help="Output directory of verify_studio.py --layers."
    )
    print(json.dumps(analyse(parser.parse_args().session)["modes"], indent=2))
