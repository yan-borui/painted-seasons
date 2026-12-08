"""Run with py -3.10 evaluate.py from the flux_4090 folder."""

import json
import sys
import tempfile
import shutil
from pathlib import Path
from statistics import mean
import numpy as np
import cv2
from PIL import Image, ImageChops

base = Path(__file__).resolve().parent
sys.path.insert(0, str(base.parent))
from material_strokes import (
    ART,
    HERE,
    SCENE_LABELS,
    TARGETS,
    read_rgb,
    render,
    measure,
    contour,
)

cv2.ocl.setUseOpenCL(False)
cv2.setNumThreads(1)
original = json.loads((HERE / "material_strokes.json").read_text(encoding="utf8"))
data = {}
chord = HERE / "chordedit_runs/baseline/chordedit-d81_6u56"
with tempfile.TemporaryDirectory(dir=base) as temp:
    work = Path(temp)
    for scene in SCENE_LABELS:
        config = original["scenes"][scene]
        summer = read_rgb(ART / scene / "summer.webp")
        assert not ImageChops.difference(
            summer, read_rgb(chord / scene / "summer.webp")
        ).getbbox()
        for label, source in [
            ("ImageGen", ART / scene),
            ("ChordEdit", chord / scene),
            ("A", base / "results/A" / scene),
            ("B", base / "results/B" / scene),
        ]:
            if label in ("A", "B"):
                # Pillow decodes by content. Supply unmodified PNG bytes under the renderer’s required filenames.
                for season in TARGETS:
                    shutil.copyfile(
                        source / (season + ".png"), work / (season + ".webp")
                    )
                source = work
            panels, mask = render(work, source, summer, 768, config["stroke"], False)
            metrics = measure(panels, mask, config["crop_xyxy"], contour(summer))
            data.setdefault(label, {})[scene] = metrics
            if label in ("ImageGen", "ChordEdit"):
                archive = config["materials"][
                    "baseline" if label == "ChordEdit" else "studio"
                ]
                assert (
                    metrics["mean_pair_color_distance"]
                    == archive["mean_pair_color_distance"]
                )
                assert metrics["seasons"] == archive["seasons"]
summary = {}
for label, scenes in data.items():
    seasons = [
        record for scene in scenes.values() for record in scene["seasons"].values()
    ]
    summary[label] = dict(
        mean_pair_color_distance=mean(
            s["mean_pair_color_distance"] for s in scenes.values()
        ),
        edge_f1_2px=mean(v["crop_band_edges"]["scores"]["2"]["f1"] for v in seasons),
        changed_outside=sum(v["changed_outside"] for v in seasons),
    )
print(json.dumps(summary, indent=2))
record = dict(
    size=768,
    levels=5,
    softness=0.25,
    source="metrics_blend.json / blend_crops.json via material_strokes.json",
    aggregation="mean across 3 scenes for color, 9 panels for F1, total outside pixels",
    versions=dict(
        opencv=cv2.__version__, numpy=np.__version__, pillow=Image.__version__
    ),
    summary=summary,
    measurements=data,
)
(base / "comparison.json").write_text(json.dumps(record, indent=2))
assert all(r["changed_outside"] == 0 for r in summary.values())
