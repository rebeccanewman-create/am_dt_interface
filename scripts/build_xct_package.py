from pathlib import Path
from datetime import datetime, timezone
import json
import re
import shutil

import numpy as np
import pandas as pd
import tifffile


# ============================================================
# SETTINGS
# ============================================================

PROJECT_ROOT = Path(r"C:\Users\rpn\OneDrive - NIST\dt_project")

XCT_RAW_DIR = PROJECT_ROOT / "data" / "raw" / "xct"
VIEWER_TEST_DIR = PROJECT_ROOT / "viewer_test"

OUTPUT_PACKAGE_NAME = "viewer_dt_package_xct"

EXPECTED_PARTS = [1, 2, 3, 4]

# Part dimensions used to convert normalized XCT coordinates to local mm.
# Update these if your part dimensions change.
PART_LENGTH_X_MM = 9.0
PART_WIDTH_Y_MM = 5.0
PART_HEIGHT_Z_MM = 5.0
LAYER_THICKNESS_MM = 0.02

# TIFF processing settings.
# Increase PIXEL_STRIDE for faster/lighter processing.
PIXEL_STRIDE = 4

# Maximum candidate points saved per slice.
# 50 points/slice * 440 slices * 4 parts = about 88,000 points.
MAX_POINTS_PER_SLICE = 50

# XCT contrast assumption.
# Usually material is brighter and pores/air are darker.
MATERIAL_IS_BRIGHT = True

# Percentile of low-density values inside the material mask.
# Lower = fewer points, higher = more points.
LOW_DENSITY_PERCENTILE = 2.0

# Ignore tiny/noisy slice masks.
MIN_MATERIAL_PIXELS = 500


# ============================================================
# GENERAL HELPERS
# ============================================================

def make_unique_output_folder(base_dir, base_name):
    candidate = base_dir / base_name
    counter = 1

    while candidate.exists():
        candidate = base_dir / f"{base_name}_{counter:03d}"
        counter += 1

    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def find_latest_dt_package():
    candidates = [
        folder for folder in VIEWER_TEST_DIR.iterdir()
        if folder.is_dir() and folder.name.startswith("viewer_dt_package")
    ]

    if not candidates:
        raise FileNotFoundError(
            f"No viewer_dt_package folder was found in {VIEWER_TEST_DIR}."
        )

    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    return candidates[0]


def copy_base_package(base_package, output_package):
    print(f"Copying base package:")
    print(f"  from: {base_package}")
    print(f"  to:   {output_package}")

    shutil.copytree(base_package, output_package, dirs_exist_ok=True)

    (output_package / "processed").mkdir(exist_ok=True)
    (output_package / "xct_surfaces").mkdir(exist_ok=True)


def load_json(path):
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)


def natural_sort_key(path):
    text = str(path).lower()
    return [
        int(part) if part.isdigit() else part
        for part in re.split(r"(\d+)", text)
    ]


def find_part_tifs(part_id):
    all_tifs = list(XCT_RAW_DIR.rglob("*.tif")) + list(XCT_RAW_DIR.rglob("*.tiff"))

    part_pattern = re.compile(rf"part\s*[_-]?{part_id}\b|part{part_id}\b", re.IGNORECASE)

    matches = [
        path for path in all_tifs
        if part_pattern.search(str(path))
    ]

    matches.sort(key=natural_sort_key)
    return matches


def find_surface_stl(part_id):
    all_stls = list(XCT_RAW_DIR.rglob("*.stl")) + list(XCT_RAW_DIR.rglob("*.STL"))

    part_pattern = re.compile(rf"part\s*[_-]?{part_id}\b|part{part_id}\b", re.IGNORECASE)

    matches = [
        path for path in all_stls
        if part_pattern.search(str(path)) and "surface" in path.name.lower()
    ]

    if matches:
        matches.sort(key=natural_sort_key)
        return matches[0]

    # Fallback: any STL for that part.
    matches = [
        path for path in all_stls
        if part_pattern.search(str(path))
    ]

    if matches:
        matches.sort(key=natural_sort_key)
        return matches[0]

    return None


def otsu_threshold(values):
    """
    Simple Otsu threshold implementation using numpy only.
    values should be normalized 0-1.
    """
    values = values[np.isfinite(values)]

    if len(values) == 0:
        return 0.5

    hist, bin_edges = np.histogram(values, bins=256, range=(0, 1))
    hist = hist.astype(float)

    total = hist.sum()
    if total == 0:
        return 0.5

    bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2

    weight_background = np.cumsum(hist)
    weight_foreground = total - weight_background

    mean_background = np.cumsum(hist * bin_centers) / np.maximum(weight_background, 1e-12)
    mean_foreground = (
        np.cumsum((hist * bin_centers)[::-1]) /
        np.maximum(np.cumsum(hist[::-1]), 1e-12)
    )[::-1]

    variance_between = (
        weight_background[:-1] *
        weight_foreground[:-1] *
        (mean_background[:-1] - mean_foreground[:-1]) ** 2
    )

    index = int(np.argmax(variance_between))
    return float(bin_centers[:-1][index])


