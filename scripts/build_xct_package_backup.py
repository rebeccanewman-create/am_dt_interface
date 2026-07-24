from pathlib import Path
from datetime import datetime, timezone
from scipy import ndimage
import json
import re
import shutil

import numpy as np
import pandas as pd
import tifffile
import trimesh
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

LOW_DENSITY_PERCENTILE = 2.0

# Use every nth pixel so the overlay does not become too large.
PIXEL_STRIDE = 4

# Increase this so areas with more internal candidates can produce more points.
# This makes "more points" more meaningful.
MAX_POINTS_PER_SLICE = 200

# True means solid metal is brighter than air/void.
# If your XCT images are inverted, change this to False.
MATERIAL_IS_BRIGHT = True

# Removes points near the outer surface of the part.
# Higher number = farther away from surface.
SURFACE_EXCLUSION_PIXELS = 6

# Also ignore top/bottom slice boundary effects.
SURFACE_EXCLUSION_SLICES = 6

# Used to estimate the material mask from grayscale values.
MATERIAL_LOW_PERCENTILE = 5
MATERIAL_HIGH_PERCENTILE = 95

MIN_INTERIOR_PIXELS = 500
EPSILON = 1e-9

SURFACE_EXCLUSION_MM = 0.35
MIN_MATERIAL_PIXELS = 500

PART_STL_PATH = Path(
    r"C:\Users\rpn\OneDrive - NIST\dt_project"
    r"\viewer_test\viewer_dt_package_xct_015"
    r"\OverhangPart_9x5x5mm.STL"
)

# Allows points extremely close to the STL boundary to remain visible.
# This handles small numerical differences.
STL_BOUNDARY_TOLERANCE_MM = 0.02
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


