from pathlib import Path
from statistics import mean, median
import json

root = Path(__file__).resolve().parent
data = json.loads((root / "comparison.json").read_text())
timings = json.loads((root / "results/timings_4090.json").read_text())
stats = {}
for label, values in data["measurements"].items():
    rows = [r for r in timings["images"] if r["group"] == label]
    record = dict(data["summary"][label])
    if rows:
        times = [r["seconds"] for r in rows]
        record.update(
            seconds_mean=mean(times),
            seconds_median=median(times),
            peak_allocated_GiB=max(r["peak_allocated_bytes"] for r in rows) / 2**30,
            peak_reserved_GiB=max(r["peak_reserved_bytes"] for r in rows) / 2**30,
        )
    record["scenes"] = {}
    for scene, item in values.items():
        record["scenes"][scene] = dict(
            color=item["mean_pair_color_distance"],
            f1=mean(
                s["crop_band_edges"]["scores"]["2"]["f1"]
                for s in item["seasons"].values()
            ),
        )
    stats[label] = record
print(json.dumps(stats, indent=2))
(root / "summary.json").write_text(json.dumps(stats, indent=2))
