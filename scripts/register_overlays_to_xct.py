"""
Register melt-pool coordinates to the NIST XCT part frame and classify every
point against the registered XCT TIFF material volume.

The script never deletes the original meltpool_points_master.csv. It creates a
new package folder and writes:

  processed/meltpool_points_master_registered.csv
  processed/xct_registration_report.json

The NIST Overhang Part X4 XCT data is already 3-2-1 registered in physical
millimetres. The primary datum is the EDM cut face, the secondary datum is the
-Y face, and the tertiary datum is the -X face. This script therefore preserves
the XCT frame and transforms the process coordinates into it.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import tifffile
from scipy import ndimage


NOMINAL_X_MM = 9.0
NOMINAL_Y_MM = 5.0
NOMINAL_Z_MM = 5.0
XCT_PIXELS_PER_MM = 83.661005
DEFAULT_VOXEL_MM = 1.0 / XCT_PIXELS_PER_MM
DEFAULT_BOUNDARY_TOLERANCE_MM = 0.04
NORMAL_ALIGNMENT_THRESHOLD = 0.80


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create a new DT package whose melt-pool points are registered "
            "and classified against the NIST XCT material volume."
        )
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        required=True,
        help="Root of dt_project (the folder containing data and viewer_test).",
    )
    parser.add_argument(
        "--package",
        type=Path,
        default=None,
        help=(
            "Existing viewer package to copy. If omitted, the newest "
            "viewer_dt_package* folder under viewer_test is used."
        ),
    )
    parser.add_argument(
        "--xct-root",
        type=Path,
        default=None,
        help="Raw XCT root. Default: PROJECT_ROOT/data/raw/xct",
    )
    parser.add_argument(
        "--output-name",
        default="viewer_dt_package_xct_registered",
        help="Base name for the new, non-destructive output package.",
    )
    parser.add_argument(
        "--mode",
        choices=("rigid_datum", "affine_envelope"),
        default="rigid_datum",
        help=(
            "rigid_datum preserves millimetres and corrects the EDM Z offset. "
            "affine_envelope also scales nominal XYZ extents to six fitted XCT "
            "planes and is intended for visualization, not dimensional claims."
        ),
    )
    parser.add_argument(
        "--boundary-tolerance-mm",
        type=float,
        default=DEFAULT_BOUNDARY_TOLERANCE_MM,
        help=(
            "Keep points this far outside the segmented XCT material to allow "
            "for voxel and registration uncertainty."
        ),
    )
    return parser.parse_args()


def unique_folder(parent: Path, base_name: str) -> Path:
    candidate = parent / base_name
    counter = 1

    while candidate.exists():
        candidate = parent / f"{base_name}_{counter:03d}"
        counter += 1

    return candidate


def find_latest_package(viewer_test_dir: Path) -> Path:
    candidates = [
        path
        for path in viewer_test_dir.glob("viewer_dt_package*")
        if path.is_dir()
    ]

    if not candidates:
        raise FileNotFoundError(
            f"No viewer_dt_package* folder was found under {viewer_test_dir}"
        )

    return max(candidates, key=lambda path: path.stat().st_mtime)


def part_pattern(part_id: int) -> re.Pattern[str]:
    return re.compile(
        rf"(?:part\s*[_\-\s]?{part_id})(?:\D|$)",
        re.IGNORECASE,
    )


def natural_key(path: Path) -> list[object]:
    return [
        int(piece) if piece.isdigit() else piece.lower()
        for piece in re.split(r"(\d+)", str(path))
    ]


def find_part_tiffs(xct_root: Path, part_id: int) -> list[Path]:
    pattern = part_pattern(part_id)
    files = [
        path
        for path in list(xct_root.rglob("*.tif"))
        + list(xct_root.rglob("*.tiff"))
        if pattern.search(str(path))
    ]
    return sorted(files, key=natural_key)


def find_part_surface(package: Path, xct_root: Path, part_id: int) -> Path:
    pattern = part_pattern(part_id)
    candidates = [
        path
        for path in list((package / "xct_surfaces").glob("*.stl"))
        + list((package / "xct_surfaces").glob("*.STL"))
        + list(xct_root.rglob("*.stl"))
        + list(xct_root.rglob("*.STL"))
        if pattern.search(str(path)) and "surface" in path.name.lower()
    ]

    if not candidates:
        raise FileNotFoundError(f"No XCT surface STL was found for Part {part_id}")

    return sorted(candidates, key=natural_key)[0]


STL_DTYPE = np.dtype(
    [
        ("normal", "<f4", (3,)),
        ("vertices", "<f4", (3, 3)),
        ("attribute", "<u2"),
    ]
)


def open_binary_stl(path: Path) -> np.memmap:
    with path.open("rb") as stream:
        stream.seek(80)
        triangle_count = int(np.fromfile(stream, dtype="<u4", count=1)[0])

    expected_size = 84 + triangle_count * STL_DTYPE.itemsize
    actual_size = path.stat().st_size

    if actual_size != expected_size:
        raise ValueError(
            f"{path.name} is not a supported binary STL "
            f"(expected {expected_size:,} bytes, found {actual_size:,})."
        )

    return np.memmap(
        path,
        dtype=STL_DTYPE,
        mode="r",
        offset=84,
        shape=(triangle_count,),
    )


def weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values)
    sorted_values = values[order]
    sorted_weights = weights[order]
    cumulative = np.cumsum(sorted_weights)
    target = cumulative[-1] * 0.5
    return float(sorted_values[np.searchsorted(cumulative, target)])


def fit_axis_aligned_xct_planes(stl_path: Path) -> dict:
    """
    Estimate six supplemental, perfectly flat planes from an already
    datum-aligned XCT surface.

    The planes are weighted medians of triangle centroids whose normals align
    with an axis and whose centroids lie near the appropriate outer side.
    They are registration references; the measured mesh is not flattened.
    """
    triangles = open_binary_stl(stl_path)
    raw_min = np.full(3, np.inf)
    raw_max = np.full(3, -np.inf)
    chunk_size = 250_000

    for start in range(0, len(triangles), chunk_size):
        vertices = np.asarray(
            triangles[start : start + chunk_size]["vertices"],
            dtype=np.float64,
        )
        raw_min = np.minimum(raw_min, vertices.min(axis=(0, 1)))
        raw_max = np.maximum(raw_max, vertices.max(axis=(0, 1)))

    size = raw_max - raw_min
    values: dict[str, list[np.ndarray]] = {
        "x_min": [],
        "x_max": [],
        "y_min": [],
        "y_max": [],
        "z_min": [],
        "z_max": [],
    }
    weights: dict[str, list[np.ndarray]] = {key: [] for key in values}

    for start in range(0, len(triangles), chunk_size):
        vertices = np.asarray(
            triangles[start : start + chunk_size]["vertices"],
            dtype=np.float64,
        )
        centroids = vertices.mean(axis=1)
        cross = np.cross(
            vertices[:, 1] - vertices[:, 0],
            vertices[:, 2] - vertices[:, 0],
        )
        double_area = np.linalg.norm(cross, axis=1)
        normals = np.divide(
            cross,
            np.maximum(double_area[:, None], 1e-30),
        )
        areas = double_area * 0.5

        for axis, axis_name in enumerate(("x", "y", "z")):
            side_band = max(float(size[axis]) * 0.20, 0.25)
            aligned = np.abs(normals[:, axis]) >= NORMAL_ALIGNMENT_THRESHOLD

            for side_name, side_mask in (
                ("min", centroids[:, axis] <= raw_min[axis] + side_band),
                ("max", centroids[:, axis] >= raw_max[axis] - side_band),
            ):
                key = f"{axis_name}_{side_name}"
                selected = aligned & side_mask & np.isfinite(areas) & (areas > 0)

                if selected.any():
                    values[key].append(centroids[selected, axis].astype(np.float32))
                    weights[key].append(areas[selected].astype(np.float32))

    fitted = {}

    for key in values:
        if not values[key]:
            raise RuntimeError(
                f"Could not fit the {key} reference plane in {stl_path.name}"
            )

        plane_values = np.concatenate(values[key])
        plane_weights = np.concatenate(weights[key])
        fitted[key] = weighted_median(plane_values, plane_weights)

    return {
        "source_stl": str(stl_path),
        "raw_bounds_mm": {
            "min": raw_min.tolist(),
            "max": raw_max.tolist(),
        },
        "fitted_planes_mm": fitted,
        "method": (
            "area-weighted median of aligned XCT surface facets; "
            "supplemental planes only"
        ),
        "normal_alignment_threshold": NORMAL_ALIGNMENT_THRESHOLD,
    }


def row_major_matrix(
    sx: float,
    sy: float,
    sz: float,
    tx: float,
    ty: float,
    tz: float,
) -> list[float]:
    return [
        sx,
        0.0,
        0.0,
        tx,
        0.0,
        sy,
        0.0,
        ty,
        0.0,
        0.0,
        sz,
        tz,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def build_process_transform(plane_report: dict, mode: str) -> dict:
    planes = plane_report["fitted_planes_mm"]
    x_min, x_max = planes["x_min"], planes["x_max"]
    y_min, y_max = planes["y_min"], planes["y_max"]
    z_min, z_max = planes["z_min"], planes["z_max"]

    if mode == "affine_envelope":
        sx = (x_max - x_min) / NOMINAL_X_MM
        sy = (y_max - y_min) / NOMINAL_Y_MM
        sz = (z_max - z_min) / NOMINAL_Z_MM
        matrix = row_major_matrix(sx, sy, sz, x_min, y_min, z_min)
        caution = (
            "Non-rigid visualization transform. It maps the nominal envelope "
            "to six supplemental XCT planes and must not be used to claim "
            "dimensional agreement or distortion."
        )
    else:
        # NIST already constrained the three datum planes to the part frame.
        # EDM physically removed material from the original build bottom.
        # Preserve one millimetre as one millimetre and align the nominal top
        # plane to the measured XCT top reference plane with a Z translation.
        top_based_z_shift = z_max - NOMINAL_Z_MM
        matrix = row_major_matrix(1.0, 1.0, 1.0, 0.0, 0.0, top_based_z_shift)
        caution = (
            "Rigid datum transform. Distances are preserved. Process layers "
            "removed by the EDM cut may map below the XCT primary datum."
        )

    return {
        "mode": mode,
        "matrix": matrix,
        "matrix_order": "row_major",
        "from": "melt_pool_build_mm",
        "to": "xct_part_mm",
        "caution": caution,
    }


def transform_points(points: np.ndarray, matrix_values: list[float]) -> np.ndarray:
    matrix = np.asarray(matrix_values, dtype=float).reshape(4, 4)
    homogeneous = np.column_stack([points, np.ones(len(points))])
    transformed = homogeneous @ matrix.T
    return transformed[:, :3]


def resolution_value(tag_value) -> float:
    if isinstance(tag_value, tuple) and len(tag_value) == 2:
        return float(tag_value[0]) / float(tag_value[1])
    return float(tag_value)


def read_tiff_geometry(tiff_files: list[Path]) -> dict:
    with tifffile.TiffFile(tiff_files[0]) as tiff:
        page = tiff.pages[0]
        height, width = page.shape[:2]

        try:
            pixels_per_mm_x = resolution_value(page.tags["XResolution"].value)
            pixels_per_mm_y = resolution_value(page.tags["YResolution"].value)
            spacing_x = 1.0 / pixels_per_mm_x
            spacing_y = 1.0 / pixels_per_mm_y
        except Exception:
            spacing_x = DEFAULT_VOXEL_MM
            spacing_y = DEFAULT_VOXEL_MM

    spacing_z = 0.5 * (spacing_x + spacing_y)
    depth = len(tiff_files)

    # NIST cropped the registered volume around the nominal 9 x 5 x 5 mm
    # design envelope, leaving an approximately symmetric boundary.
    origin_x = (NOMINAL_X_MM - width * spacing_x) * 0.5
    origin_y = (NOMINAL_Y_MM - height * spacing_y) * 0.5
    origin_z = (NOMINAL_Z_MM - depth * spacing_z) * 0.5

    return {
        "width_px": int(width),
        "height_px": int(height),
        "slices": int(depth),
        "spacing_mm": [spacing_x, spacing_y, spacing_z],
        "origin_mm": [origin_x, origin_y, origin_z],
        "row_direction": "-Y",
        "source": (
            "X/Y spacing from TIFF metadata; Z spacing from NIST cubic-voxel "
            "dataset description; symmetric registered crop around nominal envelope"
        ),
    }


def robust_normalize(image: np.ndarray) -> np.ndarray:
    image = image.astype(np.float32)
    low, high = np.percentile(image, [1.0, 99.0])

    if high <= low:
        return np.zeros_like(image, dtype=np.float32)

    return np.clip((image - low) / (high - low), 0.0, 1.0)


def otsu_threshold(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]

    if finite.size == 0:
        return 0.5

    histogram, edges = np.histogram(finite, bins=256, range=(0.0, 1.0))
    histogram = histogram.astype(float)
    centers = (edges[:-1] + edges[1:]) * 0.5
    total = histogram.sum()

    if total == 0:
        return 0.5

    background_weight = np.cumsum(histogram)
    foreground_weight = total - background_weight
    background_mean = np.cumsum(histogram * centers) / np.maximum(
        background_weight,
        1e-12,
    )
    foreground_mean = (
        np.cumsum((histogram * centers)[::-1])
        / np.maximum(np.cumsum(histogram[::-1]), 1e-12)
    )[::-1]
    between = (
        background_weight[:-1]
        * foreground_weight[:-1]
        * (background_mean[:-1] - foreground_mean[:-1]) ** 2
    )
    return float(centers[:-1][int(np.argmax(between))])


def material_mask_from_tiff(path: Path) -> np.ndarray:
    image = tifffile.imread(path)

    if image.ndim == 3:
        image = image[..., 0]

    normalized = robust_normalize(image)
    threshold = otsu_threshold(normalized)

    # Some distributed XCT stacks render material bright; individual boundary
    # slices can appear contrast-inverted. The registered crop includes an air
    # border, so identify material as the larger threshold class that remains
    # after removing components connected to the image border.
    high_internal = remove_border_connected(normalized >= threshold)
    low_internal = remove_border_connected(normalized < threshold)
    material = (
        high_internal
        if high_internal.sum() >= low_internal.sum()
        else low_internal
    )
    material = ndimage.binary_closing(material, iterations=1)

    labels, count = ndimage.label(material)

    if count:
        component_sizes = np.bincount(labels.ravel())
        minimum_size = max(64, int(material.size * 0.0005))
        keep = component_sizes >= minimum_size
        keep[0] = False
        material = keep[labels]

    return material


def remove_border_connected(mask: np.ndarray) -> np.ndarray:
    labels, count = ndimage.label(mask)

    if count == 0:
        return np.zeros_like(mask, dtype=bool)

    border_labels = np.unique(
        np.concatenate(
            [
                labels[0, :],
                labels[-1, :],
                labels[:, 0],
                labels[:, -1],
            ]
        )
    )
    result = mask.copy()
    result[np.isin(labels, border_labels)] = False
    return result


def points_to_voxels(points: np.ndarray, geometry: dict) -> tuple[np.ndarray, ...]:
    spacing_x, spacing_y, spacing_z = geometry["spacing_mm"]
    origin_x, origin_y, origin_z = geometry["origin_mm"]
    width = geometry["width_px"]
    height = geometry["height_px"]

    columns = np.rint((points[:, 0] - origin_x) / spacing_x - 0.5).astype(int)
    rows_from_bottom = np.rint(
        (points[:, 1] - origin_y) / spacing_y - 0.5
    ).astype(int)
    rows = (height - 1) - rows_from_bottom
    slices = np.rint((points[:, 2] - origin_z) / spacing_z - 0.5).astype(int)

    valid = (
        (columns >= 0)
        & (columns < width)
        & (rows >= 0)
        & (rows < height)
        & (slices >= 0)
        & (slices < geometry["slices"])
    )

    return columns, rows, slices, valid


def classify_part_points(
    registered_points: np.ndarray,
    tiff_files: list[Path],
    boundary_tolerance_mm: float,
) -> tuple[np.ndarray, np.ndarray, dict]:
    geometry = read_tiff_geometry(tiff_files)
    columns, rows, slices, valid = points_to_voxels(registered_points, geometry)

    inside = np.zeros(len(registered_points), dtype=bool)
    eligible = np.zeros(len(registered_points), dtype=bool)
    distance = np.full(len(registered_points), np.inf, dtype=float)
    spacing_x, spacing_y, _ = geometry["spacing_mm"]

    for slice_index in np.unique(slices[valid]):
        row_indices = np.flatnonzero(valid & (slices == slice_index))
        material = material_mask_from_tiff(tiff_files[int(slice_index)])
        outside_distance = ndimage.distance_transform_edt(
            ~material,
            sampling=(spacing_y, spacing_x),
        )

        query_rows = rows[row_indices]
        query_columns = columns[row_indices]
        point_inside = material[query_rows, query_columns]
        point_distance = outside_distance[query_rows, query_columns]

        inside[row_indices] = point_inside
        distance[row_indices] = point_distance
        eligible[row_indices] = (
            point_inside | (point_distance <= boundary_tolerance_mm)
        )

    return inside, eligible, distance, geometry


def load_manifest(package: Path) -> dict:
    path = package / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def main() -> None:
    args = parse_args()
    project_root = args.project_root.resolve()
    viewer_test_dir = project_root / "viewer_test"
    xct_root = (args.xct_root or project_root / "data" / "raw" / "xct").resolve()
    source_package = (
        args.package.resolve()
        if args.package
        else find_latest_package(viewer_test_dir)
    )

    if not source_package.exists():
        raise FileNotFoundError(f"Package was not found: {source_package}")

    source_csv = source_package / "processed" / "meltpool_points_master.csv"

    if not source_csv.exists():
        raise FileNotFoundError(f"Melt-pool CSV was not found: {source_csv}")

    output_package = unique_folder(
        source_package.parent,
        args.output_name,
    )
    print(f"Copying package:\n  from: {source_package}\n  to:   {output_package}")
    shutil.copytree(source_package, output_package)

    dataframe = pd.read_csv(source_csv)
    required_columns = {"part_id", "x_local", "y_local", "z_mm"}
    missing = required_columns - set(dataframe.columns)

    if missing:
        raise ValueError(f"Melt-pool CSV is missing columns: {sorted(missing)}")

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "canonical_coordinate_system": "xct_part_mm",
        "registration_reference": (
            "NIST 3-2-1 XCT registration: EDM cut primary datum, "
            "-Y secondary datum, -X tertiary datum"
        ),
        "mode": args.mode,
        "boundary_tolerance_mm": args.boundary_tolerance_mm,
        "parts": {},
    }
    per_part_manifest = {}

    dataframe["registered_xct_x"] = np.nan
    dataframe["registered_xct_y"] = np.nan
    dataframe["registered_xct_z"] = np.nan
    dataframe["inside_xct_material"] = False
    dataframe["distance_to_xct_material_mm"] = np.inf
    dataframe["display_eligible"] = False

    part_ids = sorted(
        int(value)
        for value in dataframe["part_id"].dropna().unique()
    )

    for part_id in part_ids:
        print(f"\nRegistering Part {part_id}")
        surface = find_part_surface(output_package, xct_root, part_id)
        tiffs = find_part_tiffs(xct_root, part_id)

        if not tiffs:
            raise FileNotFoundError(
                f"No XCT TIFF stack was found for Part {part_id} under {xct_root}"
            )

        plane_report = fit_axis_aligned_xct_planes(surface)
        transform = build_process_transform(plane_report, args.mode)
        part_mask = dataframe["part_id"].astype(int) == part_id
        source_points = dataframe.loc[
            part_mask,
            ["x_local", "y_local", "z_mm"],
        ].to_numpy(dtype=float)
        registered = transform_points(source_points, transform["matrix"])
        inside, eligible, distance, geometry = classify_part_points(
            registered,
            tiffs,
            args.boundary_tolerance_mm,
        )

        dataframe.loc[part_mask, "registered_xct_x"] = registered[:, 0]
        dataframe.loc[part_mask, "registered_xct_y"] = registered[:, 1]
        dataframe.loc[part_mask, "registered_xct_z"] = registered[:, 2]
        dataframe.loc[part_mask, "inside_xct_material"] = inside
        dataframe.loc[part_mask, "distance_to_xct_material_mm"] = distance
        dataframe.loc[part_mask, "display_eligible"] = eligible

        part_report = {
            "surface": plane_report,
            "melt_pool_to_xct": transform,
            "tiff_geometry": geometry,
            "point_counts": {
                "total": int(len(source_points)),
                "inside_material": int(inside.sum()),
                "display_eligible": int(eligible.sum()),
                "outside_display_region": int((~eligible).sum()),
            },
        }
        report["parts"][str(part_id)] = part_report
        per_part_manifest[str(part_id)] = {
            "source_to_canonical": {
                "cad": {"matrix": row_major_matrix(1, 1, 1, 0, 0, 0)},
                "xct": {"matrix": row_major_matrix(1, 1, 1, 0, 0, 0)},
                "melt_pool": transform,
            },
            "datum_planes_mm": plane_report["fitted_planes_mm"],
        }

        counts = part_report["point_counts"]
        print(
            f"  total={counts['total']:,}, "
            f"inside={counts['inside_material']:,}, "
            f"displayed={counts['display_eligible']:,}, "
            f"outside={counts['outside_display_region']:,}"
        )

    processed = output_package / "processed"
    processed.mkdir(exist_ok=True)
    registered_csv = processed / "meltpool_points_master_registered.csv"
    report_path = processed / "xct_registration_report.json"
    dataframe.to_csv(registered_csv, index=False)
    write_json(report_path, report)

    manifest = load_manifest(output_package)
    manifest["canonical_coordinate_system"] = "xct_part_mm"
    manifest["coordinate_registration"] = {
        "canonical_coordinate_system": "xct_part_mm",
        "method": (
            "NIST XCT 3-2-1 datum frame plus melt-pool registration and "
            "XCT material-volume classification"
        ),
        "source_to_canonical": {
            "cad": {"matrix": row_major_matrix(1, 1, 1, 0, 0, 0)},
            "xct": {"matrix": row_major_matrix(1, 1, 1, 0, 0, 0)},
            "melt_pool": {
                "matrix": row_major_matrix(1, 1, 1, 0, 0, 0),
                "note": (
                    "Per-part matrices are authoritative. Registered CSV "
                    "coordinates are preferred by the browser."
                ),
            },
        },
        "per_part": per_part_manifest,
        "display_policy": {
            "default": "display_eligible == true",
            "preserves_original_rows": True,
            "boundary_tolerance_mm": args.boundary_tolerance_mm,
        },
        "references": [
            "NIST J. Res. 125:125031 (2020), sections 3.3 and 4.1",
            "NIST J. Res. 125:125027 (2020)",
        ],
    }
    manifest.setdefault("files", {})[
        "melt_pool_points_registered"
    ] = "processed/meltpool_points_master_registered.csv"
    manifest["files"][
        "xct_registration_report"
    ] = "processed/xct_registration_report.json"
    write_json(output_package / "manifest.json", manifest)

    print("\nDONE")
    print(f"New package: {output_package}")
    print(f"Registered CSV: {registered_csv}")
    print(f"Registration report: {report_path}")
    print("The original package and original melt-pool CSV were not changed.")


if __name__ == "__main__":
    main()