def robust_normalize(image):
    image = image.astype(np.float32)

    low = np.percentile(image, 1)
    high = np.percentile(image, 99)

    if high <= low:
        return np.zeros_like(image, dtype=np.float32)

    normalized = (image - low) / (high - low)
    return np.clip(normalized, 0, 1)


# ============================================================
# XCT PROCESSING
# ============================================================

def process_xct_tif_stack(part_id, tif_files):
    print(f"Processing Part {part_id}: {len(tif_files)} TIFF slices")

    point_rows = []
    slice_rows = []

    total_slices = len(tif_files)

    for slice_index, tif_path in enumerate(tif_files, start=1):
        if slice_index % 50 == 0 or slice_index == 1:
            print(f"  Part {part_id}: slice {slice_index}/{total_slices}")

        image = tifffile.imread(tif_path)

        # If RGB or multi-channel, use first channel.
        if image.ndim == 3:
            image = image[..., 0]

        # Downsample for speed.
        image = image[::PIXEL_STRIDE, ::PIXEL_STRIDE]

        norm = robust_normalize(image)

        threshold = otsu_threshold(norm)

        if MATERIAL_IS_BRIGHT:
            material_mask = norm >= threshold
        else:
            material_mask = norm <= threshold

        material_pixels = int(material_mask.sum())

        z_norm = (slice_index - 1) / max(total_slices - 1, 1)
        z_mm = z_norm * PART_HEIGHT_Z_MM
        estimated_layer = int(round(z_mm / LAYER_THICKNESS_MM)) + 1

        if material_pixels < MIN_MATERIAL_PIXELS:
            slice_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,
                "z_norm": z_norm,
                "z_mm": z_mm,
                "estimated_layer": estimated_layer,
                "material_pixels": material_pixels,
                "candidate_pixels": 0,
                "candidate_fraction": 0,
                "mean_xct_signal": float(np.mean(norm)),
                "mean_material_signal": None,
                "otsu_threshold": threshold
            })
            continue

        material_values = norm[material_mask]

        if MATERIAL_IS_BRIGHT:
            low_density_threshold = np.percentile(material_values, LOW_DENSITY_PERCENTILE)
            candidate_mask = material_mask & (norm <= low_density_threshold)
            score = 1 - norm
        else:
            high_density_threshold = np.percentile(material_values, 100 - LOW_DENSITY_PERCENTILE)
            candidate_mask = material_mask & (norm >= high_density_threshold)
            score = norm

        candidate_pixels = int(candidate_mask.sum())
        candidate_fraction = candidate_pixels / max(material_pixels, 1)

        slice_rows.append({
            "part_id": part_id,
            "slice_index": slice_index,
            "source_tif": tif_path.name,
            "z_norm": z_norm,
            "z_mm": z_mm,
            "estimated_layer": estimated_layer,
            "material_pixels": material_pixels,
            "candidate_pixels": candidate_pixels,
            "candidate_fraction": candidate_fraction,
            "mean_xct_signal": float(np.mean(norm)),
            "mean_material_signal": float(np.mean(material_values)),
            "otsu_threshold": threshold
        })

        if candidate_pixels == 0:
            continue

        rows, cols = np.where(candidate_mask)
        candidate_scores = score[rows, cols]

        order = np.argsort(candidate_scores)[::-1]
        order = order[:MAX_POINTS_PER_SLICE]

        height_px, width_px = norm.shape

        for idx in order:
            row_px = int(rows[idx])
            col_px = int(cols[idx])

            x_norm = col_px / max(width_px - 1, 1)
            y_norm = 1 - (row_px / max(height_px - 1, 1))

            x_local = x_norm * PART_LENGTH_X_MM
            y_local = y_norm * PART_WIDTH_Y_MM

            defect_score = float(candidate_scores[idx])
            xct_signal = float(norm[row_px, col_px])

            point_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,

                "x_norm": x_norm,
                "y_norm": y_norm,
                "z_norm": z_norm,

                "x_local": x_local,
                "y_local": y_local,
                "z_mm": z_mm,

                "estimated_layer": estimated_layer,
                "xct_signal": xct_signal,
                "candidate_score": defect_score,
                "candidate_type": "low_density"
            })

    return point_rows, slice_rows


def build_xct_part_summary(slice_summary):
    if slice_summary.empty:
        return pd.DataFrame()

    return slice_summary.groupby("part_id").agg(
        slice_count=("slice_index", "count"),
        total_candidate_pixels=("candidate_pixels", "sum"),
        avg_candidate_fraction=("candidate_fraction", "mean"),
        max_candidate_fraction=("candidate_fraction", "max"),
        avg_material_signal=("mean_material_signal", "mean"),
        avg_xct_signal=("mean_xct_signal", "mean")
    ).reset_index()


