"""Summarize two Windows Edge --drag runs or redraw the chart from the archived data."""

import argparse
import filecmp
import json
import math
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw

from blend_figures import ART, HERE, label


PHASES = {"outward": range(1, 33), "return": range(33, 65), "release": [65]}
DOWNLOADS = {
    "drag_downloads": ["江南溪桥-画笺.png", "江南溪桥-四季四联.png"],
    "figures": [
        f"verify_{prefix}{layout}.png"
        for prefix in ("", "inscribed_", "long_")
        for layout in ("single", "quad")
    ],
}


def read_run(folder):
    raw = json.loads((folder / "verify_drag.json").read_text(encoding="utf-8"))
    drag = raw["long_drag"]
    if raw["errors"] or drag["points"] != 65 or len(drag["trials"]) != 5:
        raise ValueError(f"Incomplete Edge run in {folder}")
    trials = []
    for trace in drag["trials"]:
        if [f["points"] for f in trace] != [*range(1, 66), 0]:
            raise ValueError("The trace needs one ready frame per input plus pen-up")
        trials.append(
            {
                key: [round(f[key], 3) for f in trace]
                for key in ("roundtrip_ms", "to_canvas_ms", "bytes")
            }
        )
    phases = {}
    for name, indices in PHASES.items():
        canvas = sorted(t["to_canvas_ms"][i] for t in trials for i in indices)
        worker = [t["roundtrip_ms"][i] for t in trials for i in indices]
        phases[name] = dict(
            events=len(canvas),
            median_canvas_ms=round(median(canvas), 3),
            p95_canvas_ms=canvas[math.ceil(0.95 * len(canvas)) - 1],
            median_worker_ms=round(median(worker), 3),
            bytes_per_pass=[sum(t["bytes"][i] for i in indices) for t in trials],
            empty_replies=sum(t["bytes"][i] == 0 for t in trials for i in indices),
        )
    proof = drag["reference"]
    held = [proof[str(i)] for i in range(1, 66)]
    if any(sample["changed"] != 0 for sample in proof.values()):
        raise ValueError(
            "The displayed or downloaded painting differs from its reference"
        )
    return dict(
        browser=raw["browser"],
        knots=drag["knots"],
        phases=phases,
        trials=trials,
        held_vs_full_changed_pixels=[sample["changed"] for sample in held],
        held_vs_previous_changed_pixels=[
            sample["changed_since_previous"] for sample in held
        ],
        other_whole_canvas_checks={k: v for k, v in proof.items() if not k.isdigit()},
    )


def compare_downloads(first, second):
    for folder, files in DOWNLOADS.items():
        for name in files:
            if not filecmp.cmp(
                first / folder / name, second / folder / name, shallow=False
            ):
                raise ValueError(f"Export differs between builds: {name}")


def compare_runs(before, after, repeat_before=None, mixed=None):
    runs = {"before": read_run(before), "after": read_run(after)}
    if (
        runs["before"]["knots"] != runs["after"]["knots"]
        or runs["before"]["browser"] != runs["after"]["browser"]
    ):
        raise ValueError("Path or browser differs between the two runs")
    compare_downloads(before, after)
    if repeat_before:
        earlier = json.loads(
            (repeat_before / "verify_drag.json").read_text(encoding="utf-8")
        )
        other = earlier["long_drag"]
        if (
            earlier["browser"] != runs["before"]["browser"]
            or other["knots"] != runs["before"]["knots"]
            or len(other["trials"]) != 5
        ):
            raise ValueError("Earlier baseline has a different browser or path")
        runs["earlier_baseline_median_canvas_ms"] = {
            name: round(
                median(t[i]["to_canvas_ms"] for t in other["trials"] for i in indices),
                3,
            )
            for name, indices in PHASES.items()
        }
    if mixed:
        fallback = read_run(mixed)
        if (
            fallback["knots"] != runs["after"]["knots"]
            or fallback["browser"] != runs["after"]["browser"]
        ):
            raise ValueError("The mixed-cache run used a different path or browser")
        compare_downloads(after, mixed)
        runs["new_renderer_with_previous_blend"] = dict(
            maximum_changed_pixels_vs_full=max(fallback["held_vs_full_changed_pixels"]),
            held_frames=len(fallback["held_vs_full_changed_pixels"]),
            return_bytes_per_pass=fallback["phases"]["return"]["bytes_per_pass"],
            identical_downloads=sum(map(len, DOWNLOADS.values())),
            errors=[],
        )
    return dict(
        scene="bridge",
        viewport_css_px=[1440, 980],
        device_scale_factor=1,
        art_px=768,
        base="winter, 88 px, strength 50%, softness 55%",
        active="autumn, 88 px, strength 88%, softness 55%",
        method="Separate fresh Edge profiles. One warm-up and five timed passes per build. Each frame settled before the next pointer event. Arrays list held points 1–65, then release. Worker roundtrip ends at the reply. To-canvas ends at aria-busy=false after the page handles the pixels. Bytes count returned RGBA buffers. Times in ms rounded to 0.001. Whole-image checks and PNG downloads used a separate pass after timing.",
        identical_downloads=DOWNLOADS,
        **runs,
    )