def map_xct_voxel_to_part_local(col_norm, row_norm, slice_norm, config):
    """
    Converts normalized TIFF coordinates into the shared part_local_mm coordinate system.

    Inputs:
    - col_norm: image column, 0 to 1
    - row_norm: image row, 0 to 1
    - slice_norm: slice number, 0 to 1

    Output:
    - x_local, y_local, z_mm in millimeters
    """
    dimensions = config["part_dimensions_mm"]
    mapping = config["xct_volume_mapping"]

    length_x = safe_number(dimensions.get("length_x"), PART_LENGTH_X_MM)
    width_y = safe_number(dimensions.get("width_y"), PART_WIDTH_Y_MM)
    height_z = safe_number(dimensions.get("height_z"), PART_HEIGHT_Z_MM)

    source_values = {
        "tif_col": float(col_norm),
        "tif_row": float(row_norm),
        "tif_slice": float(slice_norm)
    }

    normalized_result = {
        "x_local": None,
        "y_local": None,
        "z_mm": None
    }

    for source_axis, rule in mapping.items():
        target_axis = rule["to"]
        value = source_values[source_axis]

        if rule.get("flip", False):
            value = 1 - value

        normalized_result[target_axis] = clamp01(value)

    x_local = normalized_result["x_local"] * length_x
    y_local = normalized_result["y_local"] * width_y
    z_mm = normalized_result["z_mm"] * height_z

    return {
        "x_norm": normalized_result["x_local"],
        "y_norm": normalized_result["y_local"],
        "z_norm": normalized_result["z_mm"],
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

                # Normalize the full XCT slice first.
        # Do NOT downsample the image itself here.
        # Instead, we use a stride mask later so coordinates stay accurate.
        norm = robust_normalize(image)

        threshold = otsu_threshold(norm)

        if MATERIAL_IS_BRIGHT:
            material_mask = norm >= threshold
        else:
            material_mask = norm <= threshold

        material_pixels = int(material_mask.sum())

        slice_norm = (slice_index - 1) / max(total_slices - 1, 1)

        # Representative center-point location for this slice.
        center_registered = map_xct_voxel_to_part_local(
            col_norm=0.5,
            row_norm=0.5,
            slice_norm=slice_norm,
            config=registration_config
        )

        representative_z_mm = center_registered["z_mm"]
        representative_layer = int(round(representative_z_mm / LAYER_THICKNESS_MM)) + 1

        # Skip top and bottom XCT boundary slices.
        # These often contain surface/partial-volume effects.
        if (
            slice_index <= SURFACE_EXCLUSION_SLICES or
            slice_index > total_slices - SURFACE_EXCLUSION_SLICES
        ):
            slice_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,
                "slice_norm": slice_norm,
                "representative_z_mm": representative_z_mm,
                "representative_layer": representative_layer,
                "material_pixels": material_pixels,
                "interior_pixels": 0,
                "candidate_pixels": 0,
                "candidate_fraction": 0,
                "mean_xct_signal": float(np.mean(norm)),
                "mean_material_signal": None,
                "otsu_threshold": threshold,
                "low_density_threshold": None,
                "surface_exclusion_pixels": SURFACE_EXCLUSION_PIXELS,
                "surface_exclusion_slices": SURFACE_EXCLUSION_SLICES,
                "candidate_method": "skipped_top_bottom_surface_slice"
            })
            continue

        if material_pixels < MIN_MATERIAL_PIXELS:
            slice_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,
                "slice_norm": slice_norm,
                "representative_z_mm": representative_z_mm,
                "representative_layer": representative_layer,
                "material_pixels": material_pixels,
                "interior_pixels": 0,
                "candidate_pixels": 0,
                "candidate_fraction": 0,
                "mean_xct_signal": float(np.mean(norm)),
                "mean_material_signal": None,
                "otsu_threshold": threshold,
                "low_density_threshold": None,
                "surface_exclusion_pixels": SURFACE_EXCLUSION_PIXELS,
                "surface_exclusion_slices": SURFACE_EXCLUSION_SLICES,
                "candidate_method": "not_enough_material_pixels"
            })
            continue

        # Erode the material mask inward.
        # This removes a band near the surface so we do not plot surface artifacts.
        interior_mask = ndimage.binary_erosion(
            material_mask,
            iterations=SURFACE_EXCLUSION_PIXELS
        )

        interior_pixels = int(interior_mask.sum())

        if interior_pixels < MIN_INTERIOR_PIXELS:
            slice_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,
                "slice_norm": slice_norm,
                "representative_z_mm": representative_z_mm,
                "representative_layer": representative_layer,
                "material_pixels": material_pixels,
                "interior_pixels": interior_pixels,
                "candidate_pixels": 0,
                "candidate_fraction": 0,
                "mean_xct_signal": float(np.mean(norm)),
                "mean_material_signal": float(np.mean(norm[material_mask])),
                "otsu_threshold": threshold,
                "low_density_threshold": None,
                "surface_exclusion_pixels": SURFACE_EXCLUSION_PIXELS,
                "surface_exclusion_slices": SURFACE_EXCLUSION_SLICES,
                "candidate_method": "not_enough_interior_pixels_after_surface_exclusion"
            })
            continue

        # Sample only every nth pixel so the overlay stays manageable.
        stride_mask = np.zeros_like(interior_mask, dtype=bool)
        stride_mask[::PIXEL_STRIDE, ::PIXEL_STRIDE] = True

        valid_mask = interior_mask & stride_mask
        valid_values = norm[valid_mask]

        if valid_values.size < MIN_INTERIOR_PIXELS:
            slice_rows.append({
                "part_id": part_id,
                "slice_index": slice_index,
                "source_tif": tif_path.name,
                "slice_norm": slice_norm,
                "representative_z_mm": representative_z_mm,
                "representative_layer": representative_layer,
                "material_pixels": material_pixels,
                "interior_pixels": interior_pixels,
                "candidate_pixels": 0,
                "candidate_fraction": 0,
                "mean_xct_signal": float(np.mean(norm)),
                "mean_material_signal": float(np.mean(norm[material_mask])),
                "otsu_threshold": threshold,
                "low_density_threshold": None,
                "surface_exclusion_pixels": SURFACE_EXCLUSION_PIXELS,
                "surface_exclusion_slices": SURFACE_EXCLUSION_SLICES,
                "candidate_method": "not_enough_sampled_interior_pixels"
            })
            continue

        if MATERIAL_IS_BRIGHT:
            # Solid material is assumed brighter.
            # Low-density candidates are unusually dark interior pixels.
            low_density_threshold = np.percentile(
                valid_values,
                LOW_DENSITY_PERCENTILE
            )

            candidate_mask = valid_mask & (norm <= low_density_threshold)

            denominator = max(
                low_density_threshold - float(np.min(valid_values)),
                1e-9
            )

            score = (low_density_threshold - norm) / denominator
            score = np.clip(score, 0.0, 1.0)

        else:
            # If images are inverted, low-density candidates may be unusually bright.
            low_density_threshold = np.percentile(
                valid_values,
                100 - LOW_DENSITY_PERCENTILE
            )

            candidate_mask = valid_mask & (norm >= low_density_threshold)

            denominator = max(
                float(np.max(valid_values)) - low_density_threshold,
                1e-9
            )

            score = (norm - low_density_threshold) / denominator
            score = np.clip(score, 0.0, 1.0)

        candidate_pixels = int(candidate_mask.sum())
        candidate_fraction = candidate_pixels / max(interior_pixels, 1)

        slice_rows.append({
            "part_id": part_id,
            "slice_index": slice_index,
            "source_tif": tif_path.name,
            "slice_norm": slice_norm,
            "representative_z_mm": representative_z_mm,
            "representative_layer": representative_layer,
            "material_pixels": material_pixels,
            "interior_pixels": interior_pixels,
            "candidate_pixels": candidate_pixels,
            "candidate_fraction": candidate_fraction,
            "mean_xct_signal": float(np.mean(norm)),
            "mean_material_signal": float(np.mean(norm[material_mask])),
            "otsu_threshold": threshold,
            "low_density_threshold": float(low_density_threshold),
            "surface_exclusion_pixels": SURFACE_EXCLUSION_PIXELS,
            "surface_exclusion_slices": SURFACE_EXCLUSION_SLICES,
            "candidate_method": "internal_low_density_after_surface_exclusion"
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

            col_norm = col_px / max(width_px - 1, 1)
            row_norm = row_px / max(height_px - 1, 1)

            registered = map_xct_voxel_to_part_local(
                col_norm=col_norm,
                row_norm=row_norm,
                slice_norm=slice_norm,
                config=registration_config
            )

            x_local = registered["x_local"]
            y_local = registered["y_local"]
            z_mm = registered["z_mm"]

            distance_to_box_surface_mm = min(
                x_local,
                PART_LENGTH_X_MM - x_local,
                y_local,
                PART_WIDTH_Y_MM - y_local,
                z_mm,
                PART_HEIGHT_Z_MM - z_mm
        )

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
            "candidate_type": "internal_low_density",
            "candidate_method": "internal_low_density_after_surface_exclusion",
            "surface_exclusion_pixels": SURFACE_EXCLUSION_PIXELS,
            "surface_exclusion_slices": SURFACE_EXCLUSION_SLICES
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
            "registration_notes": registration_config.get(
                "registration_notes",
                {}
            )
        },

        "coordinate_system": {
            "current_assumption": (
                "XCT TIFF stack is converted into the shared part_local_mm "
                "coordinate system using xct_registration_config.json."
            ),
            "x_local": "part length direction in millimeters",
            "y_local": "part width/depth direction in millimeters",
            "z_mm": "build height direction in millimeters",
            "caution": (
                "This is a first-pass registration. For rigorous alignment, use "
                "datum features, fiducial marks, or feature-based registration "
                "between XCT surface STL and CAD/STL."
            )
        },

        "preprocessing": {
            "pixel_stride": PIXEL_STRIDE,
            "max_points_per_slice": MAX_POINTS_PER_SLICE,
            "material_is_bright": MATERIAL_IS_BRIGHT,
            "low_density_percentile": LOW_DENSITY_PERCENTILE,
            "surface_exclusion_mm": SURFACE_EXCLUSION_MM,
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
def classify_xct_points_against_stl(
    point_rows,
    stl_path,
    boundary_tolerance_mm=STL_BOUNDARY_TOLERANCE_MM
):
    """
    Classify XCT candidates using the actual STL mesh.

    Returns:
        classified_rows:
            Every original point, including inside/outside classification.

        display_rows:
            Only points inside or extremely close to the STL.
            This is the version loaded by the interface.
    """

    if not point_rows:
        print("STL classification: no candidate points supplied.")
        return [], []

    stl_path = Path(stl_path)

    if not stl_path.exists():
        raise FileNotFoundError(
            f"Part STL was not found:\n{stl_path}"
        )

    loaded = trimesh.load(stl_path, process=True)

    if isinstance(loaded, trimesh.Scene):
        geometries = list(loaded.geometry.values())

        if not geometries:
            raise RuntimeError(
                f"No geometry was found in the STL:\n{stl_path}"
            )

        mesh = trimesh.util.concatenate(geometries)
    else:
        mesh = loaded

    if not isinstance(mesh, trimesh.Trimesh):
        raise RuntimeError(
            f"The selected file could not be loaded as a mesh:\n{stl_path}"
        )

    print("\nActual STL containment check")
    print(f"  STL: {stl_path.name}")
    print(f"  Bounds: {mesh.bounds.tolist()}")
    print(f"  Dimensions: {mesh.extents.tolist()}")
    print(f"  Watertight: {mesh.is_watertight}")

    if not mesh.is_watertight:
        raise RuntimeError(
            "The STL is not watertight, so its inside/outside region "
            "cannot be determined reliably."
        )

    # Use the registered normalized coordinates currently used by the viewer.
    normalized_points = np.asarray(
        [
            [
                float(row["x_norm"]),
                float(row["y_norm"]),
                float(row["z_norm"])
            ]
            for row in point_rows
        ],
        dtype=float
    )

    valid_coordinates = np.all(
        np.isfinite(normalized_points),
        axis=1
    )

    # Convert normalized 0–1 coordinates into the STL coordinate system.
    stl_minimum = mesh.bounds[0]
    stl_dimensions = mesh.extents

    stl_points = (
        stl_minimum
        + normalized_points * stl_dimensions
    )

    inside_stl = np.zeros(len(stl_points), dtype=bool)
    surface_distance = np.full(
        len(stl_points),
        np.inf,
        dtype=float
    )

    if valid_coordinates.any():
        valid_points = stl_points[valid_coordinates]

        inside_stl[valid_coordinates] = mesh.contains(valid_points)

        _, valid_distances, _ = trimesh.proximity.closest_point(
            mesh,
            valid_points
        )

        surface_distance[valid_coordinates] = valid_distances

    # Points within 0.02 mm of the surface are allowed because mesh
    # containment can be uncertain for a point exactly on the boundary.
    near_boundary = (
        surface_distance <= boundary_tolerance_mm
    )

    display_eligible = (
        valid_coordinates
        & (inside_stl | near_boundary)
    )

    classified_rows = []
    display_rows = []

    for index, original_row in enumerate(point_rows):
        row = dict(original_row)

        row["inside_stl"] = bool(inside_stl[index])
        row["distance_to_stl_surface_mm"] = float(
            surface_distance[index]
        )
        row["display_eligible"] = bool(
            display_eligible[index]
        )

        row["registered_stl_x"] = float(stl_points[index, 0])
        row["registered_stl_y"] = float(stl_points[index, 1])
        row["registered_stl_z"] = float(stl_points[index, 2])

        classified_rows.append(row)

        if display_eligible[index]:
            display_rows.append(dict(row))

    outside_count = int((~display_eligible).sum())
    kept_count = len(display_rows)
    original_count = len(point_rows)

    print(f"  Original candidates: {original_count:,}")
    print(f"  Outside candidates: {outside_count:,}")
    print(f"  Displayed candidates: {kept_count:,}")
    print(
        f"  Boundary tolerance: "
        f"{boundary_tolerance_mm:.3f} mm"
    )

    if original_count > 0:
        excluded_percentage = (
            100.0 * outside_count / original_count
        )

        print(
            f"  Excluded percentage: "
            f"{excluded_percentage:.1f}%"
        )

        if excluded_percentage > 80:
            print(
                "  WARNING: More than 80% of the candidates are outside "
                "the STL. This may indicate an axis, rotation, or scaling "
                "problem. Do not trust the filtered overlay until the "
                "coordinate mapping is checked."
            )

    return classified_rows, display_rows

def main():
    print("Building XCT-enhanced DT package")
    print("=" * 80)

    if not XCT_RAW_DIR.exists():
        raise FileNotFoundError(
            f"XCT raw folder was not found: {XCT_RAW_DIR}"
        )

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

    # Preserve every candidate before STL classification.
    all_raw_point_rows = []

    # Preserve every candidate with classification columns.
    all_classified_point_rows = []

    # Only eligible points will go into the interface display CSV.
    all_point_rows = []

    all_slice_rows = []

    for part_id in EXPECTED_PARTS:
        tif_files = find_part_tifs(part_id)

        if not tif_files:
            print(
                f"WARNING: No TIFF files found for Part {part_id}."
            )
            continue

        point_rows, slice_rows = process_xct_tif_stack(
            part_id=part_id,
            tif_files=tif_files,
            registration_config=registration_config
        )

        # Preserve the original candidates.
        all_raw_point_rows.extend(
            dict(row) for row in point_rows
        )

        # Classify candidates using the actual STL geometry.
        classified_rows, display_rows = (
            classify_xct_points_against_stl(
                point_rows=point_rows,
                stl_path=PART_STL_PATH,
                boundary_tolerance_mm=STL_BOUNDARY_TOLERANCE_MM
            )
        )

        # Contains all candidates with inside/outside labels.
        all_classified_point_rows.extend(classified_rows)

        # Contains only points eligible for display.
        all_point_rows.extend(display_rows)

        all_slice_rows.extend(slice_rows)

    # Create DataFrames after every part has been processed.
    raw_point_df = pd.DataFrame(all_raw_point_rows)

    classified_point_df = pd.DataFrame(
        all_classified_point_rows
    )

    point_df = pd.DataFrame(all_point_rows)
    slice_df = pd.DataFrame(all_slice_rows)

    part_df = build_xct_part_summary(slice_df)

    # Create the processed folder if it does not already exist.
    processed_dir = output_package / "processed"

    processed_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    # All original candidates, before STL containment.
    raw_point_output = (
        processed_dir / "xct_candidate_points_raw.csv"
    )

    # All candidates, including their inside/outside classification.
    classified_point_output = (
        processed_dir / "xct_candidate_points_classified.csv"
    )

    # Only eligible points. This is the file loaded by the interface.
    point_output = (
        processed_dir / "xct_candidate_points.csv"
    )

    slice_output = (
        processed_dir / "xct_slice_summary.csv"
    )

    part_output = (
        processed_dir / "xct_part_summary.csv"
    )

    raw_point_df.to_csv(
        raw_point_output,
        index=False
    )

    classified_point_df.to_csv(
        classified_point_output,
        index=False
    )

    point_df.to_csv(
        point_output,
        index=False
    )

    slice_df.to_csv(
        slice_output,
        index=False
    )

    part_df.to_csv(
        part_output,
        index=False
    )

    surface_files = copy_xct_surface_stls(
        output_package
    )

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
    print("- processed/xct_candidate_points_raw.csv")
    print("- processed/xct_candidate_points_classified.csv")
    print("- processed/xct_candidate_points.csv")
    print("- processed/xct_slice_summary.csv")
    print("- processed/xct_part_summary.csv")
    print("- xct_surfaces/*.stl")
    print("- manifest.json updated with XCT registration metadata")
    print()
    print(
        f"Raw XCT candidate points: "
        f"{len(raw_point_df):,}"
    )
    print(
        f"Classified XCT candidate points: "
        f"{len(classified_point_df):,}"
    )
    print(
        f"Displayed XCT candidate points: "
        f"{len(point_df):,}"
    )
    print(
        f"XCT slice summary rows: "
        f"{len(slice_df):,}"
    )
    print(
        f"XCT part summary rows: "
        f"{len(part_df):,}"
    )
    print()
    print("Upload this new folder to your website.")


if __name__ == "__main__":
    main()