def copy_xct_surface_stls(output_package):
    copied = []

    surface_dir = output_package / "xct_surfaces"
    surface_dir.mkdir(exist_ok=True)

    for part_id in EXPECTED_PARTS:
        stl_path = find_surface_stl(part_id)

        if stl_path is None:
            print(f"No XCT surface STL found for Part {part_id}.")
            continue

        output_name = f"part_{part_id}_xct_surface_cleaned.stl"
        output_path = surface_dir / output_name

        shutil.copy2(stl_path, output_path)

        copied.append({
            "part_id": part_id,
            "source": str(stl_path),
            "package_path": f"xct_surfaces/{output_name}"
        })

        print(f"Copied XCT surface STL for Part {part_id}: {output_name}")

    return copied


def update_manifest(output_package, xct_summary, surface_files):
    manifest_path = output_package / "manifest.json"

    if manifest_path.exists():
        manifest = load_json(manifest_path)
    else:
        manifest = {}

    xct_part_rows = xct_summary.to_dict(orient="records") if not xct_summary.empty else []

    manifest["xct"] = {
        "available": True,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),

        "data_type": "post-process XCT inspection",
        "input_data": {
            "tif_slices_per_part": "Expected approximately 440 TIFF slices per part.",
            "surface_stl_per_part": "One surface_cleaned STL per part."
        },

        "processed_files": {
            "candidate_points": "processed/xct_candidate_points.csv",
            "slice_summary": "processed/xct_slice_summary.csv",
            "part_summary": "processed/xct_part_summary.csv",
            "surface_stls_folder": "xct_surfaces/"
        },

        "coordinate_system": {
            "current_assumption": "XCT TIFF stack is mapped into normalized part-local coordinates.",
            "x_local": "image column mapped to part length",
            "y_local": "image row mapped to part width",
            "z_mm": "slice index mapped to part height",
            "caution": (
                "This is a first-pass registration. For rigorous alignment, use datum features, "
                "fiducial marks, or feature-based registration between XCT surface STL and CAD/STL."
            )
        },

        "preprocessing": {
            "pixel_stride": PIXEL_STRIDE,
            "max_points_per_slice": MAX_POINTS_PER_SLICE,
            "material_is_bright": MATERIAL_IS_BRIGHT,
            "low_density_percentile": LOW_DENSITY_PERCENTILE,
            "candidate_meaning": (
                "Candidate low-density points are approximate XCT-derived signals. "
                "They should not be treated as confirmed defects without validation."
            )
        },

        "surface_files": surface_files,
        "part_summary": xct_part_rows
    }

    write_json(manifest_path, manifest)


# ============================================================
# MAIN
# ============================================================

def main():
    print("Building XCT-enhanced DT package")
    print("=" * 80)

    if not XCT_RAW_DIR.exists():
        raise FileNotFoundError(f"XCT raw folder was not found: {XCT_RAW_DIR}")

    base_package = find_latest_dt_package()
    output_package = make_unique_output_folder(VIEWER_TEST_DIR, OUTPUT_PACKAGE_NAME)

    copy_base_package(base_package, output_package)

    all_point_rows = []
    all_slice_rows = []

    for part_id in EXPECTED_PARTS:
        tif_files = find_part_tifs(part_id)

        if not tif_files:
            print(f"WARNING: No TIFF files found for Part {part_id}.")
            continue

        point_rows, slice_rows = process_xct_tif_stack(part_id, tif_files)

        all_point_rows.extend(point_rows)
        all_slice_rows.extend(slice_rows)

    point_df = pd.DataFrame(all_point_rows)
    slice_df = pd.DataFrame(all_slice_rows)
    part_df = build_xct_part_summary(slice_df)

    processed_dir = output_package / "processed"

    point_df.to_csv(processed_dir / "xct_candidate_points.csv", index=False)
    slice_df.to_csv(processed_dir / "xct_slice_summary.csv", index=False)
    part_df.to_csv(processed_dir / "xct_part_summary.csv", index=False)

    surface_files = copy_xct_surface_stls(output_package)

    update_manifest(output_package, part_df, surface_files)

    print()
    print("DONE")
    print("=" * 80)
    print(f"New XCT package created at:")
    print(output_package)
    print()
    print("Files added:")
    print("- processed/xct_candidate_points.csv")
    print("- processed/xct_slice_summary.csv")
    print("- processed/xct_part_summary.csv")
    print("- xct_surfaces/*.stl")
    print("- manifest.json updated")
    print()
    print(f"XCT candidate points: {len(point_df):,}")
    print(f"XCT slice summary rows: {len(slice_df):,}")
    print(f"XCT part summary rows: {len(part_df):,}")
    print()
    print("Upload this new folder to your website.")


if __name__ == "__main__":
    main()