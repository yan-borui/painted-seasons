"""Measure how search range and patch size affect the fixed studio landmarks."""

import json
import math
import platform

import numpy as np
from PIL import Image, features

from material_control import resample_and_encode
from model_figures import ART, HERE, LANDMARKS, SEASONS, gray


RADII = (10, 20, 32)
SIDES = (33, 65)
TOLERANCE = 2
KNOWN_SHIFT = (18, -12)


def square(image, x, y, half):
    height, width = image.shape
    if not (half <= x < width - half and half <= y < height - half):
        raise ValueError(f"Patch at {(x, y)} with half-width {half} exceeds the image")
    return image[y - half : y + half + 1, x - half : x + half + 1]


def local_sums(values, side):
    integral = np.pad(values, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return (
        integral[side:, side:]
        - integral[:-side, side:]
        - integral[side:, :-side]
        + integral[:-side, :-side]
    )


def correlation_map(reference, candidate, x, y, side):
    radius = RADII[-1]
    template = square(reference, x, y, side // 2)
    template = template - template.mean()
    template_norm = np.linalg.norm(template)
    if not template_norm:
        raise ValueError(f"Constant template at {(x, y)} with side {side}")
    search = square(candidate, x, y, side // 2 + radius)
    # Only the valid top-left positions survive this crop of the FFT correlation.
    axes = (0, 1)
    template_fft = np.fft.rfft2(template, s=search.shape, axes=axes)
    cross = np.fft.irfft2(
        np.fft.rfft2(search) * template_fft.conj(), s=search.shape, axes=axes
    )
    width = 2 * radius + 1
    energy = local_sums(search * search, side) - local_sums(search, side) ** 2 / side**2
    denominator = template_norm * np.sqrt(np.maximum(energy, 0))
    return cross[:width, :width] / np.maximum(denominator, 1e-9)


def peak(scores, radius):
    origin = RADII[-1] - radius
    end = origin + 2 * radius + 1
    region = scores[origin:end, origin:end]
    row, column = np.unravel_index(region.argmax(), region.shape)
    dx, dy = int(column) - radius, int(row) - radius
    return dict(
        dx=dx,
        dy=dy,
        correlation=float(region[row, column]),
        at_limit=max(abs(dx), abs(dy)) == radius,
    )


def measure(reference, candidate, x, y):
    windows = {}
    wide_peaks = []
    for side in SIDES:
        scores = correlation_map(reference, candidate, x, y, side)
        forward = {str(radius): peak(scores, radius) for radius in RADII}
        wide = forward[str(RADII[-1])]
        wide_peaks.append((wide["dx"], wide["dy"]))
        # Start the reverse search at the matched point in the candidate.
        reverse_scores = correlation_map(
            candidate, reference, x + wide["dx"], y + wide["dy"], side
        )
        reverse = peak(reverse_scores, RADII[-1])
        residual = math.hypot(wide["dx"] + reverse["dx"], wide["dy"] + reverse["dy"])
        windows[str(side)] = dict(
            forward=forward, reverse=reverse, round_trip_px=residual
        )

    disagreement = math.dist(*wide_peaks)
    consistent = disagreement <= TOLERANCE and all(
        w["round_trip_px"] <= TOLERANCE
        and not w["forward"][str(RADII[-1])]["at_limit"]
        and not w["reverse"]["at_limit"]
        for w in windows.values()
    )
    return dict(
        centre=[x, y],
        windows=windows,
        patch_disagreement_px=disagreement,
        passes_consistency=consistent,
    )


def cases(scene):
    for season in SEASONS:
        with Image.open(ART / scene / f"{season}.webp") as image:
            native = image.convert("RGB")
        resized = gray(resample_and_encode(native))
        yield "resize", season, resized
        if season == "summer":
            dx, dy = KNOWN_SHIFT
            h, w = resized.shape
            yy = np.clip(np.arange(h) - dy, 0, h - 1)
            xx = np.clip(np.arange(w) - dx, 0, w - 1)
            yield "known_shift", season, resized[np.ix_(yy, xx)]
        else:
            yield "ImageGen", season, gray(native)

    for record in sorted(
        (HERE / "chordedit_runs").glob(f"*/*/{scene}/generation.json")
    ):
        for season in SEASONS:
            if season != "summer":
                with Image.open(record.parent / f"{season}.webp") as image:
                    yield record.parents[2].name, season, gray(image)


def main():
    legacy = json.loads((HERE / "metrics_chordedit.json").read_text(encoding="utf-8"))
    controls = json.loads((HERE / "material_control.json").read_text(encoding="utf-8"))[
        "rows"
    ]
    archive = {(r["config"], r["scene"], r["season"]): r["offsets"] for r in legacy}
    archive.update(
        {("resize", r["scene"], r["season"]): r["offsets"] for r in controls}
    )
    rows = []
    for scene, points in LANDMARKS.items():
        with Image.open(ART / scene / "summer.webp") as image:
            reference = gray(image)
        h, w = reference.shape
        for source, season, candidate in cases(scene):
            if candidate.shape != reference.shape:
                raise ValueError(
                    f"Inconsistent image size for {source}, {scene}, {season}"
                )
            prior = (
                None
                if source == "known_shift"
                else archive.pop((source, scene, season))
            )
            for i, (nx, ny) in enumerate(points):
                row = measure(reference, candidate, int(nx * w), int(ny * h))
                if prior is not None:
                    old = prior[i]
                    reproduced = row["windows"]["33"]["forward"]["10"]
                    row["archived_offset_equal"] = (old["dx"], old["dy"]) == (
                        reproduced["dx"],
                        reproduced["dy"],
                    )
                    row["archived_corr_abs_difference"] = abs(
                        old["correlation"] - reproduced["correlation"]
                    )
                rows.append(
                    dict(source=source, scene=scene, season=season, site=i + 1, **row)
                )
    if archive:
        raise ValueError(f"Missing images for archived measurements: {list(archive)}")
    result = dict(
        grid_px=768,
        grayscale="Pillow L, uint8 intensities converted to float64",
        search_radii_px=RADII,
        patch_sides_px=SIDES,
        tolerance_euclidean_px=TOLERANCE,
        known_shift_xy_px=KNOWN_SHIFT,
        known_shift_border="replicate",
        python=platform.python_version(),
        numpy=np.__version__,
        pillow=Image.__version__,
        webp=features.version("webp"),
        rows=rows,
    )
    (HERE / "metrics_landmarks.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
