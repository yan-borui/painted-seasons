"""Compare the archived seasonal materials under the same three studio strokes."""

import json
import platform
import subprocess
import tempfile
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageDraw, features

from blend_figures import ART, FIG, HERE, label
from edge_alignment import contour, overlap
from material_control import resample_and_encode


TARGETS = ("spring", "autumn", "winter")
SCENE_LABELS = {"bridge": "溪桥树冠", "temple": "古寺飞檐", "pavilion": "湖亭水岸"}


def read_rgb(source):
    with Image.open(source) as image:
        return image.convert("RGB")


def render(folder, material, summer, size, stroke, scaled):
    (folder / "stroke.json").write_text(
        json.dumps(dict(size=size, stroke=stroke)), encoding="utf-8"
    )
    for season in ("summer", *TARGETS):
        image = summer if season == "summer" else read_rgb(material / f"{season}.webp")
        if image.size != (size, size):
            raise ValueError(
                f"{material.name}/{season} is outside the archived artwork grid"
            )
        if scaled and season != "summer":
            image = resample_and_encode(image)
        (folder / f"{season}.rgba").write_bytes(image.convert("RGBA").tobytes())
    subprocess.run(
        ["node", str(HERE / "material_strokes.mjs"), str(folder)], check=True
    )
    mask = np.fromfile(folder / "coverage.f32", dtype="<f4").reshape(size, size)
    panels = {
        season: Image.frombytes(
            "RGBA", (size, size), (folder / f"paint-{season}.rgba").read_bytes()
        ).convert("RGB")
        for season in ("summer", *TARGETS)
    }
    if ImageChops.difference(summer, panels["summer"]).getbbox():
        raise ValueError("The four-panel artwork has a different summer reference")
    return panels, mask


def rms(values):
    return float(np.sqrt(np.mean(values * values)))


def measure(panels, mask, box, summer_edges):
    core = mask >= 0.95
    band = np.zeros(mask.shape, dtype=bool)
    left, top, right, bottom = box
    region = mask[top:bottom, left:right]
    band[top:bottom, left:right] = (0.05 < region) & (region < 0.95)
    rgb = {season: np.asarray(image) for season, image in panels.items()}
    samples = {season: data[core].astype(np.float64) for season, data in rgb.items()}
    means = {season: data.mean(axis=0) for season, data in samples.items()}
    pairs = {}
    for a, b in combinations(TARGETS, 2):
        pairs[f"{a}-{b}"] = dict(
            rgb_rmse=rms(samples[a] - samples[b]),
            mean_color_distance=rms(means[a] - means[b]),
        )
    seasons = {}
    for season in TARGETS:
        edges = overlap(summer_edges, contour(panels[season]), {"band": band})["band"]
        changed_outside = int(
            np.count_nonzero((mask == 0) & np.any(rgb[season] != rgb["summer"], axis=2))
        )
        seasons[season] = dict(
            core_rgb_rmse_from_summer=rms(samples[season] - samples["summer"]),
            changed_outside=changed_outside,
            crop_band_edges=edges,
        )
    return dict(
        core_pixels=int(core.sum()),
        crop_band_pixels=int(band.sum()),
        outside_pixels=int((mask == 0).sum()),
        core_mean_rgb={s: value.tolist() for s, value in means.items()},
        pairs=pairs,
        mean_pair_rgb_rmse=float(np.mean([p["rgb_rmse"] for p in pairs.values()])),
        mean_pair_color_distance=float(
            np.mean([p["mean_color_distance"] for p in pairs.values()])
        ),
        seasons=seasons,
    )


