"""Isolate the spatial resize and WebP stages in the offline candidate comparison."""

import io
import json

from PIL import Image, ImageDraw, ImageFont, features

from blend_figures import FONT
from model_figures import ART, HERE, LANDMARKS, SEASONS, compare


def resample_and_encode(image):
    small = image.resize((512, 512), Image.Resampling.LANCZOS)
    restored = small.resize(image.size, Image.Resampling.LANCZOS)
    with io.BytesIO() as buf:
        restored.save(buf, "WEBP", quality=95, method=6)
        buf.seek(0)
        with Image.open(buf) as decoded:
            return decoded.convert("RGB")


def bridge_detail(summer, control, candidate, studio):
    width = 288
    sheet = Image.new("RGB", (1272, 615), "#fbf8ef")
    draw = ImageDraw.Draw(sheet)
    title_font = ImageFont.truetype(FONT, 30)
    caption_font = ImageFont.truetype(FONT, 21)
    ink = "#263b32"
    draw.text(
        (24, 15), "同一座桥，缩图与季节改绘分别留下了什么？", font=title_font, fill=ink
    )
    box = (435, 453, 579, 535)
    for i, (label, art) in enumerate(
        zip(
            ("夏景原画", "夏景缩放与压缩", "ChordEdit 基线秋景", "画室秋景"),
            (summer, control, candidate, studio),
        )
    ):
        x = 24 + i * 312
        draw.text((x, 69), label, font=caption_font, fill=ink)
        sheet.paste(art.resize((width, width), Image.Resampling.LANCZOS), (x, 107))
        draw.rectangle(
            (
                x + box[0] * width / 768,
                107 + box[1] * width / 768,
                x + box[2] * width / 768,
                107 + box[3] * width / 768,
            ),
            outline="#aa5136",
            width=2,
        )
        sheet.paste(
            art.crop(box).resize((width, 164), Image.Resampling.NEAREST), (x, 408)
        )
    draw.text(
        (24, 579),
        "框内为同一 144 × 82 px 区域，下排按原始像素放大 2 倍。",
        font=caption_font,
        fill=ink,
    )
    sheet.save(HERE / "figures/material_detail.png")


def main():
    result = {
        "grid_px": 768,
        "bottleneck_px": 512,
        "down": "Lanczos",
        "up": "Lanczos",
        "webp_quality": 95,
        "webp_method": 6,
        "pillow": Image.__version__,
        "webp": features.version("webp"),
        "rows": [],
    }
    for scene in LANDMARKS:
        with Image.open(ART / scene / "summer.webp") as raw:
            summer = raw.convert("RGB")
        for season in SEASONS:
            with Image.open(ART / scene / (season + ".webp")) as raw:
                native = raw.convert("RGB")
            restored = resample_and_encode(native)
            scores = compare(summer, restored, native, scene)
            if season == "summer":
                # A reference-to-itself has no seasonal colour direction.
                del scores["foliage_projection"]
            result["rows"].append(dict(scene=scene, season=season, **scores))
        if scene == "bridge":
            (record,) = (HERE / "chordedit_runs/baseline").glob(
                "*/bridge/generation.json"
            )
            with (
                Image.open(record.parent / "autumn.webp") as candidate,
                Image.open(ART / scene / "autumn.webp") as studio,
            ):
                bridge_detail(
                    summer,
                    resample_and_encode(summer),
                    candidate.convert("RGB"),
                    studio.convert("RGB"),
                )
    (HERE / "material_control.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
