from pathlib import Path
from datetime import datetime, timezone
from scipy import ndimage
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
XCT_REGISTRATION_CONFIG = XCT_RAW_DIR / "xct_registration_config.json"

VIEWER_TEST_DIR = PROJECT_ROOT / "viewer_test"
OUTPUT_PACKAGE_NAME = "viewer_dt_package_xct"

EXPECTED_PARTS = [1, 2, 3, 4]

# These are fallback dimensions.
# The preferred dimensions come from xct_registration_config.json.
PART_LENGTH_X_MM = 9.0
PART_WIDTH_Y_MM = 5.0
PART_HEIGHT_Z_MM = 5.0
LAYER_THICKNESS_MM = 0.02
DEFAULT_XCT_PIXELS_PER_MM = 83.661005
DEFAULT_XCT_VOXEL_MM = 1.0 / DEFAULT_XCT_PIXELS_PER_MM

# TIFF processing settings.
# Increase PIXEL_STRIDE for faster/lighter processing.
PIXEL_STRIDE = 4

# Maximum candidate points saved per slice.
# Example: 50 points/slice * 440 slices * 4 parts = about 88,000 points.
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
        if folder.is_dir()
        and folder.name.startswith("viewer_dt_package")
    ]

    if not candidates:
        raise FileNotFoundError(
            f"No viewer_dt_package folder was found in {VIEWER_TEST_DIR}."
        )

    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    return candidates[0]


def copy_base_package(base_package, output_package):
    print("Copying base package:")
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


def part_regex(part_id):
    # Matches names like:
    # part1
    # part_1
    # part-1
    # part 1
    # overhangpartx4_part1_2Cropped
    return re.compile(
        rf"(?:part\s*[_\-\s]?{part_id})(?:\D|$)",
        re.IGNORECASE
    )


def find_part_tifs(part_id):
    all_tifs = list(XCT_RAW_DIR.rglob("*.tif")) + list(XCT_RAW_DIR.rglob("*.tiff"))
    pattern = part_regex(part_id)

    matches = [
        path for path in all_tifs
        if pattern.search(str(path))
    ]

    matches.sort(key=natural_sort_key)
    return matches


def find_surface_stl(part_id):
    all_stls = list(XCT_RAW_DIR.rglob("*.stl")) + list(XCT_RAW_DIR.rglob("*.STL"))
    pattern = part_regex(part_id)

    matches = [
        path for path in all_stls
        if pattern.search(str(path)) and "surface" in path.name.lower()
    ]

    if matches:
        matches.sort(key=natural_sort_key)
        return matches[0]

    # Fallback: any STL for that part.
    matches = [
        path for path in all_stls
        if pattern.search(str(path))
    ]

    if matches:
        matches.sort(key=natural_sort_key)
        return matches[0]

    return None


