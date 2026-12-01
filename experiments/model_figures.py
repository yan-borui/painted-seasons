"""Compare registered candidates on the 768px studio grid."""

import json
import os
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ART = HERE.parent / "web/art"
SEASONS = ["spring", "summer", "autumn", "winter"]
LANDMARKS = {
    "bridge": [(0.49, 0.67), (0.66, 0.65), (0.79, 0.74)],
    "temple": [(0.49, 0.49), (0.63, 0.44), (0.79, 0.37)],
    "pavilion": [(0.61, 0.48), (0.73, 0.47), (0.68, 0.65)],
}
FOLIAGE = {
    "bridge": (0.10, 0.25, 0.47, 0.51),
    "temple": (0.16, 0.34, 0.40, 0.52),
    "pavilion": (0.65, 0.04, 0.96, 0.29),
}


def gray(im):
    return np.asarray(im.convert("L"), dtype=float)


def mean11(a):
    integral = np.pad(a, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return (
        integral[11:, 11:]
        - integral[:-11, 11:]
        - integral[11:, :-11]
        + integral[:-11, :-11]
    ) / 121


def compare(base, candidate, reference, scene):
    a, b = gray(base), gray(candidate)
    u, v = mean11(a), mean11(b)
    score = (
        (2 * u * v + 6.5025)
        * (2 * (mean11(a * b) - u * v) + 58.5225)
        / (
            (u * u + v * v + 6.5025)
            * (mean11(a * a) - u * u + mean11(b * b) - v * v + 58.5225)
        )
    )
    offsets = []
    for nx, ny in LANDMARKS[scene]:
        x, y = int(nx * 768), int(ny * 768)
        roi = a[y - 16 : y + 17, x - 16 : x + 17]
        roi = roi - roi.mean()
        best = (-2, 0, 0)
        for dy in range(-10, 11):
            for dx in range(-10, 11):
                tile = b[y + dy - 16 : y + dy + 17, x + dx - 16 : x + dx + 17]
                tile = tile - tile.mean()
                corr = (roi * tile).sum() / max(
                    1e-9, np.linalg.norm(roi) * np.linalg.norm(tile)
                )
                if corr > best[0]:
                    best = (float(corr), dx, dy)
        offsets.append(dict(correlation=best[0], dx=best[1], dy=best[2]))
    box = tuple(round(v * 768) for v in FOLIAGE[scene])

    def color(im):
        return np.array(im.crop(box), dtype=float).mean(axis=(0, 1))

    delta = color(reference) - color(base)
    projection = float(
        (color(candidate) - color(base)) @ delta / max(1e-8, delta @ delta)
    )
    return dict(
        ssim=float(score.mean()),
        offsets=offsets,
        max_shift_px=max(np.hypot(p["dx"], p["dy"]) for p in offsets),
        foliage_projection=projection,
    )


def main():
    figures = HERE / "figures"
    rows = []
    for record in sorted((HERE / "chordedit_runs").glob("*/*/*/generation.json")):
        scene = record.parent.name
        config = record.parents[2].name
        ref = {
            s: Image.open(ART / scene / (s + ".webp")).convert("RGB") for s in SEASONS
        }
        pred = {
            s: Image.open(record.parent / (s + ".webp")).convert("RGB") for s in SEASONS
        }
        metadata = json.loads(record.read_text(encoding="utf-8"))
        for s in SEASONS:
            if s == "summer":
                continue
            row = dict(
                config=config, scene=scene, season=s, **metadata["measurements"][s]
            )
            rows.append(dict(**row, **compare(ref["summer"], pred[s], ref[s], scene)))
            if config == "baseline":
                rows.append(
                    dict(
                        config="ImageGen",
                        scene=scene,
                        season=s,
                        **compare(ref["summer"], ref[s], ref[s], scene),
                    )
                )
        if config != "baseline":
            continue
        sheet = Image.new("RGB", (1350, 1040), "#f8f5ec")
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.truetype(
            os.environ.get("CJK_FONT", "C:/Windows/Fonts/msyh.ttc"), 24
        )
        names = {"bridge": "江南溪桥", "temple": "山间古寺", "pavilion": "湖畔小亭"}
        draw.text(
            (18, 12), names[scene] + "    四季候选与结构配准", font=font, fill="#273e35"
        )
        for i, s in enumerate(SEASONS):
            x = 140 + 300 * i
            draw.text((x, 62), "春夏秋冬"[i], font=font, fill="#273e35")
            for j, (caption, img) in enumerate(
                [
                    ("画室素材", ref[s]),
                    ("ChordEdit", pred[s]),
                    ("叠图 50%", Image.blend(ref["summer"], pred[s], 0.5)),
                ]
            ):
                y = 112 + 304 * j
                if not i:
                    draw.text((10, y + 132), caption, font=font, fill="#273e35")
                sheet.paste(img.resize((292, 292), Image.Resampling.LANCZOS), (x, y))
        sheet.save(figures / f"chordedit_compare_{scene}.png")
    (HERE / "metrics_chordedit.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