def draw_chart(data, destination):
    sheet = Image.new("RGB", (1220, 555), "#f8f5ec")
    draw = ImageDraw.Draw(sheet)
    label(draw, (26, 12), "沿溪桥树冠往返的一笔秋色", 31)
    label(draw, (28, 62), "夏景原画上的采样路线", 20)
    crop_box = (35, 140, 545, 650)
    thumb = 348
    with Image.open(ART / "bridge/summer.webp") as art:
        sheet.paste(
            art.crop(crop_box).resize((thumb, thumb), Image.Resampling.LANCZOS),
            (28, 100),
        )
    route = [
        (
            28 + (x * 768 - crop_box[0]) * thumb / 510,
            100 + (y * 768 - crop_box[1]) * thumb / 510,
        )
        for x, y in data["after"]["knots"][:3]
    ]
    draw.line(route, fill="#fff9e6", width=7)
    draw.line(route, fill="#a34a34", width=3)
    for (x, y), word in zip((route[0], route[-1]), ("起笔", "折返")):
        draw.ellipse(
            (x - 5, y - 5, x + 5, y + 5), fill="#923d2b", outline="#fff8e8", width=2
        )
        draw.rounded_rectangle(
            (x - 21, y - 37, x + 21, y - 10), radius=3, fill="#fff8e8"
        )
        label(draw, (x, y - 24), word, 16, anchor="mm")
    label(draw, (28, 459), "同一笔先向右画，再沿原轨迹返回。", 19)
    label(draw, (430, 62), "指针移动到画布就绪（毫秒）", 22)
    labels = (("before", "原版", "#865e45"), ("after", "按覆盖变化重绘", "#18725e"))
    values = {
        k: [
            median(
                t["to_canvas_ms"][i]
                for t in data[k]["trials"]
                for i in range(begin, begin + 8)
            )
            for begin in range(1, 65, 8)
        ]
        for k, _, _ in labels
    }
    left, top, right, bottom = 488, 153, 1171, 365
    ceiling = max(
        10, math.ceil(max(max(series) for series in values.values()) / 10) * 10
    )
    xs = [left + (right - left) * (i + 0.5) / 8 for i in range(8)]
    middle = (left + right) / 2
    draw.rectangle((middle, top, right, bottom), fill="#e6eee5")
    for step in range(0, ceiling + 1, 10):
        y = bottom - (bottom - top) * step / ceiling
        draw.line((left, y, right, y), fill="#ccd4c9", width=1)
        label(draw, (left - 12, y), str(step), 15, anchor="rm")
    label(draw, ((left + middle) / 2, 129), "向前上色", 17, anchor="mm")
    label(draw, ((right + middle) / 2, 129), "沿原路返回", 17, anchor="mm")
    for k, _, color in labels:
        points = [
            (x, bottom - (bottom - top) * v / ceiling) for x, v in zip(xs, values[k])
        ]
        draw.line(points, fill=color, width=4)
        for x, y in points:
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=color)
    for x, last in zip(xs, range(9, 66, 8)):
        label(draw, (x, bottom + 15), f"{last - 7}–{last}", 14, anchor="mt")
    label(draw, (right, bottom + 44), "采样点序号", 15, anchor="rt")
    for (k, title, color), x in zip(labels, (486, 635)):
        draw.line((x, 435, x + 29, 435), fill=color, width=4)
        label(draw, (x + 38, 435), title, 17, anchor="lm")
    label(draw, (430, 463), "每点取相邻 8 次移动、5 轮共 40 次的中位时间。", 18)
    draw.line((28, 507, 1191, 507), fill="#c7cec1")
    old, new = (data[k]["phases"]["return"]["bytes_per_pass"][0] for k, _, _ in labels)
    label(
        draw,
        (28, 516),
        f"原路返回 32 次移动，每轮传回的画面由 {old / 2**20:.2f} MiB 降至 {new:,} 字节。",
        19,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--after", type=Path)
    parser.add_argument(
        "--repeat-before",
        type=Path,
        help="An earlier baseline run on the same path and browser.",
    )
    parser.add_argument(
        "--mixed",
        type=Path,
        help="Optional run with the new renderer and previous blend module.",
    )
    parser.add_argument("--output-dir", type=Path, default=HERE)
    args = parser.parse_args()
    if bool(args.before) != bool(args.after) or (
        (args.repeat_before or args.mixed) and not args.before
    ):
        parser.error("Provide both Edge output directories to summarize a comparison")
    dest = args.output_dir
    dest.mkdir(parents=True, exist_ok=True)
    if args.before:
        data = compare_runs(args.before, args.after, args.repeat_before, args.mixed)
        (dest / "canopy_drag.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        data = json.loads((HERE / "canopy_drag.json").read_text(encoding="utf-8"))
    draw_chart(data, dest / "figures/canopy_drag.png")


if __name__ == "__main__":
    main()