def otsu_threshold(values):
    """
    Simple Otsu threshold implementation using numpy only.
    values should be normalized 0 to 1.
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

    mean_background = (
        np.cumsum(hist * bin_centers) /
        np.maximum(weight_background, 1e-12)
    )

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


def safe_number(value, fallback):
    try:
        number = float(value)

        if np.isfinite(number):
            return number

        return fallback
    except Exception:
        return fallback


# ============================================================
# REGISTRATION CONFIG
# ============================================================

def load_xct_registration_config():
    """
    Loads the config that says how the XCT TIFF stack maps into the
    shared part_local_mm coordinate system.

    This makes the orientation fix permanent-ish:
    you edit the config, not the Python/JS logic.
    """
    if not XCT_REGISTRATION_CONFIG.exists():
        raise FileNotFoundError(
            f"Missing XCT registration config: {XCT_REGISTRATION_CONFIG}\n\n"
            "Create this file first:\n"
            "C:\\Users\\rpn\\OneDrive - NIST\\dt_project\\data\\raw\\xct\\xct_registration_config.json"
        )

    with open(XCT_REGISTRATION_CONFIG, "r", encoding="utf-8") as file:
        config = json.load(file)

    required = [
        "canonical_coordinate_system",
        "part_dimensions_mm",
        "xct_volume_mapping",
        "viewer_mapping"
    ]

    for key in required:
        if key not in config:
            raise ValueError(f"xct_registration_config.json is missing: {key}")

    validate_xct_registration_config(config)

    return config


def validate_xct_registration_config(config):
    mapping = config["xct_volume_mapping"]

    required_sources = {"tif_col", "tif_row", "tif_slice"}
    required_targets = {"x_local", "y_local", "z_mm"}

    actual_sources = set(mapping.keys())

    if actual_sources != required_sources:
        raise ValueError(
            "xct_volume_mapping must contain exactly these keys: "
            "tif_col, tif_row, tif_slice"
        )

    target_axes = []

    for source_axis, rule in mapping.items():
        if "to" not in rule:
            raise ValueError(f"{source_axis} is missing the 'to' field.")

        target_axes.append(rule["to"])

    if set(target_axes) != required_targets:
        raise ValueError(
            "xct_volume_mapping must map to exactly these targets: "
            "x_local, y_local, z_mm"
        )


def map_xct_voxel_to_part_local(
    col_px,
    row_px,
    slice_index,
    image_width_px,
    image_height_px,
    total_slices,
    config
):
    """
    Converts an XCT voxel center into the NIST-registered part coordinate
    system in physical millimetres.

    Inputs:
    TIFF scaling is read from xct_tiff_geometry when present. Otherwise the
    NIST dataset value of 83.661005 pixels/mm is used. The registered crop is
    centered around the nominal 9 x 5 x 5 mm design envelope.

    Output:
    - x_local, y_local, z_mm in millimeters
    """
    dimensions = config["part_dimensions_mm"]
    mapping = config["xct_volume_mapping"]

    length_x = safe_number(dimensions.get("length_x"), PART_LENGTH_X_MM)
    width_y = safe_number(dimensions.get("width_y"), PART_WIDTH_Y_MM)
    height_z = safe_number(dimensions.get("height_z"), PART_HEIGHT_Z_MM)

    geometry = config.get("xct_tiff_geometry", {})
    spacing = geometry.get("spacing_mm", {})
    spacing_x = safe_number(spacing.get("x"), DEFAULT_XCT_VOXEL_MM)
    spacing_y = safe_number(spacing.get("y"), DEFAULT_XCT_VOXEL_MM)
    spacing_z = safe_number(spacing.get("z"), DEFAULT_XCT_VOXEL_MM)

    crop_size = {
        "tif_col": image_width_px * spacing_x,
        "tif_row": image_height_px * spacing_y,
        "tif_slice": total_slices * spacing_z
    }
    default_origin = {
        "tif_col": (length_x - crop_size["tif_col"]) * 0.5,
        "tif_row": (width_y - crop_size["tif_row"]) * 0.5,
        "tif_slice": (height_z - crop_size["tif_slice"]) * 0.5
    }
    configured_origin = geometry.get("origin_mm", {})
    source_origins = {
        "tif_col": safe_number(configured_origin.get("x"), default_origin["tif_col"]),
        "tif_row": safe_number(configured_origin.get("y"), default_origin["tif_row"]),
        "tif_slice": safe_number(configured_origin.get("z"), default_origin["tif_slice"])
    }
    source_spacing = {
        "tif_col": spacing_x,
        "tif_row": spacing_y,
        "tif_slice": spacing_z
    }
    source_indices = {
        "tif_col": float(col_px),
        "tif_row": float(row_px),
        "tif_slice": float(slice_index - 1)
    }

    physical_result = {"x_local": None, "y_local": None, "z_mm": None}

    for source_axis, rule in mapping.items():
        target_axis = rule["to"]
        index = source_indices[source_axis]

        if rule.get("flip", False):
            count = {
                "tif_col": image_width_px,
                "tif_row": image_height_px,
                "tif_slice": total_slices
            }[source_axis]
            index = (count - 1) - index

        physical_result[target_axis] = (
            source_origins[source_axis]
            + (index + 0.5) * source_spacing[source_axis]
        )

    x_local = float(physical_result["x_local"])
    y_local = float(physical_result["y_local"])
    z_mm = float(physical_result["z_mm"])

    return {
        "x_norm": x_local / length_x,
        "y_norm": y_local / width_y,
        "z_norm": z_mm / height_z,
        "x_local": x_local,
        "y_local": y_local,
        "z_mm": z_mm
    }


def clamp01(value):
    return max(0.0, min(1.0, float(value)))


# ============================================================
# XCT PROCESSING
# ============================================================

def process_xct_tif_stack(part_id, tif_files, registration_config):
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

        original_height_px, original_width_px = image.shape[:2]

        # Downsample for speed while retaining original pixel indices for
        # physical coordinate registration.
        image = image[::PIXEL_STRIDE, ::PIXEL_STRIDE]

        norm = robust_normalize(image)

        threshold = otsu_threshold(norm)

        if MATERIAL_IS_BRIGHT:
            material_mask = norm >= threshold
        else:
            material_mask = norm <= threshold

        material_pixels = int(material_mask.sum())

        slice_norm = (slice_index - 1) / max(total_slices - 1, 1)

        # This is only a representative center-point location for the slice.
        # If the config maps tif_row or tif_col to z_mm, then a single slice has
        # many z-values. The point data is still correctly registered.
        center_registered = map_xct_voxel_to_part_local(
            col_px=(original_width_px - 1) * 0.5,
            row_px=(original_height_px - 1) * 0.5,
            slice_index=slice_index,
            image_width_px=original_width_px,
            image_height_px=original_height_px,
            total_slices=total_slices,
            config=registration_config
        )

        representative_z_mm = center_registered["z_mm"]
        representative_layer = int(round(representative_z_mm / LAYER_THICKNESS_MM)) + 1

        if material_pixels < MIN_MATERIAL_PIXELS:
            slice_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,
                "slice_norm": slice_norm,
                "representative_z_mm": representative_z_mm,
                "representative_layer": representative_layer,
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
            low_density_threshold = np.percentile(
                material_values,
                LOW_DENSITY_PERCENTILE
            )

            candidate_mask = material_mask & (norm <= low_density_threshold)
            score = 1 - norm
        else:
            high_density_threshold = np.percentile(
                material_values,
                100 - LOW_DENSITY_PERCENTILE
            )

            candidate_mask = material_mask & (norm >= high_density_threshold)
            score = norm

        candidate_pixels = int(candidate_mask.sum())
        candidate_fraction = candidate_pixels / max(material_pixels, 1)

        slice_rows.append({
            "part_id": part_id,
            "slice_index": slice_index,
            "source_tif": tif_path.name,
            "slice_norm": slice_norm,
            "representative_z_mm": representative_z_mm,
            "representative_layer": representative_layer,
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

            original_col_px = col_px * PIXEL_STRIDE
            original_row_px = row_px * PIXEL_STRIDE

            registered = map_xct_voxel_to_part_local(
                col_px=original_col_px,
                row_px=original_row_px,
                slice_index=slice_index,
                image_width_px=original_width_px,
                image_height_px=original_height_px,
                total_slices=total_slices,
                config=registration_config
            )

            x_local = registered["x_local"]
            y_local = registered["y_local"]
            z_mm = registered["z_mm"]

            estimated_layer = int(round(z_mm / LAYER_THICKNESS_MM)) + 1

            defect_score = float(candidate_scores[idx])
            xct_signal = float(norm[row_px, col_px])

            point_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,

                "x_norm": registered["x_norm"],
                "y_norm": registered["y_norm"],
                "z_norm": registered["z_norm"],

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
        return pd.DataFrame(columns=[
            "part_id",
            "slice_count",
            "total_candidate_pixels",
            "avg_candidate_fraction",
            "max_candidate_fraction",
            "avg_material_signal",
            "avg_xct_signal"
        ])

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


# ============================================================
# MANIFEST UPDATE
# ============================================================

def update_manifest(output_package, xct_summary, surface_files, registration_config):
    manifest_path = output_package / "manifest.json"

    if manifest_path.exists():
        manifest = load_json(manifest_path)
    else:
        manifest = {}

    xct_part_rows = (
        xct_summary.to_dict(orient="records")
        if not xct_summary.empty
        else []
    )

    # Top-level shared coordinate metadata.
    manifest["canonical_coordinate_system"] = registration_config[
        "canonical_coordinate_system"
    ]

    manifest["part_dimensions_mm"] = registration_config["part_dimensions_mm"]
    manifest["viewer_mapping"] = registration_config["viewer_mapping"]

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

        "registration": {
            "canonical_coordinate_system": registration_config[
                "canonical_coordinate_system"
            ],
            "xct_volume_mapping": registration_config["xct_volume_mapping"],
            "viewer_mapping": registration_config["viewer_mapping"],
            "xct_tiff_geometry": registration_config.get(
                "xct_tiff_geometry",
                {
                    "spacing_mm": {
                        "x": DEFAULT_XCT_VOXEL_MM,
                        "y": DEFAULT_XCT_VOXEL_MM,
                        "z": DEFAULT_XCT_VOXEL_MM
                    },
                    "crop_origin": "centered around nominal design envelope"
                }
            ),
            "registration_notes": registration_config.get(
                "registration_notes",
                {}
            )
        },

        "coordinate_system": {
            "current_assumption": (
                "NIST registered the XCT volume with a 3-2-1 datum before "
                "export. TIFF voxel centers are converted using physical "
                "voxel spacing and crop origin; they are not normalized to "
                "the CAD bounding box."
            ),
            "x_local": "part length direction in millimeters",
            "y_local": "part width/depth direction in millimeters",
            "z_mm": "build height direction in millimeters",
            "caution": (
                "Do not independently center or scale the registered XCT "
                "surface. The EDM cut changes the surviving Z extent."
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

    registration_config = load_xct_registration_config()

    print("Loaded XCT registration config:")
    print(json.dumps(registration_config, indent=2))
    print()

    base_package = find_latest_dt_package()
    output_package = make_unique_output_folder(
        VIEWER_TEST_DIR,
        OUTPUT_PACKAGE_NAME
    )

    copy_base_package(base_package, output_package)

    all_point_rows = []
    all_slice_rows = []

    for part_id in EXPECTED_PARTS:
        tif_files = find_part_tifs(part_id)

        if not tif_files:
            print(f"WARNING: No TIFF files found for Part {part_id}.")
            continue

        point_rows, slice_rows = process_xct_tif_stack(
            part_id=part_id,
            tif_files=tif_files,
            registration_config=registration_config
        )

        all_point_rows.extend(point_rows)
        all_slice_rows.extend(slice_rows)

    point_df = pd.DataFrame(all_point_rows)
    slice_df = pd.DataFrame(all_slice_rows)
    part_df = build_xct_part_summary(slice_df)

    processed_dir = output_package / "processed"

    point_output = processed_dir / "xct_candidate_points.csv"
    slice_output = processed_dir / "xct_slice_summary.csv"
    part_output = processed_dir / "xct_part_summary.csv"

    point_df.to_csv(point_output, index=False)
    slice_df.to_csv(slice_output, index=False)
    part_df.to_csv(part_output, index=False)

    surface_files = copy_xct_surface_stls(output_package)

    update_manifest(
        output_package=output_package,
        xct_summary=part_df,
        surface_files=surface_files,
        registration_config=registration_config
    )

    print()
    print("DONE")
    print("=" * 80)
    print("New XCT package created at:")
    print(output_package)
    print()
    print("Files added:")
    print("- processed/xct_candidate_points.csv")
    print("- processed/xct_slice_summary.csv")
    print("- processed/xct_part_summary.csv")
    print("- xct_surfaces/*.stl")
    print("- manifest.json updated with XCT registration metadata")
    print()
    print(f"XCT candidate points: {len(point_df):,}")
    print(f"XCT slice summary rows: {len(slice_df):,}")
    print(f"XCT part summary rows: {len(part_df):,}")
    print()
    print("Upload this new folder to your website.")


if __name__ == "__main__":
    main()