def draw_figure(views, crops):
    sheet = Image.new("RGB", (1480, 650), "#f8f5ec")
    draw = ImageDraw.Draw(sheet)
    label(draw, (18, 6), "同一笔换三季　树冠、飞檐与水岸", 35)
    cols = [(185, "baseline", "ChordEdit 基线"), (839, "studio", "画室素材")]
    for x, _, title in cols:
        label(draw, (x + 306, 63), title, 29, anchor="mt")
        draw.line((x, 99, x + 610, 99), "#c4c9ba", width=2)
        for i, season in enumerate(("春", "秋", "冬")):
            label(draw, (x + i * 206 + 99, 108), season, 24, anchor="mt")
    for row, (scene, name) in enumerate(SCENE_LABELS.items()):
        y = 145 + row * 151
        label(draw, (18, y), name, 24)
        box = crops[scene]["crop_xyxy"]
        locator = views[scene]["summer"].resize((90, 90), Image.Resampling.LANCZOS)
        ImageDraw.Draw(locator).rectangle(
            [round(v * 90 / 768) for v in box], outline="#983f29", width=2
        )
        sheet.paste(locator, (22, y + 34))
        for x, source, _ in cols:
            for i, season in enumerate(TARGETS):
                patch = views[scene][source][season]
                sheet.paste(
                    patch.resize((198, 122), Image.Resampling.NEAREST), (x + i * 206, y)
                )
    label(
        draw,
        (18, 600),
        "左侧红框标出 110 × 68 px 的取样位置。每行六幅画心共享同一幅夏景和同一条笔迹。",
        24,
    )
    FIG.mkdir(exist_ok=True)
    sheet.save(FIG / "material_strokes.png")


def main():
    cv2.ocl.setUseOpenCL(False)
    cv2.setNumThreads(1)
    archive = json.loads((HERE / "metrics_blend.json").read_text(encoding="utf-8"))
    crops = json.loads((HERE / "blend_crops.json").read_text(encoding="utf-8"))[
        "scenes"
    ]
    records = {}
    for file in sorted((HERE / "chordedit_runs").glob("*/*/*/generation.json")):
        key = (file.parent.name, file.parents[2].name)
        if key in records:
            raise ValueError(f"Multiple archived candidate sets for {key}")
        records[key] = file
    results, views = {}, {}
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for scene in SCENE_LABELS:
            (row,) = (
                r
                for r in archive
                if r["scene"] == scene
                and r["size"] == 768
                and r["levels"] == 5
                and r["softness"] == 0.25
            )
            size, stroke = row["size"], row["stroke"]
            box = crops[scene]["crop_xyxy"]
            studio = ART / scene
            summer = read_rgb(studio / "summer.webp")
            summer_edges = contour(summer)
            views[scene] = {"summer": summer}
            sources = {"studio": studio, "studio_512": studio}
            for (record_scene, config), file in records.items():
                if record_scene == scene:
                    sources[config] = file.parent
            measurements = {}
            for name, material in sources.items():
                if name not in ("studio", "studio_512"):
                    if ImageChops.difference(
                        summer, read_rgb(material / "summer.webp")
                    ).getbbox():
                        raise ValueError(
                            f"{scene}/{name} was generated from a different summer scene"
                        )
                panels, mask = render(
                    folder, material, summer, size, stroke, name == "studio_512"
                )
                item = measure(panels, mask, box, summer_edges)
                if (scene, name) in records:
                    item["generation_record"] = (
                        records[scene, name].relative_to(HERE).as_posix()
                    )
                measurements[name] = item
                if name in ("studio", "baseline"):
                    views[scene][name] = {s: panels[s].crop(box) for s in TARGETS}
            results[scene] = dict(stroke=stroke, crop_xyxy=box, materials=measurements)
    record = dict(
        size_px=768,
        pyramid_levels=5,
        rendering="SceneRenderer.quad, native panels before mounting on the sheet.",
        control="All panels use the native summer base. studio_512 downsamples only the target materials to 512 "
        "with Lanczos, restores to 768 with Lanczos, and re-encodes WebP quality 95 method 6.",
        geometry="Original strokes from metrics_blend.json, original half-open crop rectangles from blend_crops.json.",
        color_metric="At coverage >=0.95 in the entire stroke, take each season's spatial mean RGB. "
        "mean_color_distance is the RMS of the three channel-mean differences for a season pair. "
        "rgb_rmse instead uses every individual pixel and channel. Pair means weight the three "
        "unordered non-summer pairs equally. Units are 8-bit RGB code values.",
        edge_metric="Canny on the complete painted panel versus native summer, as in edge_alignment.py. "
        "Count edge centers inside the crop where 0.05 < coverage < 0.95. A matching pixel may "
        "lie outside that band or rectangle. Report precision, recall and F1 at 0 and 2 px.",
        python=platform.python_version(),
        numpy=np.__version__,
        opencv=cv2.__version__,
        pillow=Image.__version__,
        webp=features.version("webp"),
        node=subprocess.check_output(["node", "--version"], text=True).strip(),
        scenes=results,
    )
    draw_figure(views, crops)
    (HERE / "material_strokes.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
